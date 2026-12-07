from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLineEdit, QMessageBox,
                               QPlainTextEdit, QProgressBar, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from .. import tgproxy
from .style import C, button, card, label


class TgTab(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win, self.ctx, self.tg = win, win.ctx, win.tg
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        # ------------------------------------------------ статус
        c, l = card()
        self.lbl_state = label("", "h1")
        self.lbl_sub = label("", "muted", wrap=True)
        self.btn_start = button("▶  Запустить", "primary")
        self.btn_stop = button("■  Остановить", "danger")
        self.btn_restart = button("↻  Перезапустить")
        top = QHBoxLayout()
        top.addWidget(self.lbl_state, 1)
        for b in (self.btn_restart, self.btn_stop, self.btn_start):
            top.addWidget(b)
        l.addLayout(top)
        l.addWidget(self.lbl_sub)
        self.btn_open = button("Открыть в Telegram")
        self.btn_copy = button("Скопировать ссылку")
        self.lbl_link = label("", "muted", wrap=True)
        l.addLayout(self._row(self.btn_open, self.btn_copy))
        l.addWidget(self.lbl_link)
        l.addWidget(label("Если Telegram не подхватил ссылку: Настройки → Продвинутые настройки → Тип подключения → "
                          "Прокси → MTProto; сервер, порт и ключ — как в ссылке (кнопка «Скопировать ссылку»).",
                          "muted", wrap=True))
        lay.addWidget(c)

        # ------------------------------------------------ программа и обновления
        c, l = card("Программа и обновления", "Официальный TG WS Proxy (Flowseal) — менеджер скачивает его из релизов "
                                              "GitHub, проверяет SHA-256 и запускает. Проверка обновлений внутри "
                                              "самого прокси отключается, чтобы они не конфликтовали.")
        self.lbl_path = label("", wrap=True)
        self.lbl_ver = label("")
        self.bar = QProgressBar()
        self.bar.hide()
        self.btn_install = button("Скачать последнюю версию", "primary")
        self.btn_check = button("Проверить обновления")
        self.btn_pick = button("Указать exe…")
        self.btn_reset = button("Использовать папку менеджера")
        self.cb_update = QCheckBox("Устанавливать обновления автоматически")
        self.cb_start = QCheckBox("Запускать вместе с менеджером")
        self.cb_stop = QCheckBox("Останавливать при выходе из менеджера")
        for w in (self.lbl_path, self.lbl_ver, self.bar):
            l.addWidget(w)
        l.addLayout(self._row(self.btn_install, self.btn_check, self.btn_pick, self.btn_reset))
        for cb, key in ((self.cb_update, "auto_update"), (self.cb_start, "auto_start"), (self.cb_stop, "stop_on_exit")):
            cb.setChecked(bool(self.tg.opts.get(key)))
            cb.toggled.connect(lambda v, k=key: self.tg.set_opt(k, bool(v)))
            l.addWidget(cb)
        l.addWidget(label("Антивирусы иногда реагируют на exe прокси из-за упаковщика PyInstaller — это известная "
                          "особенность сборки; исходники открыты.", "muted", wrap=True))
        lay.addWidget(c)

        # ------------------------------------------------ настройки прокси
        self.card_cfg, l = card("Настройки прокси", "Те же параметры, что в окне настроек самого прокси. "
                                                    "После сохранения прокси перезапускается.")
        self.ed_host = QLineEdit()
        self.ed_host.setFixedWidth(150)
        self.sp_port = QSpinBox()
        self.sp_port.setRange(1, 65535)
        self.ed_secret = QLineEdit()
        self.ed_secret.setStyleSheet("font-family: Consolas, 'DejaVu Sans Mono', monospace;")
        b_secret = button("Новый ключ")
        l.addLayout(self._row(label("IP-адрес:"), self.ed_host, label("Порт:"), self.sp_port))
        l.addLayout(self._row(label("Ключ:"), self.ed_secret, b_secret, stretch_end=False))
        l.addWidget(label("Датацентры Telegram (DC → IP), по одному правилу на строку, формат номер:IP", "muted"))
        self.ed_dc = QPlainTextEdit()
        self.ed_dc.setFixedHeight(64)
        l.addWidget(self.ed_dc)
        self.cb_cf = QCheckBox("Резервный Cloudflare-прокси (если прямое подключение недоступно)")
        self.cb_h2 = QCheckBox("Мультиплексирование медиа (HTTP/2)")
        self.cb_cfdom = QCheckBox("Свой домен Cloudflare:")
        self.ed_cfdom = QLineEdit()
        self.ed_cfdom.setPlaceholderText("домены через запятую")
        self.cb_cfw = QCheckBox("Cloudflare Worker:")
        self.ed_cfw = QLineEdit()
        self.ed_cfw.setPlaceholderText("name.account.workers.dev, …")
        l.addWidget(self.cb_cf)
        l.addWidget(self.cb_h2)
        h = QHBoxLayout()
        h.addWidget(self.cb_cfdom)
        h.addWidget(self.ed_cfdom, 1)
        l.addLayout(h)
        h = QHBoxLayout()
        h.addWidget(self.cb_cfw)
        h.addWidget(self.ed_cfw, 1)
        l.addLayout(h)
        self.sp_pool, self.sp_buf, self.sp_logmb = QSpinBox(), QSpinBox(), QSpinBox()
        self.sp_pool.setRange(0, 64)
        self.sp_buf.setRange(4, 65536)
        self.sp_logmb.setRange(1, 1000)
        l.addLayout(self._row(label("Пул WS-сессий:"), self.sp_pool, label("Буфер, КБ:"), self.sp_buf,
                              label("Размер лога, МБ:"), self.sp_logmb))
        self.cb_verbose = QCheckBox("Подробный лог (verbose)")
        self.cb_nosecure = QCheckBox("Без TLS для CF-прокси и worker (порт 80)")
        self.cb_testdc = QCheckBox("Тестовые датацентры Telegram")
        l.addLayout(self._row(self.cb_verbose, self.cb_nosecure, self.cb_testdc))
        self.lbl_err = label("", wrap=True)
        self.lbl_err.setStyleSheet(f"color: {C['bad']};")
        l.addWidget(self.lbl_err)
        self.btn_save = button("Сохранить и применить", "primary")
        self.btn_discard = button("Отменить изменения")
        l.addLayout(self._row(self.btn_save, self.btn_discard))
        lay.addWidget(self.card_cfg)

        # ------------------------------------------------ лог
        c, l = card("Лог прокси")
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFixedHeight(170)
        self.log_view.setStyleSheet("font-family: Consolas, 'DejaVu Sans Mono', monospace; font-size: 12px;")
        b_log, b_logfile = button("Обновить"), button("Открыть файл лога")
        l.addWidget(self.log_view)
        l.addLayout(self._row(b_log, b_logfile))
        lay.addWidget(c)
        lay.addStretch(1)

        # ------------------------------------------------ сигналы
        self.btn_start.clicked.connect(self.tg.start)
        self.btn_stop.clicked.connect(self.tg.stop)
        self.btn_restart.clicked.connect(self.tg.restart)
        self.btn_open.clicked.connect(self._open_telegram)
        self.btn_copy.clicked.connect(self._copy_link)
        self.btn_install.clicked.connect(lambda: self._install())
        self.btn_check.clicked.connect(lambda: self.tg.check_updates(manual=True))
        self.btn_pick.clicked.connect(self._pick_exe)
        self.btn_reset.clicked.connect(self._reset_exe)
        b_secret.clicked.connect(lambda: self.ed_secret.setText(tgproxy.new_secret()))
        self.btn_save.clicked.connect(self._save)
        self.btn_discard.clicked.connect(self.load_form)
        b_log.clicked.connect(self.load_log)
        b_logfile.clicked.connect(self._open_log)
        t = self.tg
        t.state_changed.connect(self.refresh_view)
        t.busy_changed.connect(lambda _: self.refresh_view())
        t.checking.connect(lambda: self.lbl_ver.setText(self._ver_text() + "   · проверяю…"))
        t.update_available.connect(self._on_available)
        t.uptodate.connect(lambda v: self.refresh_view())
        t.progress.connect(self._on_progress)
        t.installed.connect(self._on_installed)
        t.failed.connect(self._on_failed)
        self.cb_cfdom.toggled.connect(self.ed_cfdom.setEnabled)
        self.cb_cfw.toggled.connect(self.ed_cfw.setEnabled)
        self.load_form()
        self.refresh_view()

    # ------------------------------------------------------------ helpers
    @staticmethod
    def _row(*widgets, stretch_end: bool = True):
        h = QHBoxLayout()
        h.setSpacing(8)
        for w in widgets:
            h.addWidget(w, 1 if isinstance(w, QLineEdit) and not stretch_end else 0)
        if stretch_end:
            h.addStretch(1)
        return h

    def _ver_text(self) -> str:
        have = self.tg.version or ("не определена" if self.tg.is_installed() else "не установлена")
        latest = self.tg.latest.version if self.tg.latest else None
        return f"Установленная версия: {have}" + (f"   ·   последняя: {latest}" if latest else "")

    # ------------------------------------------------------------ отображение
    def refresh_view(self) -> None:
        t = self.tg
        installed = t.is_installed()
        busy = t.busy
        cfg = t.cfg
        endpoint = f"{cfg['host']}:{cfg['port']}" if cfg else ""
        if busy:
            text, color, sub = "●  Выполняется операция…", C["accent"], "Подождите несколько секунд."
        elif not installed:
            text, color = "●  Не установлен", C["muted"]
            sub = "Нажмите «Скачать последнюю версию» — менеджер сам загрузит и проверит файл."
        elif t.running and t.listening:
            text, color, sub = "●  Прокси работает", C["ok"], f"Слушает {endpoint}. Telegram подключается через него."
        elif t.running:
            text, color = "●  Запускается…", C["warn"]
            sub = f"Процесс запущен, порт {endpoint} пока не отвечает. Если так долго — смотрите лог ниже."
        else:
            text, color, sub = "●  Остановлен", C["muted"], "Нажмите «Запустить»."
        self.lbl_state.setText(text)
        self.lbl_state.setStyleSheet(f"color: {color};")
        self.lbl_sub.setText(sub)
        running = t.running
        self.btn_start.setEnabled(installed and not running and not busy)
        self.btn_stop.setEnabled(running and not busy)
        self.btn_restart.setEnabled(installed and running and not busy)
        link = t.link()
        self.btn_open.setEnabled(bool(link) and installed)
        self.btn_copy.setEnabled(bool(link))
        if link and cfg:
            s = cfg["secret"]
            self.lbl_link.setText(f"Сервер {cfg['host']} · порт {cfg['port']} · ключ dd{s[:4]}…{s[-4:]}")
        else:
            self.lbl_link.setText("Ссылка появится после первого запуска.")
        exe = t.exe()
        self.lbl_path.setText(f"Файл: {exe}" + ("   (выбран вручную)" if not t.managed() else ""))
        self.lbl_ver.setText(self._ver_text())
        self.btn_install.setText("Скачать последнюю версию" if not installed else "Переустановить последнюю")
        self.btn_install.setProperty("kind", "primary" if not installed else None)
        self.btn_install.style().unpolish(self.btn_install)
        self.btn_install.style().polish(self.btn_install)
        self.btn_install.setEnabled(not busy)
        self.btn_check.setEnabled(not busy)
        self.btn_pick.setEnabled(not busy)
        self.btn_reset.setVisible(not t.managed())
        self.card_cfg.setEnabled(installed and not busy)
        if not t.busy:
            self.bar.hide()

    def _on_available(self, rel, have: str) -> None:
        self.lbl_ver.setText(self._ver_text() + f"   ·   ⬆ доступна {rel.version}")
        self.btn_install.setText(f"Обновить до {rel.version}")
        self.btn_install.setProperty("kind", "primary")
        self.btn_install.style().unpolish(self.btn_install)
        self.btn_install.style().polish(self.btn_install)
        self.win.statusBar().showMessage(f"Telegram-прокси: доступна версия {rel.version}", 8000)

    def _on_progress(self, done: int, total: int) -> None:
        self.bar.show()
        self.bar.setRange(0, total or 0)
        self.bar.setValue(done)
        self.bar.setFormat(f"Загрузка… {done // 1024 // 1024} / {total // 1024 // 1024} МБ" if total else "Загрузка…")

    def _on_installed(self, version: str) -> None:
        self.bar.hide()
        self.load_form()
        self.win.statusBar().showMessage(f"Telegram-прокси: установлена версия {version}", 8000)

    def _on_failed(self, msg: str) -> None:
        self.bar.hide()
        QMessageBox.warning(self, "Telegram-прокси", msg)

    # ------------------------------------------------------------ действия
    def _install(self) -> None:
        if self.tg.is_installed() and self.tg.latest is None:
            self.tg.install(None)
        else:
            self.tg.install(self.tg.latest)

    def _open_telegram(self) -> None:
        link = self.tg.link()
        if link:
            QDesktopServices.openUrl(QUrl(link))

    def _copy_link(self) -> None:
        link = self.tg.link()
        if link:
            QApplication.clipboard().setText(link)
            self.win.statusBar().showMessage("Ссылка скопирована. Отправьте её в «Избранное» и нажмите на неё.", 6000)

    def _pick_exe(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Выберите TgWsProxy*.exe", str(self.tg.exe().parent),
                                              "Программы (*.exe)")
        if path:
            self.tg.set_opt("exe_path", path)
            self.load_form()
            self.tg.refresh()
            self.refresh_view()

    def _reset_exe(self) -> None:
        self.tg.set_opt("exe_path", "")
        self.load_form()
        self.tg.refresh()
        self.refresh_view()

    # ------------------------------------------------------------ форма настроек
    def load_form(self) -> None:
        exe = self.tg.exe()
        cfg = tgproxy.load_config(exe) if exe.is_file() else tgproxy.load_config(exe)
        self.ed_host.setText(str(cfg["host"]))
        self.sp_port.setValue(int(cfg["port"]))
        self.ed_secret.setText(str(cfg["secret"]))
        self.ed_dc.setPlainText("\n".join(cfg.get("dc_ip", [])))
        self.cb_cf.setChecked(bool(cfg["cfproxy"]))
        self.cb_h2.setChecked(bool(cfg["h2"]))
        user, worker = tgproxy_domains(cfg, "cfproxy_user_domain"), tgproxy_domains(cfg, "cfproxy_worker_domain")
        self.cb_cfdom.setChecked(bool(cfg.get("cfproxy_user_domain_enabled", bool(user))))
        self.cb_cfw.setChecked(bool(cfg.get("cfproxy_worker_enabled", bool(worker))))
        self.ed_cfdom.setText(", ".join(user))
        self.ed_cfw.setText(", ".join(worker))
        self.ed_cfdom.setEnabled(self.cb_cfdom.isChecked())
        self.ed_cfw.setEnabled(self.cb_cfw.isChecked())
        self.sp_pool.setValue(int(cfg["pool_size"]))
        self.sp_buf.setValue(int(cfg["buf_kb"]))
        self.sp_logmb.setValue(int(cfg["log_max_mb"]))
        self.cb_verbose.setChecked(bool(cfg["verbose"]))
        self.cb_nosecure.setChecked(bool(cfg["no_secure"]))
        self.cb_testdc.setChecked(bool(cfg["force_test_dc"]))
        self.lbl_err.setText("")
        self.load_log()

    def collect(self) -> dict:
        return {
            "host": self.ed_host.text().strip(), "port": self.sp_port.value(),
            "secret": self.ed_secret.text().strip().lower(),
            "dc_ip": tgproxy.split_domains(self.ed_dc.toPlainText()),
            "cfproxy": self.cb_cf.isChecked(), "h2": self.cb_h2.isChecked(),
            "cfproxy_user_domain_enabled": self.cb_cfdom.isChecked(),
            "cfproxy_user_domain": tgproxy.split_domains(self.ed_cfdom.text()),
            "cfproxy_worker_enabled": self.cb_cfw.isChecked(),
            "cfproxy_worker_domain": tgproxy.split_domains(self.ed_cfw.text()),
            "pool_size": self.sp_pool.value(), "buf_kb": self.sp_buf.value(), "log_max_mb": self.sp_logmb.value(),
            "verbose": self.cb_verbose.isChecked(), "no_secure": self.cb_nosecure.isChecked(),
            "force_test_dc": self.cb_testdc.isChecked(), "check_updates": False,
        }

    def _save(self) -> None:
        cfg = self.collect()
        errors = tgproxy.validate_config(cfg)
        if errors:
            self.lbl_err.setText("\n".join("• " + e for e in errors))
            return
        self.lbl_err.setText("")
        old = self.tg.cfg or {}
        changed_link = (old.get("port"), old.get("secret"), old.get("host")) != (cfg["port"], cfg["secret"], cfg["host"])
        self.tg.apply_config(cfg, restart=True)
        msg = "Настройки сохранены."
        if changed_link and self.tg.cfg_exists:
            msg += " Адрес/порт/ключ изменились — обновите прокси в Telegram («Открыть в Telegram»)."
        self.win.statusBar().showMessage(msg, 8000)

    # ------------------------------------------------------------ лог
    def load_log(self) -> None:
        path = tgproxy.log_path(self.tg.exe())
        try:
            with open(path, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 60_000))
                text = f.read().decode("utf-8", errors="replace")
            lines = text.splitlines()
            self.log_view.setPlainText("\n".join(lines[-150:]))
        except OSError:
            self.log_view.setPlainText("Лога пока нет — он появится после первого запуска прокси.")
        sb = self.log_view.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _open_log(self) -> None:
        p = tgproxy.log_path(self.tg.exe())
        if p.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))


def tgproxy_domains(cfg: dict, key: str) -> list[str]:
    v = cfg.get(key, [])
    return tgproxy.split_domains(v) if isinstance(v, str) else [str(x) for x in v]
