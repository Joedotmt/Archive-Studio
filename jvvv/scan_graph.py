"""Live scan throughput chart for the operations queue."""
from __future__ import annotations

from math import floor, log10

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPalette, QPen, QTransform
from PySide6.QtWidgets import QLabel, QWidget

from .scanner import ScanReadHistory
from .utils import format_size


class ScanReadDisplay(QObject):
    """One animation per running scan, shared by its graph and progress labels."""

    frame = Signal()

    def __init__(self, history: ScanReadHistory, parent=None):
        super().__init__(parent)
        self.history = history
        self.tick = -1
        self._target_scale = 1000
        self.advance()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.advance)
        self.timer.start(16)

    def advance(self):
        # Present one completed interval behind the reader so both endpoints are known.
        position = self.history.position()
        tick = int(position)
        if tick != self.tick:
            self._start_bytes, self._target_bytes, self.rates = self.history.display_window(tick)
            self._start_scale = self._target_scale
            peak = max(1000, max(self.rates))
            decade = 10 ** floor(log10(peak))
            self._target_scale = next(step * decade for step in (1, 2, 5, 10) if step * decade >= peak)
            if self.tick != tick - 1:
                self._start_scale = self._target_scale
            self.tick = tick
        self.fraction = position - tick if tick else 0.0
        start_rate = self.rates[-2] if tick else 0
        self.rate = round(start_rate + (self.rates[-1] - start_rate) * self.fraction)
        self.bytes_read = self._start_bytes + round((self._target_bytes - self._start_bytes) * self.fraction)
        self.ceiling = self._start_scale + (self._target_scale - self._start_scale) * self.fraction
        self.frame.emit()


class ScanProgressLabel(QLabel):
    """Keep the live number in a hashing message in sync with its scan."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.display = None
        self.setTextFormat(Qt.TextFormat.PlainText)

    def set_progress(self, message, display, prefix=""):
        # Split only the scanner's leading fields. Paths and drive titles are user text.
        phase, _, remaining = message.partition(" · ")
        count, marker, path = remaining.partition(" bytes read · ")
        if display is None or not phase.startswith("Hashing ") or not marker or not count.replace(",", "").isdigit():
            self.setText(prefix + message)
            return
        self._prefix = f"{prefix}{phase} · "
        self._suffix = marker + path
        if self.display is not display:
            self._unbind()
            self.display = display
            display.frame.connect(self._draw)
        self._draw()

    def _draw(self):
        super().setText(f"{self._prefix}{self.display.bytes_read:,}{self._suffix}")

    def _unbind(self):
        if self.display is not None:
            self.display.frame.disconnect(self._draw)
            self.display = None

    def setText(self, text):
        self._unbind()
        super().setText(text)

    def clear(self):
        self._unbind()
        super().clear()


class ScanReadGraph(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.display: ScanReadDisplay | None = None
        self._cached_rates = None
        self._history_trace = QPainterPath()
        self.setMinimumHeight(110)
        self.setAccessibleName("Scan read speed over the last 60 seconds")
        self.setToolTip("File content read for hashing, averaged over the last second.")

    def sizeHint(self):
        return QSize(800, 275)

    def paintEvent(self, event):
        painter = QPainter(self)
        palette = self.palette()
        background = palette.color(QPalette.ColorRole.Base)
        ink = palette.color(QPalette.ColorRole.WindowText)
        accent = QColor("#78c783" if background.lightness() < 128 else "#32813e")
        grid = QColor(accent)
        grid.setAlpha(63)
        line_height = self.fontMetrics().height() + 4
        plot = QRectF(self.rect()).adjusted(1, line_height, -1, -line_height)

        display = self.display
        ceiling = display.ceiling if display is not None else 1000
        painter.fillRect(plot, background)
        painter.setPen(grid)
        for column in range(1, 12):
            x = plot.left() + plot.width() * column / 12
            painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
        for row in range(1, 6):
            y = plot.top() + plot.height() * row / 6
            painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))

        painter.setPen(accent)
        painter.drawRect(plot)
        if display is not None and display.tick:
            rates = display.rates
            first = 2 - len(rates)
            if self._cached_rates is not rates:
                self._cached_rates = rates
                self._history_trace = QPainterPath(QPointF(first, -rates[0]))
                for x, rate in enumerate(rates[1:-1], start=first + 1):
                    self._history_trace.lineTo(x, -rate)
            dx = plot.width() / (ScanReadHistory.seconds * ScanReadHistory.ticks_per_second)
            transform = QTransform()
            transform.translate(plot.right() - display.fraction * dx, plot.bottom())
            transform.scale(dx, plot.height() / ceiling)
            trace = transform.map(self._history_trace)
            trace.lineTo(plot.right(), plot.bottom() - display.rate * plot.height() / ceiling)
            fill = QPainterPath(trace)
            fill.lineTo(plot.right(), plot.bottom())
            fill.lineTo(transform.map(QPointF(first, 0)))
            fill.closeSubpath()
            tint = QColor(accent)
            tint.setAlpha(45)
            painter.save()
            painter.setClipRect(plot)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.fillPath(fill, tint)
            painter.setPen(QPen(accent, 2))
            painter.drawPath(trace)
            painter.restore()

        painter.setPen(ink)
        top = QRectF(1, 0, plot.width(), line_height)
        bottom = QRectF(1, plot.bottom(), plot.width(), line_height)
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        painter.drawText(top, left, "Read throughput")
        painter.drawText(top, right, f"{format_size(ceiling)}/s")
        painter.drawText(bottom, left, "60 seconds ago")
        painter.drawText(bottom, right, "Now")
