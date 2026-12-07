"""Управление TG WS Proxy (github.com/Flowseal/tg-ws-proxy): установка и обновление официального exe,
запуск/остановка, чтение и запись его config.json.

Мы не встраиваем код прокси: управляем готовым TgWsProxy_*.exe. Так обновления upstream не ломают менеджер."""
from __future__ import annotations

import copy
import hashlib
import ipaddress
import json
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import log
from .config import app_dir
from .lists import DOMAIN_RE
from .updater import is_newer
from .winutils import IS_WIN, kill_pid, process_table

TG_REPO = "Flowseal/tg-ws-proxy"
UA = "ZapretManager/2.1"
PORTABLE_DIR = "TgWsProxy_data"
FIRST_RUN_MARKER = ".first_run_done_mtproto"
IMAGE_PREFIX = "tgwsproxy"
_SHA256 = re.compile(r"sha256:([0-9a-f]{64})", re.I)

DEFAULT_CONFIG: dict = {
    "host": "127.0.0.1",
    "port": 1443,
    "dc_ip": ["2:149.154.167.220", "4:149.154.167.220"],
    "verbose": False,
    "check_updates": False,       # обновлениями занимается менеджер (иначе exe обновляется сам и мешает нам)
    "log_max_mb": 5,
    "buf_kb": 256,
    "pool_size": 4,
    "cfproxy": True,
    "h2": True,
    "cfproxy_user_domain_enabled": False,
    "cfproxy_user_domain": [],
    "cfproxy_worker_enabled": False,
    "cfproxy_worker_domain": [],
    "force_test_dc": False,
    "no_secure": False,
}


class TgError(Exception):
    pass


# ---------------------------------------------------------------- выбор сборки и пути

def asset_name(arch: str | None = None, win_major: int | None = None) -> str:
    """Какой файл релиза нужен этой системе (x64 / ARM64 / Windows 7 64 и 32 бит)."""
    a = (arch or os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE")
         or ("AMD64" if sys.maxsize > 2**32 else "X86")).upper()
    if win_major is None:
        win_major = sys.getwindowsversion().major if IS_WIN else 10
    if "ARM64" in a:
        return "TgWsProxy_windows_arm64.exe"
    is64 = "64" in a
    if win_major < 10:
        return "TgWsProxy_windows_7_64bit.exe" if is64 else "TgWsProxy_windows_7_32bit.exe"
    return "TgWsProxy_windows.exe" if is64 else "TgWsProxy_windows_7_32bit.exe"


def managed_dir() -> Path:
    return app_dir() / "tg_ws_proxy"


def resolve_exe(tgcfg: dict) -> Path:
    """Путь к exe: указанный пользователем, иначе наша папка tg_ws_proxy/."""
    p = (tgcfg.get("exe_path") or "").strip()
    if p:
        return Path(p)
    d = managed_dir()
    if d.is_dir():
        for c in sorted(d.glob("TgWsProxy*.exe")):
            if "_old" not in c.stem.lower():
                return c
    return d / asset_name()


def data_dir(exe: Path) -> Path:
    """Где exe хранит данные: портативная папка рядом с ним, иначе %APPDATA%\\TgWsProxy (как делает сам exe)."""
    portable = exe.parent / PORTABLE_DIR
    if portable.is_dir():
        return portable
    return Path(os.environ.get("APPDATA") or Path.home()) / "TgWsProxy"


def config_path(exe: Path) -> Path:
    return data_dir(exe) / "config.json"


def log_path(exe: Path) -> Path:
    return data_dir(exe) / "proxy.log"


# ---------------------------------------------------------------- версия exe

def exe_version(path: Path) -> str | None:
    """Версия из ресурса VERSIONINFO (читается без запуска): '1.12.0'."""
    try:
        with open(path, "rb") as f:
            head = f.read(8 * 1024 * 1024)
    except OSError:
        return None
    sig = struct.pack("<I", 0xFEEF04BD)
    i = head.find(sig)
    while i >= 0:
        try:
            _, ms, ls = struct.unpack_from("<III", head, i + 4)
        except struct.error:
            return None
        parts = [ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF]
        if parts[0] < 1000 and any(parts):
            while len(parts) > 3 and parts[-1] == 0:
                parts.pop()
            return ".".join(str(p) for p in parts)
        i = head.find(sig, i + 1)
    return None


# ---------------------------------------------------------------- конфигурация

def new_secret() -> str:
    return os.urandom(16).hex()


def load_config(exe: Path) -> dict:
    """Конфиг как его увидит прокси: файл + значения по умолчанию. Секрет создаётся, если его нет."""
    raw: dict = {}
    try:
        data = json.loads(config_path(exe).read_text("utf-8"))
        if isinstance(data, dict):
            raw = data
    except (OSError, ValueError):
        pass
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(raw)
    if not re.fullmatch(r"[0-9a-fA-F]{32}", str(cfg.get("secret", ""))):
        cfg["secret"] = new_secret()
    return cfg


def save_config(exe: Path, cfg: dict) -> None:
    """Записывает только известные ключи, остальные (язык, тема, автозапуск и т.д.) сохраняются как были."""
    path = config_path(exe)
    raw: dict = {}
    try:
        data = json.loads(path.read_text("utf-8"))
        if isinstance(data, dict):
            raw = data
    except (OSError, ValueError):
        pass
    for k in list(DEFAULT_CONFIG) + ["secret"]:
        if k in cfg:
            raw[k] = cfg[k]
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(raw, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _migrate_standard(portable: Path) -> None:
    """Переносит настройки из %APPDATA%\\TgWsProxy в портативную папку (как это делает сам exe),
    чтобы ключ, уже добавленный в Telegram, не поменялся."""
    std = Path(os.environ.get("APPDATA") or Path.home()) / "TgWsProxy"
    if not std.is_dir() or std.resolve() == portable.resolve():
        return
    copied = []
    for src in std.iterdir():
        if src.is_file() and ".log" not in src.name and not src.name.endswith(".lock"):
            try:
                (portable / src.name).write_bytes(src.read_bytes())
                copied.append(src.name)
            except OSError:
                pass
    if copied:
        log.info(f"[TG] Настройки перенесены из {std} ({', '.join(copied)})")


def prepare(exe: Path, managed: bool) -> dict:
    """Готовит данные перед запуском: портативная папка (для своей копии), конфиг, пропуск окна первого запуска."""
    if managed:
        portable = exe.parent / PORTABLE_DIR
        fresh = not portable.exists() or not any(portable.iterdir())
        portable.mkdir(parents=True, exist_ok=True)
        if fresh:
            _migrate_standard(portable)
    d = data_dir(exe)
    d.mkdir(parents=True, exist_ok=True)
    cfg = load_config(exe)
    try:                                   # смотрим в сам файл: после слияния с дефолтами ключа «не видно»
        in_file = json.loads(config_path(exe).read_text("utf-8")).get("check_updates")
    except (OSError, ValueError, AttributeError):
        in_file = None
    if in_file is not False:
        cfg["check_updates"] = False
        save_config(exe, cfg)
    marker = d / FIRST_RUN_MARKER
    if not marker.exists():
        try:
            marker.touch()
        except OSError:
            pass
    return cfg


def validate_config(cfg: dict) -> list[str]:
    errors: list[str] = []
    host = str(cfg.get("host", "")).strip()
    try:
        ipaddress.ip_address(host)
    except ValueError:
        errors.append("IP-адрес: нужен IP, например 127.0.0.1 или 0.0.0.0")
    try:
        if not 1 <= int(cfg.get("port", 0)) <= 65535:
            raise ValueError
    except (TypeError, ValueError):
        errors.append("Порт: число от 1 до 65535")
    if not re.fullmatch(r"[0-9a-fA-F]{32}", str(cfg.get("secret", ""))):
        errors.append("Ключ: ровно 32 символа 0-9, a-f (нажмите «Новый ключ»)")
    for entry in cfg.get("dc_ip", []):
        dc, _, ip = str(entry).partition(":")
        try:
            int(dc)
            socket.inet_pton(socket.AF_INET, ip)
        except (ValueError, OSError):
            errors.append(f"DC → IP: «{entry}» — нужен формат номер:IP (например 4:149.154.167.220)")
    for key, lo, hi, name in (("pool_size", 0, 64, "Пул WS-сессий"), ("buf_kb", 4, 65536, "Буфер, КБ"),
                              ("log_max_mb", 1, 1000, "Размер лога, МБ")):
        try:
            if not lo <= int(cfg.get(key, 0)) <= hi:
                raise ValueError
        except (TypeError, ValueError):
            errors.append(f"{name}: число от {lo} до {hi}")
    for key, name in (("cfproxy_user_domain", "Свой домен"), ("cfproxy_worker_domain", "Cloudflare Worker")):
        for d in cfg.get(key, []):
            if not DOMAIN_RE.match(str(d).lower()):
                errors.append(f"{name}: «{d}» — некорректное доменное имя")
    return errors


def split_domains(text: str) -> list[str]:
    seen, out = set(), []
    for t in re.split(r"[\s,;]+", text.strip()):
        if t and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def tg_link(cfg: dict) -> str:
    host = str(cfg.get("host", "127.0.0.1"))
    if host == "0.0.0.0":
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("8.8.8.8", 80))
                host = s.getsockname()[0]
        except OSError:
            host = "127.0.0.1"
    return f"tg://proxy?server={host}&port={cfg.get('port', 1443)}&secret=dd{cfg.get('secret', '')}"


# ---------------------------------------------------------------- процессы

def tg_processes() -> list[tuple[int, int, str]]:
    return [p for p in process_table()
            if p[2].lower().startswith(IMAGE_PREFIX) and p[2].lower().endswith(".exe")]


def port_open(host: str, port: int, timeout: float = 0.4) -> bool:
    h = "127.0.0.1" if host in ("0.0.0.0", "", "::") else host
    try:
        with socket.create_connection((h, int(port)), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def relaunch_env() -> dict:
    """Окружение для запуска другого PyInstaller-приложения (как в upstream): без наших _PYI_/_MEIPASS."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI_", "_MEIPASS"))}
    if getattr(sys, "_MEIPASS", None):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    for var in ("PATH", "LD_LIBRARY_PATH"):
        original = env.pop(var + "_ORIG", None)
        if original is not None:
            env[var] = original
    return env


def start(exe: Path, cfg: dict, wait: float = 15.0) -> subprocess.Popen:
    if not exe.is_file():
        raise TgError(f"Не найден {exe}")
    flags = (0x00000008 | 0x00000200) if IS_WIN else 0     # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        proc = subprocess.Popen([str(exe)], cwd=str(exe.parent), env=relaunch_env(), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags,
                                close_fds=True)
    except OSError as e:
        raise TgError(f"Не удалось запустить {exe.name}: {e}") from e
    deadline = time.time() + wait
    while time.time() < deadline:
        if port_open(cfg.get("host", "127.0.0.1"), cfg.get("port", 1443)):
            log.info(f"[TG] Прокси запущен: {cfg.get('host')}:{cfg.get('port')}")
            return proc
        if proc.poll() is not None and not tg_processes():
            raise TgError("Процесс сразу завершился. Возможно, порт занят или антивирус заблокировал запуск. "
                          f"Подробности — в логе: {log_path(exe)}")
        time.sleep(0.25)
    log.warn("[TG] Процесс запущен, но порт пока не отвечает — смотрите лог прокси")
    return proc


def stop_order(table: list[tuple[int, int, str]]) -> tuple[list[int], list[int]]:
    """-> (дочерние процессы, родители). onefile-exe PyInstaller = загрузчик + дочерний процесс.
    Завершаем только дочерний: загрузчик сам удалит временную папку _MEI и выйдет."""
    cands = [p for p in table if p[2].lower().startswith(IMAGE_PREFIX) and p[2].lower().endswith(".exe")]
    pids = {p[0] for p in cands}
    children = [p[0] for p in cands if p[1] in pids]
    parents = [p[0] for p in cands if p[1] not in pids]
    return children, parents


def stop(timeout: float = 8.0) -> bool:
    """Останавливает прокси. True — если что-то было запущено."""
    table = process_table()
    children, parents = stop_order(table)
    if not children and not parents:
        return False
    for pid in children:
        kill_pid(pid)
    deadline = time.time() + timeout
    while time.time() < deadline and tg_processes():
        time.sleep(0.2)
    for pid, _, _ in tg_processes():          # загрузчик не вышел сам — добиваем с деревом
        kill_pid(pid, tree=True)
    time.sleep(0.3)
    log.info("[TG] Прокси остановлен")
    return True


# ---------------------------------------------------------------- релизы и установка

@dataclass
class TgRelease:
    tag: str
    version: str
    html_url: str
    assets: dict = field(default_factory=dict)      # имя -> {"url", "digest"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _open(url: str, timeout: float, headers: dict | None = None):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})}),
                                  timeout=timeout)


def fetch_latest(timeout: float = 12) -> TgRelease:
    """GitHub API (даёт контрольные суммы). Если недоступен — только номер версии через редирект."""
    errors = []
    try:
        with _open(f"https://api.github.com/repos/{TG_REPO}/releases/latest", timeout,
                   {"Accept": "application/vnd.github+json"}) as r:
            d = json.load(r)
        tag = str(d["tag_name"]).strip()
        assets = {a["name"]: {"url": a["browser_download_url"], "digest": a.get("digest") or ""}
                  for a in d.get("assets", []) if a.get("name") and a.get("browser_download_url")}
        return TgRelease(tag, tag.lstrip("vV"), d.get("html_url") or f"https://github.com/{TG_REPO}/releases/latest",
                         assets)
    except Exception as e:                                   # noqa: BLE001
        errors.append(f"API: {e}")
    try:
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            opener.open(urllib.request.Request(f"https://github.com/{TG_REPO}/releases/latest",
                                               headers={"User-Agent": UA}), timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code not in (301, 302, 303, 307, 308):
                raise
            tag = (e.headers.get("Location") or "").rstrip("/").rsplit("/", 1)[-1]
        if tag:
            rel = TgRelease(tag, tag.lstrip("vV"), f"https://github.com/{TG_REPO}/releases/tag/{tag}")
            try:       # страница со списком файлов тоже отдаёт SHA-256 и не упирается в лимит API
                with _open(f"https://github.com/{TG_REPO}/releases/expanded_assets/{tag}", timeout) as r:
                    rel.assets = parse_expanded_assets(r.read().decode("utf-8", "replace"))
            except Exception as e:                           # noqa: BLE001
                errors.append(f"assets: {e}")
            return rel
    except Exception as e:                                   # noqa: BLE001
        errors.append(f"redirect: {e}")
    raise TgError("Не удалось получить данные о релизе (" + "; ".join(errors) + ")")


def parse_expanded_assets(html: str) -> dict:
    """Имя файла -> {"url", "digest"} из HTML страницы expanded_assets."""
    assets = {}
    for block in re.split(r"<li\b", html)[1:]:
        m = re.search(r'href="(/[^"]*/releases/download/[^"]+/([^"/]+))"', block)
        d = _SHA256.search(block)
        if m and d:
            assets[m.group(2)] = {"url": "https://github.com" + m.group(1), "digest": d.group(0).lower()}
    return assets


def pick_asset(rel: TgRelease, name: str | None = None) -> dict | None:
    """Файл релиза для этой системы — только с контрольной суммой SHA-256 (как требует и сам прокси)."""
    a = rel.assets.get(name or asset_name())
    return a if a and _SHA256.fullmatch(a.get("digest", "")) else None


def has_update(rel: TgRelease, installed: str | None) -> bool:
    return is_newer(rel.version, installed)


def download_verified(asset: dict, dest_dir: Path, progress=None, cancel=None) -> Path:
    m = _SHA256.fullmatch(asset.get("digest", ""))
    if not m:
        raise TgError("У файла релиза нет контрольной суммы SHA-256 — установка отменена")
    dest_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=str(dest_dir), suffix=".part", prefix="TgWsProxy_dl_")
    path = Path(name)
    try:
        sha = hashlib.sha256()
        with os.fdopen(fd, "wb") as out, _open(asset["url"], 30) as r:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                if cancel is not None and cancel.is_set():
                    raise TgError("Загрузка отменена")
                chunk = r.read(65536)
                if not chunk:
                    break
                out.write(chunk)
                sha.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        if sha.hexdigest() != m.group(1).lower():
            raise TgError("Контрольная сумма файла не совпала с указанной на GitHub — файл отброшен")
        return path
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def install_exe(downloaded: Path, exe: Path) -> None:
    """Подменяет exe с откатом. Прокси к этому моменту должен быть остановлен."""
    with open(downloaded, "rb") as f:
        head = f.read(2)
    if head != b"MZ" or downloaded.stat().st_size < 5 * 1024 * 1024:
        raise TgError("Скачанный файл не похож на программу Windows")
    exe.parent.mkdir(parents=True, exist_ok=True)
    backup = exe.with_name(exe.stem + "_oldtgws.exe")     # так же называет резерв и сам прокси — он его чистит
    had_old = exe.exists()
    if had_old:
        backup.unlink(missing_ok=True)
        exe.rename(backup)
    try:
        downloaded.replace(exe)
    except OSError as e:
        restored = True
        if had_old:
            try:
                backup.replace(exe)
            except OSError:
                restored = False
        raise TgError(f"Не удалось заменить {exe.name}: {e}" + (
            "" if restored else f". Прежняя версия сохранена как {backup.name} — верните ей имя {exe.name}")) from e
