# Reistant

A lightweight, Windows-first desktop utility and productivity assistant built with Python and PySide6, themed around an analytical Adachi Rei (`HCI3-P0`) assistant persona.

## Features

- **Notes & Snippets:** Unified quick notes, tasks, and copyable text/commands with optional titles, search, `All / Tasks / Pinned / Overlay` filters, per-note countdown or clock timers (`In X min` / `At HH:mm` via inline Rei panel controls), and clipboard tools (`List Clipboard` with text and image preview, `Clean CB`, `Clear CB`).
- **Desktop Notes Overlay:** Frameless, box-free, click-through desktop HUD rendering strictly outlined text for notes marked `Overlay` (auto-hides when no notes are marked), with a dimmed full-screen **8-handle Position & Size Editor** (`Save` / `Cancel`).
- **Power Timer:** Schedule Windows `Shutdown` or in-app `Sleep` countdowns with live status and 1-click cancellation.
- **Performance Monitor:** 8 live 60-second `QPainter` telemetry charts (`CPU`, `RAM`, `GPU Core`, `GPU VRAM`, `Disk I/O`, `Network I/O`, `Swap`, `Kernel Activity`) with selectable refresh intervals (`1s / 2s / 5s`), plus system health scan, driver check, top RAM consumers, Fast Startup toggle, and Full Shutdown.
- **System Settings:** Live Windows Power Plan switching, screen/sleep timeouts, temporary sleep prevention, DNS flush, Explorer hidden files & extensions toggles, and Windows Admin tool launchers — with automatic per-command **Windows UAC** elevation fallback when needed (no mandatory Admin launch).
- **App Settings & Themes:** 5 built-in themes (`Rei Dark`, `Rei Light`, `Ocean Blue`, `Emerald Dark`, `Daylight Blue`), GUI scaling (`75%–150%`), Windows startup toggle (`HKCU\...\Run`), close-to-tray behavior, and overlay always-on-top toggle.

## Requirements & Running

- **OS:** Windows 10 / 11
- **Python:** 3.10+ (tested on Python 3.14)
- **Dependencies:** `PySide6-Essentials`, `psutil`

```bash
pip install PySide6-Essentials psutil
python main.py
```

## Project Structure

```text
Reistant/
├── main.py                  # Application entrypoint, system tray, overlay wiring
├── core/
│   ├── actions.py           # Action registrations and OS-to-UI response mapping
│   ├── dispatcher.py        # Single-operation gate and confirmation flow
│   ├── identity.py          # App identity, persona formatting, legal notices
│   ├── logger.py            # Thread-safe JSONL activity logger
│   ├── models.py            # Emotion, ActionSpec, ActionResponse models
│   ├── tools.py             # Local JSON stores (Notes, Shortcuts, Settings)
│   └── worker.py            # QThreadPool background worker
├── platform_layer/
│   ├── base.py              # Abstract OS backend contract
│   └── windows.py           # Windows commands, registry, UAC fallback, telemetry
└── ui/
    ├── main_panel.py        # 3-column responsive window and Rei feedback panel
    ├── notes_widget.py      # Notes & Snippets + clipboard footer
    ├── overlay_widget.py    # Click-through outlined HUD & 8-handle position editor
    ├── perf_page.py         # 8-chart live monitor & maintenance actions
    ├── folder_shortcuts.py  # Custom folder/app shortcut grid
    └── theme.py             # Theme palettes and shared QSS/button helpers
```

## Intellectual Property, Copyright & Disclaimer

- **Software Ownership:** The **Reistant** concept, software architecture, source code, and UI implementation are the original work of **realseezz** and are released under the [MIT License](LICENSE).
- **Character Rights:** **Adachi Rei (足立レイ)**, her name, and all associated character intellectual property belong exclusively to her creator, **Missile (みさいる)**.
- **Unofficial & Non-Commercial:** This is an **unofficial, non-commercial fan/utility project**. It is not affiliated with, endorsed by, or sponsored by Missile (みさいる) or any official Adachi Rei rights holders.
- **Third-Party / User Assets:** No copyrighted official artwork or voicebank assets are bundled with this repository. Any custom icons or images placed locally by users in `assets/` remain the property and responsibility of their respective rights holders.
