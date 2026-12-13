"""Lightweight 8-unit live hardware/system performance monitor page."""

from collections import deque
import subprocess
import time

import psutil
from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.identity import format_rei_response
from core.models import Emotion
from core.tools import AppSettingsStore
from platform_layer.base import SystemBackend
from ui.theme import (
    ACCENT_ORANGE,
    BG_DARK,
    BG_PANEL,
    BORDER_SUBTLE,
    EMOTION_COLORS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    make_button,
)


def _format_uptime(seconds: float) -> str:
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    if days > 0:
        return f"{days}d {hours:02d}:{mins:02d}:{secs:02d}"
    return f"{hours:02d}:{mins:02d}:{secs:02d}"


class _GpuProbeSignals(QObject):
    ready = Signal(object)


class _GpuProbeWorker(QRunnable):
    """Queries nvidia-smi off the UI thread without spawning a console window."""

    def __init__(self) -> None:
        super().__init__()
        self.signals = _GpuProbeSignals()

    def run(self) -> None:
        try:
            proc = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=2.0,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                self._emit_safe(None)
                return
            parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
            if len(parts) < 5:
                self._emit_safe(None)
                return
            self._emit_safe(
                {
                    "name": parts[0],
                    "util": float(parts[1]),
                    "vram_used": float(parts[2]),
                    "vram_total": max(1.0, float(parts[3])),
                    "temp": float(parts[4]),
                }
            )
        except (OSError, ValueError, subprocess.TimeoutExpired):
            self._emit_safe(None)

    def _emit_safe(self, payload: object) -> None:
        try:
            self.signals.ready.emit(payload)
        except RuntimeError:
            pass


class LiveChartCard(QFrame):
    """Single live-updating metric card with a 60-sample QPainter area chart."""

    clicked = Signal(str)

    def __init__(
        self,
        unit_id: str,
        title: str,
        accent_hex: str,
        *,
        max_value: float = 100.0,
        auto_scale: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("PerfCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(195)
        self._unit_id = unit_id
        self._accent = QColor(accent_hex)
        self._max_value = max_value
        self._auto_scale = auto_scale
        self._samples: deque[float] = deque([0.0] * 60, maxlen=60)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)

        header = QHBoxLayout()
        self._title_lbl = QLabel(title, self)
        self._title_lbl.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px; font-weight: 700;")
        self._value_lbl = QLabel("--", self)
        self._value_lbl.setStyleSheet(f"color: {accent_hex}; font-size: 18px; font-weight: 700;")
        header.addWidget(self._title_lbl)
        header.addStretch(1)
        header.addWidget(self._value_lbl)

        self._sub_lbl = QLabel("", self)
        self._sub_lbl.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 12px;")

        self._extra_lbl = QLabel("", self)
        self._extra_lbl.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")

        self._canvas = _SparklineCanvas(self._samples, self._accent, self)

        layout.addLayout(header)
        layout.addWidget(self._sub_lbl)
        layout.addWidget(self._extra_lbl)
        layout.addWidget(self._canvas, 1)

    def push_sample(self, value: float, display_text: str, sub_text: str, extra_text: str = "") -> None:
        self._samples.append(max(0.0, value))
        self._value_lbl.setText(display_text)
        self._sub_lbl.setText(sub_text)
        self._extra_lbl.setText(extra_text)
        if self._auto_scale:
            peak = max(self._samples) if self._samples else 1.0
            scale = max(1.0, peak * 1.25)
        else:
            scale = self._max_value
        self._canvas.set_scale(scale)
        self._canvas.update()

    def stats(self) -> tuple[float, float]:
        if not self._samples:
            return 0.0, 0.0
        return max(self._samples), sum(self._samples) / len(self._samples)

    def current_summary(self) -> tuple[float, str, str, str]:
        latest = self._samples[-1] if self._samples else 0.0
        return latest, self._value_lbl.text(), self._sub_lbl.text(), self._extra_lbl.text()

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._unit_id)
            event.accept()
        else:
            super().mousePressEvent(event)


class _SparklineCanvas(QWidget):
    """Pure QPainter area-line canvas for 60 samples."""

    def __init__(self, samples: deque[float], accent: QColor, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._samples = samples
        self._accent = accent
        self._scale = 100.0
        self.setMinimumHeight(88)

    def set_scale(self, scale: float) -> None:
        self._scale = max(1.0, scale)

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(self.rect()).adjusted(2, 4, -2, -4)
        if rect.width() <= 4 or rect.height() <= 4:
            return

        grid_pen = QPen(QColor(BORDER_SUBTLE), 1, Qt.PenStyle.DotLine)
        painter.setPen(grid_pen)
        for frac in (0.25, 0.5, 0.75):
            y = rect.top() + rect.height() * frac
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))

        n = len(self._samples)
        if n < 2:
            return

        step_x = rect.width() / (n - 1)
        points: list[QPointF] = []
        for idx, val in enumerate(self._samples):
            clamped = min(val, self._scale) / self._scale
            x = rect.left() + idx * step_x
            y = rect.bottom() - clamped * rect.height()
            points.append(QPointF(x, y))

        line_path = QPainterPath(points[0])
        for pt in points[1:]:
            line_path.lineTo(pt)

        fill_path = QPainterPath(line_path)
        fill_path.lineTo(QPointF(points[-1].x(), rect.bottom()))
        fill_path.lineTo(QPointF(points[0].x(), rect.bottom()))
        fill_path.closeSubpath()

        fill_color = QColor(self._accent)
        fill_color.setAlpha(45)
        painter.fillPath(fill_path, fill_color)

        painter.setPen(QPen(self._accent, 2))
        painter.drawPath(line_path)


class PerformanceMonitorPage(QWidget):
    """Scrollable 8-unit live performance dashboard with Device Health actions below."""

    unit_feedback = Signal(object)
    action_requested = Signal(str, object)

    def __init__(
        self,
        backend: SystemBackend | None = None,
        settings: AppSettingsStore | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._backend = backend
        self._settings = settings or AppSettingsStore()
        self._timer = QTimer(self)
        self._timer.setInterval(self._settings.get_perf_interval_sec() * 1000)
        self._timer.timeout.connect(self._sample)

        self._tick_count = 0
        self._gpu_busy = False
        self._gpu_data: dict | None = None
        self._prev_disk = psutil.disk_io_counters()
        self._prev_net = psutil.net_io_counters()
        self._prev_cpu_stats = psutil.cpu_stats()
        self._prev_ts = time.monotonic()
        self._boot_ts = psutil.boot_time()
        self._logical_cores = psutil.cpu_count(logical=True) or 1
        psutil.cpu_percent(interval=None)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)

        hdr_row = QHBoxLayout()
        hdr_row.setSpacing(8)
        header = QLabel("Performance Monitor (8 Units - Live 60s)", self)
        header.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 16px; font-weight: 700;")

        interval_lbl = QLabel("Refresh:", self)
        interval_lbl.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        self._interval_combo = QComboBox(self)
        for sec in (1, 2, 5):
            self._interval_combo.addItem(f"{sec}s", sec)
        idx = self._interval_combo.findData(self._settings.get_perf_interval_sec())
        self._interval_combo.setCurrentIndex(max(0, idx))
        self._interval_combo.currentIndexChanged.connect(self._on_interval_changed)

        hdr_row.addWidget(header)
        hdr_row.addStretch(1)
        hdr_row.addWidget(interval_lbl)
        hdr_row.addWidget(self._interval_combo)

        self._telemetry_lbl = QLabel("System Up Time: -- | Active Processes: --", self)
        self._telemetry_lbl.setTextFormat(Qt.TextFormat.RichText)
        self._telemetry_lbl.setWordWrap(True)
        self._telemetry_lbl.setToolTip(
            "System Up Time: Time since last full Windows restart (Fast Startup preserves uptime).\n"
            "Active Processes: Total running apps and Windows background processes."
        )
        self._telemetry_lbl.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 12px;")
        layout.addLayout(hdr_row)
        layout.addWidget(self._telemetry_lbl)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet(f"QScrollArea {{ background: {BG_DARK}; border: none; }}")

        self._grid_host = QWidget(scroll)
        self._grid_host.setStyleSheet(f"background: {BG_DARK};")
        host_lay = QVBoxLayout(self._grid_host)
        host_lay.setContentsMargins(0, 0, 6, 6)
        host_lay.setSpacing(14)

        self._grid = QGridLayout()
        self._grid.setSpacing(10)

        self._cpu_card = LiveChartCard("cpu", "CPU USAGE", ACCENT_ORANGE, parent=self._grid_host)
        self._ram_card = LiveChartCard("ram", "MEMORY (RAM)", "#34D399", parent=self._grid_host)
        self._gpu_card = LiveChartCard("gpu", "GPU CORE", "#A78BFA", parent=self._grid_host)
        self._vram_card = LiveChartCard("vram", "GPU VRAM", "#EC4899", parent=self._grid_host)
        self._disk_card = LiveChartCard("disk", "DISK I/O", "#60A5FA", auto_scale=True, parent=self._grid_host)
        self._net_card = LiveChartCard("net", "NETWORK I/O", "#F59E0B", auto_scale=True, parent=self._grid_host)
        self._swap_card = LiveChartCard("swap", "SWAP / PAGEFILE", "#2DD4BF", parent=self._grid_host)
        self._kernel_card = LiveChartCard("kernel", "KERNEL ACTIVITY", "#9AA4B8", auto_scale=True, parent=self._grid_host)

        self._cards_by_id = {
            "cpu": self._cpu_card,
            "ram": self._ram_card,
            "gpu": self._gpu_card,
            "vram": self._vram_card,
            "disk": self._disk_card,
            "net": self._net_card,
            "swap": self._swap_card,
            "kernel": self._kernel_card,
        }
        for card in self._cards_by_id.values():
            card.clicked.connect(self._on_unit_clicked)

        host_lay.addLayout(self._grid)

        health_hdr = QLabel("Device Health & Optimization", self._grid_host)
        health_hdr.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 15px; font-weight: 700;")
        host_lay.addWidget(health_hdr)

        self._health_grid = QGridLayout()
        self._health_grid.setSpacing(10)
        self._health_cards = self._build_health_cards(self._grid_host)
        host_lay.addLayout(self._health_grid)

        self._two_col: bool | None = None
        self.set_two_columns(True)

        scroll.setWidget(self._grid_host)
        layout.addWidget(scroll, 1)

        self.setStyleSheet(
            f"""
            QFrame#PerfCard {{
                background-color: {BG_PANEL};
                border: 1px solid {BORDER_SUBTLE};
                border-radius: 10px;
            }}
            QFrame#PerfCard:hover {{
                border-color: {ACCENT_ORANGE};
            }}
            QFrame#PerfCard QLabel {{
                background: transparent;
                border: none;
            }}
            """
        )

    def _on_interval_changed(self, _index: int) -> None:
        sec = int(self._interval_combo.currentData() or 1)
        self._settings.set_perf_interval_sec(sec)
        self._timer.setInterval(sec * 1000)

    def set_monitoring_active(self, active: bool) -> None:
        if active:
            self.refresh_fast_startup_badge()
            if not self._timer.isActive():
                self._prev_disk = psutil.disk_io_counters()
                self._prev_net = psutil.net_io_counters()
                self._prev_cpu_stats = psutil.cpu_stats()
                self._prev_ts = time.monotonic()
                self._tick_count = 0
                self._sample()
                self._timer.start()
        else:
            self._timer.stop()

    def is_monitoring_active(self) -> bool:
        return self._timer.isActive()

    def set_two_columns(self, two_col: bool) -> None:
        if self._two_col is two_col:
            return
        self._two_col = two_col
        while self._grid.count():
            self._grid.takeAt(0)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, 1 if two_col else 0)
        for idx, card in enumerate(self._cards_by_id.values()):
            if two_col:
                self._grid.addWidget(card, idx // 2, idx % 2)
            else:
                self._grid.addWidget(card, idx, 0)
        self._grid.activate()

        while self._health_grid.count():
            self._health_grid.takeAt(0)
        self._health_grid.setColumnStretch(0, 1)
        self._health_grid.setColumnStretch(1, 1 if two_col else 0)
        clean_box, diag_box, maint_box = self._health_cards
        if two_col:
            self._health_grid.addWidget(clean_box, 0, 0, 2, 1)
            self._health_grid.addWidget(diag_box, 0, 1)
            self._health_grid.addWidget(maint_box, 1, 1)
        else:
            self._health_grid.addWidget(clean_box, 0, 0)
            self._health_grid.addWidget(diag_box, 1, 0)
            self._health_grid.addWidget(maint_box, 2, 0)
        self._health_grid.activate()

    def _make_btn(self, text: str, action_id: str, payload: dict | None = None, *, primary: bool = False) -> QPushButton:
        return make_button(
            self,
            text,
            lambda aid=action_id, pl=payload: self.action_requested.emit(aid, pl),
            primary=primary,
        )

    def _build_health_cards(self, parent: QWidget) -> tuple[QGroupBox, QGroupBox, QGroupBox]:
        clean_box = QGroupBox("Cleanup && Maintenance", parent)
        clean_lay = QVBoxLayout(clean_box)
        clean_lay.setSpacing(10)
        clean_lay.addWidget(self._make_btn("Clean Temp Files (Confirm)", "clean_temp"))
        clean_lay.addWidget(self._make_btn("Empty Recycle Bin (Confirm)", "empty_recycle_bin"))
        clean_lay.addWidget(self._make_btn("Flush DNS Cache (Confirm)", "flush_dns"))

        fs_row = QHBoxLayout()
        fs_row.addWidget(self._make_btn("Toggle Fast Startup (Confirm)", "toggle_fast_startup"))
        self._fast_startup_badge = QLabel("[--]", clean_box)
        fs_row.addWidget(self._fast_startup_badge)
        fs_row.addStretch(1)
        clean_lay.addLayout(fs_row)
        self.refresh_fast_startup_badge()

        clean_lay.addWidget(self._make_btn("Full Shutdown (Reset Uptime)", "full_shutdown"))
        clean_lay.addStretch(1)

        diag_box = QGroupBox("System Diagnostics", parent)
        diag_lay = QVBoxLayout(diag_box)
        diag_lay.setSpacing(8)
        diag_lay.addWidget(self._make_btn("Run Health Scan", "health_scan", primary=True))
        diag_lay.addWidget(self._make_btn("Check Component Drivers", "driver_check"))
        diag_lay.addWidget(self._make_btn("Top RAM Consumers", "ram_consumers"))
        diag_lay.addStretch(1)

        maint_box = QGroupBox("Windows Maintenance Tools", parent)
        maint_lay = QVBoxLayout(maint_box)
        maint_lay.setSpacing(8)
        maint_lay.addWidget(self._make_btn("Startup Apps", "open_tool", {"tool_id": "startupapps"}))
        maint_lay.addWidget(self._make_btn("Disk Cleanup", "open_tool", {"tool_id": "cleanmgr"}))
        maint_lay.addStretch(1)
        return clean_box, diag_box, maint_box

    def refresh_fast_startup_badge(self) -> None:
        if self._backend is None or not hasattr(self, "_fast_startup_badge"):
            return
        state = self._backend.get_fast_startup_enabled()
        if state is True:
            self._fast_startup_badge.setText("[ON]")
            color = EMOTION_COLORS[Emotion.HAPPY]
        elif state is False:
            self._fast_startup_badge.setText("[OFF]")
            color = TEXT_MUTED
        else:
            self._fast_startup_badge.setText("[N/A]")
            color = TEXT_MUTED
        self._fast_startup_badge.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 700;")

    def minimum_content_width(self) -> int:
        return self._grid_host.minimumSizeHint().width() + 44

    def _trigger_gpu_probe(self) -> None:
        if self._gpu_busy:
            return
        self._gpu_busy = True
        worker = _GpuProbeWorker()
        worker.signals.ready.connect(self._on_gpu_ready)
        QThreadPool.globalInstance().start(worker)

    def _on_gpu_ready(self, data: object) -> None:
        self._gpu_busy = False
        self._gpu_data = data if isinstance(data, dict) else None

    def _sample(self) -> None:
        now = time.monotonic()
        dt = max(0.2, now - self._prev_ts)
        self._prev_ts = now
        self._tick_count += 1

        uptime_str = _format_uptime(time.time() - self._boot_ts)
        proc_cnt = len(psutil.pids())
        self._telemetry_lbl.setText(
            f'<span style="color:{TEXT_MUTED};">System Up Time:</span> '
            f'<b style="color:{TEXT_PRIMARY};">{uptime_str}</b> '
            f'<span style="color:{BORDER_SUBTLE};">|</span> '
            f'<span style="color:{TEXT_MUTED};">Active Processes:</span> '
            f'<b style="color:{TEXT_PRIMARY};">{proc_cnt}</b>'
        )

        # 1. CPU
        cpu_pct = psutil.cpu_percent(interval=None)
        freq = psutil.cpu_freq()
        freq_txt = f"{freq.current / 1000:.2f} GHz" if freq else "N/A"
        cpu_peak, cpu_avg = self._cpu_card.stats()
        self._cpu_card.push_sample(
            cpu_pct,
            f"{cpu_pct:.1f}%",
            f"{self._logical_cores} cores | {freq_txt}",
            f"Peak: {max(cpu_peak, cpu_pct):.1f}% | 60s Avg: {cpu_avg:.1f}%",
        )

        # 2. RAM
        mem = psutil.virtual_memory()
        used_gb = mem.used / (1024**3)
        avail_gb = mem.available / (1024**3)
        total_gb = mem.total / (1024**3)
        self._ram_card.push_sample(
            mem.percent,
            f"{mem.percent:.1f}%",
            f"{used_gb:.2f} / {total_gb:.2f} GB used",
            f"Available: {avail_gb:.2f} GB",
        )

        # 3 & 4. GPU Core + VRAM (non-blocking probe every 2s)
        if self._tick_count == 1 or self._tick_count % 2 == 0:
            self._trigger_gpu_probe()
        if self._gpu_data:
            g = self._gpu_data
            vram_pct = (g["vram_used"] / g["vram_total"]) * 100.0
            self._gpu_card.push_sample(
                g["util"],
                f"{g['util']:.0f}%",
                g["name"],
                f"Temperature: {g['temp']:.1f} C",
            )
            self._vram_card.push_sample(
                vram_pct,
                f"{vram_pct:.1f}%",
                f"{g['vram_used']:.0f} / {g['vram_total']:.0f} MB",
                "Dedicated GPU Memory",
            )
        else:
            self._gpu_card.push_sample(0.0, "--", "Probing GPU...", "Requires NVIDIA driver / nvidia-smi")
            self._vram_card.push_sample(0.0, "--", "Probing VRAM...", "")

        # 5. Disk I/O
        disk_now = psutil.disk_io_counters()
        if disk_now and self._prev_disk:
            r_mb = max(0.0, (disk_now.read_bytes - self._prev_disk.read_bytes) / (1024**2) / dt)
            w_mb = max(0.0, (disk_now.write_bytes - self._prev_disk.write_bytes) / (1024**2) / dt)
            self._prev_disk = disk_now
        else:
            r_mb = w_mb = 0.0
        total_disk = r_mb + w_mb
        try:
            du = psutil.disk_usage("C:\\")
            disk_extra = f"C:\\ {du.percent:.0f}% used ({du.free / (1024**3):.1f} GB free)"
        except OSError:
            disk_extra = ""
        self._disk_card.push_sample(
            total_disk,
            f"{total_disk:.2f} MB/s",
            f"Read: {r_mb:.2f} MB/s | Write: {w_mb:.2f} MB/s",
            disk_extra,
        )

        # 6. Network I/O
        net_now = psutil.net_io_counters()
        if net_now and self._prev_net:
            dl_kb = max(0.0, (net_now.bytes_recv - self._prev_net.bytes_recv) / 1024 / dt)
            ul_kb = max(0.0, (net_now.bytes_sent - self._prev_net.bytes_sent) / 1024 / dt)
            self._prev_net = net_now
        else:
            dl_kb = ul_kb = 0.0
        total_net = dl_kb + ul_kb
        net_extra = (
            f"Total Rx: {net_now.bytes_recv / (1024**2):.0f} MB | Tx: {net_now.bytes_sent / (1024**2):.0f} MB"
            if net_now
            else ""
        )
        self._net_card.push_sample(
            total_net,
            f"{total_net:.1f} KB/s",
            f"Down: {dl_kb:.1f} KB/s | Up: {ul_kb:.1f} KB/s",
            net_extra,
        )

        # 7. Swap / Pagefile
        swap = psutil.swap_memory()
        self._swap_card.push_sample(
            swap.percent,
            f"{swap.percent:.1f}%",
            f"{swap.used / (1024**3):.2f} / {swap.total / (1024**3):.2f} GB used",
            f"Free: {swap.free / (1024**3):.2f} GB",
        )

        # 8. Kernel Activity (Context Switches & Interrupts)
        cpu_stats = psutil.cpu_stats()
        ctx_rate = max(0, int((cpu_stats.ctx_switches - self._prev_cpu_stats.ctx_switches) / dt))
        intr_rate = max(0, int((cpu_stats.interrupts - self._prev_cpu_stats.interrupts) / dt))
        self._prev_cpu_stats = cpu_stats
        self._kernel_card.push_sample(
            float(ctx_rate),
            f"{ctx_rate}/s",
            f"Context Switches: {ctx_rate}/s",
            f"Interrupts: {intr_rate}/s | Syscalls: {cpu_stats.syscalls}",
        )

    def _on_unit_clicked(self, unit_id: str) -> None:
        card = self._cards_by_id.get(unit_id)
        if card is None:
            return
        val, disp, sub, extra = card.current_summary()

        titles = {
            "cpu": "CPU Analysis",
            "ram": "Memory Analysis",
            "gpu": "GPU Core Analysis",
            "vram": "GPU VRAM Analysis",
            "disk": "Disk I/O Analysis",
            "net": "Network I/O Analysis",
            "swap": "Swap / Pagefile Analysis",
            "kernel": "Kernel Activity Analysis",
        }
        if unit_id == "cpu":
            high = val >= 80.0
            note = "Processor load is elevated; cooling fan output may increase." if high else "Processor load is within normal operating margins."
        elif unit_id == "ram":
            high = val >= 85.0
            note = "Physical memory is heavily utilized; paging to disk may occur." if high else "Memory headroom is sufficient for current tasks."
        elif unit_id in ("gpu", "vram"):
            high = val >= 85.0
            note = "Graphics subsystem is under heavy workload." if high else "Graphics subsystem is operating within normal bounds."
        elif unit_id == "disk":
            high = val >= 100.0
            note = "Sustained disk throughput detected." if high else "Storage I/O activity is nominal."
        elif unit_id == "net":
            high = False
            note = "Network interface is actively transferring packets." if val > 10.0 else "Network traffic is currently light."
        elif unit_id == "swap":
            high = val >= 75.0
            note = "High pagefile usage detected; RAM pressure may be present." if high else "Pagefile allocation is stable."
        else:
            high = False
            note = "Kernel scheduler and hardware interrupts are running normally."

        emotion = Emotion.WARNING if high else Emotion.HAPPY
        detail = f"{disp} ({sub}). {extra}. {note}".replace(".. ", ". ").strip()
        self.unit_feedback.emit(format_rei_response(f"perf_{unit_id}", emotion, titles[unit_id], detail))
