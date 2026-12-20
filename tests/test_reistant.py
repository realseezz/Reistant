"""Lightweight unit tests for Reistant core stores, dispatcher, backend, and UI widgets."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from core.actions import register_all_actions
from core.dispatcher import ActionDispatcher
from core.identity import rei_response, resolve_emotion
from core.instance_lock import SingleInstanceGuard
from core.logger import ActivityLogger
from core.models import ActionResponse, Emotion, make_response
from core.tools import AppSettingsStore, NotesStore, ProfilesStore, ShortcutsStore, get_storage_dir
from core.updater import (
    is_newer_version,
    normalize_version,
    parse_release_payload,
    select_latest_release,
    stage_update_from_zip,
)
from platform_layer.base import CommandResult
import platform_layer.windows as winmod
from platform_layer.windows import WindowsBackend
from ui.hotkeys import HotkeyRecorderButton, parse_hotkey_combo
from ui.notes_widget import QuickNotesWidget
from ui.overlay_widget import _build_overlay_lines, _measure_overlay_size
from ui.rei_widgets import SquareCropWidget
from ui.shortcuts_overlay import QuickShortcutsOverlay
from ui.theme import DEFAULT_THEME_NAME, REI_DARK_PALETTE, THEME_NAMES, THEMES, resolve_active_palette
from ui.title_bar import NAV_ITEMS, TitleBar, load_nav_icon, load_themed_svg_icon


class CoreStoresTests(unittest.TestCase):
    def test_notes_pin_overlay_and_timers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            legacy = t / "snippets.json"
            legacy.write_text(json.dumps([{"id": "s1", "label": "Run", "text": "python main.py"}]), encoding="utf-8")

            ns = NotesStore(t / "notes.json", migrate_snippets_path=legacy)
            self.assertFalse(legacy.exists())
            self.assertEqual(len(ns.list_pinned()), 1)
            self.assertEqual(len(ns.list_overlay()), 0)

            future_due = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(timespec="seconds")
            n = ns.add_note("Check PR", title="Work", pinned=False, overlay=True, due_at=future_due)
            self.assertEqual(len(ns.list_overlay()), 1)
            self.assertEqual(ns.check_due_notes(), [])

            past_due = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat(timespec="seconds")
            ns.update_note(n["id"], due_at=past_due)
            triggered = ns.check_due_notes()
            self.assertEqual(len(triggered), 1)
            self.assertEqual(triggered[0]["id"], n["id"])
            self.assertEqual(ns.check_due_notes(), [])

            rep = ns.add_note("Hydrate", due_at=past_due, repeat_seconds=60)
            rep_trig = ns.check_due_notes()
            self.assertEqual(len(rep_trig), 1)
            self.assertEqual(rep_trig[0]["id"], rep["id"])
            updated_rep = next(i for i in ns.list_notes(limit=0) if i["id"] == rep["id"])
            self.assertFalse(updated_rep["alarm_notified"])
            self.assertGreater(updated_rep["due_at"], past_due)

    def test_profiles_empty_and_crud(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ps = ProfilesStore(Path(tmp) / "profiles.json")
            self.assertEqual(ps.list_profiles(), [])
            ps.save_profile("Dev", power_plan="High performance", prevent_sleep=True, launch_targets=["C:\\Temp"])
            got = ps.get_profile("dev")
            self.assertIsNotNone(got)
            assert got is not None
            self.assertEqual(got["power_plan"], "High performance")
            self.assertTrue(got["prevent_sleep"])
            self.assertTrue(ps.delete_profile("Dev"))
            self.assertIsNone(ps.get_profile("Dev"))

    def test_settings_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            s = AppSettingsStore(Path(tmp) / "settings.json")
            s.save_custom_theme("My Custom", {"ACCENT_ORANGE": "#39C5BB"})
            s.set_gui_scale(1.25)
            s.set_minimize_on_close(False)
            s.set_perf_interval_sec(5)
            s.set_overlay_scale(1.6)
            s.set_overlay_pos(120, 80)
            s.set_notes_font_family("Consolas")
            s.set_notes_color("#39C5BB")
            self.assertEqual(s.get_theme(), "My Custom")
            self.assertEqual(s.get_notes_font_family(), "Consolas")
            self.assertEqual(s.get_notes_color(), "#39C5BB")
            self.assertAlmostEqual(s.get_gui_scale(), 1.25)
            self.assertFalse(s.get_minimize_on_close())
            self.assertEqual(s.get_perf_interval_sec(), 5)
            self.assertAlmostEqual(s.get_overlay_scale(), 1.6)
            self.assertEqual(s.get_overlay_pos(), (120, 80))


class DispatcherTests(unittest.TestCase):
    def test_action_registration_and_local_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            logger = ActivityLogger(t / "activity.log")
            disp = ActionDispatcher(logger=logger)
            register_all_actions(
                disp,
                WindowsBackend(),
                notes=NotesStore(t / "notes.json", migrate_snippets_path=None),
                shortcuts=ShortcutsStore(t / "shortcuts.json"),
                profiles=ProfilesStore(t / "profiles.json"),
                logger=logger,
            )
            results: list[ActionResponse] = []
            disp.response_ready.connect(results.append)
            ok = disp.run_local(
                "unit_local",
                lambda: make_response("unit_local", Emotion.HAPPY, "OK", "Done", success=True),
            )
            self.assertTrue(ok)
            self.assertEqual(len(results), 1)
            self.assertTrue(results[0].success)


class BackendTests(unittest.TestCase):
    def test_uac_fallback_mocked(self) -> None:
        backend = WindowsBackend()
        captured: list[list[str]] = []

        def fake_elevated(args: list[str], *, timeout: float = 20.0) -> CommandResult:
            captured.append(args)
            return CommandResult(returncode=0, stdout="Executed with UAC elevation.", stderr="")

        with patch.object(winmod.winreg, "OpenKey", side_effect=PermissionError("Access is denied")):
            with patch.object(winmod, "run_elevated_command", side_effect=fake_elevated):
                res = backend.set_fast_startup_enabled(False)
                self.assertTrue(res.ok)
                self.assertEqual(captured[-1][0], "reg.exe")

        class FakeProc:
            returncode = 5
            stdout = ""
            stderr = "Access is denied."

        with patch.object(winmod.subprocess, "run", return_value=FakeProc()):
            with patch.object(winmod, "run_elevated_command", side_effect=fake_elevated):
                res = backend.flush_dns()
                self.assertTrue(res.ok)
                self.assertEqual(captured[-1], ["ipconfig", "/flushdns"])

    def test_large_file_finder_and_process_list(self) -> None:
        backend = WindowsBackend()
        top = backend.list_top_ram_processes(limit=2)
        self.assertGreaterEqual(len(top), 1)
        self.assertEqual(len(top[0]), 3)

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "small.bin").write_bytes(b"a" * 50)
            big = t / "big.bin"
            big.write_bytes(b"a" * 2048)
            found = backend.find_largest_files([str(t)], limit=5)
            self.assertTrue(found[0][0].endswith("big.bin"))
            self.assertEqual(found[0][1], 2048)
            dres = backend.delete_file(str(big))
            self.assertTrue(dres.ok)
            self.assertFalse(big.exists())


class UiComponentsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._app = QApplication.instance() or QApplication([])

    def test_themes_and_svg_title_bar(self) -> None:
        self.assertEqual(THEME_NAMES, (DEFAULT_THEME_NAME,))
        required_keys = (
            "BG_SIDEBAR",
            "BG_DARK",
            "BG_PANEL",
            "BORDER_SUBTLE",
            "TEXT_PRIMARY",
            "TEXT_MUTED",
            "ACCENT_ORANGE",
            "ACCENT_HOVER",
            "BTN_HOVER",
            "PRIMARY_FG",
        )
        for name, pal in THEMES.items():
            for key in required_keys:
                self.assertTrue(pal[key].startswith("#"), f"{name}:{key}")

        with tempfile.TemporaryDirectory() as tmp:
            st = AppSettingsStore(Path(tmp) / "settings.json")
            self.assertEqual(st.get_theme(), DEFAULT_THEME_NAME)
            self.assertEqual(resolve_active_palette(st), REI_DARK_PALETTE)

            custom_pal = dict(REI_DARK_PALETTE)
            custom_pal["ACCENT_ORANGE"] = "#39C5BB"
            self.assertTrue(st.save_custom_theme("MyMiku", custom_pal))
            self.assertEqual(st.get_theme(), "MyMiku")
            self.assertEqual(resolve_active_palette(st)["ACCENT_ORANGE"], "#39C5BB")

            # Reset to Rei Dark without deleting saved custom themes
            self.assertTrue(st.reset_theme_to_default())
            self.assertEqual(st.get_theme(), DEFAULT_THEME_NAME)
            self.assertIn("MyMiku", st.get_custom_themes())
            self.assertEqual(resolve_active_palette(st), REI_DARK_PALETTE)

            # Deleting all saved custom themes falls back to Rei Dark
            self.assertTrue(st.delete_custom_theme("MyMiku"))
            self.assertEqual(st.get_custom_themes(), {})
            self.assertEqual(st.get_theme(), DEFAULT_THEME_NAME)

        for label, stem, code in NAV_ITEMS:
            self.assertFalse(load_nav_icon(stem, code, "#FF6B2B").isNull(), label)
        for fn in ("win_min.svg", "win_max.svg", "win_restore.svg", "win_close.svg"):
            self.assertFalse(load_themed_svg_icon(fn, "#FF6B2B").isNull(), fn)

        tb = TitleBar("Reistant", NAV_ITEMS)
        self.assertEqual(len(tb._tab_btns), 6)

    def test_square_crop_widget(self) -> None:
        img = QImage(600, 300, QImage.Format.Format_RGBA8888)
        img.fill(QColor("#FF6B2B"))
        cw = SquareCropWidget()
        cw.set_image(img)
        self.assertLessEqual(cw.width(), 280)
        self.assertLessEqual(cw.height(), 155)
        cropped = cw.cropped_image()
        self.assertEqual(cropped.width(), cropped.height())
        self.assertGreater(cropped.width(), 0)
        cw.set_zoom(2.0)
        zoomed = cw.cropped_image()
        self.assertEqual(zoomed.width(), zoomed.height())
        self.assertLess(zoomed.width(), cropped.width())

    def test_hotkey_parser_storage_and_shortcuts_overlay(self) -> None:
        self.assertIsNotNone(parse_hotkey_combo("Ctrl+Alt+S"))
        self.assertIsNotNone(parse_hotkey_combo("Ctrl+Shift+F5"))
        self.assertIsNone(parse_hotkey_combo("S"))
        self.assertIsNone(parse_hotkey_combo("Ctrl+"))

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            settings = AppSettingsStore(t / "settings.json")
            self.assertEqual(settings.get_hotkey("shortcuts_overlay"), "")
            settings.set_hotkey("shortcuts_overlay", "Ctrl+Alt+S")
            self.assertEqual(settings.get_hotkey("shortcuts_overlay"), "Ctrl+Alt+S")
            settings.set_hotkey("shortcuts_overlay", "")
            self.assertEqual(settings.get_hotkey("shortcuts_overlay"), "")

            sc_store = ShortcutsStore(t / "shortcuts.json")
            sc_store.add_shortcut("Docs", str(t))
            sc_overlay = QuickShortcutsOverlay(sc_store)
            sc_overlay.refresh_tiles()
            self.assertEqual(sc_overlay._grid.count(), 1)
            launched: list[str] = []
            sc_overlay.launch_requested.connect(launched.append)
            sc_overlay._on_tile_clicked("Docs")
            self.assertEqual(launched, ["Docs"])
            self.assertFalse(sc_overlay.isVisible())

            file_target = t / "CapCut.lnk"
            file_target.write_text("dummy", encoding="utf-8")
            dir_target = t / "capcut"
            dir_target.mkdir()
            sc_store.add_shortcut("CapCutDir", str(dir_target))
            sc_store.add_shortcut("CapCutFile", str(file_target))

            with patch("core.tools.subprocess.Popen") as popen_mock, patch(
                "core.tools.os.startfile", create=True
            ) as startfile_mock:
                sc_store.launch("CapCutDir")
                popen_mock.assert_called_once_with(["explorer", os.path.normpath(str(dir_target))])
                startfile_mock.assert_not_called()

                popen_mock.reset_mock()
                sc_store.launch("CapCutFile")
                startfile_mock.assert_called_once_with(str(file_target))
                popen_mock.assert_not_called()

    def test_updater_versioning_staging_and_titlebar_indicator(self) -> None:
        self.assertTrue(is_newer_version("v0.1.2.2-alpha", "0.1.1-alpha"))
        self.assertTrue(is_newer_version("0.1.0-beta", "0.1.0-alpha"))
        self.assertFalse(is_newer_version("v0.1.2-alpha", "0.1.2-alpha"))
        self.assertEqual(normalize_version(" V0.1.2.2-Alpha "), "0.1.2.2-alpha")

        info = parse_release_payload(
            {
                "tag_name": "v0.2.0",
                "zipball_url": "https://example.com/zipball",
                "assets": [{"name": "Reistant-0.2.0.zip", "browser_download_url": "https://example.com/rel.zip"}],
            },
            current_version="0.1.0-alpha",
        )
        self.assertIsNotNone(info)
        assert info is not None
        self.assertEqual(info.version, "0.2.0")
        self.assertEqual(info.download_url, "https://example.com/rel.zip")

        self.assertIsNone(
            parse_release_payload(
                {"tag_name": "setup", "zipball_url": "https://example.com/s.zip"},
                current_version="0.1.0-alpha",
            )
        )
        selected = select_latest_release(
            [
                {"tag_name": "setup", "zipball_url": "https://example.com/setup.zip"},
                {"tag_name": "v0.3.0", "draft": True, "zipball_url": "https://example.com/draft.zip"},
                {"tag_name": "v0.1.2.2-alpha", "zipball_url": "https://example.com/latest.zip"},
                {"tag_name": "v0.1.0-beta", "zipball_url": "https://example.com/older.zip"},
            ],
            current_version="0.1.1-alpha",
        )
        self.assertIsNotNone(selected)
        assert selected is not None
        self.assertEqual(selected.version, "0.1.2.2-alpha")

        self.assertIsNone(
            select_latest_release(
                [
                    {"tag_name": "v0.1.2.2-alpha", "zipball_url": "https://example.com/latest.zip"},
                    {"tag_name": "v0.1.0-beta", "zipball_url": "https://example.com/older.zip"},
                ],
                current_version="0.1.2.2-alpha",
            )
        )

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            zip_path = t / "pkg.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("realseezz-Reistant-abc/main.py", "print('ok')\n")
                zf.writestr("realseezz-Reistant-abc/core/identity.py", "APP_VERSION='0.2.0'\n")
            ok, msg, script = stage_update_from_zip(
                zip_path,
                t / "app",
                1234,
                "python.exe",
                str(t / "app" / "main.py"),
                t / "stage",
            )
            self.assertTrue(ok, msg)
            self.assertIsNotNone(script)
            assert script is not None
            content = script.read_text(encoding="utf-8")
            self.assertIn("storage", content)
            self.assertIn("1234", content)

        tb = TitleBar("Reistant", NAV_ITEMS)
        self.assertTrue(tb._update_btn.isHidden())
        tb.set_update_available("0.2.0")
        self.assertFalse(tb._update_btn.isHidden())
        self.assertEqual(tb._update_btn.text(), "New v0.2.0")
        clicked: list[bool] = []
        tb.update_clicked.connect(lambda: clicked.append(True))
        tb._update_btn.click()
        self.assertEqual(clicked, [True])

    def test_persistent_storage_dir_for_installed_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            dev_root = t / "dev_repo"
            (dev_root / ".git").mkdir(parents=True)
            self.assertEqual(get_storage_dir(dev_root), dev_root / "storage")

            inst_root = t / "installed_app"
            (inst_root / "storage").mkdir(parents=True)
            (inst_root / "storage" / "settings.json").write_text('{"theme":"Rei Dark"}', encoding="utf-8")
            fake_appdata = t / "AppData" / "Roaming"
            with patch.dict(os.environ, {"APPDATA": str(fake_appdata)}):
                resolved = get_storage_dir(inst_root)
                self.assertEqual(resolved, fake_appdata / "Reistant" / "storage")
                self.assertTrue((resolved / "settings.json").exists())

                (inst_root / "storage" / "shortcut_icons").mkdir(parents=True, exist_ok=True)
                (inst_root / "storage" / "shortcut_icons" / "demo.png").write_bytes(b"png")
                resolved2 = get_storage_dir(inst_root)
                self.assertTrue((resolved2 / "shortcut_icons" / "demo.png").exists())

                sc_store = ShortcutsStore(resolved2 / "shortcuts.json")
                sc_store.add_shortcut("Demo", str(t), icon=str(inst_root / "storage" / "shortcut_icons" / "demo.png"))
                (inst_root / "storage" / "shortcut_icons" / "demo.png").unlink()
                loaded = sc_store.list_shortcuts()
                self.assertEqual(Path(loaded[0]["icon"]).resolve(), (resolved2 / "shortcut_icons" / "demo.png").resolve())

        btn = HotkeyRecorderButton("Ctrl+Alt+S")
        cleared: list[bool] = []
        btn.recording_started.connect(lambda: cleared.append(True))
        btn._start_recording()
        self.assertEqual(btn.combo(), "")
        self.assertEqual(cleared, [True])
        btn._cancel_recording()
        self.assertEqual(btn.text(), "Click to set...")

    def test_single_instance_guard(self) -> None:
        key = f"ReistantTestLock_{os.getpid()}"
        activated: list[bool] = []
        primary = SingleInstanceGuard(key=key)
        secondary = SingleInstanceGuard(key=key)
        try:
            self.assertTrue(primary.try_acquire(lambda: activated.append(True)))
            self.assertFalse(secondary.try_acquire())
            QApplication.processEvents()
            self.assertEqual(activated, [True])
        finally:
            secondary.release()
            primary.release()

    def test_central_emotion_policy(self) -> None:
        self.assertEqual(resolve_emotion(success=True), Emotion.HAPPY)
        self.assertEqual(resolve_emotion(success=False), Emotion.IDLE)
        self.assertEqual(resolve_emotion(success=False, warning=True), Emotion.WARNING)
        self.assertEqual(resolve_emotion(requires_confirm=True), Emotion.WARNING)
        self.assertEqual(rei_response("a", "T", "D").emotion, Emotion.HAPPY)
        self.assertEqual(rei_response("a", "T", "D", success=False).emotion, Emotion.IDLE)
        self.assertEqual(rei_response("a", "T", "D", success=False, warning=True).emotion, Emotion.WARNING)

    def test_notes_timing_and_overlay_font_scaling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            ns = NotesStore(t / "notes.json")
            st = AppSettingsStore(t / "settings.json")
            st.set_notes_font_family("Consolas")
            st.set_notes_color("#39C5BB")
            ns.add_note("Overlay Note", overlay=True, font_family="Consolas", color="#39C5BB")

            nw = QuickNotesWidget(ns, settings=st)
            nw.set_timing_spec("in", amount=5000, unit="sec", repeat=True)
            due_at, rep = nw._compute_timing_values()
            self.assertTrue(bool(due_at))
            self.assertEqual(rep, 5000)

            lines = _build_overlay_lines(ns)
            self.assertEqual(lines[0][1].name().upper(), "#39C5BB")
            self.assertEqual(lines[0][3], "Consolas")
            w1, h1 = _measure_overlay_size(lines, scale=1.0)
            w2, h2 = _measure_overlay_size(lines, scale=2.0)
            self.assertGreater(w2, w1)
            self.assertGreater(h2, h1)


if __name__ == "__main__":
    unittest.main()
