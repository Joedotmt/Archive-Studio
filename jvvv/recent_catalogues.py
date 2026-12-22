"""The short, local history shown on the Archive Studio start screen."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QModelIndex, QObject, QSize, Qt, Signal
from PySide6.QtGui import QContextMenuEvent, QFont, QFontMetrics, QKeyEvent, QMouseEvent, QPainter
from PySide6.QtWidgets import (
    QFrame, QListWidget, QListWidgetItem, QMenu, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
)


class _CatalogueRow(QStyledItemDelegate):
    """Keep the name readable and elide the middle of long folder paths."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        name = opt.text
        opt.text = ""
        opt.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        pad = opt.fontMetrics.height()
        line = opt.rect.adjusted(pad, 0, -pad, 0)
        name_font = QFont(opt.font)
        name_font.setBold(True)
        name_metrics = QFontMetrics(name_font)
        name_width = min(name_metrics.horizontalAdvance(name) + 2, line.width() // 2)
        folder = line.adjusted(name_width + pad, 0, 0, 0)
        line.setWidth(name_width)
        selected = opt.state & QStyle.StateFlag.State_Selected
        painter.save()
        painter.setFont(name_font)
        painter.setPen(opt.palette.highlightedText().color() if selected else opt.palette.text().color())
        painter.drawText(line, Qt.AlignmentFlag.AlignVCenter,
                         name_metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, name_width))
        painter.setFont(opt.font)
        if not selected:
            painter.setOpacity(0.75)
        parent = str(Path(index.data(Qt.ItemDataRole.UserRole)).parent)
        painter.drawText(folder, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                         opt.fontMetrics.elidedText(parent, Qt.TextElideMode.ElideMiddle, folder.width()))
        painter.restore()


class RecentCatalogueList(QListWidget):
    open_requested = Signal(str)
    remove_requested = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("recentCatalogues")
        self.setAccessibleName("Recent catalogues")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setItemDelegate(_CatalogueRow(self))
        self.itemDoubleClicked.connect(self._open)

    def set_paths(self, paths: list[str]) -> None:
        self.clear()
        for path in paths:
            item = QListWidgetItem(Path(path).name)
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, path)
            item.setToolTip(path)
            self.addItem(item)
        self.setVisible(bool(paths))
        self.fit_rows()

    def fit_rows(self) -> None:
        # Show the entire bounded history. Only the surrounding page needs to scroll.
        height = 2 * self.fontMetrics().height() + 2
        for row in range(self.count()):
            self.item(row).setSizeHint(QSize(0, height))
        self.setFixedHeight(height * self.count() + self.frameWidth() * 2)

    def _open(self, item: QListWidgetItem) -> None:
        self.open_requested.emit(item.data(Qt.ItemDataRole.UserRole))

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.MouseButtonPress and self.isVisible() and watched is not self.viewport():
            self.setCurrentRow(-1)
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        # Qt normally selects on press, before delivering the context menu event.
        if event.button() == Qt.MouseButton.RightButton:
            self.clearSelection()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentItem() is not None:
            self._open(self.currentItem())
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        keyboard = event.reason() == QContextMenuEvent.Reason.Keyboard
        item = self.currentItem() if keyboard else self.itemAt(event.pos())
        if item is None:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        pos = self.visualItemRect(item).center() if keyboard else event.pos()
        menu = QMenu()
        menu.setObjectName("recentCatalogueMenu")
        remove = menu.addAction("Remove from List")
        choice = menu.exec(self.viewport().mapToGlobal(pos))
        if not keyboard:
            self.setCurrentRow(-1)
        if choice == remove:
            self.remove_requested.emit(path)
