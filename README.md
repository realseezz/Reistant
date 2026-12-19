# Reistant

A lightweight, Windows-first desktop utility and productivity assistant built with Python and PySide6, themed around an analytical Adachi Rei (`HCI3-P0`) assistant persona.

## Features

- **Frameless Window & Centered SVG Tabs:** Custom themed title bar (`TitleBar`) with centered SVG navigation icons (hover tooltips), Aero Snap dragging, and 8-edge native resizing (`startSystemResize`).
- **Notes & Snippets:** Unified quick notes, tasks, and copyable text/commands with optional titles, search, `All / Tasks / Pinned / Overlay` filters, per-note countdown or clock timers (`In X min` / `At HH:mm` via inline Rei panel controls), and 15-item **Clipboard History** (bold text items, inline proportional images, left-click to copy, right-click image preview, `Clean CB`, `Clear CB`).
- **Desktop Notes Overlay:** Frameless, box-free, click-through, always-on-top desktop HUD rendering strictly outlined text for notes marked `Overlay` (auto-hides when none are marked), with a dimmed full-screen **8-handle Position & Size Editor** (`Save` / `Cancel`).
- **Quick Modes & Custom Shortcuts:** `+ Custom` captures the current active Power Plan and Sleep Lock state into a 1-click mode (right-click to edit/add launch targets or delete). Custom shortcuts support an inline **1:1 Square Icon Cropper** in Rei's panel and render full-square rounded icons with names underneath.
- **Power Timer:** Schedule Windows `Shutdown` or in-app `Sleep` countdowns with live status and 1-click cancellation.
- **Performance Monitor:** 8 live 60-second `QPainter` telemetry charts (`CPU`, `RAM`, `GPU Core`, `GPU VRAM`, `Disk I/O`, `Network I/O`, `Swap`, `Kernel Activity`) with selectable refresh intervals (`1s / 2s / 5s`), plus **Large File Finder** (`User Folder`, `Drive`, `All Drives`, `Folder...` with `Open` & confirmed `Del`), interactive **Top RAM Consumers** & **Port Inspector** (with confirmed `End Process`), health scan, Fast Startup toggle, and Full Shutdown.
- **System Settings:** Live Windows Power Plan switching, screen/sleep timeouts, temporary sleep prevention, DNS flush, Explorer hidden files & extensions toggles, and Windows Admin tool launchers — with automatic per-command **Windows UAC** elevation fallback when needed (no mandatory Admin launch).
- **App Settings & 10 Character Themes:** Dark & Light themes for **Rei** (`#FF6B2B`), **Miku** (`#4CC9F0`), **Neru** (`#FFD426`), **Teto** (`#F02424`), and **Gumi** (`#84E15A`), GUI scaling (`75%–150%`), Windows startup toggle (`HKCU\...\Run`), and close-to-tray behavior.

## Requirements & Running

### Quick Install (Windows)

Download `Reistant-Setup.exe` from GitHub Releases and run it. It installs the latest release into `%LocalAppData%\Reistant`, sets up Python 3.10+ (via `winget` if missing) and `.venv`, and creates Desktop & Start Menu shortcuts.

### Manual Run

- **OS:** Windows 10 / 11
- **Python:** 3.10+ (tested on Python 3.14)
- **Dependencies:** `PySide6-Essentials`, `psutil`

```bash
pip install -r requirements.txt
python main.py
```

### Running Tests

```bash
python -m unittest discover -s tests -v
```

## Project Structure

```text
Reistant/
├── main.py                  # Application entrypoint, system tray, overlay wiring
├── requirements.txt         # Python dependencies
├── LICENSE                  # MIT License
├── .gitignore               # Excluded local data, caches, and internal notes
├── assets/
│   └── icons/               # SVG navigation and window control icons
├── core/
│   ├── actions.py           # Action registrations and OS-to-UI response mapping
│   ├── dispatcher.py        # Single-operation gate and confirmation flow
│   ├── identity.py          # App identity, persona formatting, legal notices
│   ├── logger.py            # Thread-safe JSONL activity logger
│   ├── models.py            # Emotion, ActionSpec, ActionResponse models
│   ├── tools.py             # Local JSON stores (Notes, Profiles, Shortcuts, Settings)
│   ├── updater.py           # GitHub release checker and staged atomic self-updater
│   └── worker.py            # QThreadPool background worker
├── installer/
│   ├── install_reistant.ps1 # Online bootstrapper (latest release, venv, shortcuts)
│   ├── Reistant-Setup.bat   # Launcher used inside Reistant-Setup.exe
│   └── build_setup.ps1      # Builds Reistant-Setup.exe via Windows IExpress
├── platform_layer/
│   ├── base.py              # Abstract OS backend contract
│   └── windows.py           # Windows commands, registry, UAC fallback, telemetry
├── storage/                 # Local runtime JSON stores, logs, and shortcut icons (gitignored)
├── ui/
│   ├── anchors.py           # Anchor configuration for figure, bubble, and menus
│   ├── bubble_widget.py     # Frameless translucent speech bubble widget
│   ├── confirm_dialog.py    # Confirmation popup for system-impacting actions
│   ├── figure_window.py     # Desktop corner figure window (optional/deferred)
│   ├── folder_shortcuts.py  # Custom folder/app full-square shortcut grid
│   ├── main_panel.py        # Main window, center workspace, Rei panel & inline forms
│   ├── notes_widget.py      # Notes & Snippets + clipboard footer
│   ├── overlay_widget.py    # Click-through outlined HUD & 8-handle position editor
│   ├── perf_page.py         # 8-chart live monitor & maintenance actions
│   ├── positioning.py       # High-DPI policy, multi-monitor lookup, boundary clamping
│   ├── rei_widgets.py       # Clickable image label, preview dialog, 1:1 cropper
│   ├── theme.py             # 10 character theme palettes & shared QSS/button helpers
│   └── title_bar.py         # Custom frameless title bar & SVG tab navigation
└── tests/
    └── test_reistant.py     # Unit tests for stores, dispatcher, backend & UI widgets
```

## Intellectual Property, Copyright & Disclaimer

- **Software Ownership:** The **Reistant** concept, software architecture, source code, and UI implementation are the original work of **realseezz** and are released under the [MIT License](LICENSE).
- **Character Rights:** **Adachi Rei (足立レイ)**, her name, and all associated character intellectual property belong exclusively to her creator, **Missile (みさいる)**.
- **Unofficial & Non-Commercial:** This is an **unofficial, non-commercial fan/utility project**. It is not affiliated with, endorsed by, or sponsored by Missile (みさいる) or any official Adachi Rei rights holders.
- **Third-Party / User Assets:** No copyrighted official artwork or voicebank assets are bundled with this repository. Any custom icons or images placed locally by users in `assets/` remain the property and responsibility of their respective rights holders.
