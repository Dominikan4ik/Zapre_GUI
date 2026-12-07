from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from pathlib import Path

IS_WIN = sys.platform.startswith("win")
NO_WINDOW = 0x08000000 if IS_WIN else 0
TASK_NAME = "ZapretManager"


def decode(b: bytes | None) -> str:
    if not b:
        return ""
    for enc in (("utf-8",) if not IS_WIN else ("utf-8", "cp866", "cp1251")):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode("utf-8", "replace")


def run_hidden(cmd: list[str], timeout: float = 15) -> subprocess.CompletedProcess:
    """Запуск без окна консоли. Возвращает CompletedProcess с bytes."""
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout,
                              creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)
    except (FileNotFoundError, PermissionError):
        return subprocess.CompletedProcess(cmd, 127, b"", b"command not found")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, b"", b"timeout")


def is_admin() -> bool:
    if IS_WIN:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _q(s: str) -> str:
    return '"' + s.replace('"', '\\"') + '"'


def relaunch_as_admin() -> bool:
    """Перезапуск с запросом UAC. True, если запрос отправлен."""
    if not IS_WIN:
        return False
    if getattr(sys, "frozen", False):
        exe, args = sys.executable, sys.argv[1:]
    else:
        exe, args = sys.executable, [os.path.abspath(sys.argv[0]), *sys.argv[1:]]
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", exe, " ".join(_q(a) for a in args), None, 1)
        return rc > 32
    except Exception:
        return False


def _autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return f'{_q(sys.executable)} --minimized'
    pyw = Path(sys.executable).with_name("pythonw.exe")
    py = str(pyw if pyw.exists() else sys.executable)
    return f'{_q(py)} {_q(os.path.abspath(sys.argv[0]))} --minimized'


def autostart_enabled() -> bool:
    if not IS_WIN:
        return False
    return run_hidden(["schtasks", "/Query", "/TN", TASK_NAME]).returncode == 0


def set_autostart(enable: bool) -> tuple[bool, str]:
    """Автозапуск при входе в Windows через планировщик (с повышенными правами, без UAC-окна)."""
    if not IS_WIN:
        return False, "Доступно только в Windows"
    if enable:
        r = run_hidden(["schtasks", "/Create", "/TN", TASK_NAME, "/TR", _autostart_command(),
                        "/SC", "ONLOGON", "/RL", "HIGHEST", "/F"])
    else:
        r = run_hidden(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"])
    return r.returncode == 0, decode(r.stderr or r.stdout).strip()


# ---------------------------------------------------------------- процессы

def _toolhelp_table() -> list[tuple[int, int, str]]:
    """Таблица процессов Windows через ToolHelp32: (pid, ppid, имя exe)."""
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32FirstW.restype = wintypes.BOOL
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)       # TH32CS_SNAPPROCESS
    if snap in (None, ctypes.c_void_p(-1).value):
        raise OSError("CreateToolhelp32Snapshot failed")
    out: list[tuple[int, int, str]] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            out.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID), entry.szExeFile))
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return out


def process_table() -> list[tuple[int, int, str]]:
    """[(pid, ppid, имя)] всех процессов. Без внешних зависимостей."""
    if IS_WIN:
        try:
            return _toolhelp_table()
        except Exception:                                    # noqa: BLE001 — запасной вариант
            r = run_hidden(["tasklist", "/FO", "CSV", "/NH"])
            out = []
            for line in decode(r.stdout).splitlines():
                parts = line.strip().strip('"').split('","')
                if len(parts) > 1 and parts[1].isdigit():
                    out.append((int(parts[1]), 0, parts[0]))
            return out
    r = run_hidden(["ps", "-eo", "pid=,ppid=,stat=,comm="])
    out = []
    for line in decode(r.stdout).splitlines():
        parts = line.split(None, 3)
        if len(parts) == 4 and parts[0].isdigit() and parts[1].isdigit() and not parts[2].startswith("Z"):
            out.append((int(parts[0]), int(parts[1]), parts[3].strip()))     # зомби — уже завершённые
    return out


def kill_pid(pid: int, tree: bool = False) -> None:
    if IS_WIN:
        cmd = ["taskkill", "/F", "/PID", str(pid)]
        if tree:
            cmd.insert(2, "/T")
        run_hidden(cmd)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass
