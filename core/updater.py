"""GitHub release version checking and atomic staged self-updater."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
import zipfile

from PySide6.QtCore import QObject, Signal

from core.identity import APP_NAME, APP_VERSION

GITHUB_REPO = "realseezz/Reistant"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases?per_page=15"

_PRE_RANK = {"alpha": 0, "a": 0, "beta": 1, "b": 1, "rc": 2}
_VERSION_RE = re.compile(
    r"^v?(\d+)\.(\d+)\.(\d+)(?:[-._]?(alpha|beta|rc|a|b)[._-]?(\d*))?$",
    re.IGNORECASE,
)


@dataclass(slots=True, frozen=True)
class UpdateInfo:
    """Metadata for an available GitHub release."""

    version: str
    tag_name: str
    download_url: str
    release_notes: str = ""


def parse_version(raw: str) -> tuple[int, int, int, int, int] | None:
    """Parse semver-like strings (e.g. 'v0.1.0-alpha', '0.2.0') into a comparable tuple."""
    clean = str(raw).strip()
    m = _VERSION_RE.match(clean)
    if not m:
        return None
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    pre_tag = (m.group(4) or "").lower()
    if not pre_tag:
        return (major, minor, patch, 3, 0)
    pre_rank = _PRE_RANK.get(pre_tag, 0)
    pre_num = int(m.group(5)) if m.group(5) else 0
    return (major, minor, patch, pre_rank, pre_num)


def is_newer_version(candidate: str, current: str = APP_VERSION) -> bool:
    """Return True when candidate is strictly newer than current."""
    cand_t = parse_version(candidate)
    curr_t = parse_version(current)
    if cand_t is None or curr_t is None:
        return False
    return cand_t > curr_t


def parse_release_payload(payload: dict, current_version: str = APP_VERSION) -> UpdateInfo | None:
    """Extract UpdateInfo from a GitHub release JSON dict if newer than current_version."""
    if not isinstance(payload, dict) or payload.get("draft"):
        return None
    tag = str(payload.get("tag_name", "")).strip()
    if not tag or tag.lower().startswith("setup") or not is_newer_version(tag, current_version):
        return None

    download_url = ""
    assets = payload.get("assets", [])
    if isinstance(assets, list):
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = str(asset.get("name", "")).lower()
            url = str(asset.get("browser_download_url", "")).strip()
            if name.endswith(".zip") and url:
                download_url = url
                break
    if not download_url:
        download_url = str(payload.get("zipball_url", "")).strip()
    if not download_url:
        return None

    return UpdateInfo(
        version=tag.lstrip("vV"),
        tag_name=tag,
        download_url=download_url,
        release_notes=str(payload.get("body", "") or "").strip(),
    )


def select_latest_release(payloads: list[dict], current_version: str = APP_VERSION) -> UpdateInfo | None:
    """Pick the highest semver app release from a list of GitHub release dicts."""
    best: UpdateInfo | None = None
    best_ver: tuple[int, int, int, int, int] | None = None
    for item in payloads:
        info = parse_release_payload(item, current_version=current_version)
        if info is None:
            continue
        ver_t = parse_version(info.tag_name)
        if ver_t is not None and (best_ver is None or ver_t > best_ver):
            best = info
            best_ver = ver_t
    return best


def check_latest_release(current_version: str = APP_VERSION, timeout: float = 8.0) -> UpdateInfo | None:
    """Query GitHub Releases API; return UpdateInfo if a newer release exists, else None."""
    req = urllib.request.Request(
        LATEST_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"{APP_NAME}/{current_version}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError, OSError):
        return None
    if isinstance(data, list):
        return select_latest_release(data, current_version=current_version)
    return parse_release_payload(data, current_version=current_version)


def _locate_extracted_root(extract_dir: Path) -> Path | None:
    """Find the directory inside extract_dir that holds main.py and core/."""
    if (extract_dir / "main.py").is_file() and (extract_dir / "core").is_dir():
        return extract_dir
    for child in extract_dir.iterdir():
        if child.is_dir() and (child / "main.py").is_file() and (child / "core").is_dir():
            return child
    return None


def stage_update_from_zip(
    zip_path: Path,
    app_root: Path,
    pid: int,
    executable: str,
    entrypoint: str,
    stage_dir: Path,
) -> tuple[bool, str, Path | None]:
    """Validate zip, extract payload, and write a detached PowerShell updater script."""
    extract_dir = stage_dir / "extracted"
    extract_dir.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            bad = zf.testzip()
            if bad is not None:
                return False, f"Corrupted archive entry: {bad}", None
            zf.extractall(extract_dir)
    except (zipfile.BadZipFile, OSError) as exc:
        return False, f"Failed to extract update archive: {exc}", None

    src_root = _locate_extracted_root(extract_dir)
    if src_root is None:
        return False, "Update archive does not contain a valid Reistant application root.", None

    script_path = stage_dir / "apply_update.ps1"
    src_escaped = str(src_root).replace("'", "''")
    dst_escaped = str(app_root).replace("'", "''")
    stage_escaped = str(stage_dir).replace("'", "''")
    exe_escaped = str(executable).replace("'", "''")
    entry_escaped = str(entrypoint).replace("'", "''")

    ps_script = f"""$ErrorActionPreference = 'Stop'
$targetPid = {int(pid)}
for ($i = 0; $i -lt 60; $i++) {{
    if (-not (Get-Process -Id $targetPid -ErrorAction SilentlyContinue)) {{ break }}
    Start-Sleep -Milliseconds 250
}}
Start-Sleep -Milliseconds 300
$src = '{src_escaped}'
$dst = '{dst_escaped}'
$excluded = @('storage', '.git', '.venv', 'venv', '__pycache__', 'AGENTS.md', 'PLAN.md')
try {{
    if (-not (Test-Path -LiteralPath $dst)) {{
        New-Item -ItemType Directory -Path $dst -Force | Out-Null
    }}
    Get-ChildItem -LiteralPath $src -Recurse -File -Force | ForEach-Object {{
        $rel = $_.FullName.Substring($src.Length).TrimStart('\\', '/')
        $first = ($rel -split '[\\\\/]')[0]
        if ($excluded -contains $first) {{ return }}
        $targetFile = Join-Path $dst $rel
        $targetDir = Split-Path -Parent $targetFile
        if ($targetDir -and -not (Test-Path -LiteralPath $targetDir)) {{
            New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
        }}
        Copy-Item -LiteralPath $_.FullName -Destination $targetFile -Force
    }}
}} catch {{
    try {{
        $errLog = Join-Path $env:TEMP 'reistant_update_error.log'
        "[$(Get-Date -Format o)] $_" | Add-Content -LiteralPath $errLog -Encoding UTF8
    }} catch {{}}
}}
Start-Process -FilePath '{exe_escaped}' -ArgumentList @('"{entry_escaped}"') -WorkingDirectory $dst
Remove-Item -LiteralPath '{stage_escaped}' -Recurse -Force -ErrorAction SilentlyContinue
"""
    script_path.write_text(ps_script, encoding="utf-8")
    return True, "Update staged.", script_path


def download_and_stage_update(
    download_url: str,
    app_root: Path,
    *,
    current_version: str = APP_VERSION,
    timeout: float = 30.0,
) -> tuple[bool, str, Path | None]:
    """Download release zip to temp, validate, and stage atomic swap script."""
    if not download_url:
        return False, "Missing update download URL.", None

    stage_dir = Path(tempfile.mkdtemp(prefix="reistant_update_"))
    zip_path = stage_dir / "update.zip"
    req = urllib.request.Request(
        download_url,
        headers={
            "Accept": "application/octet-stream, application/zip",
            "User-Agent": f"{APP_NAME}/{current_version}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, zip_path.open("wb") as out:
            shutil.copyfileobj(resp, out)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
        shutil.rmtree(stage_dir, ignore_errors=True)
        return False, f"Update download failed: {exc}", None

    entrypoint = str(app_root / "main.py")
    ok, msg, script_path = stage_update_from_zip(
        zip_path,
        app_root,
        os.getpid(),
        sys.executable,
        entrypoint,
        stage_dir,
    )
    if not ok:
        shutil.rmtree(stage_dir, ignore_errors=True)
    return ok, msg, script_path


def launch_staged_updater(script_path: Path) -> None:
    """Launch the detached PowerShell update script and return immediately."""
    flags = 0
    if sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(script_path),
        ],
        creationflags=flags,
        close_fds=True,
    )


class BackgroundUpdateChecker(QObject):
    """Non-blocking background release checker for tray/windowed operation."""

    update_available = Signal(object)

    def __init__(self, current_version: str = APP_VERSION, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._current_version = current_version
        self._checking = False
        self._lock = threading.Lock()

    def check_async(self) -> None:
        with self._lock:
            if self._checking:
                return
            self._checking = True

        def _run() -> None:
            try:
                info = check_latest_release(self._current_version)
                if info is not None:
                    self.update_available.emit(info)
            finally:
                with self._lock:
                    self._checking = False

        threading.Thread(target=_run, daemon=True).start()
