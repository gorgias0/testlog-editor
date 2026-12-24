"""The main window's colours and styling: the light and dark palettes, style sheets, themed icons and the status pill.

A mixin of MainWindow (main.py): its methods use the window through self."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap

from icons import (
    BOLD_LINE_SVG,
    BULLET_LIST_LINE_SVG,
    CHECKLIST_LINE_SVG,
    DIFF_LINE_SVG,
    FOLDER_ADD_LINE_SVG,
    FOLDER_LINE_SVG,
    FOLDER_PINNED_LINE_SVG,
    HORIZONTAL_RULE_LINE_SVG,
    ITALIC_LINE_SVG,
    NOTE_LINE_SVG,
    NOTE_PINNED_LINE_SVG,
    NUMBERED_LIST_LINE_SVG,
    TEXT_TOOL_LINE_SVG,
    themed_icon,
    TRASH_LINE_SVG,
    UNDERLINE_LINE_SVG,
)
from testlog_utils import DEFAULT_TESTLOG_STATUS, normalize_testlog_status


class ThemeMixin:
    def _theme_palette(self, theme_mode=None):
        active_theme = theme_mode or self.theme_mode
        if active_theme == "dark":
            return {
                "window_bg": "#1c2128",
                "chrome_bg": "#1c2128",
                "chrome_hover": "#2d333b",
                "panel_bg": "#22272e",
                "panel_border": "#373e47",
                "text": "#e6edf3",
                "muted_text": "#adbac7",
                "link": "#93c5fd",
                "code_bg": "#313843",
                "code_border": "#4b5563",
                "code_text": "#e6edf3",
                "table_header_bg": "#313843",
                "table_alt_bg": "#2d333b",
                "blockquote_border": "#768390",
                "hr": "#444c56",
                "copy_button_bg": "#3a424d",
                "copy_button_border": "#667281",
                "scrollbar_track": "#232830",
                "scrollbar_thumb": "#566170",
                "scrollbar_thumb_hover": "#6b7788",
                "selection_bg": "#2563eb",
                "selection_text": "#ffffff",
                "sidebar_bg": "#1c2128",
                "control_bg": "#2d333b",
                "control_border": "#444c56",
                "accent": "#2563eb",
                "accent_text": "#ffffff",
                "row_selected_bg": "#1f3a63",
                "row_selected_text": "#ffffff",
                "chip_bg": "#2d333b",
                "chip_text": "#cdd9e5",
                "status_doing": "#57ab5a",
                "status_todo": "#c69026",
                "status_done": "#768390",
                "current_line_bg": "#2d333b",
            }
        return {
            "window_bg": "#f6f7f9",
            "chrome_bg": "#f6f7f9",
            "chrome_hover": "#e8ebef",
            "panel_bg": "#ffffff",
            "panel_border": "#e3e6ea",
            "text": "#1f2328",
            "muted_text": "#57606a",
            "link": "#2563eb",
            "code_bg": "#eef2f7",
            "code_border": "#cfd8e3",
            "code_text": "#273444",
            "table_header_bg": "#e7edf5",
            "table_alt_bg": "#f1f5f9",
            "blockquote_border": "#94a3b8",
            "hr": "#d6dee8",
            "copy_button_bg": "#d7dee8",
            "copy_button_border": "#b4c0ce",
            "scrollbar_track": "#edf2f7",
            "scrollbar_thumb": "#b8c3d1",
            "scrollbar_thumb_hover": "#9aa9bb",
            "selection_bg": "#bfdbfe",
            "selection_text": "#17202b",
            "sidebar_bg": "#f6f7f9",
            "control_bg": "#ffffff",
            "control_border": "#d8dce1",
            "accent": "#2563eb",
            "accent_text": "#ffffff",
            "row_selected_bg": "#dbe7fd",
            "row_selected_text": "#0b3a8f",
            "chip_bg": "#eef1f4",
            "chip_text": "#3d444d",
            "status_doing": "#1a7f37",
            "status_todo": "#bf8700",
            "status_done": "#8c959f",
            "current_line_bg": "#eef6ff",
        }

    def _editor_scrollbar_stylesheet(self, theme_mode=None):
        palette = self._theme_palette(theme_mode=theme_mode)
        return f"""
        QScrollBar:vertical {{
            background: {palette["scrollbar_track"]};
            width: 12px;
            margin: 0;
            border-left: 1px solid {palette["panel_border"]};
        }}
        QScrollBar::handle:vertical {{
            background: {palette["scrollbar_thumb"]};
            min-height: 28px;
            border-radius: 6px;
            margin: 2px;
        }}
        QScrollBar::handle:vertical:hover {{
            background: {palette["scrollbar_thumb_hover"]};
        }}
        QScrollBar:horizontal {{
            background: {palette["scrollbar_track"]};
            height: 12px;
            margin: 0;
            border-top: 1px solid {palette["panel_border"]};
        }}
        QScrollBar::handle:horizontal {{
            background: {palette["scrollbar_thumb"]};
            min-width: 28px;
            border-radius: 6px;
            margin: 2px;
        }}
        QScrollBar::handle:horizontal:hover {{
            background: {palette["scrollbar_thumb_hover"]};
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical,
        QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
            background: none;
            border: none;
            width: 0;
            height: 0;
        }}
        """

    def _preview_scrollbar_css(self, theme_mode=None):
        palette = self._theme_palette(theme_mode=theme_mode)
        return f"""
  html {{
    scrollbar-color: {palette["scrollbar_thumb"]} {palette["scrollbar_track"]};
  }}
  ::-webkit-scrollbar {{
    width: 12px;
    height: 12px;
  }}
  ::-webkit-scrollbar-track {{
    background: {palette["scrollbar_track"]};
  }}
  ::-webkit-scrollbar-thumb {{
    background: {palette["scrollbar_thumb"]};
    border-radius: 6px;
    border: 2px solid {palette["scrollbar_track"]};
  }}
  ::-webkit-scrollbar-thumb:hover {{
    background: {palette["scrollbar_thumb_hover"]};
  }}
  ::-webkit-scrollbar-corner {{
    background: {palette["scrollbar_track"]};
  }}
"""

    def _toolbar_stylesheet(self, theme_mode=None):
        palette = self._theme_palette(theme_mode=theme_mode)
        return f"""
            QToolBar {{
                spacing: 2px;
                padding: 5px 8px;
                background: {palette["chrome_bg"]};
                border: none;
                border-bottom: 1px solid {palette["panel_border"]};
            }}
            QToolButton {{
                min-width: 30px;
                min-height: 30px;
                padding: 2px 6px;
                border: none;
                border-radius: 6px;
                background: transparent;
                color: {palette["text"]};
                font-size: 13px;
            }}
            QToolButton:hover {{
                background: {palette["chrome_hover"]};
            }}
            QToolButton#headingButton {{
                font-weight: 600;
                padding-right: 18px;
            }}
            QToolButton#headingButton::menu-indicator {{
                subcontrol-origin: padding;
                subcontrol-position: right center;
                right: 4px;
            }}
            QToolButton#labelledToolButton {{
                background: {palette["control_bg"]};
                border: 1px solid {palette["control_border"]};
                min-height: 0;
                padding: 0 10px;
                margin-left: 4px;
            }}
            QToolButton#labelledToolButton:hover {{
                background: {palette["chrome_hover"]};
            }}
            QWidget#viewSwitch {{
                background: {palette["chrome_hover"]};
                border-radius: 7px;
            }}
            QWidget#viewSwitch QToolButton {{
                min-width: 0;
                min-height: 0;
                padding: 2px 10px;
                border-radius: 5px;
                color: {palette["muted_text"]};
                font-size: 12px;
            }}
            QWidget#viewSwitch QToolButton:checked {{
                background: {palette["panel_bg"]};
                color: {palette["text"]};
                font-weight: 600;
            }}
            QToolBar::separator {{
                background: {palette["panel_border"]};
                width: 1px;
                margin: 6px 8px;
            }}
        """

    def _set_theme_mode(self, mode):
        if mode == self.theme_mode:
            return
        self.theme_mode = mode
        self.settings.setValue("theme_mode", mode)
        self._apply_theme()
        self.update_preview()
        self._retranslate_ui()

    def _apply_theme(self):
        palette = self._theme_palette()
        self.setStyleSheet(
            f"""
            QMainWindow, QWidget {{
                background: {palette["window_bg"]};
                color: {palette["text"]};
            }}
            QLabel {{
                background: transparent;
                color: {palette["text"]};
            }}
            QMenuBar, QMenuBar::item, QMenu, QStatusBar, QToolBar {{
                background: {palette["chrome_bg"]};
                color: {palette["text"]};
            }}
            QMenu::item:selected, QMenuBar::item:selected {{
                background: {palette["chrome_hover"]};
            }}
            QMenuBar {{
                padding: 2px 6px;
            }}
            QMenuBar::item {{
                padding: 5px 10px;
                border-radius: 5px;
            }}
            QMenu {{
                padding: 6px;
                border: 1px solid {palette["panel_border"]};
            }}
            QMenu::item {{
                padding: 6px 28px 6px 28px;
                border-radius: 5px;
            }}
            QMenu::item:disabled {{
                color: {palette["muted_text"]};
            }}
            QMenu::indicator {{
                width: 14px;
                height: 14px;
                left: 8px;
            }}
            QMenu::separator {{
                height: 1px;
                background: {palette["panel_border"]};
                margin: 5px 8px;
            }}
            QTreeView, QListWidget, QListView, QLineEdit, QTextEdit, QPlainTextEdit {{
                background: {palette["panel_bg"]};
                color: {palette["text"]};
                border: 1px solid {palette["panel_border"]};
            }}
            QTreeView::item:selected, QListView::item:selected {{
                background: {palette["chrome_hover"]};
                color: {palette["text"]};
            }}
            QLineEdit {{
                selection-background-color: {palette["selection_bg"]};
                selection-color: {palette["selection_text"]};
                padding: 4px 6px;
            }}
            QPushButton {{
                background: {palette["chrome_bg"]};
                color: {palette["text"]};
                border: 1px solid {palette["panel_border"]};
                padding: 4px 8px;
            }}
            QPushButton:hover {{ background: {palette["chrome_hover"]}; }}
            QSplitter::handle {{
                background: {palette["chrome_bg"]};
            }}
            QSplitter::handle:hover {{
                background: {palette["chrome_hover"]};
            }}
            QToolBar {{
                border: none;
                border-bottom: 1px solid {palette["panel_border"]};
            }}
            QStatusBar {{
                border-top: 1px solid {palette["panel_border"]};
                color: {palette["muted_text"]};
            }}
            QStatusBar QLabel {{
                color: {palette["muted_text"]};
                padding: 0 6px;
            }}
            QWidget#noteHeader {{
                background: {palette["panel_bg"]};
                border-bottom: 1px solid {palette["panel_border"]};
            }}
            QLabel#noteHeaderFolder {{
                color: {palette["muted_text"]};
                font-size: 11px;
            }}
            QLabel#noteHeaderTitle {{
                color: {palette["text"]};
                font-size: 15px;
                font-weight: 600;
            }}
            QWidget#noteHeader QStackedWidget, QWidget#noteHeader QWidget#tagChips {{
                background: transparent;
            }}
            QWidget#noteHeader QToolButton#tagChip {{
                background: {palette["chip_bg"]};
                color: {palette["chip_text"]};
                border: 1px solid {palette["chip_bg"]};
                border-radius: 11px;
                padding: 2px 9px;
                font-size: 12px;
            }}
            QWidget#noteHeader QToolButton#tagAddButton {{
                background: transparent;
                color: {palette["muted_text"]};
                border: 1px dashed {palette["control_border"]};
                border-radius: 11px;
                padding: 2px 8px;
                font-size: 12px;
            }}
            QWidget#noteHeader QToolButton#tagChip:hover, QWidget#noteHeader QToolButton#tagAddButton:hover {{
                background: {palette["chrome_hover"]};
            }}
            QWidget#noteHeader QLineEdit {{
                background: {palette["control_bg"]};
                border: 1px solid {palette["control_border"]};
                border-radius: 6px;
                padding: 3px 8px;
            }}
            QWidget#sidebar {{
                background: {palette["sidebar_bg"]};
                border-right: 1px solid {palette["panel_border"]};
            }}
            QWidget#sidebar QLineEdit {{
                background: {palette["control_bg"]};
                border: 1px solid {palette["control_border"]};
                border-radius: 6px;
                padding: 5px 8px;
            }}
            QWidget#sidebar QPushButton, QWidget#sidebar QToolButton {{
                background: {palette["control_bg"]};
                color: {palette["text"]};
                border: 1px solid {palette["control_border"]};
                border-radius: 6px;
                padding: 5px 8px;
            }}
            QWidget#sidebar QPushButton:hover, QWidget#sidebar QToolButton:hover {{
                background: {palette["chrome_hover"]};
            }}
            QWidget#sidebar QToolButton#sortButton {{
                min-height: 0;
                padding-right: 20px;
            }}
            QWidget#sidebar QToolButton#sortButton::menu-indicator {{
                subcontrol-origin: padding;
                subcontrol-position: right center;
                right: 6px;
            }}
            QWidget#sidebar QPushButton#newNoteButton {{
                background: {palette["accent"]};
                color: {palette["accent_text"]};
                border: 1px solid {palette["accent"]};
                font-weight: 600;
            }}
            QWidget#sidebar QPushButton#newNoteButton:hover {{
                background: #1d4ed8;
                border-color: #1d4ed8;
            }}
            QWidget#sidebar QTreeView {{
                background: {palette["sidebar_bg"]};
                border: none;
                outline: 0;
            }}
            QWidget#sidebar QTreeView::item {{
                border-radius: 6px;
                padding: 0 4px;
            }}
            QWidget#sidebar QTreeView::item:hover:!selected {{
                background: {palette["chrome_hover"]};
            }}
            QWidget#sidebar QTreeView::item:selected {{
                background: {palette["row_selected_bg"]};
                color: {palette["row_selected_text"]};
            }}
            {self._editor_scrollbar_stylesheet()}
            """
        )
        if hasattr(self, "btn_sort"):
            # A tool button (the sort menu) and push buttons size differently under the same
            # style sheet; give the sidebar's button row one height.
            row = (self.btn_new_file, self.btn_new_folder, self.btn_sort)
            for button in row:
                button.setMinimumHeight(0)
                button.setMaximumHeight(16777215)
            height = max(button.sizeHint().height() for button in row[:2])
            for button in row:
                button.setFixedHeight(height)
        if hasattr(self, "fs_model"):
            self._apply_tree_icons()
        if hasattr(self, "tree"):
            # Qt paints the indent area left of a selected row with the palette's highlight colour,
            # which the style sheet does not reach; match it to the row so the highlight is one block.
            tree_palette = self.tree.palette()
            tree_palette.setColor(QPalette.ColorRole.Highlight, QColor(palette["row_selected_bg"]))
            tree_palette.setColor(QPalette.ColorRole.HighlightedText, QColor(palette["row_selected_text"]))
            self.tree.setPalette(tree_palette)
        if hasattr(self, "tree_delegate"):
            self.tree_delegate.set_status_colors(
                {"todo": palette["status_todo"], "doing": palette["status_doing"], "done": palette["status_done"]}
            )
        if hasattr(self, "editor"):
            self._apply_editor_stylesheet()
        if self.diff_window is not None:
            self.diff_window.apply_theme(palette)
        if getattr(self, "history_window", None) is not None:
            self.history_window.apply_theme(palette)
        if getattr(self, "text_tool_dialog", None) is not None:
            self.text_tool_dialog.apply_theme(palette)
        self._style_preview(palette)
        if hasattr(self, "toolbar_bold_action"):
            self._apply_toolbar_icons()
        self._style_status_pill()
        if hasattr(self, "toolbar"):
            self.toolbar.setStyleSheet(self._toolbar_stylesheet())
        if hasattr(self, "editor_highlighter"):
            self.editor_highlighter.set_theme_mode(self.theme_mode)
        if self.fulltext_search_dialog is not None:
            self.fulltext_search_dialog.apply_theme(palette, self.theme_mode)
        if self.recent_files_switcher is not None:
            self.recent_files_switcher.apply_theme(palette, self.theme_mode)

    def _apply_toolbar_icons(self):
        color = self._theme_palette()["text"]
        icons = {
            self.toolbar_bold_action: BOLD_LINE_SVG,
            self.toolbar_italic_action: ITALIC_LINE_SVG,
            self.toolbar_underline_action: UNDERLINE_LINE_SVG,
            self.toolbar_bullet_action: BULLET_LIST_LINE_SVG,
            self.toolbar_numbered_action: NUMBERED_LIST_LINE_SVG,
            self.toolbar_checklist_action: CHECKLIST_LINE_SVG,
            self.toolbar_hr_action: HORIZONTAL_RULE_LINE_SVG,
            self.toolbar_text_tool_action: TEXT_TOOL_LINE_SVG,
            self.toolbar_diff_action: DIFF_LINE_SVG,
        }
        for action, svg in icons.items():
            action.setIcon(themed_icon(svg, color, size=36))

    def _apply_tree_icons(self):
        palette = self._theme_palette()
        stroke, accent = palette["muted_text"], palette["accent"]
        # Rendered at twice the 20 px row icon size so they stay sharp on high-DPI screens.
        self.fs_model.folder_icon = themed_icon(FOLDER_LINE_SVG, stroke, size=40, accent=accent)
        self.fs_model.folder_pinned_icon = themed_icon(FOLDER_PINNED_LINE_SVG, stroke, size=40, accent=accent)
        self.fs_model.testlog_icon = themed_icon(NOTE_LINE_SVG, stroke, size=40, accent=accent)
        self.fs_model.testlog_pinned_icon = themed_icon(NOTE_PINNED_LINE_SVG, stroke, size=40, accent=accent)
        self.fs_model.trash_icon = themed_icon(TRASH_LINE_SVG, stroke, size=40, accent=accent)
        if hasattr(self, "btn_new_folder"):
            self.btn_new_folder.setIcon(themed_icon(FOLDER_ADD_LINE_SVG, palette["text"], size=40))
        if hasattr(self, "tree"):
            self.tree.viewport().update()

    def _editor_selection_background_color(self):
        palette = self._theme_palette()
        if hasattr(self, "find_bar") and self.find_bar.has_active_match():
            return "#A57538" if self.theme_mode == "dark" else "#f59e0b"
        return palette["selection_bg"]

    def _editor_selection_text_color(self):
        palette = self._theme_palette()
        if hasattr(self, "find_bar") and self.find_bar.has_active_match():
            return palette["text"]
        return palette["selection_text"]

    def _apply_editor_stylesheet(self):
        if not hasattr(self, "editor"):
            return
        palette = self._theme_palette()
        selection_bg = self._editor_selection_background_color()
        selection_text = self._editor_selection_text_color()
        self.editor.setStyleSheet(
            f"""
            QTextEdit {{
                background: {palette['panel_bg']};
                color: {palette['text']};
                border: none;
                padding: 10px 0 0 20px;
                selection-background-color: {selection_bg};
                selection-color: {selection_text};
            }}
            {self._editor_scrollbar_stylesheet()}
            """
        )

    def _set_status_combo(self, status):
        if not hasattr(self, "status_combo"):
            return
        normalized_status = normalize_testlog_status(status)
        combo_index = self.status_combo.findData(normalized_status)
        if combo_index < 0:
            combo_index = self.status_combo.findData(DEFAULT_TESTLOG_STATUS)
        self.status_combo.blockSignals(True)
        self.status_combo.setCurrentIndex(combo_index)
        self.status_combo.blockSignals(False)
        self._style_status_pill()

    def _style_status_pill(self):
        if not hasattr(self, "status_combo"):
            return
        palette = self._theme_palette()
        status = self.status_combo.currentData() or DEFAULT_TESTLOG_STATUS
        theme = "dark" if self.theme_mode == "dark" else "light"
        background, border, text = self.STATUS_PILL_COLORS[theme][status]
        for index in range(self.status_combo.count()):
            item_status = self.status_combo.itemData(index)
            self.status_combo.setItemIcon(index, self._status_dot_icon(palette[f"status_{item_status}"]))
        self.status_combo.setStyleSheet(
            f"""
            QComboBox#statusPill {{
                background: {background};
                border: 1px solid {border};
                border-radius: 13px;
                color: {text};
                font-weight: 600;
                min-height: 22px;
                padding: 1px 8px 1px 10px;
            }}
            QComboBox#statusPill::drop-down {{
                border: none;
                width: 16px;
            }}
            QComboBox#statusPill QAbstractItemView {{
                background: {palette["panel_bg"]};
                color: {palette["text"]};
                selection-background-color: {palette["row_selected_bg"]};
                selection-color: {palette["row_selected_text"]};
            }}
            """
        )

    @staticmethod
    def _status_dot_icon(color):
        pixmap = QPixmap(16, 16)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(4, 4, 8, 8)
        painter.end()
        return QIcon(pixmap)
