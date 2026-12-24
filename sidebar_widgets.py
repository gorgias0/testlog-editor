"""Small widgets of the sidebar and note header: the workspace tree's row painter, the keys that move through the tree, and the tags field with its completer."""

import re

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QCompleter,
    QLineEdit,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from workspace_models import TESTLOG_STATUS_ROLE, TESTLOG_TAGS_ROLE


TREE_NAVIGATION_KEYS = {
    Qt.Key.Key_Up,
    Qt.Key.Key_Down,
    Qt.Key.Key_PageUp,
    Qt.Key.Key_PageDown,
    Qt.Key.Key_Home,
    Qt.Key.Key_End,
}


class WorkspaceTreeItemDelegate(QStyledItemDelegate):
    STATUS_COLORS = {
        "todo": "#d4a72c",
        "doing": "#2ea043",
        "done": "#8b8b93",
    }

    TAGS_GAP = 8
    TAGS_MIN_WIDTH = 28

    def __init__(self, parent=None):
        super().__init__(parent)
        self.status_colors = dict(self.STATUS_COLORS)

    def set_status_colors(self, colors):
        self.status_colors.update(colors)

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(max(size.height(), 28))
        return size

    def paint(self, painter, option, index):
        # The selected row's highlight already shows where the cursor is; skip Qt's dotted focus frame.
        option = QStyleOptionViewItem(option)
        option.state &= ~QStyle.StateFlag.State_HasFocus
        status = index.data(TESTLOG_STATUS_ROLE)
        if not status:
            super().paint(painter, option, index)
            return

        dot_space = 18
        tags = index.data(TESTLOG_TAGS_ROLE) or []
        tags_text = ""
        tags_width = 0
        if tags:
            # Tags sit in grey between the name and the status dot, but only in the space the
            # full name does not need; when too little is left they stay in the tooltip only.
            name = index.data(Qt.ItemDataRole.DisplayRole) or ""
            name_width = option.fontMetrics.horizontalAdvance(name)
            icon_width = option.decorationSize.width() + self.TAGS_GAP
            free_width = option.rect.width() - dot_space - icon_width - name_width - self.TAGS_GAP * 2
            if free_width >= self.TAGS_MIN_WIDTH:
                tags_text = option.fontMetrics.elidedText(" · ".join(tags), Qt.TextElideMode.ElideRight, free_width)
                tags_width = option.fontMetrics.horizontalAdvance(tags_text)

        item_option = QStyleOptionViewItem(option)
        reserved = dot_space + (tags_width + self.TAGS_GAP if tags_text else 0)
        item_option.rect = option.rect.adjusted(0, 0, -reserved, 0)
        # Paint the row background (selection, hover) across the whole row, including the tags
        # and the status dot, so selected rows read as one block.
        full_row = QStyleOptionViewItem(option)
        self.initStyleOption(full_row, index)
        full_row.text = ""
        full_row.icon = QIcon()
        style = option.widget.style() if option.widget is not None else QApplication.style()
        style.drawPrimitive(QStyle.PrimitiveElement.PE_PanelItemViewItem, full_row, painter, option.widget)
        super().paint(painter, item_option, index)

        if tags_text:
            painter.save()
            painter.setFont(option.font)
            painter.setPen(option.palette.color(QPalette.ColorRole.PlaceholderText))
            tags_rect = QRect(option.rect.right() - dot_space - tags_width, option.rect.top(), tags_width, option.rect.height())
            painter.drawText(tags_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, tags_text)
            painter.restore()

        dot_size = 10
        dot_x = option.rect.right() - dot_space + ((dot_space - dot_size) // 2)
        dot_y = option.rect.center().y() - (dot_size // 2)
        dot_rect = QRect(dot_x, dot_y, dot_size, dot_size)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setBrush(QColor(self.status_colors.get(status, self.status_colors["todo"])))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(dot_rect)
        painter.restore()


class TagLineEdit(QLineEdit):
    focused = Signal()

    def focusInEvent(self, event):
        self.focused.emit()
        super().focusInEvent(event)


class TagCompleter(QCompleter):
    # Completes only the tag being typed in a comma or space separated list, not the whole field.
    def splitPath(self, path):
        return [re.split(r"[,\s]+", path)[-1]]

    def pathFromIndex(self, index):
        text = self.widget().text()
        typed = re.search(r"[^,\s]*$", text)
        return f"{text[:typed.start()]}{super().pathFromIndex(index)}, "
