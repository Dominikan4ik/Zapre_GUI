from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from .. import log, tgproxy
from ..tgproxy import TgError
from .workers import run_async


class TgController(QObject):
    """Состояние и действия над TG WS Proxy (установка, запуск, настройки). Работает независимо от zapret."""
    state_changed = Signal()
    checking = Signal()
    update_available = Signal(object, str)     # TgRelease, установленная версия
    uptodate = Signal(str)
    progress = Signal(int, int)
    installed = Signal(str)
    failed = Signal(str)
    busy_changed = Signal(bool)

    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.busy = False
        self.running = False
        self.listening = False
        self.version: str | None = None
        self.cfg_exists = False
        self.cfg: dict | None = None
        self.latest: tgproxy.TgRelease | None = None

    # -- настройки менеджера
    @property
    def opts(self) -> dict:
        return self.ctx.cfg["tg"]

    def set_opt(self, key: str, value) -> None:
        self.opts[key] = value
        self.ctx.cfg.save()

    def exe(self):
        return tgproxy.resolve_exe(self.opts)

    def managed(self) -> bool:
        return not (self.opts.get("exe_path") or "").strip()

    def is_installed(self) -> bool:
        return self.exe().is_file()

    def _set_busy(self, value: bool) -> None:
        self.busy = value
        self.busy_changed.emit(value)

    # -- состояние
    def refresh(self) -> None:
        exe = self.exe()

        def probe():
            procs = tgproxy.tg_processes()
            present = exe.is_file()
            cfg = tgproxy.load_config(exe) if present else None
            exists = present and tgproxy.config_path(exe).exists()
            listening = bool(procs and cfg and tgproxy.port_open(cfg["host"], cfg["port"]))
            return {"running": bool(procs), "listening": listening, "cfg_exists": bool(exists), "cfg": cfg,
                    "version": tgproxy.exe_version(exe) if present else None}

        run_async(self, probe, self._probed)

    def _probed(self, r: dict) -> None:
        new = (r["running"], r["listening"], r["version"], r["cfg_exists"])
        old = (self.running, self.listening, self.version, self.cfg_exists)
        self.running, self.listening, self.version = r["running"], r["listening"], r["version"]
        self.cfg_exists, self.cfg = r["cfg_exists"], r["cfg"]
        if new != old:
            self.state_changed.emit()

    def link(self) -> str | None:
        return tgproxy.tg_link(self.cfg) if (self.cfg and self.cfg_exists) else None

    # -- запуск / остановка
    def _run(self, job, done_msg: str = "") -> None:
        if self.busy:
            return
        self._set_busy(True)
        self.state_changed.emit()

        def done(res):
            self._set_busy(False)
            if done_msg and res != "noop":
                log.info(f"[TG] {done_msg}")
            self.refresh()
            self.state_changed.emit()

        def fail(msg):
            self._set_busy(False)
            log.error(f"[TG] {msg}")
            self.failed.emit(msg)
            self.refresh()
            self.state_changed.emit()
        run_async(self, job, done, fail)

    def start(self) -> None:
        if not self.is_installed():
            self.failed.emit("TG WS Proxy не установлен. Нажмите «Скачать последнюю версию».")
            return
        exe, managed = self.exe(), self.managed()

        def job():
            if tgproxy.tg_processes():
                return "noop"
            cfg = tgproxy.prepare(exe, managed)
            errors = tgproxy.validate_config(cfg)
            if errors:
                raise TgError("Некорректные настройки: " + "; ".join(errors))
            tgproxy.start(exe, cfg)
            return "ok"
        self._run(job)

    def stop(self) -> None:
        self._run(lambda: "ok" if tgproxy.stop() else "noop")

    def restart(self) -> None:
        exe, managed = self.exe(), self.managed()

        def job():
            tgproxy.stop()
            cfg = tgproxy.prepare(exe, managed)
            errors = tgproxy.validate_config(cfg)
            if errors:
                raise TgError("Некорректные настройки: " + "; ".join(errors))
            tgproxy.start(exe, cfg)
            return "ok"
        self._run(job, "Перезапущен")

    def apply_config(self, cfg: dict, restart: bool = True) -> None:
        tgproxy.prepare(self.exe(), self.managed())
        tgproxy.save_config(self.exe(), cfg)
        log.info("[TG] Настройки сохранены")
        if restart and self.running:
            self.restart()
        else:
            self.refresh()

    def shutdown(self) -> None:
        """Остановка при выходе из менеджера (синхронно)."""
        if self.opts.get("stop_on_exit") and tgproxy.tg_processes():
            tgproxy.stop()

    # -- обновления
    def check_updates(self, manual: bool = False) -> None:
        self.checking.emit()
        run_async(self, tgproxy.fetch_latest, lambda rel: self._checked(rel, manual),
                  lambda m: self._check_failed(m, manual))

    def _checked(self, rel, manual: bool) -> None:
        self.latest = rel
        exe = self.exe()
        have = tgproxy.exe_version(exe) if exe.is_file() else None
        if tgproxy.has_update(rel, have):
            log.info(f"[TG] Доступна версия {rel.version} (установлена: {have or 'нет'})")
            self.update_available.emit(rel, have or "")
            if have and self.opts.get("auto_update") and not manual and not self.busy:
                self.install(rel)
        else:
            log.info(f"[TG] Установлена актуальная версия: {have}")
            self.uptodate.emit(have or "")

    def _check_failed(self, msg: str, manual: bool) -> None:
        log.warn(f"[TG] Проверка обновлений не удалась: {msg}")
        if manual:
            self.failed.emit(msg)

    def install(self, rel=None) -> None:
        """Скачивает и ставит релиз (rel=None — последний). Если прокси работал — запускает снова."""
        if self.busy:
            return
        exe, managed, was_running = self.exe(), self.managed(), self.running
        self._set_busy(True)
        self.state_changed.emit()

        def job():
            r = rel or tgproxy.fetch_latest()
            asset = tgproxy.pick_asset(r)
            if not asset:
                raise TgError(f"Для этой системы ({tgproxy.asset_name()}) нет файла с проверенной контрольной суммой. "
                              f"Повторите позже или скачайте вручную: {r.html_url}")
            log.info(f"[TG] Скачиваю {r.tag} ({asset['url'].rsplit('/', 1)[-1]})…")
            tgproxy.stop()
            dl = tgproxy.download_verified(asset, exe.parent, progress=self.progress.emit)
            tgproxy.install_exe(dl, exe)
            tgproxy.prepare(exe, managed)
            got = tgproxy.exe_version(exe)
            if got and got != r.version:
                log.warn(f"[TG] Версия установленного файла ({got}) не совпала с релизом ({r.version})")
            return r.version

        def done(version):
            self._set_busy(False)
            log.info(f"[TG] Установлена версия {version}")
            self.latest = None
            self.installed.emit(version)
            self.refresh()
            self.state_changed.emit()
            if was_running:
                self.start()

        def fail(msg):
            self._set_busy(False)
            log.error(f"[TG] Установка не удалась: {msg}")
            self.failed.emit(msg)
            self.refresh()
            self.state_changed.emit()
        run_async(self, job, done, fail)
