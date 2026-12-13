"""Windows-specific backend implementation."""

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import winreg

import psutil

from platform_layer.base import (
    CommandResult,
    DriverCheckResult,
    ExplorerVisibility,
    HealthReport,
    PowerPlan,
    PowerTimeouts,
    SystemBackend,
    SystemPulse,
    TempCleanResult,
)

_EXPLORER_ADVANCED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
_RUN_STARTUP_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_STARTUP_VALUE_NAME = "Reistant"
_FAST_STARTUP_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Power"
_POWER_SCHEME_RE = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F-]{27})\s+\((.+?)\)\s*(\*)?")
_AC_INDEX_RE = re.compile(r"Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)")

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_ES_DISPLAY_REQUIRED = 0x00000002

_SHCNE_ASSOCCHANGED = 0x08000000
_SHCNF_FLUSH = 0x1000

_PERMISSION_MARKERS = (
    "access is denied",
    "requires elevation",
    "elevated permissions",
    "error: 740",
    "erisim engellendi",
    "yukseltme gerektirir",
    "requested operation requires elevation",
)

_SYSTEM_TOOLS: dict[str, str] = {
    "taskmgr": "taskmgr.exe",
    "devmgmt": "devmgmt.msc",
    "services": "services.msc",
    "eventvwr": "eventvwr.msc",
    "regedit": "regedit.exe",
    "ncpa": "ncpa.cpl",
    "control": "control.exe",
    "cleanmgr": "cleanmgr.exe",
    "startupapps": "ms-settings:startupapps",
}


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", wintypes.ULONG),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", wintypes.LPVOID),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIcon", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


def run_elevated_command(args: list[str], *, timeout: float = 20.0) -> CommandResult:
    """Execute a command via Windows UAC ('runas') without requiring the main app to be Admin."""
    if not args:
        return CommandResult(returncode=-1, stdout="", stderr="No executable specified.")
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    info = _SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(_SHELLEXECUTEINFOW)
    info.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = "runas"
    info.lpFile = args[0]
    info.lpParameters = subprocess.list2cmdline(args[1:]) if len(args) > 1 else None
    info.nShow = 0  # SW_HIDE

    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        err = ctypes.get_last_error()
        if err in (1223, 5):  # ERROR_CANCELLED or ERROR_ACCESS_DENIED
            return CommandResult(
                returncode=err,
                stdout="",
                stderr="UAC elevation was cancelled or denied.",
                permission_denied=True,
            )
        return CommandResult(returncode=err or -1, stdout="", stderr=f"ShellExecuteExW failed (error {err}).")

    if not info.hProcess:
        return CommandResult(returncode=0, stdout="Executed with UAC elevation.", stderr="")

    try:
        wait_res = kernel32.WaitForSingleObject(info.hProcess, int(max(1.0, timeout) * 1000))
        if wait_res == 0x00000102:  # WAIT_TIMEOUT
            return CommandResult(returncode=-1, stdout="", stderr="Elevated command timed out.", timed_out=True)
        exit_code = wintypes.DWORD(0)
        kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(exit_code))
        code = int(exit_code.value)
        if code == 0:
            return CommandResult(returncode=0, stdout="Executed with UAC elevation.", stderr="")
        return CommandResult(
            returncode=code,
            stdout="",
            stderr=f"Elevated command exited with code {code}.",
            permission_denied=(code == 5),
        )
    finally:
        kernel32.CloseHandle(info.hProcess)


def run_command(
    args: list[str],
    *,
    timeout: float = 10.0,
    elevate_on_denied: bool = False,
) -> CommandResult:
    """Execute a Windows command without spawning a console window."""
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        return CommandResult(returncode=-1, stdout="", stderr="Command timed out.", timed_out=True)
    except PermissionError as exc:
        if elevate_on_denied:
            return run_elevated_command(args, timeout=max(timeout, 20.0))
        return CommandResult(returncode=5, stdout="", stderr=str(exc), permission_denied=True)
    except OSError as exc:
        return CommandResult(returncode=-1, stdout="", stderr=str(exc))

    combined = f"{proc.stdout}\n{proc.stderr}".lower()
    denied = proc.returncode == 5 or any(marker in combined for marker in _PERMISSION_MARKERS)
    if denied and elevate_on_denied:
        return run_elevated_command(args, timeout=max(timeout, 20.0))
    return CommandResult(
        returncode=proc.returncode,
        stdout=proc.stdout.strip(),
        stderr=proc.stderr.strip(),
        permission_denied=denied,
    )


def _notify_shell_change() -> None:
    """Notify Windows Explorer to refresh cached shell/registry settings."""
    ctypes.windll.shell32.SHChangeNotify(_SHCNE_ASSOCCHANGED, _SHCNF_FLUSH, None, None)


def _read_explorer_dword(value_name: str, default: int) -> int:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _EXPLORER_ADVANCED_KEY, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, value_name)
            return int(value)
    except OSError:
        return default


def _write_explorer_dword(value_name: str, value: int) -> CommandResult:
    try:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER,
            _EXPLORER_ADVANCED_KEY,
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            winreg.SetValueEx(key, value_name, 0, winreg.REG_DWORD, int(value))
        _notify_shell_change()
        return CommandResult(returncode=0, stdout=f"{value_name}={value}", stderr="")
    except PermissionError as exc:
        return CommandResult(returncode=5, stdout="", stderr=str(exc), permission_denied=True)
    except OSError as exc:
        return CommandResult(returncode=-1, stdout="", stderr=str(exc))


class WindowsBackend(SystemBackend):
    """Windows implementation of SystemBackend."""

    def get_system_pulse(self) -> SystemPulse:
        cpu = psutil.cpu_percent(interval=0.1)
        mem = psutil.virtual_memory()
        battery = psutil.sensors_battery()
        return SystemPulse(
            cpu_percent=round(cpu, 1),
            ram_percent=round(mem.percent, 1),
            ram_used_gb=round(mem.used / (1024**3), 2),
            ram_total_gb=round(mem.total / (1024**3), 2),
            battery_percent=round(battery.percent, 1) if battery is not None else None,
            battery_plugged=bool(battery.power_plugged) if battery is not None else None,
        )

    def list_power_plans(self) -> tuple[CommandResult, list[PowerPlan]]:
        res = run_command(["powercfg", "/list"])
        plans: list[PowerPlan] = []
        if res.ok:
            for line in res.stdout.splitlines():
                match = _POWER_SCHEME_RE.search(line)
                if match:
                    plans.append(
                        PowerPlan(
                            guid=match.group(1),
                            name=match.group(2).strip(),
                            active=bool(match.group(3)),
                        )
                    )
        return res, plans

    def set_power_plan(self, guid: str) -> CommandResult:
        return run_command(["powercfg", "/setactive", guid], elevate_on_denied=True)

    def _query_ac_minutes(self, subgroup: str, setting: str) -> int:
        res = run_command(["powercfg", "/query", "SCHEME_CURRENT", subgroup, setting])
        if res.ok:
            match = _AC_INDEX_RE.search(res.stdout)
            if match:
                return int(match.group(1), 16) // 60
        return 0

    def get_power_timeouts(self) -> PowerTimeouts:
        return PowerTimeouts(
            screen_ac_min=self._query_ac_minutes("SUB_VIDEO", "VIDEOIDLE"),
            sleep_ac_min=self._query_ac_minutes("SUB_SLEEP", "STANDBYIDLE"),
        )

    def set_power_timeouts(self, screen_ac_min: int, sleep_ac_min: int) -> CommandResult:
        r1 = run_command(
            ["powercfg", "/change", "monitor-timeout-ac", str(max(0, screen_ac_min))],
            elevate_on_denied=True,
        )
        if not r1.ok:
            return r1
        return run_command(
            ["powercfg", "/change", "standby-timeout-ac", str(max(0, sleep_ac_min))],
            elevate_on_denied=True,
        )

    def flush_dns(self) -> CommandResult:
        return run_command(["ipconfig", "/flushdns"], elevate_on_denied=True)

    def set_sleep_prevention(self, enabled: bool, *, keep_display: bool = False) -> bool:
        flags = _ES_CONTINUOUS
        if enabled:
            flags |= _ES_SYSTEM_REQUIRED
            if keep_display:
                flags |= _ES_DISPLAY_REQUIRED
        prev = ctypes.windll.kernel32.SetThreadExecutionState(flags)
        return prev != 0

    def get_explorer_visibility(self) -> ExplorerVisibility:
        hidden_val = _read_explorer_dword("Hidden", default=2)
        hide_ext_val = _read_explorer_dword("HideFileExt", default=1)
        return ExplorerVisibility(
            show_hidden=(hidden_val == 1),
            show_extensions=(hide_ext_val == 0),
        )

    def set_hidden_files_visible(self, visible: bool) -> CommandResult:
        return _write_explorer_dword("Hidden", 1 if visible else 2)

    def set_file_extensions_visible(self, visible: bool) -> CommandResult:
        return _write_explorer_dword("HideFileExt", 0 if visible else 1)

    def open_system_tool(self, tool_id: str) -> CommandResult:
        target = _SYSTEM_TOOLS.get(tool_id)
        if not target:
            return CommandResult(returncode=-1, stdout="", stderr=f"Unknown system tool: {tool_id}")
        try:
            # os.startfile uses ShellExecuteW, allowing Windows UAC elevation prompts
            os.startfile(target)  # type: ignore[attr-defined]
            return CommandResult(returncode=0, stdout=f"Launched {tool_id}", stderr="")
        except PermissionError as exc:
            return CommandResult(returncode=5, stdout="", stderr=str(exc), permission_denied=True)
        except OSError as exc:
            denied = getattr(exc, "winerror", None) in (5, 740, 1223)
            return CommandResult(returncode=-1, stdout="", stderr=str(exc), permission_denied=denied)

    def clean_temp_files(self) -> TempCleanResult:
        temp_dir = Path(tempfile.gettempdir())
        removed = 0
        skipped = 0
        freed_bytes = 0
        for item in temp_dir.iterdir():
            try:
                if item.is_file() or item.is_symlink():
                    size = item.stat().st_size
                    item.unlink()
                    removed += 1
                    freed_bytes += size
                elif item.is_dir():
                    dir_size = sum(f.stat().st_size for f in item.rglob("*") if f.is_file())
                    shutil.rmtree(item)
                    removed += 1
                    freed_bytes += dir_size
            except OSError:
                skipped += 1
        return TempCleanResult(
            removed_files=removed,
            skipped_locked=skipped,
            freed_mb=round(freed_bytes / (1024**2), 2),
        )

    def empty_recycle_bin(self) -> CommandResult:
        # SHERB_NOCONFIRMATION (1) | SHERB_NOPROGRESSUI (2) | SHERB_NOSOUND (4)
        hr = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x07)
        # S_OK (0) or E_UNEXPECTED (-2147418113) when bin is already empty
        if hr in (0, -2147418113):
            return CommandResult(returncode=0, stdout="Recycle Bin emptied", stderr="")
        return CommandResult(returncode=hr, stdout="", stderr=f"Shell error code: {hr}")

    def get_health_report(self) -> HealthReport:
        du = psutil.disk_usage("C:\\")
        mem = psutil.virtual_memory()
        swap = psutil.swap_memory()
        uptime_h = round(max(0.0, time.time() - psutil.boot_time()) / 3600.0, 1)

        issues: list[str] = []
        if du.percent >= 85.0:
            issues.append(f"C:\\ disk usage is high ({du.percent:.0f}%).")
        if mem.percent >= 85.0:
            issues.append(f"RAM usage is elevated ({mem.percent:.0f}%).")
        if swap.percent >= 75.0:
            issues.append(f"Pagefile/Swap usage is high ({swap.percent:.0f}%).")
        if uptime_h >= 168.0:
            issues.append(f"System uptime is {uptime_h:.0f}h; a reboot may refresh system state.")

        return HealthReport(
            disk_percent=round(du.percent, 1),
            disk_free_gb=round(du.free / (1024**3), 1),
            ram_percent=round(mem.percent, 1),
            swap_percent=round(swap.percent, 1),
            uptime_hours=uptime_h,
            issues=tuple(issues),
        )

    def get_top_ram_processes(self, limit: int = 4) -> list[tuple[str, float]]:
        items: list[tuple[str, float]] = []
        for proc in psutil.process_iter(["name", "memory_info"]):
            try:
                info = proc.info
                mem_info = info.get("memory_info")
                if mem_info:
                    items.append((str(info.get("name") or "unknown"), round(mem_info.rss / (1024**2), 1)))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        items.sort(key=lambda x: x[1], reverse=True)
        return items[:limit]

    def check_drivers(self) -> DriverCheckResult:
        ps_script = r"""
$ErrorActionPreference = 'SilentlyContinue'
Get-PnpDevice -PresentOnly | Where-Object { $_.Status -ne 'OK' } | Select-Object -First 8 | ForEach-Object {
    "PROB|$($_.FriendlyName) ($($_.Status))"
}
Get-CimInstance Win32_PnPSignedDriver |
    Where-Object { $_.DeviceClass -in 'DISPLAY','NET','MEDIA','DISKDRIVE' -and $_.DriverVersion -and $_.DeviceName } |
    Sort-Object DeviceClass, DeviceName -Unique |
    Select-Object -First 8 | ForEach-Object {
        $dt = if ($_.DriverDate) { $_.DriverDate.ToString('yyyy-MM-dd') } else { 'unknown' }
        "DRV|$($_.DeviceClass): $($_.DeviceName) | v$($_.DriverVersion) ($dt)"
    }
try {
    $sess = New-Object -ComObject Microsoft.Update.Session
    $searcher = $sess.CreateUpdateSearcher()
    $res = $searcher.Search("IsInstalled=0 and Type='Driver'")
    "ONLINE_OK|$($res.Updates.Count)"
    foreach ($u in $res.Updates) {
        "UPD|$($u.Title)"
    }
} catch {
    "ONLINE_ERR|$($_.Exception.Message)"
}
"""
        cmd_res = run_command(["powershell", "-NoProfile", "-Command", ps_script], timeout=35.0)
        key_drivers: list[str] = []
        problem_devices: list[str] = []
        pending_updates: list[str] = []
        online_checked = False
        online_error = ""

        if cmd_res.timed_out:
            online_error = "Driver check timed out."
        elif not cmd_res.ok and not cmd_res.stdout:
            online_error = cmd_res.stderr or "PowerShell query failed."
        else:
            for line in cmd_res.stdout.splitlines():
                if line.startswith("PROB|"):
                    problem_devices.append(line[5:].strip())
                elif line.startswith("DRV|"):
                    key_drivers.append(line[4:].strip())
                elif line.startswith("ONLINE_OK|"):
                    online_checked = True
                elif line.startswith("UPD|"):
                    pending_updates.append(line[4:].strip())
                elif line.startswith("ONLINE_ERR|"):
                    online_error = line[11:].strip()

        return DriverCheckResult(
            key_drivers=tuple(key_drivers),
            problem_devices=tuple(problem_devices),
            pending_updates=tuple(pending_updates),
            online_checked=online_checked,
            online_error=online_error,
        )

    def full_shutdown(self) -> CommandResult:
        return run_command(["shutdown", "/s", "/t", "5"])

    def get_fast_startup_enabled(self) -> bool | None:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _FAST_STARTUP_KEY, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, "HiberbootEnabled")
                return int(val) == 1
        except OSError:
            return None

    def set_fast_startup_enabled(self, enabled: bool) -> CommandResult:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _FAST_STARTUP_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, "HiberbootEnabled", 0, winreg.REG_DWORD, 1 if enabled else 0)
            return CommandResult(returncode=0, stdout=f"HiberbootEnabled={1 if enabled else 0}", stderr="")
        except PermissionError:
            return run_elevated_command(
                [
                    "reg.exe",
                    "add",
                    f"HKLM\\{_FAST_STARTUP_KEY}",
                    "/v",
                    "HiberbootEnabled",
                    "/t",
                    "REG_DWORD",
                    "/d",
                    "1" if enabled else "0",
                    "/f",
                ]
            )
        except OSError as exc:
            return CommandResult(returncode=-1, stdout="", stderr=str(exc))

    def get_startup_enabled(self) -> bool:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_STARTUP_KEY, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, _STARTUP_VALUE_NAME)
                return bool(str(val).strip())
        except OSError:
            return False

    def set_startup_enabled(self, enabled: bool, launch_cmd: str) -> CommandResult:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, _RUN_STARTUP_KEY, 0, winreg.KEY_SET_VALUE
            ) as key:
                if enabled:
                    winreg.SetValueEx(key, _STARTUP_VALUE_NAME, 0, winreg.REG_SZ, launch_cmd)
                else:
                    try:
                        winreg.DeleteValue(key, _STARTUP_VALUE_NAME)
                    except FileNotFoundError:
                        pass
            return CommandResult(
                returncode=0,
                stdout=f"Startup={'enabled' if enabled else 'disabled'}",
                stderr="",
            )
        except OSError as exc:
            return CommandResult(returncode=-1, stdout="", stderr=str(exc))

    def schedule_shutdown(self, seconds: int) -> CommandResult:
        secs = max(1, int(seconds))
        res = run_command(["shutdown", "/s", "/t", str(secs)])
        if res.returncode == 1190:
            run_command(["shutdown", "/a"])
            res = run_command(["shutdown", "/s", "/t", str(secs)])
        return res

    def cancel_scheduled_shutdown(self) -> CommandResult:
        return run_command(["shutdown", "/a"])

    def sleep_now(self) -> CommandResult:
        try:
            ok = ctypes.windll.powrprof.SetSuspendState(False, False, False)
            if ok:
                return CommandResult(returncode=0, stdout="System entered sleep state.", stderr="")
            return CommandResult(returncode=1, stdout="", stderr="SetSuspendState returned 0.")
        except OSError as exc:
            return CommandResult(returncode=-1, stdout="", stderr=str(exc))

    def get_startup_enabled(self) -> bool:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_STARTUP_KEY, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, _STARTUP_VALUE_NAME)
                return bool(str(val).strip())
        except OSError:
            return False

    def set_startup_enabled(self, enabled: bool, launch_cmd: str) -> CommandResult:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, _RUN_STARTUP_KEY, 0, winreg.KEY_SET_VALUE
            ) as key:
                if enabled:
                    winreg.SetValueEx(key, _STARTUP_VALUE_NAME, 0, winreg.REG_SZ, launch_cmd)
                else:
                    try:
                        winreg.DeleteValue(key, _STARTUP_VALUE_NAME)
                    except FileNotFoundError:
                        pass
            return CommandResult(
                returncode=0,
                stdout=f"Startup={'enabled' if enabled else 'disabled'}",
                stderr="",
            )
        except OSError as exc:
            return CommandResult(returncode=-1, stdout="", stderr=str(exc))
