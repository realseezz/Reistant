"""Application entrypoint for Adachi Rei Desktop Assistant (Windowed Mode)."""

import os
from pathlib import Path
import subprocess
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from core.actions import register_all_actions
from core.dispatcher import ActionDispatcher
from core.identity import APP_NAME, APP_VERSION, rei_response
from core.instance_lock import SingleInstanceGuard
from core.logger import ActivityLogger
from core.models import Emotion
from core.tools import AppSettingsStore
from core.updater import BackgroundUpdateChecker, UpdateInfo
from platform_layer import get_backend
from ui.hotkeys import GlobalHotkeyManager
from ui.main_panel import MainControlPanel
from ui.overlay_widget import DesktopOverlayWidget
from ui.positioning import configure_high_dpi
from ui.shortcuts_overlay import QuickShortcutsOverlay
from ui.theme import ACCENT_ORANGE, BG_DARK


def _build_tray_icon() -> QIcon:
    icon_path = Path(__file__).resolve().parent / "assets" / "icons" / "app_icon.png"
    if icon_path.exists():
        ic = QIcon(str(icon_path))
        if not ic.isNull():
            return ic
    pm = QPixmap(32, 32)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(BG_DARK))
    painter.setPen(QColor(ACCENT_ORANGE))
    painter.drawRoundedRect(2, 2, 28, 28, 8, 8)
    painter.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, "R0")
    painter.end()
    return QIcon(pm)


def main() -> int:
    settings = AppSettingsStore()
    scale = settings.get_gui_scale()
    if abs(scale - 1.0) > 1e-3:
        os.environ["QT_SCALE_FACTOR"] = str(scale)
    else:
        os.environ.pop("QT_SCALE_FACTOR", None)

    configure_high_dpi()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app_icon = _build_tray_icon()
    app.setWindowIcon(app_icon)
    app.setQuitOnLastWindowClosed(False)

    window_ref: list[MainControlPanel | None] = [None]

    def bring_to_front() -> None:
        win = window_ref[0]
        if win is not None:
            win.showNormal()
            win.raise_()
            win.activateWindow()

    instance_guard = SingleInstanceGuard(parent=app)
    if not instance_guard.try_acquire(bring_to_front):
        return 0

    backend = get_backend()
    logger = ActivityLogger()
    dispatcher = ActionDispatcher(logger=logger)
    notes, shortcuts = register_all_actions(dispatcher, backend, logger=logger)

    window = MainControlPanel(
        backend,
        shortcuts,
        logger=logger,
        notes=notes,
        settings=settings,
        local_runner=dispatcher.run_local,
    )
    window_ref[0] = window

    dispatcher.working_started.connect(window.set_working)
    dispatcher.confirm_requested.connect(window.show_confirm)
    dispatcher.response_ready.connect(window.show_response)
    dispatcher.busy_rejected.connect(window.show_busy_warning)

    window.action_requested.connect(lambda aid, payload: dispatcher.trigger(aid, payload=payload))
    window.confirm_accepted.connect(lambda aid: dispatcher.trigger(aid, confirmed=True))
    window.confirm_rejected.connect(
        lambda aid: window.show_response(
            rei_response(aid, "Operation Cancelled", "User confirmation was not granted.", emotion=Emotion.IDLE)
        )
    )
    window.local_feedback.connect(window.show_response)

    def restart_app() -> None:
        instance_guard.release()
        env = os.environ.copy()
        env.pop("QT_SCALE_FACTOR", None)
        subprocess.Popen([sys.executable, str(Path(__file__).resolve())], env=env)
        app.quit()

    window.restart_requested.connect(restart_app)

    tray = QSystemTrayIcon(app_icon, app)
    tray.setToolTip(APP_NAME)
    tray_menu = QMenu()
    act_show = QAction("Show Window", tray_menu)
    act_show.triggered.connect(lambda: (window.show(), window.raise_(), window.activateWindow()))
    act_overlay = QAction("Desktop Overlay", tray_menu)
    act_overlay.setCheckable(True)
    act_quit = QAction("Quit", tray_menu)
    act_quit.triggered.connect(app.quit)
    tray_menu.addAction(act_show)
    tray_menu.addAction(act_overlay)
    tray_menu.addSeparator()
    tray_menu.addAction(act_quit)
    tray.setContextMenu(tray_menu)
    tray.activated.connect(
        lambda reason: (window.show(), window.raise_(), window.activateWindow())
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick
        else None
    )
    tray.show()

    overlay = DesktopOverlayWidget(notes=notes, settings=settings)

    def set_overlay_visible(enabled: bool) -> None:
        if enabled and not notes.list_overlay():
            enabled = False
        settings.set_overlay_enabled(enabled)
        window.set_overlay_toggle_state(enabled)
        act_overlay.blockSignals(True)
        act_overlay.setChecked(enabled)
        act_overlay.blockSignals(False)
        if enabled:
            overlay.set_timer_text(window.get_timer_overlay_text())
            overlay.refresh_content()
            overlay.show()
        else:
            overlay.hide()

    def sync_overlay() -> None:
        if settings.get_overlay_enabled() and not notes.list_overlay():
            set_overlay_visible(False)
            return
        overlay.set_timer_text(window.get_timer_overlay_text())
        overlay.refresh_content()

    act_overlay.toggled.connect(set_overlay_visible)
    window.overlay_toggled.connect(set_overlay_visible)
    window.overlay_sync_needed.connect(sync_overlay)
    window.overlay_pos_saved.connect(overlay.apply_saved_layout)
    window.alarm_triggered.connect(
        lambda msg: tray.showMessage(APP_NAME, msg, QSystemTrayIcon.MessageIcon.Information, 5000)
    )
    set_overlay_visible(settings.get_overlay_enabled())

    shortcuts_overlay = QuickShortcutsOverlay(shortcuts)
    shortcuts_overlay.launch_requested.connect(
        lambda name: dispatcher.trigger("shortcut_launch", payload={"name": name})
    )

    hotkey_mgr = GlobalHotkeyManager(int(window.winId()), app)
    app.installNativeEventFilter(hotkey_mgr.native_filter())

    def on_hotkey_triggered(action_key: str) -> None:
        if action_key == "shortcuts_overlay":
            shortcuts_overlay.toggle_launcher()

    def apply_hotkey(action_key: str, combo: str) -> None:
        previous = settings.get_hotkey(action_key)
        ok, err = hotkey_mgr.register(action_key, combo)
        if not ok:
            if previous:
                hotkey_mgr.register(action_key, previous)
            window.set_hotkey_display(action_key, previous)
            window.show_response(
                rei_response("hotkey_set", "Hotkey Unavailable", err, emotion=Emotion.IDLE)
            )
            return
        settings.set_hotkey(action_key, combo)
        msg = f"Global hotkey set to '{combo}'." if combo else "Global hotkey cleared."
        window.show_response(rei_response("hotkey_set", "Global Hotkey", msg))

    hotkey_mgr.hotkey_triggered.connect(on_hotkey_triggered)
    window.hotkey_updated.connect(apply_hotkey)

    saved_shortcuts_hk = settings.get_hotkey("shortcuts_overlay")
    if saved_shortcuts_hk:
        ok, _ = hotkey_mgr.register("shortcuts_overlay", saved_shortcuts_hk)
        if not ok:
            window.set_hotkey_display("shortcuts_overlay", "")

    available_update: list[UpdateInfo | None] = [None]
    update_checker = BackgroundUpdateChecker(APP_VERSION, app)

    def on_update_available(info: UpdateInfo) -> None:
        available_update[0] = info
        window.set_available_update(info.version)

    def on_update_clicked() -> None:
        info = available_update[0]
        if info is None:
            return
        dispatcher.trigger(
            "app_update_apply",
            payload={"version": info.version, "download_url": info.download_url},
        )

    def on_dispatcher_response(resp) -> None:
        if resp.action_id == "app_update_apply" and resp.success:
            QTimer.singleShot(250, app.quit)

    update_checker.update_available.connect(on_update_available)
    window.update_requested.connect(on_update_clicked)
    dispatcher.response_ready.connect(on_dispatcher_response)

    update_timer = QTimer(app)
    update_timer.setInterval(1 * 60 * 60 * 1000)
    update_timer.timeout.connect(update_checker.check_async)
    update_timer.start()
    update_checker.check_async()

    app.aboutToQuit.connect(
        lambda: (
            instance_guard.release(),
            hotkey_mgr.unregister_all(),
            shortcuts_overlay.close(),
            overlay.close(),
            backend.set_sleep_prevention(False),
        )
    )

    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
