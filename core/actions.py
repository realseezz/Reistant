"""Registers all Phase 1 assistant actions onto ActionDispatcher."""

import os
from pathlib import Path
from typing import Any

from core.dispatcher import ActionDispatcher
from core.identity import APP_VERSION, format_rei_response
from core.logger import ActivityLogger
from core.models import ActionResponse, ActionSpec, Emotion
from core.tools import NotesStore, ProfilesStore, ShortcutsStore
from core.updater import download_and_stage_update, launch_staged_updater
from platform_layer.base import CommandResult, SystemBackend


def _map_command_result(
    action_id: str,
    title: str,
    res: CommandResult,
    success_detail: str,
) -> ActionResponse:
    """Convert an OS CommandResult into a standardized Rei ActionResponse."""
    if res.permission_denied:
        return format_rei_response(
            action_id,
            Emotion.WARNING,
            title,
            "Administrator privileges are required for this operation. Execution was denied.",
            success=False,
        )
    if res.timed_out:
        return format_rei_response(
            action_id,
            Emotion.WARNING,
            title,
            "Operation timed out; the system did not respond in time.",
            success=False,
        )
    if not res.ok:
        detail = res.stderr or res.stdout or f"Exit code: {res.returncode}"
        return format_rei_response(
            action_id,
            Emotion.WARNING,
            title,
            f"Operation could not be completed: {detail}",
            success=False,
        )
    return format_rei_response(
        action_id,
        Emotion.HAPPY,
        title,
        success_detail,
        success=True,
    )


def register_all_actions(
    dispatcher: ActionDispatcher,
    backend: SystemBackend,
    *,
    notes: NotesStore | None = None,
    shortcuts: ShortcutsStore | None = None,
    profiles: ProfilesStore | None = None,
    logger: ActivityLogger | None = None,
) -> tuple[NotesStore, ShortcutsStore]:
    """Register easy tools and deep OS actions onto the dispatcher."""
    notes_store = notes or NotesStore()
    shortcuts_store = shortcuts or ShortcutsStore()
    profiles_store = profiles or ProfilesStore()
    activity_logger = logger or ActivityLogger()

    def handle_system_pulse(_payload: dict[str, Any] | None) -> ActionResponse:
        p = backend.get_system_pulse()
        bat = (
            f" | Battery: {p.battery_percent}% ({'Plugged in' if p.battery_plugged else 'On battery'})"
            if p.battery_percent is not None
            else ""
        )
        high_load = p.cpu_percent >= 85.0 or p.ram_percent >= 90.0
        emotion = Emotion.WARNING if high_load else Emotion.HAPPY
        detail = (
            f"CPU: {p.cpu_percent}% | RAM: {p.ram_percent}% "
            f"({p.ram_used_gb}/{p.ram_total_gb} GB){bat}"
        )
        if high_load:
            detail += " — System load is currently elevated."
        return format_rei_response("system_pulse", emotion, "System Pulse", detail, success=True)

    def handle_note_add(payload: dict[str, Any] | None) -> ActionResponse:
        text = str((payload or {}).get("text", "")).strip()
        if not text:
            return format_rei_response(
                "note_add", Emotion.IDLE, "Quick Note", "Note text cannot be empty.", success=False
            )
        notes_store.add_note(text)
        return format_rei_response(
            "note_add", Emotion.HAPPY, "Quick Note", f"Saved to local storage: {text[:80]}"
        )

    def handle_note_list(_payload: dict[str, Any] | None) -> ActionResponse:
        items = notes_store.list_notes(limit=5)
        if not items:
            return format_rei_response(
                "note_list", Emotion.IDLE, "Quick Notes", "No saved notes found."
            )
        summary = "\n".join(f"- {i['text'][:70]}" for i in items)
        return format_rei_response(
            "note_list", Emotion.HAPPY, "Quick Notes", f"Latest {len(items)} note(s):\n{summary}"
        )

    def handle_shortcut_launch(payload: dict[str, Any] | None) -> ActionResponse:
        name = str((payload or {}).get("name", "")).strip()
        if not name:
            return format_rei_response(
                "shortcut_launch", Emotion.WARNING, "Shortcut", "No shortcut name specified.", success=False
            )
        try:
            target = shortcuts_store.launch(name)
            return format_rei_response(
                "shortcut_launch", Emotion.HAPPY, "Shortcut", f"Launched '{name}' ({target})."
            )
        except (KeyError, OSError) as exc:
            return format_rei_response(
                "shortcut_launch", Emotion.WARNING, "Shortcut", f"Launch failed: {exc}", success=False
            )

    def handle_shortcut_remove(payload: dict[str, Any] | None) -> ActionResponse:
        name = str((payload or {}).get("name", "")).strip()
        if not name or not shortcuts_store.remove_shortcut(name):
            return format_rei_response(
                "shortcut_remove", Emotion.WARNING, "Folder Shortcut", f"Shortcut '{name}' not found.", success=False
            )
        return format_rei_response(
            "shortcut_remove", Emotion.HAPPY, "Folder Shortcut", f"Removed folder shortcut '{name}'."
        )

    def handle_power_list(_payload: dict[str, Any] | None) -> ActionResponse:
        res, plans = backend.list_power_plans()
        if not res.ok:
            return _map_command_result("power_list", "Power Plans", res, "")
        summary = ", ".join(f"{pl.name}{'*' if pl.active else ''}" for pl in plans)
        return format_rei_response(
            "power_list", Emotion.HAPPY, "Power Plans", f"Available plans: {summary}"
        )

    def handle_power_set(payload: dict[str, Any] | None) -> ActionResponse:
        guid = str((payload or {}).get("guid", "")).strip()
        if not guid:
            return format_rei_response(
                "power_set", Emotion.WARNING, "Power Plan", "Target plan GUID was not provided.", success=False
            )
        res = backend.set_power_plan(guid)
        return _map_command_result("power_set", "Power Plan", res, f"Power plan activated: {guid}")

    def handle_power_timeouts_set(payload: dict[str, Any] | None) -> ActionResponse:
        data = payload or {}
        screen_min = int(data.get("screen_ac_min", 0))
        sleep_min = int(data.get("sleep_ac_min", 0))
        res = backend.set_power_timeouts(screen_min, sleep_min)
        s_txt = "Never" if screen_min == 0 else f"{screen_min} min"
        sl_txt = "Never" if sleep_min == 0 else f"{sleep_min} min"
        return _map_command_result(
            "power_timeouts_set",
            "Screen & Sleep Timeouts",
            res,
            f"Updated AC timeouts — Screen: {s_txt} | Sleep: {sl_txt}.",
        )

    def handle_explorer_status(_payload: dict[str, Any] | None) -> ActionResponse:
        vis = backend.get_explorer_visibility()
        hidden_str = "Visible" if vis.show_hidden else "Hidden"
        ext_str = "Visible" if vis.show_extensions else "Hidden"
        return format_rei_response(
            "explorer_status",
            Emotion.HAPPY,
            "Explorer Visibility",
            f"Hidden files: {hidden_str} | File extensions: {ext_str}",
        )

    def handle_toggle_hidden(_payload: dict[str, Any] | None) -> ActionResponse:
        current = backend.get_explorer_visibility().show_hidden
        target = not current
        res = backend.set_hidden_files_visible(target)
        state = "visible" if target else "hidden"
        return _map_command_result(
            "toggle_hidden_files", "Hidden Files", res, f"Hidden files are now {state}."
        )

    def handle_toggle_extensions(_payload: dict[str, Any] | None) -> ActionResponse:
        current = backend.get_explorer_visibility().show_extensions
        target = not current
        res = backend.set_file_extensions_visible(target)
        state = "visible" if target else "hidden"
        return _map_command_result(
            "toggle_file_extensions",
            "File Extensions",
            res,
            f"Known file extensions are now {state}.",
        )

    def handle_flush_dns(_payload: dict[str, Any] | None) -> ActionResponse:
        res = backend.flush_dns()
        return _map_command_result(
            "flush_dns", "DNS Cache", res, "Windows DNS resolver cache has been flushed."
        )

    def handle_sleep_prevent(enabled: bool) -> ActionResponse:
        ok = backend.set_sleep_prevention(enabled)
        action_id = "sleep_prevent_on" if enabled else "sleep_prevent_off"
        if not ok:
            return format_rei_response(
                action_id,
                Emotion.WARNING,
                "Sleep Control",
                "Failed to update system sleep execution state.",
                success=False,
            )
        if enabled:
            return format_rei_response(
                action_id,
                Emotion.HAPPY,
                "Sleep Prevention Active",
                "Automatic system sleep is temporarily prevented while this app is running.",
            )
        return format_rei_response(
            action_id,
            Emotion.HAPPY,
            "Sleep Prevention Disabled",
            "Standard Windows sleep timer behavior has been restored.",
        )

    def handle_open_tool(payload: dict[str, Any] | None) -> ActionResponse:
        tool_id = str((payload or {}).get("tool_id", "")).strip()
        res = backend.open_system_tool(tool_id)
        return _map_command_result(
            "open_tool", f"System Tool ({tool_id})", res, f"Launched '{tool_id}'."
        )

    def handle_recent_logs(_payload: dict[str, Any] | None) -> ActionResponse:
        entries = activity_logger.read_recent(5)
        if not entries:
            return format_rei_response(
                "recent_logs", Emotion.IDLE, "Activity Log", "No recorded actions yet."
            )
        summary = "\n".join(f"- {e.get('action_id')} ({e.get('emotion')})" for e in entries)
        return format_rei_response(
            "recent_logs", Emotion.HAPPY, "Activity Log", f"Latest {len(entries)} record(s):\n{summary}"
        )

    def handle_health_scan(_payload: dict[str, Any] | None) -> ActionResponse:
        rep = backend.get_health_report()
        metrics = (
            f"C:\\ Disk: {rep.disk_percent}% used ({rep.disk_free_gb} GB free) | "
            f"RAM: {rep.ram_percent}% | Swap: {rep.swap_percent}% | Uptime: {rep.uptime_hours}h"
        )
        if rep.issues:
            detail = f"{metrics}\nFindings:\n" + "\n".join(f"- {i}" for i in rep.issues)
            return format_rei_response("health_scan", Emotion.WARNING, "Device Health Scan", detail)
        return format_rei_response(
            "health_scan",
            Emotion.HAPPY,
            "Device Health Scan",
            f"{metrics}\nAll monitored health indicators are within nominal bounds.",
        )

    def handle_clean_temp(_payload: dict[str, Any] | None) -> ActionResponse:
        res = backend.clean_temp_files()
        return format_rei_response(
            "clean_temp",
            Emotion.HAPPY,
            "Temp Files Cleanup",
            f"Removed {res.removed_files} item(s), freed {res.freed_mb} MB "
            f"({res.skipped_locked} locked item(s) skipped safely).",
        )

    def handle_empty_recycle_bin(_payload: dict[str, Any] | None) -> ActionResponse:
        res = backend.empty_recycle_bin()
        return _map_command_result(
            "empty_recycle_bin", "Recycle Bin", res, "Recycle Bin has been emptied."
        )

    def handle_ram_consumers(_payload: dict[str, Any] | None) -> ActionResponse:
        top = backend.get_top_ram_processes(limit=4)
        detail = "\n".join(f"- {name}: {mb:.1f} MB" for name, mb in top) if top else "No process data."
        return format_rei_response("ram_consumers", Emotion.HAPPY, "Top RAM Consumers", detail, success=True)

    def handle_process_kill(payload: dict[str, Any] | None) -> ActionResponse:
        raw_pid = (payload or {}).get("pid", 0)
        name = str((payload or {}).get("name", "process")).strip() or "process"
        try:
            pid = int(raw_pid)
        except (TypeError, ValueError):
            pid = 0
        if pid <= 0:
            return format_rei_response(
                "process_kill", Emotion.WARNING, "End Process", "Invalid process PID.", success=False
            )
        res = backend.kill_process(pid)
        return _map_command_result(
            "process_kill",
            "End Process",
            res,
            f"Terminated '{name}' (PID {pid}).",
        )

    def confirm_process_kill(payload: dict[str, Any] | None) -> str:
        pid = (payload or {}).get("pid", "?")
        name = (payload or {}).get("name", "unknown")
        return f"Process '{name}' (PID {pid}) will be terminated immediately. Unsaved work in it may be lost."

    def handle_disk_scan(payload: dict[str, Any] | None) -> ActionResponse:
        roots = list((payload or {}).get("roots", []))
        if not roots:
            return format_rei_response(
                "disk_scan", Emotion.IDLE, "Large File Finder", "No scan path specified.", success=False
            )
        items = backend.find_largest_files(roots, limit=12)
        if not items:
            return format_rei_response(
                "disk_scan", Emotion.IDLE, "Large File Finder", "No files found in the selected scope."
            )
        label = ", ".join(roots) if len(roots) <= 2 else f"{len(roots)} drives"
        return format_rei_response(
            "disk_scan",
            Emotion.HAPPY,
            "Large File Finder",
            f"Scanned {label}. Found top {len(items)} largest file(s) below (Open or Del):",
        )

    def handle_file_delete(payload: dict[str, Any] | None) -> ActionResponse:
        path = str((payload or {}).get("path", "")).strip()
        if not path:
            return format_rei_response(
                "file_delete", Emotion.WARNING, "Delete File", "No file path provided.", success=False
            )
        res = backend.delete_file(path)
        return _map_command_result("file_delete", "Delete File", res, f"Permanently deleted: {path}")

    def confirm_file_delete(payload: dict[str, Any] | None) -> str:
        path = str((payload or {}).get("path", ""))
        size_txt = str((payload or {}).get("size_txt", ""))
        return f"Permanently delete this file ({size_txt})?\n{path}"

    def handle_full_shutdown(_payload: dict[str, Any] | None) -> ActionResponse:
        res = backend.full_shutdown()
        return _map_command_result(
            "full_shutdown",
            "Full Shutdown",
            res,
            "Full shutdown scheduled in 5 seconds (Fast Startup bypassed; Uptime will reset on next boot).",
        )

    def handle_power_timer_shutdown(payload: dict[str, Any] | None) -> ActionResponse:
        raw_min = (payload or {}).get("minutes", 0)
        try:
            minutes = int(raw_min)
        except (TypeError, ValueError):
            minutes = 0
        if minutes < 1 or minutes > 1440:
            return format_rei_response(
                "power_timer_shutdown",
                Emotion.IDLE,
                "Power Timer",
                "Timer duration must be between 1 and 1440 minutes.",
                success=False,
            )
        res = backend.schedule_shutdown(minutes * 60)
        return _map_command_result(
            "power_timer_shutdown",
            "Power Timer",
            res,
            f"Windows shutdown scheduled in {minutes} minute(s).",
        )

    def handle_power_timer_cancel_shutdown(_payload: dict[str, Any] | None) -> ActionResponse:
        res = backend.cancel_scheduled_shutdown()
        if not res.ok and res.returncode == 1116:
            return format_rei_response(
                "power_timer_cancel_shutdown",
                Emotion.IDLE,
                "Power Timer",
                "No Windows shutdown was pending.",
                success=True,
            )
        return _map_command_result(
            "power_timer_cancel_shutdown",
            "Power Timer",
            res,
            "Scheduled Windows shutdown cancelled.",
        )

    def handle_power_timer_sleep(_payload: dict[str, Any] | None) -> ActionResponse:
        res = backend.sleep_now()
        return _map_command_result(
            "power_timer_sleep",
            "Power Timer",
            res,
            "System sleep command executed.",
        )

    def handle_profile_run(payload: dict[str, Any] | None) -> ActionResponse:
        name = str((payload or {}).get("name", "")).strip()
        profile = profiles_store.get_profile(name)
        if profile is None:
            return format_rei_response(
                "profile_run", Emotion.WARNING, "Quick Mode", f"Profile '{name}' was not found.", success=False
            )
        steps: list[str] = []
        errors: list[str] = []

        plan_kw = str(profile.get("power_plan", "")).strip().lower()
        if plan_kw:
            res_list, plans = backend.list_power_plans()
            matched = next(
                (p for p in plans if p.guid.lower() == plan_kw or plan_kw in p.name.lower()),
                None,
            )
            if matched is not None:
                res_set = backend.set_power_plan(matched.guid)
                if res_set.ok:
                    steps.append(f"Power: {matched.name}")
                else:
                    errors.append(res_set.stderr or f"Power plan failed ({res_set.returncode})")
            elif not res_list.ok:
                errors.append(res_list.stderr or "Could not list power plans.")

        prevent = bool(profile.get("prevent_sleep", False))
        backend.set_sleep_prevention(prevent)
        steps.append("Sleep lock: ON" if prevent else "Sleep lock: OFF")

        launched_names: list[str] = []
        for target in profile.get("launch_targets", []):
            try:
                os.startfile(target)  # type: ignore[attr-defined]
                launched_names.append(os.path.basename(target.rstrip("\\/")) or target)
            except OSError as exc:
                errors.append(f"{target}: {exc}")
        if launched_names:
            steps.append(f"Launched: {', '.join(launched_names)}")
        elif not profile.get("launch_targets"):
            steps.append("Apps/Folders: None (right-click mode -> Edit to add)")

        summary = " | ".join(steps)
        if errors:
            return format_rei_response(
                "profile_run",
                Emotion.WARNING,
                f"Mode: {profile['name']}",
                f"{summary}\nErrors: {'; '.join(errors)}",
                success=False,
            )
        return format_rei_response("profile_run", Emotion.HAPPY, f"Mode: {profile['name']}", summary)

    def handle_toggle_fast_startup(_payload: dict[str, Any] | None) -> ActionResponse:
        current = backend.get_fast_startup_enabled()
        target = not bool(current)
        res = backend.set_fast_startup_enabled(target)
        state = "enabled" if target else "disabled"
        return _map_command_result(
            "toggle_fast_startup", "Fast Startup", res, f"Windows Fast Startup is now {state}."
        )

    def confirm_fast_startup(_payload: dict[str, Any] | None) -> str:
        cur = backend.get_fast_startup_enabled()
        cur_txt = "Enabled" if cur is True else ("Disabled" if cur is False else "Unknown")
        tgt_txt = "Disabled" if cur is True else "Enabled"
        return f"Current Fast Startup state: {cur_txt}. Switch to {tgt_txt}? (Requires Admin privileges)"

    def confirm_power_set(payload: dict[str, Any] | None) -> str:
        target_guid = str((payload or {}).get("guid", "")).strip()
        res, plans = backend.list_power_plans()
        current_name = next((p.name for p in plans if p.active), "Unknown") if res.ok else "Unknown"
        target_name = next((p.name for p in plans if p.guid == target_guid), target_guid) if res.ok else target_guid
        return f"Current active plan: {current_name}. Switch to: {target_name}?"

    def confirm_power_timeouts(payload: dict[str, Any] | None) -> str:
        cur = backend.get_power_timeouts()
        fmt = lambda m: "Never" if m == 0 else f"{m} min"
        data = payload or {}
        ns = int(data.get("screen_ac_min", cur.screen_ac_min))
        nsl = int(data.get("sleep_ac_min", cur.sleep_ac_min))
        return (
            f"Current AC timeouts — Screen: {fmt(cur.screen_ac_min)} | Sleep: {fmt(cur.sleep_ac_min)}. "
            f"Change to — Screen: {fmt(ns)} | Sleep: {fmt(nsl)}?"
        )

    def confirm_toggle_hidden(_payload: dict[str, Any] | None) -> str:
        cur = backend.get_explorer_visibility().show_hidden
        return f"Current hidden files state: {'Visible' if cur else 'Hidden'}. Switch to {'Hidden' if cur else 'Visible'}?"

    def confirm_toggle_ext(_payload: dict[str, Any] | None) -> str:
        cur = backend.get_explorer_visibility().show_extensions
        return f"Current file extensions state: {'Visible' if cur else 'Hidden'}. Switch to {'Hidden' if cur else 'Visible'}?"

    def confirm_app_update(payload: dict[str, Any] | None) -> str:
        ver = str((payload or {}).get("version", "")).strip() or "latest"
        return (
            f"Update Reistant from v{APP_VERSION} to v{ver}. "
            "The update will be downloaded, applied, and the app will restart automatically."
        )

    def handle_app_update_apply(payload: dict[str, Any] | None) -> ActionResponse:
        url = str((payload or {}).get("download_url", "")).strip()
        ver = str((payload or {}).get("version", "")).strip() or "latest"
        app_root = Path(__file__).resolve().parent.parent
        ok, msg, script_path = download_and_stage_update(url, app_root)
        if not ok or script_path is None:
            return format_rei_response(
                "app_update_apply", Emotion.WARNING, "Update Failed", msg, success=False
            )
        try:
            launch_staged_updater(script_path)
        except OSError as exc:
            return format_rei_response(
                "app_update_apply",
                Emotion.WARNING,
                "Update Failed",
                f"Could not launch updater process: {exc}",
                success=False,
            )
        return format_rei_response(
            "app_update_apply",
            Emotion.HAPPY,
            "Applying Update",
            f"Update to v{ver} staged. Restarting Reistant...",
        )

    registrations: list[tuple[ActionSpec, Any]] = [
        (ActionSpec("system_pulse", "System Pulse", "tools"), handle_system_pulse),
        (ActionSpec("note_add", "Add Quick Note", "tools"), handle_note_add),
        (ActionSpec("note_list", "List Quick Notes", "tools"), handle_note_list),
        (ActionSpec("shortcut_launch", "Launch Shortcut", "tools"), handle_shortcut_launch),
        (
            ActionSpec(
                "shortcut_remove",
                "Remove Folder Shortcut",
                "tools",
                requires_confirm=True,
                confirm_title="Remove Folder Shortcut",
                confirm_body="The selected folder shortcut will be removed from Quick Tools.",
            ),
            handle_shortcut_remove,
        ),
        (ActionSpec("power_list", "List Power Plans", "system"), handle_power_list),
        (
            ActionSpec(
                "power_set",
                "Switch Power Plan",
                "system",
                requires_confirm=True,
                confirm_title="Power Plan Change",
                confirm_body_fn=confirm_power_set,
            ),
            handle_power_set,
        ),
        (
            ActionSpec(
                "power_timeouts_set",
                "Update Screen & Sleep Timeouts",
                "system",
                requires_confirm=True,
                confirm_title="Screen & Sleep Timeouts",
                confirm_body_fn=confirm_power_timeouts,
            ),
            handle_power_timeouts_set,
        ),
        (ActionSpec("explorer_status", "Read Explorer Visibility", "system"), handle_explorer_status),
        (
            ActionSpec(
                "toggle_hidden_files",
                "Toggle Hidden Files",
                "system",
                requires_confirm=True,
                confirm_title="Hidden Files Visibility",
                confirm_body_fn=confirm_toggle_hidden,
            ),
            handle_toggle_hidden,
        ),
        (
            ActionSpec(
                "toggle_file_extensions",
                "Toggle File Extensions",
                "system",
                requires_confirm=True,
                confirm_title="File Extensions Visibility",
                confirm_body_fn=confirm_toggle_ext,
            ),
            handle_toggle_extensions,
        ),
        (
            ActionSpec(
                "flush_dns",
                "Flush DNS Cache",
                "system",
                requires_confirm=True,
                confirm_title="Flush DNS Cache",
                confirm_body="The Windows DNS resolver cache will be cleared (active connections stay open, new lookups will re-query).",
            ),
            handle_flush_dns,
        ),
        (
            ActionSpec("sleep_prevent_on", "Prevent Sleep (Temp)", "system"),
            lambda _p: handle_sleep_prevent(True),
        ),
        (
            ActionSpec("sleep_prevent_off", "Restore Sleep Timer", "system"),
            lambda _p: handle_sleep_prevent(False),
        ),
        (ActionSpec("open_tool", "Open System Tool", "system"), handle_open_tool),
        (ActionSpec("recent_logs", "Recent Activity Log", "tools"), handle_recent_logs),
        (ActionSpec("health_scan", "Device Health Scan", "health"), handle_health_scan),
        (
            ActionSpec(
                "clean_temp",
                "Clean Temp Files",
                "health",
                requires_confirm=True,
                confirm_title="Clean Temp Files",
                confirm_body="Unlocked temporary files in your user %TEMP% folder will be permanently deleted.",
            ),
            handle_clean_temp,
        ),
        (
            ActionSpec(
                "empty_recycle_bin",
                "Empty Recycle Bin",
                "health",
                requires_confirm=True,
                confirm_title="Empty Recycle Bin",
                confirm_body="All items currently in the Windows Recycle Bin will be permanently deleted.",
            ),
            handle_empty_recycle_bin,
        ),
        (ActionSpec("ram_consumers", "Top RAM Consumers", "health"), handle_ram_consumers),
        (
            ActionSpec(
                "full_shutdown",
                "Full Shutdown (Reset Uptime)",
                "health",
                requires_confirm=True,
                confirm_title="Full Shutdown",
                confirm_body="Save all open work. Windows will perform a full shutdown in 5 seconds (bypasses Fast Startup and resets System Up Time).",
            ),
            handle_full_shutdown,
        ),
        (
            ActionSpec(
                "toggle_fast_startup",
                "Toggle Fast Startup",
                "health",
                requires_confirm=True,
                confirm_title="Windows Fast Startup",
                confirm_body_fn=confirm_fast_startup,
            ),
            handle_toggle_fast_startup,
        ),
        (ActionSpec("power_timer_shutdown", "Schedule Shutdown Timer", "tools"), handle_power_timer_shutdown),
        (
            ActionSpec("power_timer_cancel_shutdown", "Cancel Shutdown Timer", "tools"),
            handle_power_timer_cancel_shutdown,
        ),
        (ActionSpec("power_timer_sleep", "Sleep Timer Trigger", "tools"), handle_power_timer_sleep),
        (ActionSpec("profile_run", "Activate Quick Mode", "tools"), handle_profile_run),
        (
            ActionSpec(
                "process_kill",
                "End Process",
                "health",
                requires_confirm=True,
                confirm_title="End Process",
                confirm_body_fn=confirm_process_kill,
            ),
            handle_process_kill,
        ),
        (ActionSpec("disk_scan", "Scan Largest Files", "health"), handle_disk_scan),
        (
            ActionSpec(
                "file_delete",
                "Delete Large File",
                "health",
                requires_confirm=True,
                confirm_title="Delete File",
                confirm_body_fn=confirm_file_delete,
            ),
            handle_file_delete,
        ),
        (
            ActionSpec(
                "app_update_apply",
                "Update Reistant",
                "system",
                requires_confirm=True,
                confirm_title="Update Reistant",
                confirm_body_fn=confirm_app_update,
            ),
            handle_app_update_apply,
        ),
    ]

    for spec, handler in registrations:
        dispatcher.register_action(spec, handler)

    return notes_store, shortcuts_store
