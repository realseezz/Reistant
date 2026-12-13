"""Abstract platform interface and shared OS-layer data structures."""

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class CommandResult:
    """Normalized result from an OS subprocess invocation."""

    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False
    permission_denied: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out and not self.permission_denied


@dataclass(slots=True, frozen=True)
class PowerPlan:
    """Represents an OS power scheme."""

    guid: str
    name: str
    active: bool


@dataclass(slots=True, frozen=True)
class SystemPulse:
    """Point-in-time system resource snapshot."""

    cpu_percent: float
    ram_percent: float
    ram_used_gb: float
    ram_total_gb: float
    battery_percent: float | None
    battery_plugged: bool | None


@dataclass(slots=True, frozen=True)
class ExplorerVisibility:
    """Current File Explorer visibility flags."""

    show_hidden: bool
    show_extensions: bool


@dataclass(slots=True, frozen=True)
class PowerTimeouts:
    """Current AC screen and sleep timeouts in minutes (0 = Never)."""

    screen_ac_min: int
    sleep_ac_min: int


@dataclass(slots=True, frozen=True)
class TempCleanResult:
    """Summary of user temp folder cleanup."""

    removed_files: int
    skipped_locked: int
    freed_mb: float


@dataclass(slots=True, frozen=True)
class HealthReport:
    """Point-in-time device health summary."""

    disk_percent: float
    disk_free_gb: float
    ram_percent: float
    swap_percent: float
    uptime_hours: float
    issues: tuple[str, ...]


class SystemBackend(ABC):
    """Cross-platform contract for OS-level operations."""

    @abstractmethod
    def get_system_pulse(self) -> SystemPulse:
        """Read current CPU, RAM, and battery metrics."""

    @abstractmethod
    def list_power_plans(self) -> tuple[CommandResult, list[PowerPlan]]:
        """Return available power plans and command status."""

    @abstractmethod
    def set_power_plan(self, guid: str) -> CommandResult:
        """Activate a power plan by GUID."""

    @abstractmethod
    def get_power_timeouts(self) -> PowerTimeouts:
        """Read current AC display and sleep timeouts in minutes."""

    @abstractmethod
    def set_power_timeouts(self, screen_ac_min: int, sleep_ac_min: int) -> CommandResult:
        """Set AC display and sleep timeouts in minutes (0 = Never)."""

    @abstractmethod
    def flush_dns(self) -> CommandResult:
        """Clear the OS DNS resolver cache."""

    @abstractmethod
    def set_sleep_prevention(self, enabled: bool, *, keep_display: bool = False) -> bool:
        """Enable or disable temporary sleep prevention for this process."""

    @abstractmethod
    def get_explorer_visibility(self) -> ExplorerVisibility:
        """Read hidden-file and file-extension visibility settings."""

    @abstractmethod
    def set_hidden_files_visible(self, visible: bool) -> CommandResult:
        """Toggle hidden files visibility."""

    @abstractmethod
    def set_file_extensions_visible(self, visible: bool) -> CommandResult:
        """Toggle known file extensions visibility."""

    @abstractmethod
    def open_system_tool(self, tool_id: str) -> CommandResult:
        """Launch a built-in OS administration tool by identifier."""

    @abstractmethod
    def clean_temp_files(self) -> TempCleanResult:
        """Safely remove unlocked files from the user's temp directory."""

    @abstractmethod
    def empty_recycle_bin(self) -> CommandResult:
        """Empty the OS recycle bin."""

    @abstractmethod
    def get_health_report(self) -> HealthReport:
        """Evaluate disk, memory, swap, and uptime health indicators."""

    @abstractmethod
    def get_top_ram_processes(self, limit: int = 4) -> list[tuple[str, float]]:
        """Return top memory-consuming processes as (name, ram_mb)."""

    @abstractmethod
    def full_shutdown(self) -> CommandResult:
        """Trigger a full OS shutdown bypassing Fast Startup to reset uptime."""

    @abstractmethod
    def get_fast_startup_enabled(self) -> bool | None:
        """Read Windows Fast Startup (HiberbootEnabled) state, or None if unavailable."""

    @abstractmethod
    def set_fast_startup_enabled(self, enabled: bool) -> CommandResult:
        """Enable or disable Windows Fast Startup (requires Admin on HKLM)."""

    @abstractmethod
    def schedule_shutdown(self, seconds: int) -> CommandResult:
        """Schedule an OS shutdown after the given delay in seconds."""

    @abstractmethod
    def cancel_scheduled_shutdown(self) -> CommandResult:
        """Cancel any pending OS scheduled shutdown."""

    @abstractmethod
    def sleep_now(self) -> CommandResult:
        """Put the OS into sleep/suspend state immediately."""

    @abstractmethod
    def get_startup_enabled(self) -> bool:
        """Return whether the assistant is configured to launch on OS login."""

    @abstractmethod
    def set_startup_enabled(self, enabled: bool, launch_cmd: str) -> CommandResult:
        """Enable or disable launch on OS login."""

    @abstractmethod
    def list_top_ram_processes(self, limit: int = 8) -> list[tuple[int, str, float]]:
        """Return top memory-consuming processes as (pid, name, ram_mb)."""

    @abstractmethod
    def find_port_processes(self, port: int) -> list[tuple[int, str, str]]:
        """Return processes bound to the given port as (pid, name, status)."""

    @abstractmethod
    def kill_process(self, pid: int) -> CommandResult:
        """Terminate a process by PID."""

    @abstractmethod
    def list_fixed_drives(self) -> list[str]:
        """Return mounted fixed drive roots (e.g., ['C:\\\\', 'D:\\\\'])."""

    @abstractmethod
    def find_largest_files(self, roots: list[str], limit: int = 12) -> list[tuple[str, int]]:
        """Scan roots and return up to limit largest files as (path, size_bytes)."""

    @abstractmethod
    def get_last_large_files(self) -> list[tuple[str, int]]:
        """Return results from the most recent find_largest_files scan."""

    @abstractmethod
    def reveal_in_explorer(self, path: str) -> CommandResult:
        """Open the OS file manager highlighting the specified file."""

    @abstractmethod
    def delete_file(self, path: str) -> CommandResult:
        """Permanently delete a single file."""
