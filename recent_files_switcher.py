"""The recent-files switcher (Ctrl+R): a search box over the window listing recent notes, and the row painter it uses."""

import os
from pathlib import Path
import sys

from PySide6.QtCore import QFileInfo, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QGraphicsDropShadowEffect,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from sidebar_widgets import WorkspaceTreeItemDelegate
from testlog_utils import is_inside_folder, read_testlog_status_from_archive
from trash import skip_trash_dirs


class RecentFileItemDelegate(QStyledItemDelegate):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.colors = {
            "bg": "#ffffff",
            "selected_bg": "#dbeafe",
            "selected_border": "#2280e0",
            "text": "#17202b",
            "selected_text": "#0f172a",
            "muted": "#64748b",
        }

    def set_colors(self, colors):
        self.colors.update(colors)

    def paint(self, painter, option, index):
        item_data = index.data(Qt.ItemDataRole.UserRole) or {}
        filename = item_data.get("filename", "")
        relative_path = item_data.get("relative_path", "")
        modified = item_data.get("modified", "")
        number = item_data.get("number")
        status = item_data.get("status")
        selected = bool(option.state & QStyle.StateFlag.State_Selected)

        painter.save()
        rect = option.rect
        if selected:
            painter.fillRect(rect, QColor(self.colors["selected_bg"]))
            painter.fillRect(rect.x(), rect.y(), 3, rect.height(), QColor(self.colors["selected_border"]))
        else:
            painter.fillRect(rect, QColor(self.colors["bg"]))

        left = rect.x() + 12
        number_width = 32 if number else 0
        text_left = left + number_width
        modified_width = 160 if modified else 0
        status_width = 18 if status else 0
        text_width = rect.width() - text_left + rect.x() - modified_width - status_width - 28
        filename_rect = rect.adjusted(text_left - rect.x(), 7, -(modified_width + status_width + 28), -26)
        path_rect = rect.adjusted(text_left - rect.x(), 29, -12, -8)
        modified_rect = rect.adjusted(rect.width() - modified_width - 16, 7, -16, -26)

        if number:
            number_rect = rect.adjusted(12, 7, -(rect.width() - number_width - 12), -26)
            painter.setPen(QColor(self.colors["muted"]))
            painter.drawText(number_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{number}.")

        filename_font = option.font
        filename_font.setBold(True)
        painter.setFont(filename_font)
        painter.setPen(QColor(self.colors["selected_text"] if selected else self.colors["text"]))
        painter.drawText(
            filename_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            option.fontMetrics.elidedText(filename, Qt.TextElideMode.ElideRight, text_width),
        )
        if modified:
            modified_font = option.font
            modified_font.setPointSize(max(8, modified_font.pointSize() - 1))
            painter.setFont(modified_font)
            painter.setPen(QColor(self.colors["muted"]))
            painter.drawText(
                modified_rect,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                painter.fontMetrics().elidedText(modified, Qt.TextElideMode.ElideRight, modified_width),
            )

        if status:
            dot_size = 10
            dot_x = modified_rect.left() - status_width + ((status_width - dot_size) // 2)
            dot_y = filename_rect.center().y() - (dot_size // 2)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            status_colors = self.colors.get("status", WorkspaceTreeItemDelegate.STATUS_COLORS)
            painter.setBrush(QColor(status_colors.get(status, status_colors["todo"])))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QRect(dot_x, dot_y, dot_size, dot_size))

        path_font = option.font
        path_font.setPointSize(max(8, path_font.pointSize() - 1))
        painter.setFont(path_font)
        painter.setPen(QColor(self.colors["muted"]))
        painter.drawText(
            path_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            option.fontMetrics.elidedText(relative_path, Qt.TextElideMode.ElideMiddle, text_width),
        )
        painter.restore()

    def sizeHint(self, option, index):
        return QSize(540, 58)


class RecentFilesSwitcher(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._workspace_dir = None
        self._items = []

        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setModal(False)
        self.setFixedWidth(560)
        self.setObjectName("recentFilesSwitcher")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._shadow_margin = 0 if sys.platform == "win32" else 10
        self.shadow = QGraphicsDropShadowEffect(self)
        self.shadow.setBlurRadius(32)
        self.shadow.setOffset(0, 12)
        self.shadow.setEnabled(self._shadow_margin > 0)
        self.setGraphicsEffect(self.shadow)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            self._shadow_margin,
            self._shadow_margin,
            self._shadow_margin,
            self._shadow_margin,
        )
        layout.setSpacing(0)

        self.frame = QWidget(self)
        self.frame.setObjectName("recentFilesSwitcherFrame")
        layout.addWidget(self.frame)

        frame_layout = QVBoxLayout(self.frame)
        frame_layout.setContentsMargins(2, 2, 2, 2)
        frame_layout.setSpacing(0)

        self.search_field = QLineEdit(self)
        self.search_field.setPlaceholderText(self._tr("Open file..."))
        frame_layout.addWidget(self.search_field)

        self.results_list = QListWidget(self)
        self.item_delegate = RecentFileItemDelegate(self.results_list)
        self.results_list.setItemDelegate(self.item_delegate)
        self.results_list.setFixedHeight(8 * 58)
        self.results_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        frame_layout.addWidget(self.results_list)

        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(150)
        self.search_timer.timeout.connect(self.update_list)

        self.search_field.textChanged.connect(lambda _text: self.search_timer.start())
        self.search_field.installEventFilter(self)
        self.results_list.installEventFilter(self)
        self.results_list.itemActivated.connect(lambda _item: self._open_selected())
        self.results_list.itemClicked.connect(lambda _item: self._open_selected())

        self.apply_theme(
            {
                "panel_bg": "#ffffff",
                "panel_border": "#dddddd",
                "text": "#17202b",
                "muted_text": "#64748b",
                "chrome_hover": "#dbeafe",
                # The light theme's status colours (main_theme.py); apply_theme reads them.
                "status_doing": "#1a7f37",
                "status_todo": "#bf8700",
                "status_done": "#8c959f",
            },
            "light",
        )

    def apply_theme(self, palette, theme_mode):
        if theme_mode == "dark":
            colors = {
                "bg": "#111827",
                "border": "#9ca3af",
                "text": palette["text"],
                "muted": palette["muted_text"],
                "selected_bg": palette["chrome_hover"],
                "selected_border": "#6cb6ff",
                "selected_text": palette["text"],
                "input_border": "#334155",
                "shadow": QColor(0, 0, 0, 150),
            }
        else:
            colors = {
                "bg": "#ffffff",
                "border": "#94a3b8",
                "text": "#17202b",
                "muted": "#64748b",
                "selected_bg": "#dbeafe",
                "selected_border": "#2280e0",
                "selected_text": "#0f172a",
                "input_border": "#eeeeee",
                "shadow": QColor(15, 23, 42, 90),
            }

        colors["status"] = {"todo": palette["status_todo"], "doing": palette["status_doing"], "done": palette["status_done"]}
        self.item_delegate.set_colors(colors)
        self.shadow.setColor(colors["shadow"])
        self.setStyleSheet(f"""
            QDialog#recentFilesSwitcher {{
                background: transparent;
                border: none;
            }}
            QWidget#recentFilesSwitcherFrame {{
                background: {colors["bg"]};
                color: {colors["text"]};
                border: 2px solid {colors["border"]};
                border-radius: 8px;
            }}
            QLineEdit {{
                background: {colors["bg"]};
                color: {colors["text"]};
                font-size: 15px;
                padding: 10px 12px;
                border: none;
                border-bottom: 1px solid {colors["input_border"]};
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
            }}
            QListWidget {{
                border: none;
                outline: none;
                background: {colors["bg"]};
                border-bottom-left-radius: 6px;
                border-bottom-right-radius: 6px;
            }}
            QListWidget::item {{
                padding: 8px 12px;
                border-left: 3px solid transparent;
            }}
            QListWidget::item:selected {{
                background: {colors["selected_bg"]};
                border-left: 3px solid {colors["selected_border"]};
                color: {colors["selected_text"]};
            }}
        """)
        self.results_list.viewport().update()

    def _tr(self, text):
        parent = self.parent()
        return parent._tr(text) if parent is not None and hasattr(parent, "_tr") else text

    def open_for_workspace(self, workspace_dir):
        self.search_field.setPlaceholderText(self._tr("Open file..."))
        self._workspace_dir = workspace_dir
        parent = self.parent()
        if parent is not None and hasattr(parent, "_show_modal_overlay"):
            parent._show_modal_overlay()
        self.search_timer.stop()
        self.search_field.clear()
        self.update_list()
        self.adjustSize()
        self.show()
        self.raise_()
        self.activateWindow()
        self.search_field.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def showEvent(self, event):
        super().showEvent(event)
        parent = self.parentWidget()
        if parent is None:
            return
        center = parent.rect().center()
        x_pos = center.x() - self.width() // 2
        y_pos = center.y() - 220
        self.move(parent.mapToGlobal(QPoint(max(24, x_pos), max(80, y_pos))))

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        focused = QApplication.focusWidget()
        if focused is None or (focused is not self and not self.isAncestorOf(focused)):
            self.reject()

    def hideEvent(self, event):
        super().hideEvent(event)
        parent = self.parent()
        if parent is not None and hasattr(parent, "_hide_modal_overlay"):
            parent._hide_modal_overlay()

    def eventFilter(self, obj, event):
        if event.type() == event.Type.KeyPress and obj in (self.search_field, self.results_list):
            if self._handle_key(event):
                return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        if not self._handle_key(event):
            super().keyPressEvent(event)

    def _handle_key(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.reject()
            return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._open_selected()
            return True
        if key == Qt.Key.Key_Down:
            self._move_selection(1)
            return True
        if key == Qt.Key.Key_Up:
            self._move_selection(-1)
            return True
        # Alt+1..8 opens the Nth row; plain digits are typed, so names like "2026-10-17 smoke" can be searched.
        if event.modifiers() == Qt.KeyboardModifier.AltModifier and key in (
            Qt.Key.Key_1,
            Qt.Key.Key_2,
            Qt.Key.Key_3,
            Qt.Key.Key_4,
            Qt.Key.Key_5,
            Qt.Key.Key_6,
            Qt.Key.Key_7,
            Qt.Key.Key_8,
        ):
            self._open_at_index(int(key) - int(Qt.Key.Key_1))
            return True
        return False

    def update_list(self):
        query = self.search_field.text().strip().lower()
        if query:
            items = self._workspace_matches(query)
        else:
            items = self._recent_items()

        self._items = items[:8]
        self.results_list.clear()
        for index, item_data in enumerate(self._items, start=1):
            row_data = dict(item_data)
            row_data["number"] = None if query else index
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, row_data)
            item.setSizeHint(QSize(540, 58))
            self.results_list.addItem(item)

        if self.results_list.count():
            self.results_list.setCurrentRow(0)

    def _recent_items(self):
        parent = self.parent()
        if parent is None:
            return []
        paths = parent._recent_files()
        items = []
        for path in paths:
            item_data = self._item_for_path(path)
            if item_data is not None:
                items.append(item_data)
        return items

    def _workspace_matches(self, query):
        if not self._workspace_dir or not os.path.isdir(self._workspace_dir):
            return []
        matches = []
        for root, dirs, filenames in os.walk(self._workspace_dir):
            skip_trash_dirs(self._workspace_dir, root, dirs)
            for filename in filenames:
                if not filename.endswith(".testlog"):
                    continue
                if query not in Path(filename).stem.lower():
                    continue
                item_data = self._item_for_path(os.path.join(root, filename))
                if item_data is not None:
                    matches.append(item_data)
        matches.sort(key=lambda item: item["filename"].lower())
        return matches[:8]

    def _item_for_path(self, path):
        if not path or not os.path.exists(path) or not path.endswith(".testlog"):
            return None
        workspace_dir = self._workspace_dir
        if workspace_dir and is_inside_folder(os.path.abspath(path), os.path.abspath(workspace_dir)):
            relative_path = os.path.relpath(path, workspace_dir)
        else:
            relative_path = path
        relative_path = os.path.splitext(relative_path)[0]
        return {
            "path": path,
            "filename": Path(path).stem,
            "relative_path": relative_path,
            "modified": QFileInfo(path).lastModified().toString("yyyy-MM-dd HH:mm"),
            "status": read_testlog_status_from_archive(path),
        }

    def _move_selection(self, delta):
        count = self.results_list.count()
        if count == 0:
            return
        current_row = self.results_list.currentRow()
        if current_row < 0:
            current_row = 0
        next_row = max(0, min(count - 1, current_row + delta))
        self.results_list.setCurrentRow(next_row)

    def _open_at_index(self, index):
        if index < 0 or index >= self.results_list.count():
            return
        self.results_list.setCurrentRow(index)
        self._open_selected()

    def _open_selected(self):
        item = self.results_list.currentItem()
        if item is None:
            return
        item_data = item.data(Qt.ItemDataRole.UserRole) or {}
        path = item_data.get("path")
        if not path:
            return
        parent = self.parent()
        if parent is not None:
            if hasattr(parent, "_flush_pending_changes") and not parent._flush_pending_changes():
                return
            parent.open_testlog(path)
            parent._add_to_recent(path)
        self.accept()
