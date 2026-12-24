"""Full-text search across the workspace: the background indexer and the search dialog."""

from html import escape as html_escape
import os
from pathlib import Path
import sys
import threading

from PySide6.QtCore import QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QGraphicsDropShadowEffect,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from testlog_archive import read_testlog_note_text
from testlog_utils import build_fulltext_search_results, highlight_fulltext_snippet
from trash import skip_trash_dirs


class FullTextIndexSignals(QObject):
    progress = Signal(int, int, int)
    complete = Signal(int, dict)


class Indexer(threading.Thread):
    def __init__(self, workspace_dir, on_progress, on_complete):
        super().__init__(daemon=True)
        self.workspace_dir = workspace_dir
        self.on_progress = on_progress
        self.on_complete = on_complete
        self.index = {}

    def run(self):
        files = []
        for root, dirs, filenames in os.walk(self.workspace_dir):
            skip_trash_dirs(self.workspace_dir, root, dirs)
            for name in filenames:
                if name.endswith(".testlog"):
                    files.append(os.path.join(root, name))

        for current_index, path in enumerate(files, start=1):
            note_text = read_testlog_note_text(path)
            if note_text is not None:
                self.index[path] = note_text
            self.on_progress(current_index, len(files))

        self.on_complete(dict(self.index))


class FullTextSearchDialog(QDialog):
    resultActivated = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._workspace_dir = None
        self._index = {}
        self._results = []
        self._last_query = ""
        self._theme_colors = {}

        self.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setModal(False)
        self.setFixedWidth(600)
        self.setObjectName("fullTextSearchDialog")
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
        self.frame.setObjectName("fullTextSearchFrame")
        layout.addWidget(self.frame)

        frame_layout = QVBoxLayout(self.frame)
        frame_layout.setContentsMargins(2, 2, 2, 2)
        frame_layout.setSpacing(0)

        self.search_input = QLineEdit(self)
        self.search_input.setPlaceholderText(self._tr("Search all documents..."))
        frame_layout.addWidget(self.search_input)

        self.status_label = QLabel(self)
        self.status_label.setStyleSheet("padding: 8px 12px; color: #64748b; font-size: 12px;")
        self.status_label.hide()
        frame_layout.addWidget(self.status_label)

        self.results_list = QListWidget(self)
        self.results_list.setMinimumHeight(0)
        self.results_list.setMaximumHeight(360)
        self.results_list.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.results_list.hide()
        frame_layout.addWidget(self.results_list)

        self.search_timer = QTimer(self)
        self.search_timer.setSingleShot(True)
        self.search_timer.setInterval(200)
        self.search_timer.timeout.connect(self._refresh_results)

        self.search_input.textChanged.connect(lambda _text: self._schedule_search())
        self.search_input.installEventFilter(self)
        self.results_list.installEventFilter(self)
        self.results_list.itemActivated.connect(self._open_current_item)
        self.results_list.itemClicked.connect(self._open_current_item)

    def apply_theme(self, palette, theme_mode):
        if theme_mode == "dark":
            colors = {
                "dialog_bg": "#111827",
                "dialog_border": "#9ca3af",
                "dialog_text": "#e6edf3",
                "muted_text": "#9fb0c3",
                "path_text": "#7f92a8",
                "input_bg": "#111827",
                "input_border": "#334155",
                "result_hover": "#1e293b",
                "result_selected": "#334155",
                "selected_border": "#6cb6ff",
                "result_selected_text": "#f8fafc",
                "status_bg": "#162033",
                "shadow": QColor(0, 0, 0, 150),
            }
        else:
            colors = {
                "dialog_bg": "#ffffff",
                "dialog_border": "#b8c5d6",
                "dialog_text": "#17202b",
                "muted_text": "#526070",
                "path_text": "#7c8da1",
                "input_bg": "#f8fbff",
                "input_border": "#d7e0eb",
                "result_hover": "#eef4fb",
                "result_selected": "#dbeafe",
                "selected_border": "#2280e0",
                "result_selected_text": "#0f172a",
                "status_bg": "#f3f7fb",
                "shadow": QColor(15, 23, 42, 85),
            }

        self._theme_colors = colors
        self.shadow.setColor(colors["shadow"])
        self.setStyleSheet(
            f"""
            QDialog#fullTextSearchDialog {{
                background: transparent;
                border: none;
            }}
            QWidget#fullTextSearchFrame {{
                background: {colors["dialog_bg"]};
                color: {colors["dialog_text"]};
                border: 2px solid {colors["dialog_border"]};
                border-radius: 8px;
            }}
            QLineEdit {{
                background: {colors["input_bg"]};
                color: {colors["dialog_text"]};
                font-size: 15px;
                padding: 10px 12px;
                border: none;
                border-bottom: 1px solid {colors["input_border"]};
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
            }}
            QLineEdit::placeholder {{
                color: {colors["muted_text"]};
            }}
            QListWidget {{
                background: {colors["dialog_bg"]};
                border: none;
                font-size: 13px;
                outline: none;
                border-bottom-left-radius: 6px;
                border-bottom-right-radius: 6px;
            }}
            QListWidget::item {{
                padding: 8px 12px;
                border-left: 3px solid transparent;
            }}
            QListWidget::item:hover {{
                background: {colors["result_hover"]};
            }}
            QListWidget::item:selected {{
                background: {colors["result_selected"]};
                border-left: 3px solid {colors["selected_border"]};
                color: {colors["result_selected_text"]};
            }}
            """
        )
        self.status_label.setStyleSheet(
            f"padding: 8px 12px; color: {colors['muted_text']}; "
            f"background: {colors['status_bg']}; font-size: 12px;"
        )

    def _tr(self, text):
        parent = self.parent()
        return parent._tr(text) if parent is not None and hasattr(parent, "_tr") else text

    def open_for_workspace(self, workspace_dir, index, indexing_active=False, progress=None):
        self.search_input.setPlaceholderText(self._tr("Search all documents..."))
        self._workspace_dir = workspace_dir
        self._index = dict(index or {})
        parent = self.parent()
        if parent is not None and hasattr(parent, "_show_modal_overlay"):
            parent._show_modal_overlay()
        self._set_indexing_status(indexing_active, progress or (0, 0))
        self.search_input.clear()
        self.results_list.clear()
        self.results_list.hide()
        self.results_list.setFixedHeight(0)
        self._sync_dialog_height()
        self.show()
        self.raise_()
        self.activateWindow()
        self.search_input.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def hideEvent(self, event):
        super().hideEvent(event)
        parent = self.parent()
        if parent is not None and hasattr(parent, "_hide_modal_overlay"):
            parent._hide_modal_overlay()

    def update_index(self, index):
        self._index = dict(index or {})
        if self.isVisible() and self.search_input.text().strip():
            self._schedule_search()

    def update_progress(self, current, total):
        self._set_indexing_status(True, (current, total))

    def mark_index_complete(self):
        self._set_indexing_status(False, (0, 0))
        if self.isVisible() and self.search_input.text().strip():
            self._schedule_search()

    def showEvent(self, event):
        super().showEvent(event)
        parent = self.parentWidget()
        if parent is None:
            return
        center = parent.rect().center()
        x_pos = center.x() - self.width() // 2
        y_pos = center.y() - 220
        self.move(parent.mapToGlobal(QPoint(max(24, x_pos), max(80, y_pos))))

    def eventFilter(self, obj, event):
        if event.type() == event.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.close()
                return True
            if obj is self.search_input:
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self._activate_selected_result()
                    return True
                if event.key() == Qt.Key.Key_Down and self.results_list.isVisible() and self.results_list.count():
                    self.results_list.setFocus(Qt.FocusReason.ShortcutFocusReason)
                    self.results_list.setCurrentRow(max(0, self.results_list.currentRow()))
                    return True
            if obj is self.results_list and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._activate_selected_result()
                return True
        return super().eventFilter(obj, event)

    def _schedule_search(self):
        self.search_timer.start()

    def _set_indexing_status(self, indexing_active, progress):
        if indexing_active:
            current, total = progress
            self.status_label.setText(self._tr("Indexing... ({current}/{total})").format(current=current, total=total))
            self.status_label.show()
            return
        self.status_label.hide()

    def _refresh_results(self):
        query = self.search_input.text().strip()
        self._last_query = query
        self.results_list.clear()
        self._results = []

        if not query:
            self.results_list.hide()
            self.results_list.setFixedHeight(0)
            self._sync_dialog_height()
            return

        self._results = build_fulltext_search_results(query, self._index)
        for result in self._results:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, result)
            item.setSizeHint(QSize(560, 74))
            self.results_list.addItem(item)
            self.results_list.setItemWidget(item, self._build_result_widget(result, query))

        self.results_list.setVisible(bool(self._results))
        if self._results:
            frame_height = self.results_list.frameWidth() * 2
            content_height = self.results_list.sizeHintForRow(0) * self.results_list.count()
            if content_height <= 0:
                content_height = 74 * self.results_list.count()
            visible_height = min(360, frame_height + content_height)
            self.results_list.setFixedHeight(visible_height)
            self.results_list.setCurrentRow(0)
        else:
            self.results_list.setFixedHeight(0)
        self._sync_dialog_height()

    def _sync_dialog_height(self):
        self.layout().activate()
        self.frame.layout().activate()
        content_height = self.frame.sizeHint().height() + (self._shadow_margin * 2)
        self.setFixedHeight(content_height)
        self.resize(self.width(), content_height)

    def _build_result_widget(self, result, query):
        container = QWidget(self.results_list)
        container.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        display_name = Path(result["path"]).stem
        filename_label = QLabel(f"<b>{html_escape(display_name)}</b>", container)
        filename_label.setStyleSheet(
            f"background: transparent; color: {self._theme_colors.get('dialog_text', '#111827')};"
        )
        layout.addWidget(filename_label)

        snippet_label = QLabel(highlight_fulltext_snippet(result["snippet"], query), container)
        snippet_label.setTextFormat(Qt.TextFormat.RichText)
        snippet_label.setWordWrap(True)
        snippet_label.setStyleSheet(
            f"background: transparent; color: {self._theme_colors.get('muted_text', '#475569')};"
        )
        layout.addWidget(snippet_label)

        if self._workspace_dir:
            relative_path = os.path.relpath(result["path"], self._workspace_dir)
            relative_parent = os.path.dirname(relative_path)
            if relative_parent and relative_parent != ".":
                path_label = QLabel(relative_parent, container)
                path_label.setStyleSheet(
                    f"background: transparent; color: {self._theme_colors.get('path_text', '#94a3b8')}; font-size: 11px;"
                )
                layout.addWidget(path_label)

        return container

    def _open_current_item(self, item):
        result = item.data(Qt.ItemDataRole.UserRole)
        if not result:
            return
        self.close()
        self.resultActivated.emit(result["path"], self._last_query)

    def _activate_selected_result(self):
        if not self.results_list.isVisible() or not self.results_list.count():
            return
        current_item = self.results_list.currentItem() or self.results_list.item(0)
        if current_item is not None:
            self._open_current_item(current_item)
