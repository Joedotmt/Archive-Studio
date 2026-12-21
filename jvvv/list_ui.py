"""Shared interaction and presentation for catalogue lists."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, Qt
from PySide6.QtGui import QIcon, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QGridLayout, QGroupBox, QLabel, QLineEdit, QSizePolicy,
    QSplitter, QTableView, QTableWidget, QTableWidgetItem,
    QTreeWidget, QVBoxLayout, QWidget,
)


class _ListInteraction:
    def _configure_list(self, selection_mode: QAbstractItemView.SelectionMode) -> None:
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(selection_mode)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

    def updateGeometries(self) -> None:
        super().updateGeometries()
        if self.model() is not None and self.model().rowCount():
            scroll_bar = self.verticalScrollBar()
            scroll_bar.setMaximum(scroll_bar.maximum() + self.viewport().height() // 2)

    def wheelEvent(self, event: QWheelEvent) -> None:
        horizontal = self.horizontalScrollBar()
        if (
            event.modifiers() in (Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.AltModifier)
            and event.angleDelta().y()
            and not event.angleDelta().x()
            and horizontal.maximum() > horizontal.minimum()
        ):
            # Let Qt handle wheel speed without Shift's page-at-a-time behavior.
            wheel = QWheelEvent(event)
            wheel.setModifiers(Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(horizontal, wheel)
            event.setAccepted(wheel.isAccepted())
            return
        super().wheelEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and not self.indexAt(event.position().toPoint()).isValid()
        ):
            selection = self.selectionModel()
            if selection is not None:
                # Selection-change handlers should see that there is no current row.
                selection.clearCurrentIndex()
                selection.clearSelection()
            event.accept()
            return
        super().mousePressEvent(event)


def _configure_table(table: QTableView) -> None:
    table.setShowGrid(False)
    table.verticalHeader().hide()


class ListTableView(_ListInteraction, QTableView):
    def __init__(self) -> None:
        super().__init__()
        self._configure_list(QAbstractItemView.SelectionMode.SingleSelection)
        _configure_table(self)


class OverviewPanel(QGroupBox):
    def __init__(self, title: str) -> None:
        super().__init__(title)
        self.setObjectName("detailsPanel")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.grid = QGridLayout(self)
        for column in (1, 3, 5):
            self.grid.setColumnStretch(column, 1)

    def add_field(self, title: str, row: int, column: int, *, span: int = 1,
                  wrap: bool = False, tooltip: str = "") -> QLabel:
        key = QLabel(title)
        key.setObjectName("detailKey")
        key.setToolTip(tooltip)
        value = QLabel("-")
        value.setObjectName("detailValue")
        value.setTextFormat(Qt.TextFormat.PlainText)
        value.setWordWrap(wrap)
        value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                      | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        value.setToolTip(tooltip)
        self.grid.addWidget(key, row, column)
        self.grid.addWidget(value, row, column + 1, 1, span)
        return value


class BrowserWorkspace(QSplitter):
    """The filterable list and detail panes used by both catalogue perspectives."""

    def __init__(self, table: QTableView, filter_hint: str, overview_title: str) -> None:
        super().__init__()
        self.setObjectName("workspaceSplitter")
        self.filter_edit = QLineEdit()
        self.filter_edit.setObjectName("filterField")
        self.filter_edit.setPlaceholderText(filter_hint)
        left = QWidget()
        left.setObjectName("volumePane")
        self.list_layout = QVBoxLayout(left)
        self.list_layout.addWidget(self.filter_edit)
        self.list_layout.addWidget(table, 1)
        right = QWidget()
        right.setObjectName("contentPane")
        self.content_layout = QVBoxLayout(right)
        self.overview = OverviewPanel(overview_title)
        self.content_layout.addWidget(self.overview)
        self.addWidget(left)
        self.addWidget(right)
        self.setStretchFactor(0, 1)
        self.setStretchFactor(1, 2)

    def apply_scale(self, scale: Callable[[int], int]) -> None:
        self.setHandleWidth(scale(3))
        self.overview.grid.setHorizontalSpacing(scale(12))
        self.overview.grid.setVerticalSpacing(scale(4))
        self.list_layout.setContentsMargins(scale(6), scale(6), scale(3), scale(6))
        self.content_layout.setContentsMargins(scale(3), scale(6), scale(6), scale(6))
        for layout in (self.list_layout, self.content_layout):
            layout.setSpacing(scale(5))


class ListTableWidget(_ListInteraction, QTableWidget):
    def __init__(
        self,
        headers: Sequence[str],
        *,
        selection_mode: QAbstractItemView.SelectionMode = QAbstractItemView.SelectionMode.SingleSelection,
    ) -> None:
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(headers)
        self._configure_list(selection_mode)
        _configure_table(self)
        self.horizontalHeader().setStretchLastSection(True)

    def append_text_row(
        self, values: Sequence[str], *, user_data: object = None, tooltip: str | None = None,
    ) -> None:
        row = self.rowCount()
        self.insertRow(row)
        for column, text in enumerate(values):
            item = QTableWidgetItem(text)
            if user_data is not None:
                item.setData(Qt.ItemDataRole.UserRole, user_data)
            if tooltip is not None:
                item.setToolTip(tooltip)
            self.setItem(row, column, item)


class ListTreeWidget(_ListInteraction, QTreeWidget):
    def __init__(self) -> None:
        super().__init__()
        self._configure_list(QAbstractItemView.SelectionMode.SingleSelection)
        self.setHeaderHidden(True)

    def scrollTo(
        self,
        index: QModelIndex,
        hint: QAbstractItemView.ScrollHint = QAbstractItemView.ScrollHint.EnsureVisible,
    ) -> None:
        scrollbar = self.verticalScrollBar()
        position = scrollbar.value()
        rect = self.visualRect(index)
        keep_position = (
            hint == QAbstractItemView.ScrollHint.EnsureVisible
            and rect.isValid()
            and rect.top() >= 0
            and rect.bottom() < self.viewport().height()
        )
        super().scrollTo(index, hint)
        if not keep_position:
            position = scrollbar.value()
        self._restore_scroll_space(position)

    def dataChanged(
        self, top_left: QModelIndex, bottom_right: QModelIndex, roles: Sequence[int] = (),
    ) -> None:
        position = self.verticalScrollBar().value()
        super().dataChanged(top_left, bottom_right, roles)
        self._restore_scroll_space(position)

    def _restore_scroll_space(self, position: int) -> None:
        # QTreeView can recalculate its range during navigation and after row
        # height changes without going through the shared geometry hook.
        self.updateGeometries()
        self.verticalScrollBar().setValue(position)


@dataclass(frozen=True)
class TableColumn:
    title: str
    display: Callable[[Any], Any]
    sort_key: Callable[[Any], Any] | None = None
    alignment: Qt.AlignmentFlag | None = None
    decoration: Callable[[Any], QIcon | None] | None = None
    tooltip: Callable[[Any], str | None] | None = None
    header_tooltip: str | None = None


class StandardTableModel(QAbstractTableModel):
    def __init__(self, columns: list[TableColumn], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.columns = columns
        self.items: list[Any] = []
        self.sort_column = 0
        self.sort_order = Qt.SortOrder.AscendingOrder

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # type: ignore[override]
        return 0 if parent.isValid() else len(self.items)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # type: ignore[override]
        return 0 if parent.isValid() else len(self.columns)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:  # type: ignore[override]
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.columns[section].title
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.ToolTipRole:
            return self.columns[section].header_tooltip
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:  # type: ignore[override]
        if not index.isValid():
            return None

        item = self.items[index.row()]
        column = self.columns[index.column()]

        if role == Qt.ItemDataRole.DisplayRole:
            return column.display(item)

        if role == Qt.ItemDataRole.DecorationRole and column.decoration is not None:
            return column.decoration(item)

        if role == Qt.ItemDataRole.TextAlignmentRole and column.alignment is not None:
            return column.alignment | Qt.AlignmentFlag.AlignVCenter

        if role == Qt.ItemDataRole.ToolTipRole and column.tooltip is not None:
            return column.tooltip(item)

        return self.role_value(item, role)

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:  # type: ignore[override]
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def set_items(self, items: list[Any]) -> None:
        self.beginResetModel()
        self.items = items
        self._sort_items()
        self.endResetModel()

    def append_items(self, items: list[Any]) -> None:
        if not items:
            return
        first_row = len(self.items)
        last_row = first_row + len(items) - 1
        self.beginInsertRows(QModelIndex(), first_row, last_row)
        self.items.extend(items)
        self.endInsertRows()

    def item_at(self, index: QModelIndex) -> Any | None:
        if not index.isValid() or index.row() < 0 or index.row() >= len(self.items):
            return None
        return self.items[index.row()]

    def sort(
        self,
        column: int,
        order: Qt.SortOrder = Qt.SortOrder.AscendingOrder,
    ) -> None:  # type: ignore[override]
        if not 0 <= column < len(self.columns):
            return
        self.sort_column = column
        self.sort_order = order
        self.layoutAboutToBeChanged.emit()
        self._sort_items(preserve_indexes=True)
        self.layoutChanged.emit()

    def role_value(self, item: Any, role: int) -> Any:
        return None

    def group_key(self, item: Any) -> Any:
        return 0

    def _sort_items(self, *, preserve_indexes: bool = False) -> None:
        indexes = self.persistentIndexList() if preserve_indexes else []
        reverse = self.sort_order == Qt.SortOrder.DescendingOrder
        column = self.columns[self.sort_column]
        sort_key = column.sort_key or column.display
        groups: dict[Any, list[int]] = {}
        for row, item in enumerate(self.items):
            groups.setdefault(self.group_key(item), []).append(row)
        row_order: list[int] = []
        for group in sorted(groups):
            rows = groups[group]
            rows.sort(
                key=lambda row: self._normalized_sort_value(sort_key(self.items[row])),
                reverse=reverse,
            )
            row_order.extend(rows)
        self.items = [self.items[row] for row in row_order]
        if indexes:
            old_rows = {index.row() for index in indexes}
            new_rows = {
                old_row: new_row for new_row, old_row in enumerate(row_order)
                if old_row in old_rows
            }
            self.changePersistentIndexList(
                indexes,
                [self.index(new_rows[index.row()], index.column()) for index in indexes],
            )

    def _normalized_sort_value(self, value: Any) -> Any:
        if isinstance(value, str):
            return value.casefold()
        if value is None:
            return ""
        return value
