"""Разбор general*.bat -> готовая командная строка движка (winws.exe / winws2.exe) без запуска bat-файлов.

Поддерживаются обе линейки zapret-discord-youtube:
  * 1.x — bin/winws.exe;
  * 2.x — bin/winws2.exe + Lua-скрипты (--lua-init), переменные %LUA%, %YoutubeWSOptions%, %YoutubeWSProfile%.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

GAME_FILE = Path("utils") / "game_filter.enabled"
YWS_FILE = Path("utils") / "youtube_ws.enabled"
ENGINES = ("winws2.exe", "winws.exe")
_PORTS_RE = re.compile(r"^\d{1,5}(-\d{1,5})?$")
GAME_MODES = {"disabled": "Отключён", "all": "TCP и UDP", "tcp": "Только TCP", "udp": "Только UDP"}
YWS_MODES = {"ws-disorder": "ws-disorder (по умолчанию)", "ws-disorder2": "ws-disorder2",
             "ws-fake": "ws-fake", "disabled": "Выключен"}


@dataclass
class GameFilter:
    mode: str = "disabled"
    tcp: str = "1024-65535"
    udp: str = "1024-65535"

    @property
    def tcp_value(self) -> str:
        return self.tcp if self.mode in ("all", "tcp") else "12"

    @property
    def udp_value(self) -> str:
        return self.udp if self.mode in ("all", "udp") else "12"


def read_game_filter(zdir: Path) -> GameFilter:
    gf = GameFilter()
    try:
        text = (zdir / GAME_FILE).read_text("utf-8", errors="replace")
    except OSError:
        return gf
    for line in text.splitlines():
        k, _, v = line.strip().partition("=")
        k, v = k.strip().lower(), v.strip().lower()
        if k == "mode" and v in GAME_MODES:
            gf.mode = v
        elif k == "tcp" and _PORTS_RE.match(v):
            gf.tcp = v
        elif k == "udp" and _PORTS_RE.match(v):
            gf.udp = v
        elif not v and k in GAME_MODES:      # старый формат: просто "all" / "tcp" / "udp"
            gf.mode = k
    return gf


def write_game_filter(zdir: Path, gf: GameFilter) -> None:
    p = zdir / GAME_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"mode={gf.mode}\r\ntcp={gf.tcp}\r\nudp={gf.udp}\r\n", encoding="utf-8")


# ---------------------------------------------------------------- YouTube WS (только zapret 2.x)

_YWS_ACTIONS = {
    "ws-fake": ("--lua-desync=fake:blob=gz:tcp_seq=-10000:tcp_ack=-66000:ip_id=zero:repeats=5 "
                "--lua-desync=multidisorder:pos=1,midsld:ip_id=zero", "--blob=gz:0x00000000"),
    "ws-disorder": ("--lua-desync=multidisorder:pos=1,midsld-1:ip_id=zero", ""),
    "ws-disorder2": ("--lua-desync=multidisorder:pos=1,sld+2,midsld+2,endhost-3:ip_id=zero", ""),
}


def read_youtube_ws(zdir: Path) -> str:
    """Как service.bat: нет файла -> ws-disorder; файл без/с неизвестным mode= -> disabled."""
    p = zdir / YWS_FILE
    if not p.exists():
        return "ws-disorder"
    try:
        text = p.read_text("utf-8", errors="replace")
    except OSError:
        return "ws-disorder"
    mode = "disabled"
    for line in text.splitlines():
        m = re.fullmatch(r"mode=([a-z][a-z0-9-]*)", line.strip(), re.I)
        if m and m.group(1).lower() in YWS_MODES:
            mode = m.group(1).lower()
    return mode


def write_youtube_ws(zdir: Path, mode: str) -> None:
    p = zdir / YWS_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"mode={mode}\r\n", encoding="utf-8")


def youtube_ws_args(mode: str) -> tuple[str, str]:
    """-> (%YoutubeWSOptions%, %YoutubeWSProfile%) — те же строки, что собирает service.bat."""
    if mode not in _YWS_ACTIONS:
        return "", ""
    actions, extra = _YWS_ACTIONS[mode]
    options = ('--wf-tcp-empty=1 --ipcache-hostname=1 --lua-init=@"..\\lua\\wssize-compensate.lua" '
               '--lua-init=@"..\\lua\\wssize-retry.lua"')
    if extra:
        options += " " + extra
    profile = ("--name=GooglevideoWS --filter-tcp=443 --hostlist-domains=googlevideo.com --payload=all "
               "--in-range=-s1 --lua-desync=wssize_first_retry --lua-desync=wssize_compensate --in-range=x "
               f"--lua-desync=wssize:wsize=1:scale=1 --payload=tls_client_hello {actions} --new")
    return options, profile


# ---------------------------------------------------------------- разбор bat

_EXE_RE = re.compile(r'(winws2?\.exe)"?\s*(.*)$', re.I)


def extract_command(text: str) -> tuple[str, str] | None:
    """Достаёт (имя exe, аргументы) из bat. Учитывает переносы через ^ и пустые строки между ними
    (service.bat читает файл через for /f, который пустые строки пропускает)."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for i, line in enumerate(lines):
        if line.lstrip().lower().startswith(("rem ", "::")):
            continue
        m = _EXE_RE.search(line)
        if not m or "--" not in m.group(2):
            continue
        first = m.group(2).rstrip()
        pending = first.endswith("^")
        parts = [first[:-1] if pending else first]
        j = i
        while pending and j + 1 < len(lines):
            j += 1
            ln = lines[j].strip()
            if not ln:
                continue
            pending = ln.endswith("^")
            parts.append(ln[:-1].rstrip() if pending else ln)
        return m.group(1).lower(), " ".join(p.strip() for p in parts if p.strip())
    return None


def tokenize(cmd: str) -> list[str]:
    """Разбиение как в cmd.exe: кавычки группируют, ^ экранирует символ вне кавычек."""
    out: list[str] = []
    cur: list[str] = []
    in_q = has = False
    i = 0
    while i < len(cmd):
        ch = cmd[i]
        if ch == '"':
            in_q, has = not in_q, True
        elif ch == "^" and not in_q and i + 1 < len(cmd):
            i += 1
            cur.append(cmd[i])
            has = True
        elif ch.isspace() and not in_q:
            if has:
                out.append("".join(cur))
                cur, has = [], False
        else:
            cur.append(ch)
            has = True
        i += 1
    if has:
        out.append("".join(cur))
    return out


@dataclass
class Strategy:
    name: str          # например "general (ALT2)"
    path: Path
    template: str      # аргументы с переменными %BIN%, %LISTS%, %LUA%, %GameFilterTCP% ...
    exe: str = "winws.exe"

    @property
    def uses_youtube_ws(self) -> bool:
        return "%youtubews" in self.template.lower()

    def build_args(self, zdir: Path, gf: GameFilter) -> list[str]:
        sep = os.sep
        yo, yp = youtube_ws_args(read_youtube_ws(zdir))
        env = {
            "bin": str(zdir / "bin") + sep,
            "lists": str(zdir / "lists") + sep,
            "lua": str(zdir / "lua") + sep,
            "~dp0": str(zdir) + sep,
            "gamefiltertcp": gf.tcp_value,
            "gamefilterudp": gf.udp_value,
            "gamefilter": gf.tcp_value if gf.mode in ("tcp", "all") else gf.udp_value if gf.mode == "udp" else "12",
            "youtubewsoptions": yo,
            "youtubewsprofile": yp,
        }
        text = re.sub(r"%([~\w]+)%", lambda m: env.get(m.group(1).lower(), m.group(0)), self.template)
        return tokenize(text)

    def command_preview(self, zdir: Path, gf: GameFilter) -> str:
        return self.exe + " " + " ".join(self.build_args(zdir, gf))


def _sort_key(name: str):
    num = re.search(r"(\d+)", name)
    base = re.sub(r"\d+", "", name).lower()
    return (0 if name.lower() == "general" else 1, base, int(num.group(1)) if num else 0)


def bat_files(zdir: Path) -> list[Path]:
    if not zdir.is_dir():
        return []
    return [p for p in zdir.glob("*.bat") if p.name.lower() != "service.bat"]


def discover(zdir: Path) -> list[Strategy]:
    """Все *.bat в корне папки zapret, где есть запуск winws.exe / winws2.exe (кроме service.bat)."""
    result: list[Strategy] = []
    for p in bat_files(zdir):
        try:
            text = p.read_text("utf-8-sig", errors="replace")
        except OSError:
            continue
        found = extract_command(text)
        if found:
            exe, cmd = found
            result.append(Strategy(name=p.stem, path=p, template=cmd, exe=exe))
    result.sort(key=lambda s: _sort_key(s.name))
    return result


def engine_exe(zdir: Path) -> str | None:
    """Какой движок лежит в bin: winws2.exe (zapret 2.x) или winws.exe (1.x)."""
    for n in ENGINES:
        if (zdir / "bin" / n).is_file():
            return n
    return None


def zapret_installed(zdir: Path) -> bool:
    return engine_exe(zdir) is not None
