import sys
import os
import uuid
import json
import mimetypes
import shutil
import re
import base64
import tempfile
import ctypes
import getpass
import logging
import threading
import time
from datetime import datetime, timezone
from enum import Enum
from html import escape as html_escape
from html.parser import HTMLParser
from urllib.parse import quote as url_quote, unquote as url_unquote, urlparse
from pathlib import Path
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QSplitter,
    QTextEdit, QFileDialog, QTreeView,
    QWidget, QVBoxLayout,
    QPushButton, QHBoxLayout, QInputDialog,
    QToolBar, QStatusBar, QLabel, QComboBox,
    QMenu, QMessageBox,
    QLineEdit, QStyle, QSizePolicy, QToolButton,
    QDialog, QDialogButtonBox, QFormLayout, QCheckBox,
    QListWidget, QListWidgetItem, QGraphicsDropShadowEffect,
    QStyledItemDelegate, QStyleOptionViewItem, QCompleter, QAbstractItemView, QButtonGroup,
    QStackedWidget,
)
from PySide6.QtCore import Qt, QCoreApplication, QEvent, QFileSystemWatcher, QTimer, QDir, QMarginsF, QUrl, QSettings, QDate, QTime, QObject, Slot, Signal, QItemSelectionModel, QSize, QPoint, QFileInfo, QRect, QStringListModel
from PySide6.QtGui import QImage, QAction, QActionGroup, QPageLayout, QPageSize, QFont, QFontDatabase, QKeySequence, QTextCursor, QTextBlockFormat, QIntValidator, QShortcut, QColor, QTextCharFormat, QSyntaxHighlighter, QDesktopServices, QPainter, QPalette, QIcon, QPixmap
from markdown_it import MarkdownIt
from styles import PREVIEW_STYLE
from icons import (
    APP_ICON_SVG,
    BOLD_LINE_SVG,
    BULLET_LIST_LINE_SVG,
    CHECKLIST_LINE_SVG,
    DIFF_LINE_SVG,
    HORIZONTAL_RULE_LINE_SVG,
    ITALIC_LINE_SVG,
    NUMBERED_LIST_LINE_SVG,
    TEXT_TOOL_LINE_SVG,
    UNDERLINE_LINE_SVG,
    FOLDER_ADD_LINE_SVG,
    FOLDER_LINE_SVG,
    FOLDER_PINNED_LINE_SVG,
    NOTE_LINE_SVG,
    NOTE_PINNED_LINE_SVG,
    TRASH_LINE_SVG,
    icon_from_svg,
    multi_icon_from_svg,
    themed_icon,
)
from app_logging import install_excepthook, setup_logging
from archive_folder import ARCHIVE_DIR_NAME, LEGACY_ARCHIVE_DIR_NAMES, archive_dir, merge_legacy_archives
from diff_window import DiffWindow
from history_window import VersionHistoryWindow
from document_find_bar import DocumentFindBar
from json_tools import format_json_best_effort
from text_tool_dialog import TextToolDialog
from text_transforms import TransformError, decode_base64_text, decode_url_component, encode_url_component
from single_instance import SingleInstance, instance_key
import note_history
from note_disk_guard import DiskBaseline, DiskState, baseline_after_write, check_note_on_disk, conflict_copy_path, file_signature
from testlog_archive import (
    extract_testlog_archive,
    read_testlog_note_text,
    rewrite_testlog_status,
    export_note_images,
    rewrite_testlog_tags,
    TestlogArchiveError,
    write_testlog_archive,
)
from testlog_utils import (
    build_fulltext_search_results,
    DEFAULT_TESTLOG_STATUS,
    format_testlog_tags,
    merge_testlog_tags,
    get_testlog_status,
    get_testlog_tags,
    guess_markdown_from_plain_text,
    is_valid_item_name,
    highlight_fulltext_snippet,
    normalize_testlog_status,
    normalize_testlog_tags,
    read_testlog_status_from_archive,
    resolve_preview_image_path,
    set_testlog_status,
    set_testlog_tags,
    suggest_filename_from_heading,
    strip_testlog_front_matter,
    TESTLOG_STATUS_LABELS,
    TESTLOG_STATUS_OPTIONS,
)
from translations import TRANSLATIONS
from trash import (
    TrashError,
    available_path,
    top_level_paths,
    empty_trash,
    is_in_trash,
    move_to_trash,
    purge_trash,
    restore_from_trash,
    skip_trash_dirs,
    trash_dir,
)
from version import get_version_info
from workspace_models import TESTLOG_STATUS_ROLE, TESTLOG_TAGS_ROLE, WorkspaceFileSystemModel, WorkspaceSortProxyModel

try:
    from mdit_py_plugins.tasklists import tasklists_plugin
except ImportError:
    tasklists_plugin = None

logger = logging.getLogger("testlog")


class SortMode(Enum):
    NAME = "name"
    MODIFIED = "modified"
    CREATED = "created"
    STATUS = "status"


def format_editor_counts(translate, language, total, without_ws, selected, selected_without_ws):
    # Swedish groups thousands with a (non-breaking) space, English with a comma.
    separator = "\u00a0" if language == "sv" else ","

    def number(value):
        return f"{value:,}".replace(",", separator)

    text = translate("{with_ws} characters · {without_ws} without spaces").format(
        with_ws=number(total), without_ws=number(without_ws)
    )
    if selected:
        text += translate(" · {sel_with_ws} selected ({sel_without_ws} without spaces)").format(
            sel_with_ws=number(selected), sel_without_ws=number(selected_without_ws)
        )
    return text


class ViewMode(Enum):
    SINGLE = "single"
    SPLIT = "split"


DEFAULT_INDENT_STYLE = "spaces2"
INDENT_STYLE_TEXT = {
    "spaces2": "  ",
    "spaces4": "    ",
    "tabs": "\t",
}
EDITOR_LINE_HEIGHT_PERCENT = 115
EDITOR_LINE_HEIGHT_TYPE = QTextBlockFormat.LineHeightTypes.ProportionalHeight.value


class Editor(QTextEdit):
    def __init__(
        self,
        on_image_paste,
        translate=lambda text: text,
        link_base_path=lambda: None,
        indent_text=INDENT_STYLE_TEXT[DEFAULT_INDENT_STYLE],
    ):
        super().__init__()
        self.on_image_paste = on_image_paste
        self._tr = translate
        self._link_base_path = link_base_path
        self.indent_text = indent_text
        self.setAcceptRichText(False)
        self._preview_scroll_sync_active = False
        self._preview_scroll_sync_timer = QTimer(self)
        self._preview_scroll_sync_timer.setSingleShot(True)
        self._preview_scroll_sync_timer.timeout.connect(self._clear_preview_scroll_sync)
        self.verticalScrollBar().sliderPressed.connect(self._begin_preview_scroll_sync)
        self.verticalScrollBar().sliderReleased.connect(self._hold_preview_scroll_sync_briefly)
        self._applying_block_spacing = False
        self.document().contentsChange.connect(self._apply_line_spacing_for_changed_range)
        QTimer.singleShot(0, self.apply_line_spacing_to_document)

    def _capture_view_state(self):
        return (
            self.verticalScrollBar().value(),
            self.horizontalScrollBar().value(),
        )

    def _restore_view_state(self, view_state):
        vertical_value, horizontal_value = view_state
        self.verticalScrollBar().setValue(vertical_value)
        self.horizontalScrollBar().setValue(horizontal_value)

    def _begin_preview_scroll_sync(self):
        self._preview_scroll_sync_active = True
        self._preview_scroll_sync_timer.stop()

    def _hold_preview_scroll_sync_briefly(self):
        self._preview_scroll_sync_active = True
        self._preview_scroll_sync_timer.start(180)

    def _clear_preview_scroll_sync(self):
        self._preview_scroll_sync_active = False

    def should_sync_preview_scroll(self):
        return self._preview_scroll_sync_active

    def _get_leading_whitespace(self, line: str) -> str:
        match = re.match(r'^(\s+)', line)
        return match.group(1) if match else ""

    def set_indent_text(self, indent_text):
        self.indent_text = indent_text or INDENT_STYLE_TEXT[DEFAULT_INDENT_STYLE]

    def _set_text_cursor_visible(self, cursor):
        self.setTextCursor(cursor)
        self.ensureCursorVisible()
        QTimer.singleShot(0, self.ensureCursorVisible)

    def insertFromMimeData(self, source):
        if source.hasImage():
            image = QImage(source.imageData())
            self.on_image_paste(image)
        elif source.hasText():
            self.insertPlainText(source.text())
        else:
            super().insertFromMimeData(source)

    def apply_line_spacing_to_document(self):
        self._apply_line_spacing_range(0, self.document().characterCount())

    def _apply_line_spacing_for_changed_range(self, position, chars_removed, chars_added):
        if self._applying_block_spacing:
            return

        span = max(chars_removed, chars_added, 1)
        self._apply_line_spacing_range(position, span)

    def _apply_line_spacing_range(self, position, span):
        doc = self.document()
        if doc is None or self._applying_block_spacing:
            return

        start_block = doc.findBlock(max(0, position))
        end_pos = min(max(0, position) + max(0, span), max(0, doc.characterCount() - 1))
        end_block = doc.findBlock(end_pos)

        if not start_block.isValid():
            start_block = doc.firstBlock()
        if not end_block.isValid():
            end_block = doc.lastBlock()
        if not start_block.isValid() or not end_block.isValid():
            return

        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        self._applying_block_spacing = True
        try:
            block = start_block
            while block.isValid():
                block_format = block.blockFormat()
                if (
                    block_format.lineHeight() != EDITOR_LINE_HEIGHT_PERCENT
                    or block_format.lineHeightType() != EDITOR_LINE_HEIGHT_TYPE
                ):
                    block_format.setLineHeight(
                        float(EDITOR_LINE_HEIGHT_PERCENT),
                        EDITOR_LINE_HEIGHT_TYPE,
                    )
                    cursor.setPosition(block.position())
                    cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
                    cursor.mergeBlockFormat(block_format)

                if block == end_block:
                    break
                block = block.next()
        finally:
            self._applying_block_spacing = False
            cursor.endEditBlock()

    def keyPressEvent(self, event):
        if event.key() in (
            Qt.Key.Key_PageUp,
            Qt.Key.Key_PageDown,
            Qt.Key.Key_Home,
            Qt.Key.Key_End,
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
        ):
            self._hold_preview_scroll_sync_briefly()
        if event.key() == Qt.Key.Key_Return and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self._handle_smart_enter()
            return
        elif event.key() == Qt.Key.Key_C and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            if self.textCursor().hasSelection():
                super().keyPressEvent(event)
            else:
                self.copy_line()
            return
        elif event.key() == Qt.Key.Key_X and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            if self.textCursor().hasSelection():
                super().keyPressEvent(event)
            else:
                self.cut_line()
            return
        elif event.key() == Qt.Key.Key_Tab and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self._handle_tab()
            return
        elif (
            event.key() == Qt.Key.Key_Backtab
            or event.key() == Qt.Key.Key_Tab and event.modifiers() == Qt.KeyboardModifier.ShiftModifier
        ):
            self._handle_shift_tab()
            return
        elif event.key() == Qt.Key.Key_Up and event.modifiers() == Qt.KeyboardModifier.AltModifier:
            self.move_lines_up()
            return
        elif event.key() == Qt.Key.Key_Down and event.modifiers() == Qt.KeyboardModifier.AltModifier:
            self.move_lines_down()
            return
        elif event.text() == '`':
            self._handle_backtick()
            return
        elif event.key() == Qt.Key.Key_B and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            self.format_bold()
            return
        elif event.key() == Qt.Key.Key_I and event.modifiers() == Qt.KeyboardModifier.ControlModifier:
            self.format_italic()
            return
        elif event.key() == Qt.Key.Key_K and event.modifiers() == (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            self.format_code_block()
            return
        elif event.key() == Qt.Key.Key_D and event.modifiers() == (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
            self.insert_current_date()
            return
        elif event.key() == Qt.Key.Key_D and event.modifiers() == (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            self.duplicate_lines_down()
            return
        
        super().keyPressEvent(event)

    def wheelEvent(self, event):
        self._hold_preview_scroll_sync_briefly()
        super().wheelEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.modifiers() & Qt.KeyboardModifier.AltModifier:
            link_url = self._link_at_position(self.cursorForPosition(event.pos()).position())
            if link_url:
                self.copy_link(link_url)
                return
        if event.button() == Qt.MouseButton.LeftButton and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            link_url = self._link_at_position(self.cursorForPosition(event.pos()).position())
            if link_url:
                self.open_link(link_url)
                return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        link_url = self._link_at_position(self.cursorForPosition(event.pos()).position())
        menu = self.createStandardContextMenu()
        if link_url:
            menu.insertSeparator(menu.actions()[0] if menu.actions() else None)
            copy_link_action = QAction(self._tr("Copy Link"), menu)
            copy_link_action.triggered.connect(lambda checked=False, url=link_url: self.copy_link(url))
            open_link_action = QAction(self._tr("Open Link"), menu)
            open_link_action.triggered.connect(lambda checked=False, url=link_url: self.open_link(url))
            menu.insertAction(menu.actions()[0] if menu.actions() else None, copy_link_action)
            menu.insertAction(copy_link_action, open_link_action)
            open_link_action.setEnabled(not link_url.startswith("#"))
        menu.exec(event.globalPos())
        menu.deleteLater()

    def copy_link(self, url):
        QApplication.clipboard().setText(url)

    def open_link(self, url):
        if not url or url.startswith("#"):
            return

        parsed_url = urlparse(url)
        if parsed_url.scheme:
            target = QUrl(url)
        else:
            base_path = self._link_base_path()
            if base_path:
                target_path = url
                fragment = ""
                if "#" in target_path:
                    target_path, fragment = target_path.split("#", 1)
                    fragment = f"#{fragment}"
                if target_path:
                    target = QUrl.fromLocalFile(
                        os.path.abspath(os.path.join(base_path, url_unquote(target_path)))
                    )
                    if fragment:
                        target.setFragment(fragment[1:])
                else:
                    return
            else:
                target = QUrl.fromUserInput(url)

        QDesktopServices.openUrl(target)

    def _link_at_position(self, position):
        text = self.toPlainText()
        if not text:
            return None

        lookup_position = max(0, min(python_index_from_utf16(text, position), len(text) - 1))
        for pattern, url_group in (
            (r"!?\[[^\]\n]*\]\(([^)\s]+)(?:\s+['\"][^'\"]*['\"])?\)", 1),
            (r"<((?:https?|ftp)://[^>\s]+|mailto:[^>\s]+)>", 1),
            (r"((?:https?|ftp)://[^\s<>()]+|mailto:[^\s<>()]+)", 1),
        ):
            for match in re.finditer(pattern, text):
                if match.start() <= lookup_position <= match.end():
                    return match.group(url_group).rstrip(".,;:")
        return None

    def _handle_smart_enter(self):
        cursor = self.textCursor()
        if not cursor.hasSelection():
            self._smart_enter_at_cursor()
            return
        # Enter replaces the selection, like a normal Enter, in one undo step.
        cursor.beginEditBlock()
        cursor.removeSelectedText()
        self.setTextCursor(cursor)
        self._smart_enter_at_cursor()
        cursor.endEditBlock()

    def _smart_enter_at_cursor(self):
        cursor = self.textCursor()
        block = cursor.block()
        line_text = block.text()
        doc = self.document()
        is_last_line = block.blockNumber() == doc.blockCount() - 1
        position_in_block = python_index_from_utf16(line_text, cursor.positionInBlock())
        indent = self._get_leading_whitespace(line_text)

        if indent and not line_text.strip():
            # Clear the whitespace and start a new line; selecting the whole block also took
            # the line break before it and removed the line.
            cursor.movePosition(cursor.MoveOperation.StartOfBlock)
            cursor.movePosition(cursor.MoveOperation.EndOfBlock, cursor.MoveMode.KeepAnchor)
            cursor.insertText("\n")
            self._set_text_cursor_visible(cursor)
            return

        if self._move_into_new_code_block(cursor, line_text, position_in_block):
            return

        list_text = line_text[len(indent):]

        checkbox_match = re.match(r'^(-\s+\[( |x|X)\]\s?)(.*)$', list_text)
        if checkbox_match:
            prefix = checkbox_match.group(1)
            content = checkbox_match.group(3)
            if not content.strip():
                cursor.movePosition(cursor.MoveOperation.StartOfLine)
                cursor.movePosition(cursor.MoveOperation.EndOfLine, cursor.MoveMode.KeepAnchor)
                cursor.removeSelectedText()
                if indent:
                    cursor.insertText(indent)
                self._set_text_cursor_visible(cursor)
                if not indent and not is_last_line:
                    cursor.insertText('\n')
                    self._set_text_cursor_visible(cursor)
            elif position_in_block < len(line_text):
                self._split_list_item(f'{indent}{prefix}', content, position_in_block, f'{indent}- [ ] ')
            else:
                cursor.movePosition(cursor.MoveOperation.EndOfLine)
                cursor.insertText(f'\n{indent}- [ ] ')
                self._set_text_cursor_visible(cursor)
            return

        # Check for bullet list
        bullet_match = re.match(r'^(-\s+)(.*)$', list_text)
        if bullet_match:
            prefix = bullet_match.group(1)
            content = bullet_match.group(2)
            if not content.strip():
                # Empty list item, exit list mode
                cursor.movePosition(cursor.MoveOperation.StartOfLine)
                cursor.movePosition(cursor.MoveOperation.EndOfLine, cursor.MoveMode.KeepAnchor)
                cursor.removeSelectedText()
                if indent:
                    cursor.insertText(indent)
                self._set_text_cursor_visible(cursor)
                if not indent and not is_last_line:
                    cursor.insertText('\n')
                    self._set_text_cursor_visible(cursor)
            elif position_in_block < len(line_text):
                self._split_list_item(f'{indent}{prefix}', content, position_in_block, f'{indent}{prefix}')
            else:
                # Continue list
                cursor.movePosition(cursor.MoveOperation.EndOfLine)
                cursor.insertText(f'\n{indent}{prefix}')
                self._set_text_cursor_visible(cursor)
            return

        # Check for numbered list
        match = re.match(r'^((\d+)\.\s+)(.*)$', list_text)
        if match:
            prefix = match.group(1)
            num = int(match.group(2))
            content = match.group(3)
            if not content.strip():
                # Empty numbered item, exit list mode
                cursor.movePosition(cursor.MoveOperation.StartOfLine)
                cursor.movePosition(cursor.MoveOperation.EndOfLine, cursor.MoveMode.KeepAnchor)
                cursor.removeSelectedText()
                if indent:
                    cursor.insertText(indent)
                self._set_text_cursor_visible(cursor)
                if not indent and not is_last_line:
                    cursor.insertText('\n')
                    self._set_text_cursor_visible(cursor)
            elif position_in_block < len(line_text):
                self._split_list_item(f'{indent}{prefix}', content, position_in_block, f'{indent}{num + 1}. ')
            else:
                # Continue numbered list
                cursor.movePosition(cursor.MoveOperation.EndOfLine)
                cursor.insertText(f'\n{indent}{num + 1}. ')
                self._set_text_cursor_visible(cursor)
            return

        if indent:
            cursor.insertText(f'\n{indent}')
            self._set_text_cursor_visible(cursor)
            return

        cursor.insertText('\n')
        self._set_text_cursor_visible(cursor)

    def _split_list_item(self, current_prefix, content, position_in_block, next_prefix):
        cursor = self.textCursor()
        split_offset = max(0, position_in_block - len(current_prefix))
        before_content = content[:split_offset]
        after_content = content[split_offset:]

        cursor.beginEditBlock()
        cursor.movePosition(cursor.MoveOperation.StartOfLine)
        cursor.movePosition(cursor.MoveOperation.EndOfLine, cursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        cursor.insertText(f"{current_prefix}{before_content}\n{next_prefix}{after_content}")
        cursor.setPosition(cursor.position() - utf16_length(after_content))
        self._set_text_cursor_visible(cursor)
        cursor.endEditBlock()

    def _handle_tab(self):
        cursor = self.textCursor()
        if cursor.hasSelection():
            self._indent_selected_lines(cursor)
            return

        block = cursor.block()
        line_text = block.text()

        if self._is_list_line(line_text):
            # Indent list item; the cursor keeps its place in the text, shifted by the change.
            column = cursor.positionInBlock()
            prefix_size = utf16_length(self._indent_prefix_for_line(line_text))
            leading = utf16_length(self._get_leading_whitespace(line_text))
            cursor.beginEditBlock()
            change = self._indent_block(block)
            cursor.endEditBlock()
            shift = change if column > leading else prefix_size
            cursor.setPosition(block.position() + max(0, column + shift))
            self._set_text_cursor_visible(cursor)
        else:
            # Default tab
            cursor.insertText(self._indent_prefix_for_line(line_text))

    def _handle_shift_tab(self):
        cursor = self.textCursor()
        if cursor.hasSelection():
            self._unindent_selected_lines(cursor)
            return

        block = cursor.block()
        line_text = block.text()

        # Remove one indentation unit from the start of the line; the cursor keeps its place.
        column = cursor.positionInBlock()
        chars_to_remove = self._unindent_char_count(line_text)
        cursor.beginEditBlock()
        cursor.setPosition(block.position())
        for _ in range(chars_to_remove):
            cursor.deleteChar()
        cursor.endEditBlock()
        cursor.setPosition(block.position() + max(0, column - chars_to_remove))
        self._set_text_cursor_visible(cursor)

    def _selected_block_range(self, cursor):
        selection_start = cursor.selectionStart()
        selection_end = cursor.selectionEnd()
        start_block = self.document().findBlock(selection_start)
        end_block = self.document().findBlock(selection_end)
        if (
            selection_end > selection_start
            and selection_end == end_block.position()
            and end_block.previous().isValid()
        ):
            end_block = end_block.previous()
        return start_block, end_block, selection_start, selection_end

    def _indent_prefix_for_line(self, line_text):
        return self.indent_text

    def _is_list_line(self, line_text):
        return bool(re.match(r'^\s*[-+*]\s+', line_text) or self._ordered_list_match(line_text))

    def _ordered_list_match(self, line_text):
        # "1." and "1.item" are list markers, but "3.14" and "2026.10.17" are not.
        return re.match(r'^(\s*)(\d+)(\.)(?!\d)(\s*)', line_text)

    def _unindent_char_count(self, line_text):
        if not line_text:
            return 0
        if self.indent_text == '\t' and line_text.startswith('\t'):
            return 1
        if line_text.startswith('\t'):
            return 1
        space_match = re.match(r'^( +)', line_text)
        if space_match:
            leading_spaces = len(space_match.group(1))
            if re.match(r'^ +(?:[-+*]|\d+\.)\s+', line_text):
                if self.indent_text == '\t':
                    return min(4, leading_spaces)
                indent_width = len(self.indent_text)
                if indent_width == 2 and leading_spaces % 3 == 0:
                    return min(3, leading_spaces)
                return min(indent_width, leading_spaces)
            if self.indent_text != '\t' and line_text.startswith(self.indent_text):
                return len(self.indent_text)
            if leading_spaces >= 4 and len(self.indent_text) <= 4:
                return min(4, leading_spaces)
            if leading_spaces >= 2:
                return min(2, leading_spaces)
            return 1
        if line_text.startswith(' '):
            return 1
        return 0

    def _indent_selected_lines(self, cursor):
        start_block, end_block, selection_start, selection_end = self._selected_block_range(cursor)
        block = start_block
        inserted_count = 0
        ordered_counter = None
        ordered_indent = None

        cursor.beginEditBlock()
        while block.isValid() and block.blockNumber() <= end_block.blockNumber():
            ordered_match = self._ordered_list_match(block.text())
            ordered_number = None
            if ordered_match:
                current_indent = ordered_match.group(1)
                if ordered_counter is None or current_indent != ordered_indent:
                    ordered_counter = 1
                    ordered_indent = current_indent
                else:
                    ordered_counter += 1
                ordered_number = ordered_counter
            else:
                ordered_counter = None
                ordered_indent = None

            inserted_count += self._indent_block(block, ordered_number=ordered_number)
            block = block.next()
        cursor.endEditBlock()

        cursor.setPosition(selection_start)
        cursor.setPosition(selection_end + inserted_count, QTextCursor.MoveMode.KeepAnchor)
        self._set_text_cursor_visible(cursor)

    def _indent_block(self, block, ordered_number=None):
        line_text = block.text()
        prefix = self._indent_prefix_for_line(line_text)
        edit_cursor = QTextCursor(block)
        edit_cursor.insertText(prefix)
        change_count = len(prefix)

        numbered_match = self._ordered_list_match(line_text)
        if numbered_match:
            next_number = ordered_number or 1
            next_marker = f'{next_number}. '
            marker_length = (
                len(numbered_match.group(2))
                + len(numbered_match.group(3))
                + len(numbered_match.group(4))
            )
            number_start = block.position() + len(prefix) + len(numbered_match.group(1))
            edit_cursor.setPosition(number_start)
            edit_cursor.setPosition(
                number_start + marker_length,
                QTextCursor.MoveMode.KeepAnchor,
            )
            edit_cursor.insertText(next_marker)
            change_count += len(next_marker) - marker_length

        return change_count

    def _unindent_selected_lines(self, cursor):
        start_block, end_block, selection_start, selection_end = self._selected_block_range(cursor)
        block = start_block
        removed_count = 0

        cursor.beginEditBlock()
        while block.isValid() and block.blockNumber() <= end_block.blockNumber():
            next_block = block.next()
            chars_to_remove = self._unindent_char_count(block.text())
            if chars_to_remove:
                edit_cursor = QTextCursor(block)
                for _ in range(chars_to_remove):
                    edit_cursor.deleteChar()
                removed_count += chars_to_remove
            block = next_block
        cursor.endEditBlock()

        cursor.setPosition(selection_start)
        cursor.setPosition(max(selection_start, selection_end - removed_count), QTextCursor.MoveMode.KeepAnchor)
        self._set_text_cursor_visible(cursor)

    def format_bold(self):
        self._toggle_inline_marker("**")

    def format_italic(self):
        self._toggle_inline_marker("*")

    def format_inline_code(self):
        self._toggle_inline_marker("`")

    def _marker_at(self, position, marker):
        # True when exactly this marker sits at position; a lone "*" next to another "*" is part
        # of "**" (bold), not italic.
        doc = self.document()
        if position < 0 or position + len(marker) > doc.characterCount() - 1:
            return False
        if "".join(doc.characterAt(position + offset) for offset in range(len(marker))) != marker:
            return False
        if marker == "*":
            return doc.characterAt(position - 1) != "*" and doc.characterAt(position + 1) != "*"
        return True

    def _toggle_inline_marker(self, marker):
        # Wrap the selection and keep it selected, so pressing the shortcut again removes the
        # markers again (selected with the text or just around it).
        cursor = self.textCursor()
        size = len(marker)
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        selected = cursor.selectedText()
        cursor.beginEditBlock()
        if cursor.hasSelection() and self._marker_at(start - size, marker) and self._marker_at(end, marker):
            for position in (end, start - size):
                cursor.setPosition(position)
                cursor.setPosition(position + size, QTextCursor.MoveMode.KeepAnchor)
                cursor.removeSelectedText()
            new_start, new_end = start - size, end - size
        elif (
            cursor.hasSelection()
            and len(selected) >= 2 * size + 1
            and self._marker_at(start, marker)
            and self._marker_at(end - size, marker)
        ):
            inner = selected[size:-size]
            cursor.insertText(inner)
            new_start, new_end = start, start + utf16_length(inner)
        elif not cursor.hasSelection() and self._marker_at(start - size, marker) and self._marker_at(start, marker):
            cursor.setPosition(start - size)
            cursor.setPosition(start + size, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
            new_start = new_end = start - size
        else:
            cursor.insertText(f"{marker}{selected}{marker}")
            new_start = start + size
            new_end = new_start + utf16_length(selected)
        cursor.endEditBlock()
        cursor.setPosition(new_start)
        cursor.setPosition(new_end, QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)

    def format_underline(self):
        cursor = self.textCursor()
        if cursor.hasSelection():
            text = cursor.selectedText()
            cursor.removeSelectedText()
            cursor.insertText(f'<u>{text}</u>')
        else:
            cursor.insertText('<u></u>')
            cursor.movePosition(cursor.MoveOperation.Left, cursor.MoveMode.MoveAnchor, 4)
            self.setTextCursor(cursor)

    def _handle_backtick(self):
        cursor = self.textCursor()
        if cursor.hasSelection():
            self.format_inline_code()
        else:
            # Insert single backtick
            cursor.insertText('`')
            self.setTextCursor(cursor)
            
            # Check if we now have three consecutive backticks
            self._check_for_triple_backtick()

    def _check_for_triple_backtick(self):
        cursor = self.textCursor()
        block = cursor.block()
        line_text = block.text()
        pos = python_index_from_utf16(line_text, cursor.positionInBlock())

        # Get the three characters before cursor
        if pos >= 3:
            before_text = line_text[max(0, pos - 3):pos]
            if before_text == '```':
                # Check if preceded by whitespace or at start of line
                if (pos == 3 or line_text[pos - 4].isspace()) and not self._inside_code_fence(block):
                    # Delete the three backticks
                    cursor.movePosition(cursor.MoveOperation.Left, cursor.MoveMode.MoveAnchor, 3)
                    cursor.movePosition(cursor.MoveOperation.Right, cursor.MoveMode.KeepAnchor, 3)
                    cursor.removeSelectedText()
                    self.setTextCursor(cursor)

                    # Insert the code block and stay on the opening fence, so a language name
                    # ("```py") can follow; Enter then moves into the empty body line.
                    cursor.insertText('```\n\n```')
                    cursor.movePosition(cursor.MoveOperation.Up)
                    cursor.movePosition(cursor.MoveOperation.Up)
                    cursor.movePosition(cursor.MoveOperation.EndOfLine)
                    self.setTextCursor(cursor)

    def _inside_code_fence(self, block):
        # True when an unclosed ``` or ~~~ fence is above this line; typing ``` there closes it.
        opening = None
        previous = self.document().firstBlock()
        while previous.isValid() and previous != block:
            fence = re.match(r"^\s*(`{3,}|~{3,})(.*)$", previous.text())
            if fence:
                marker = fence.group(1)
                if opening is None:
                    opening = marker
                elif marker[0] == opening[0] and len(marker) >= len(opening) and not fence.group(2).strip():
                    opening = None
            previous = previous.next()
        return opening is not None

    def _move_into_new_code_block(self, cursor, line_text, position_in_block):
        # On the opening fence of an empty code block ("```py", empty line, "```"), Enter moves
        # into the body instead of adding another line.
        if position_in_block != len(line_text) or not re.match(r"^\s*(`{3,}|~{3,})[^`]*$", line_text):
            return False
        body = cursor.block().next()
        closing = body.next()
        if not (body.isValid() and closing.isValid() and not body.text().strip()):
            return False
        if not re.match(r"^\s*(`{3,}|~{3,})\s*$", closing.text()) or self._inside_code_fence(cursor.block()):
            return False
        cursor.setPosition(body.position() + utf16_length(body.text()))
        self._set_text_cursor_visible(cursor)
        return True

    def format_code_block(self):
        cursor = self.textCursor()
        if cursor.hasSelection():
            text = cursor.selectedText()
            cursor.removeSelectedText()
            cursor.insertText(f'```\n{text}\n```')
        else:
            cursor.insertText('```\n\n```')
            cursor.movePosition(cursor.MoveOperation.Up)
            cursor.movePosition(cursor.MoveOperation.EndOfLine)
            self.setTextCursor(cursor)

    def insert_current_date(self):
        cursor = self.textCursor()
        cursor.insertText(QDate.currentDate().toString("yyyy-MM-dd"))

    def insert_current_time(self):
        cursor = self.textCursor()
        cursor.insertText(QTime.currentTime().toString("HH:mm"))
        self.setTextCursor(cursor)

    def insert_current_date_time(self):
        cursor = self.textCursor()
        cursor.insertText(
            f"{QDate.currentDate().toString('yyyy-MM-dd')} {QTime.currentTime().toString('HH:mm:ss')}"
        )
        self.setTextCursor(cursor)

    def insert_markdown_text(self, text):
        cursor = self.textCursor()
        cursor.insertText(text)
        self.setTextCursor(cursor)

    def copy_line(self):
        line_text, _ = self._selected_line_range()
        QApplication.clipboard().setText(line_text)

    def cut_line(self):
        line_text, (start_pos, end_pos) = self._selected_line_range()
        QApplication.clipboard().setText(line_text)

        view_state = self._capture_view_state()
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.setPosition(start_pos)
        cursor.setPosition(end_pos, cursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self._restore_view_state(view_state)

    def move_lines_up(self):
        self._move_selected_lines(-1)

    def move_lines_down(self):
        self._move_selected_lines(1)

    def duplicate_lines_down(self):
        text, (_, end_pos) = self._selected_line_range()
        view_state = self._capture_view_state()
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.setPosition(end_pos)

        insert_text = text
        if end_pos > 0:
            doc_text = self.toPlainText()
            if end_pos >= len(doc_text) or doc_text[end_pos - 1] != "\n":
                insert_text = "\n" + insert_text

        cursor.insertText(insert_text)

        new_start = end_pos + (len(insert_text) - len(text))
        new_cursor = self.textCursor()
        new_cursor.setPosition(new_start)
        new_cursor.setPosition(new_start + len(text), new_cursor.MoveMode.KeepAnchor)
        self.setTextCursor(new_cursor)
        cursor.endEditBlock()
        self._restore_view_state(view_state)

    def _selected_line_range(self):
        cursor = self.textCursor()
        doc = self.document()

        start_pos = cursor.selectionStart() if cursor.hasSelection() else cursor.position()
        end_pos = cursor.selectionEnd() if cursor.hasSelection() else cursor.position()

        start_block = doc.findBlock(start_pos)
        end_block = doc.findBlock(end_pos)

        if cursor.hasSelection() and end_pos > start_pos and end_pos == end_block.position():
            end_block = end_block.previous()

        if not end_block.isValid():
            end_block = start_block

        start_pos = start_block.position()
        last_block_number = end_block.blockNumber()
        if last_block_number < doc.blockCount() - 1:
            end_pos = doc.findBlockByNumber(last_block_number + 1).position()
        else:
            end_pos = doc.characterCount() - 1

        range_cursor = self.textCursor()
        range_cursor.setPosition(start_pos)
        range_cursor.setPosition(end_pos, range_cursor.MoveMode.KeepAnchor)
        return range_cursor.selectedText().replace("\u2029", "\n"), (start_pos, end_pos)

    def _move_selected_lines(self, direction):
        doc = self.document()
        full_text = self.toPlainText()
        view_state = self._capture_view_state()
        original_cursor = self.textCursor()
        _, (start_pos, end_pos) = self._selected_line_range()
        anchor_offset = original_cursor.anchor() - start_pos
        position_offset = original_cursor.position() - start_pos

        start_block = doc.findBlock(start_pos)
        end_lookup_pos = max(start_pos, end_pos - 1)
        end_block = doc.findBlock(end_lookup_pos)

        if direction < 0:
            previous_block = start_block.previous()
            if not previous_block.isValid():
                return
            replace_start = previous_block.position()
            replace_end = end_pos
            moved_text = full_text[start_pos:end_pos]
            adjacent_text = full_text[replace_start:start_pos]
            # Moving the last line up: it has no line break of its own, so take the one from above.
            if moved_text and not moved_text.endswith("\n") and adjacent_text.endswith("\n"):
                moved_text += "\n"
                adjacent_text = adjacent_text[:-1]
            replacement_text = moved_text + adjacent_text
            selection_start = replace_start
            selection_end = replace_start + len(moved_text)
        else:
            next_block = end_block.next()
            if not next_block.isValid():
                return
            replace_start = start_pos
            if next_block.blockNumber() < doc.blockCount() - 1:
                replace_end = doc.findBlockByNumber(next_block.blockNumber() + 1).position()
            else:
                replace_end = len(full_text)
            moved_text = full_text[start_pos:end_pos]
            adjacent_text = full_text[end_pos:replace_end]
            if adjacent_text and not adjacent_text.endswith("\n") and moved_text.endswith("\n"):
                adjacent_text += "\n"
                moved_text = moved_text[:-1]
            replacement_text = adjacent_text + moved_text
            selection_start = start_pos + len(adjacent_text)
            selection_end = selection_start + len(moved_text)

        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.setPosition(replace_start)
        cursor.setPosition(replace_end, cursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        cursor.insertText(replacement_text)
        self._renumber_ordered_lists(replace_start, replace_start + len(replacement_text))

        new_cursor = self.textCursor()
        moved_length = len(moved_text)
        new_anchor = selection_start + max(0, min(anchor_offset, moved_length))
        new_position = selection_start + max(0, min(position_offset, moved_length))
        new_cursor.setPosition(new_anchor)
        if original_cursor.hasSelection():
            new_cursor.setPosition(new_position, new_cursor.MoveMode.KeepAnchor)
        else:
            new_cursor.setPosition(new_position)
        self.setTextCursor(new_cursor)

        cursor.endEditBlock()
        self._restore_view_state(view_state)

    def _renumber_ordered_lists(self, changed_start=None, changed_end=None):
        # Renumber only the ordered lists next to the changed text. Numbered lines elsewhere,
        # inside code fences, and the spacing after each number are left alone, and each list
        # level keeps its lowest number as its start (so a list starting at 5 stays at 5).
        doc = self.document()
        runs = []
        current_run = []
        in_fence = False
        block = doc.firstBlock()
        while block.isValid():
            text = block.text()
            ordered_match = None
            if re.match(r'^\s*(```|~~~)', text):
                in_fence = not in_fence
            elif not in_fence:
                ordered_match = self._ordered_list_match(text)
            if ordered_match:
                current_run.append((block, ordered_match))
            elif current_run:
                runs.append(current_run)
                current_run = []
            block = block.next()
        if current_run:
            runs.append(current_run)

        if changed_start is not None:
            first_block = doc.findBlock(changed_start)
            last_block = doc.findBlock(max(changed_start, changed_end - 1))
            if first_block.previous().isValid():
                first_block = first_block.previous()
            if last_block.next().isValid():
                last_block = last_block.next()
            first_number, last_number = first_block.blockNumber(), last_block.blockNumber()
            runs = [
                run for run in runs
                if run[0][0].blockNumber() <= last_number and run[-1][0].blockNumber() >= first_number
            ]

        cursor = QTextCursor(doc)
        for run in runs:
            groups = []
            levels = []
            items = []
            for block, ordered_match in run:
                indent = ordered_match.group(1)
                while levels and len(levels[-1][0]) > len(indent):
                    levels.pop()
                while levels and levels[-1][0] != indent and len(levels[-1][0]) >= len(indent):
                    levels.pop()
                if not (levels and levels[-1][0] == indent):
                    groups.append([])
                    levels.append((indent, len(groups) - 1))
                group_index = levels[-1][1]
                groups[group_index].append(int(ordered_match.group(2)))
                items.append((block, ordered_match, group_index, len(groups[group_index]) - 1))

            starts = [min(numbers) for numbers in groups]
            for block, ordered_match, group_index, offset in items:
                number = str(starts[group_index] + offset)
                if number == ordered_match.group(2):
                    continue
                number_start = block.position() + len(ordered_match.group(1))
                cursor.setPosition(number_start)
                cursor.setPosition(number_start + len(ordered_match.group(2)), QTextCursor.MoveMode.KeepAnchor)
                cursor.insertText(number)


class MarkdownHighlighter(QSyntaxHighlighter):
    CODE_BLOCK_STATE = 1

    def __init__(self, document, theme_mode="light"):
        super().__init__(document)
        self.theme_mode = theme_mode
        self._build_formats()

    def set_theme_mode(self, theme_mode):
        if theme_mode == self.theme_mode:
            return
        self.theme_mode = theme_mode
        self._build_formats()
        self.rehighlight()

    def _build_formats(self):
        dark = self.theme_mode == "dark"

        def make_format(*, foreground=None, background=None, bold=False, italic=False, underline=False):
            text_format = QTextCharFormat()
            if foreground is not None:
                text_format.setForeground(QColor(foreground))
            if background is not None:
                text_format.setBackground(QColor(background))
            if bold:
                text_format.setFontWeight(QFont.Weight.Bold)
            if italic:
                text_format.setFontItalic(True)
            if underline:
                text_format.setFontUnderline(True)
            return text_format

        self.heading_line_formats = {
            1: make_format(foreground="#1d4ed8" if not dark else "#93c5fd", bold=True),
            2: make_format(foreground="#2563eb" if not dark else "#7dd3fc", bold=True),
            3: make_format(foreground="#0f766e" if not dark else "#5eead4", bold=True),
            4: make_format(foreground="#7c3aed" if not dark else "#c4b5fd", bold=True),
            5: make_format(foreground="#9333ea" if not dark else "#d8b4fe", bold=True),
            6: make_format(foreground="#a16207" if not dark else "#fcd34d", bold=True),
        }
        self.heading_marker_format = make_format(foreground="#94a3b8" if not dark else "#6b7280", bold=True)
        self.list_marker_format = make_format(foreground="#0284c7" if not dark else "#7dd3fc", bold=True)
        self.checkbox_format = make_format(foreground="#059669" if not dark else "#86efac", bold=True)
        self.quote_format = make_format(foreground="#6b7280" if not dark else "#9ca3af", italic=True)
        self.quote_marker_format = make_format(foreground="#94a3b8" if not dark else "#6b7280", bold=True)
        self.code_block_format = make_format(
            foreground="#f8fafc" if not dark else "#f8fafc",
        )
        self.code_fence_format = make_format(
            foreground="#cbd5e1" if not dark else "#cbd5e1",
            bold=True,
        )
        self.inline_code_format = make_format(
            foreground="#b45309" if not dark else "#fdba74",
            background="#f3f4f6" if not dark else "#1f2937",
        )
        self.emphasis_marker_format = make_format(foreground="#94a3b8" if not dark else "#6b7280")
        self.bold_text_format = make_format(foreground="#111827" if not dark else "#f9fafb", bold=True)
        self.italic_text_format = make_format(foreground="#1f2937" if not dark else "#e5e7eb", italic=True)
        self.link_text_format = make_format(foreground="#2563eb" if not dark else "#93c5fd", underline=True)
        self.link_url_format = make_format(foreground="#7c3aed" if not dark else "#c4b5fd", underline=True)
        self.image_alt_format = make_format(foreground="#0f766e" if not dark else "#5eead4")
        self.image_url_format = make_format(foreground="#b45309" if not dark else "#fdba74")
        self.rule_format = make_format(foreground="#94a3b8" if not dark else "#6b7280", bold=True)

    def _apply_match_format(self, text, pattern, groups):
        for match in re.finditer(pattern, text):
            for group_index, text_format in groups:
                start, end = match.span(group_index)
                if end > start:
                    self.setFormat(start, end - start, text_format)

    @classmethod
    def _fence_state(cls, marker):
        # Inside a code block the state also records the opening fence ("````" or "~~~"), because
        # only a fence of the same character and at least the same length closes it.
        return cls.CODE_BLOCK_STATE + 2 * len(marker) + (1 if marker[0] == "~" else 0)

    def highlightBlock(self, text):
        self.setCurrentBlockState(0)
        previous_state = self.previousBlockState()
        fence_match = re.match(r"^(\s*)(`{3,}|~{3,})(.*)$", text)

        if previous_state >= self.CODE_BLOCK_STATE:
            self.setFormat(0, len(text), self.code_block_format)
            opening_length, opening_tilde = divmod(previous_state - self.CODE_BLOCK_STATE, 2)
            closes = (
                fence_match
                and (fence_match.group(2)[0] == "~") == bool(opening_tilde)
                and len(fence_match.group(2)) >= opening_length
                and not fence_match.group(3).strip()
            )
            if closes:
                self.setFormat(0, len(text), self.code_fence_format)
                self.setCurrentBlockState(0)
            else:
                self.setCurrentBlockState(previous_state)
            return

        if fence_match:
            self.setFormat(0, len(text), self.code_fence_format)
            self.setCurrentBlockState(self._fence_state(fence_match.group(2)))
            return

        heading_match = re.match(r"^(#{1,6})(\s+)(.*)$", text)
        if heading_match:
            level = len(heading_match.group(1))
            self.setFormat(0, len(text), self.heading_line_formats[level])
            self.setFormat(0, len(heading_match.group(1)), self.heading_marker_format)
            return

        if re.fullmatch(r"\s{0,3}([-*_])(?:\s*\1){2,}\s*", text):
            self.setFormat(0, len(text), self.rule_format)
            return

        quote_match = re.match(r"^(\s*>\s?)(.*)$", text)
        if quote_match:
            marker_length = len(quote_match.group(1))
            self.setFormat(0, len(text), self.quote_format)
            self.setFormat(0, marker_length, self.quote_marker_format)

        list_match = re.match(r"^(\s*)([-+*]|\d+[.)])(\s+)", text)
        if list_match:
            marker_start = len(list_match.group(1))
            marker_length = len(list_match.group(2))
            self.setFormat(marker_start, marker_length, self.list_marker_format)
            checkbox_match = re.match(r"^(\s*(?:[-+*]|\d+[.)])\s+)(\[(?: |x|X)\])", text)
            if checkbox_match:
                checkbox_start = len(checkbox_match.group(1))
                self.setFormat(checkbox_start, len(checkbox_match.group(2)), self.checkbox_format)

        self._apply_match_format(text, r"(`+)([^`].*?)(\1)", [
            (1, self.emphasis_marker_format),
            (2, self.inline_code_format),
            (3, self.emphasis_marker_format),
        ])
        # Bold text first, then both markers, so the markers keep their own colour.
        for match in re.finditer(r"(\*\*|__)(?=\S)((?:(?!\1).)+?[*_]*)(?<=\S)\1", text):
            marker_length = len(match.group(1))
            self.setFormat(match.start(), match.end() - match.start(), self.bold_text_format)
            self.setFormat(match.start(), marker_length, self.emphasis_marker_format)
            self.setFormat(match.end() - marker_length, marker_length, self.emphasis_marker_format)
        self._apply_match_format(text, r"(?<!\*)\*(?!\*)(?=\S)([^*]+?)(?<=\S)\*(?!\*)|(?<!_)_(?!_)(?=\S)([^_]+?)(?<=\S)_(?!_)", [
            (1, self.italic_text_format),
            (2, self.italic_text_format),
        ])
        self._apply_match_format(text, r"(!\[)([^\]]*)(\]\()([^)]+)(\))", [
            (1, self.emphasis_marker_format),
            (2, self.image_alt_format),
            (3, self.emphasis_marker_format),
            (4, self.image_url_format),
            (5, self.emphasis_marker_format),
        ])
        self._apply_match_format(text, r"(?<!!)(\[)([^\]]+)(\]\()([^)]+)(\))", [
            (1, self.emphasis_marker_format),
            (2, self.link_text_format),
            (3, self.emphasis_marker_format),
            (4, self.link_url_format),
            (5, self.emphasis_marker_format),
        ])
        self._apply_match_format(text, r"(<)((?:https?|ftp)://[^>\s]+|mailto:[^>\s]+)(>)", [
            (1, self.emphasis_marker_format),
            (2, self.link_url_format),
            (3, self.emphasis_marker_format),
        ])
        self._apply_match_format(text, r"(?<![\](<])((?:https?|ftp)://[^\s<>()]+|mailto:[^\s<>()]+)", [
            (1, self.link_url_format),
        ])


class PreviewBridge(QObject):
    def __init__(self, copy_text_handler, checkbox_toggle_handler, parent=None):
        super().__init__(parent)
        self._copy_text_handler = copy_text_handler
        self._checkbox_toggle_handler = checkbox_toggle_handler

    @Slot(str)
    def copyText(self, text):
        self._copy_text_handler(text)

    @Slot(int, bool)
    def toggleCheckbox(self, index, checked):
        self._checkbox_toggle_handler(index, checked)


ASTRAL_CHARACTER_PATTERN = re.compile("[\U00010000-\U0010FFFF]")


def utf16_length(text):
    return len(text.encode("utf-16-le")) // 2


def python_index_from_utf16(text, offset):
    # Qt positions count UTF-16 code units; an emoji outside the BMP is two units but one Python character.
    if not ASTRAL_CHARACTER_PATTERN.search(text):
        return max(0, min(offset, len(text)))
    units = 0
    for index, character in enumerate(text):
        if units >= offset:
            return index
        units += 2 if ord(character) > 0xFFFF else 1
    return len(text)


WINDOWS_DRIVE_PATH_PATTERN = re.compile(r"^[A-Za-z]:(?:/|\\|%5[Cc])")


TREE_NAVIGATION_KEYS = {
    Qt.Key.Key_Up,
    Qt.Key.Key_Down,
    Qt.Key.Key_PageUp,
    Qt.Key.Key_PageDown,
    Qt.Key.Key_Home,
    Qt.Key.Key_End,
}


class PreviewBareUrlLinkifier(HTMLParser):
    URL_PATTERN = re.compile(r"(?P<url>(?:https?|ftp)://[^\s<>()]+|mailto:[^\s<>()]+)")
    SKIP_TAGS = {"a", "code", "pre", "script", "style"}

    def __init__(self):
        # Decoded text arrives in one piece, so "&amp;" no longer splits a URL; it is re-escaped below.
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        self.parts.append(self.get_starttag_text())
        if tag.lower() in self.SKIP_TAGS:
            self._skip_depth += 1

    def handle_startendtag(self, tag, attrs):
        self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        self.parts.append(f"</{tag}>")
        if tag.lower() in self.SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data):
        if self._skip_depth:
            self.parts.append(html_escape(data))
            return
        position = 0
        for match in self.URL_PATTERN.finditer(data):
            self.parts.append(html_escape(data[position:match.start()]))
            self.parts.append(self._link_replacement(match))
            position = match.end()
        self.parts.append(html_escape(data[position:]))

    def handle_comment(self, data):
        self.parts.append(f"<!--{data}-->")

    def _link_replacement(self, match):
        url = match.group("url")
        trailing = ""
        while url and url[-1] in ".,;:":
            trailing = url[-1] + trailing
            url = url[:-1]
        safe_url = html_escape(url, quote=True)
        return f'<a href="{safe_url}">{html_escape(url)}</a>{html_escape(trailing)}'

    def result(self):
        return "".join(self.parts)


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
        if workspace_dir and MainWindow._is_inside_folder(os.path.abspath(path), os.path.abspath(workspace_dir)):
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


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("TestLog Editor", "TestLog Editor")
        self.current_language = self.settings.value("language", self._default_language(), type=str)
        self.editor_font_size = int(self.settings.value("editor_font_size", 12))
        self.theme_mode = self.settings.value("theme_mode", "light", type=str)
        self.indent_style = self._load_indent_style()
        self.setWindowTitle("TestLog Editor")
        self.setWindowIcon(multi_icon_from_svg(APP_ICON_SVG))
        self.resize(1400, 800)

        self.current_file = None
        self.workspace_dir = None
        self.text_tool_dialog = None
        self.diff_window = None
        self.history_window = None
        # Version history: the pinned start version of the open note's session, and a request
        # (from restoring a version) to keep the next replaced text regardless of the timing rule.
        self._session_start_stamp = None
        self._force_history_record = False
        self.pinned_files = self._load_pinned_files()
        self.pinned_paths = set(self.pinned_files)
        self.current_status = DEFAULT_TESTLOG_STATUS
        self.sort_mode = SortMode.NAME
        self.view_mode = ViewMode.SINGLE
        self._syncing_scrollbars = False
        self._pending_preview_scroll_ratio = 0.0
        self._preview_loaded = False
        self._preview_base_url = QUrl()
        self._pending_preview_body_html = ""
        self._preview_shell_key = None
        # The preview (Qt WebEngine, i.e. Chromium) is created when it is first shown; see
        # _ensure_preview. While it is hidden, update_preview only marks it out of date.
        self.preview = None
        self._preview_stale = True
        self.fulltext_index = {}
        self.fulltext_indexing = False
        self.fulltext_index_progress = (0, 0)
        self.fulltext_index_generation = 0
        self.fulltext_index_overrides = {}
        self.fulltext_search_dialog = None
        self.recent_files_switcher = None
        self.modal_overlay = None
        self.fulltext_index_signals = FullTextIndexSignals(self)
        self.fulltext_index_signals.progress.connect(self._on_fulltext_index_progress)
        self.fulltext_index_signals.complete.connect(self._on_fulltext_index_complete)
        self.md_parser = MarkdownIt("commonmark", {"html": False}).enable("table")
        if tasklists_plugin is not None:
            self.md_parser.use(tasklists_plugin)
        self._new_session()

        self._setup_ui()
        self.set_sort(self._load_sort_mode())
        self.refresh_pinned()
        geometry = self.settings.value("geometry")
        if geometry:
            self.restoreGeometry(geometry)
        self._setup_menu()
        self._setup_toolbar()
        # Every change of the open file also changes the window title, so follow that.
        self.windowTitleChanged.connect(lambda _title: self._refresh_note_header())
        self.view_mode = self._load_view_mode()
        self.action_split_view.setChecked(self.view_mode == ViewMode.SPLIT)
        self.set_split_mode(self.view_mode == ViewMode.SPLIT)
        self._configure_focus_navigation()
        self._apply_theme()
        self._retranslate_ui()
        self._load_last_workspace()

    def _default_language(self):
        return "sv" if os.environ.get("LANG", "").lower().startswith("sv") else "en"

    def _tr(self, text):
        return TRANSLATIONS.get(self.current_language, {}).get(text, text)

    def _with_mnemonic(self, text):
        return f"&{text}" if text else text

    def _window_title(self, filename=None):
        base = f"{self._tr('TestLog Editor')} {get_version_info()['version']}"
        if filename:
            return f"{base} - {filename}"
        return base

    def _editor_link_base_path(self):
        if self.current_file:
            return os.path.dirname(self.current_file)
        return self.workspace_dir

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

    def _sanitize_preview_url(self, value, attribute_name):
        # Network paths (//host/x or \\host\x) would make Windows contact a share and send the user's login.
        if value.startswith(("//", "\\\\")) or value.lower().startswith("%5c%5c"):
            return ""
        # C:\x.png (rendered as C:%5Cx.png) and C:/x.png would otherwise be read as a "c:" URL scheme.
        if WINDOWS_DRIVE_PATH_PATTERN.match(value):
            return "file:///" + url_quote(url_unquote(value).replace("\\", "/"), safe="/:")
        parsed = urlparse(value)
        scheme = parsed.scheme.lower()
        if not scheme:
            return value
        if scheme == "file":
            return value
        if attribute_name == "src" and value.lower().startswith("data:image/"):
            return value
        if attribute_name == "href" and scheme in {"http", "https", "ftp", "mailto"}:
            return value
        return ""

    def _sanitize_preview_html(self, html):
        html = re.sub(
            r"<\s*(script|iframe|object|embed|form|svg|math)[^>]*>.*?<\s*/\s*\1\s*>",
            "",
            html,
            flags=re.IGNORECASE | re.DOTALL,
        )
        html = re.sub(
            r"<\s*(meta|link|base)[^>]*>",
            "",
            html,
            flags=re.IGNORECASE,
        )
        # Rewrite attributes inside tags only. Raw HTML is disabled, so every tag here comes from
        # the renderer; running these patterns over the whole page also cut ordinary text such as
        # "one = 1" or "href='x'".
        return re.sub(r"<[A-Za-z][^>]*>", self._sanitize_preview_tag, html)

    def _sanitize_preview_tag(self, match):
        tag = re.sub(
            r"\s+on[a-z0-9_-]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)",
            "",
            match.group(0),
            flags=re.IGNORECASE,
        )

        def replace_url_attr(attr_match):
            attribute_name = attr_match.group("attr").lower()
            quote = attr_match.group("quote")
            safe_value = self._sanitize_preview_url(attr_match.group("value"), attribute_name)
            return f' {attribute_name}={quote}{safe_value}{quote}'

        return re.sub(
            r"\s(?P<attr>href|src)\s*=\s*(?P<quote>[\"'])(?P<value>.*?)(?P=quote)",
            replace_url_attr,
            tag,
            flags=re.IGNORECASE | re.DOTALL,
        )

    def _set_language(self, language_code):
        if language_code == self.current_language:
            return
        self.current_language = language_code
        self.settings.setValue("language", language_code)
        self._retranslate_ui()

    def _new_session(self, session_dir=None):
        # Each note gets a temporary folder for its images; remove the previous one, which
        # otherwise stayed behind in the temp folder with the note's text and images.
        previous_session = getattr(self, "session_dir", None)
        self.session_dir = session_dir or tempfile.mkdtemp(prefix="testlog_")
        if previous_session and os.path.normcase(previous_session) != os.path.normcase(self.session_dir):
            shutil.rmtree(previous_session, ignore_errors=True)
        self.images_dir = os.path.join(self.session_dir, "images")
        os.makedirs(self.images_dir, exist_ok=True)
        # Earlier versions of the open note (note_history.py), unpacked from its history/ entries.
        self.history_dir = os.path.join(self.session_dir, note_history.HISTORY_DIR)
        self._preview_loaded = False
        self._preview_base_url = QUrl()
        self._preview_shell_key = None
        # What the open note looked like on disk when last read or written (note_disk_guard);
        # set again by open_testlog and _write_testlog.
        self._disk_baseline = None
        self._disk_conflict_pending = False

    def _load_last_workspace(self):
        path = self.settings.value("last_workspace", "", type=str)
        if path and os.path.isdir(path):
            self._set_workspace(path)

    def _load_pinned_files(self):
        pinned = self.settings.value("pinned_files", [])
        if isinstance(pinned, str):
            pinned = [pinned]
        return list(pinned or [])

    def _save_pinned_files(self):
        self.settings.setValue("pinned_files", self.pinned_files)

    def _recent_files(self):
        recent = self.settings.value("recent_files", [])
        if isinstance(recent, str):
            recent = [recent]
        return [path for path in list(recent or []) if os.path.exists(path)]

    def _add_to_recent(self, path):
        if not path:
            return
        recent = self._recent_files()
        if path in recent:
            recent.remove(path)
        recent.insert(0, path)
        recent = [recent_path for recent_path in recent if os.path.exists(recent_path)]
        self.settings.setValue("recent_files", recent[:8])

    def _load_sort_mode(self):
        saved_sort = self.settings.value("sort_mode", SortMode.NAME.value, type=str)
        try:
            return SortMode(saved_sort)
        except ValueError:
            return SortMode.NAME

    def _load_view_mode(self):
        saved_mode = self.settings.value("view_mode", ViewMode.SINGLE.value, type=str)
        try:
            return ViewMode(saved_mode)
        except ValueError:
            return ViewMode.SINGLE

    def _load_indent_style(self):
        saved_style = self.settings.value("indent_style", DEFAULT_INDENT_STYLE, type=str)
        return saved_style if saved_style in INDENT_STYLE_TEXT else DEFAULT_INDENT_STYLE

    def _set_indent_style(self, style):
        if style not in INDENT_STYLE_TEXT:
            style = DEFAULT_INDENT_STYLE
        if style == self.indent_style:
            return
        self.indent_style = style
        self.settings.setValue("indent_style", style)
        if hasattr(self, "editor"):
            self.editor.set_indent_text(INDENT_STYLE_TEXT[style])
        self._retranslate_ui()

    def _apply_editor_font(self):
        if not hasattr(self, "editor"):
            return
        if sys.platform == "win32":
            preferred_families = ["Cascadia Mono", "Consolas", "Courier New"]
        elif sys.platform == "darwin":
            preferred_families = ["SF Mono", "Menlo", "Monaco"]
        else:
            preferred_families = ["Noto Sans Mono", "DejaVu Sans Mono", "Liberation Mono", "Monospace"]

        available_families = set(QFontDatabase.families())
        chosen_family = next((family for family in preferred_families if family in available_families), "Monospace")

        font = QFont(chosen_family)
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPointSize(self.editor_font_size)
        self.editor.setFont(font)
        if self.diff_window is not None:
            self.diff_window.apply_editor_font(font)
        if self.history_window is not None:
            self.history_window.apply_editor_font(font)

    def _set_editor_font_size(self, size):
        if size == self.editor_font_size:
            return
        self.editor_font_size = size
        self.settings.setValue("editor_font_size", size)
        self._apply_editor_font()
        self._retranslate_ui()

    def _increase_editor_font_size(self):
        self._step_editor_font_size(1)

    def _decrease_editor_font_size(self):
        self._step_editor_font_size(-1)

    def _step_editor_font_size(self, direction):
        sizes = sorted(self.font_size_actions)
        if not sizes:
            return
        if direction > 0:
            next_size = next((size for size in sizes if size > self.editor_font_size), sizes[-1])
        else:
            next_size = next((size for size in reversed(sizes) if size < self.editor_font_size), sizes[0])
        self._set_editor_font_size(next_size)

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

    def _show_modal_overlay(self):
        if self.modal_overlay is None:
            self.modal_overlay = QWidget(self)
            self.modal_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.modal_overlay.setGeometry(self.rect())
        self.modal_overlay.setStyleSheet("background: rgba(0, 0, 0, 120);")
        self.modal_overlay.show()
        self.modal_overlay.raise_()

    def _hide_modal_overlay(self):
        if self.modal_overlay is not None:
            self.modal_overlay.hide()

    def _set_workspace(self, path):
        if path != self.workspace_dir and not self._flush_pending_changes():
            return
        self.workspace_dir = path
        self._purge_workspace_trash()
        self._merge_legacy_archives()
        self.fs_model.setRootPath(path)
        if self._set_tree_workspace_root():
            self.tree.update()
            self.setWindowTitle(self._window_title(os.path.basename(path)))
            self.statusBar().showMessage(self._tr("Workspace opened: {path}").format(path=path), 3000)
            self.settings.setValue("last_workspace", path)
            self._start_fulltext_indexing()
            self._open_most_recent_testlog()

    def _merge_legacy_archives(self):
        # Archive used to be named after the UI language ("Arkiv"); fold it into the one Archive folder.
        try:
            moves = merge_legacy_archives(self.workspace_dir)
        except OSError:
            logger.exception("Could not merge legacy archive folders in %s", self.workspace_dir)
            return
        for old_path, new_path in moves:
            self._update_tracked_paths(old_path, new_path)
        if moves:
            self.refresh_pinned()
            logger.info("Merged %d item(s) from legacy archive folders in %s", len(moves), self.workspace_dir)

    def _rewrite_recent_paths(self, old_path, new_path):
        old_abs = os.path.abspath(old_path)
        recent = self.settings.value("recent_files", [])
        if isinstance(recent, str):
            recent = [recent]
        updated = []
        for recent_path in list(recent or []):
            recent_abs = os.path.abspath(recent_path)
            if recent_abs == old_abs or recent_abs.startswith(old_abs + os.sep):
                recent_path = os.path.abspath(new_path) + recent_abs[len(old_abs):]
            updated.append(recent_path)
        self.settings.setValue("recent_files", updated)

    def _purge_workspace_trash(self):
        try:
            purged = purge_trash(self.workspace_dir)
        except Exception:
            logger.exception("Could not purge Trash in %s", self.workspace_dir)
            return
        if purged:
            logger.info("Purged %d item(s) older than 30 days from Trash in %s", len(purged), self.workspace_dir)

    def _set_tree_workspace_root(self):
        if not self.workspace_dir:
            return False

        source_root = self.fs_model.index(self.workspace_dir)
        if not source_root.isValid():
            return False

        proxy_root = self.fs_proxy_model.mapFromSource(source_root)
        if not proxy_root.isValid():
            return False

        if self.tree.rootIndex() != proxy_root:
            self.tree.setRootIndex(proxy_root)
        return True

    def _setup_menu(self):
        menubar = self.menuBar()
        self.file_menu = menubar.addMenu("")
        self.edit_menu = menubar.addMenu("")
        self.transform_menu = menubar.addMenu("")
        self.format_menu = menubar.addMenu("")
        self.insert_menu = menubar.addMenu("")
        self.view_menu = menubar.addMenu("")
        self.tools_menu = menubar.addMenu("")
        self.language_menu = menubar.addMenu("")
        self.help_menu = menubar.addMenu("")

        self.new_action = QAction(self)
        self.new_action.setShortcut("Ctrl+N")
        self.new_action.triggered.connect(self.new_note_from_shortcut)
        self.new_folder_action = QAction(self)
        self.new_folder_action.setShortcut("Ctrl+Shift+N")
        self.new_folder_action.triggered.connect(self.new_folder_in_workspace)

        self.open_action = QAction(self)
        self.open_action.setShortcut("Ctrl+O")
        self.open_action.triggered.connect(self.open_file)

        self.undo_action = QAction(self)
        self.undo_action.setShortcut("Ctrl+Z")
        self.undo_action.triggered.connect(self.editor.undo)
        self.redo_action = QAction(self)
        self.redo_action.setShortcut("Ctrl+Y")
        self.redo_action.triggered.connect(self.editor.redo)
        self.copy_line_action = QAction(self)
        self.copy_line_action.triggered.connect(self.editor.copy_line)
        self.cut_line_action = QAction(self)
        self.cut_line_action.triggered.connect(self.editor.cut_line)
        self.duplicate_lines_action = QAction(self)
        self.duplicate_lines_action.setShortcut("Ctrl+Shift+D")
        self.duplicate_lines_action.triggered.connect(self.editor.duplicate_lines_down)
        self.move_lines_up_action = QAction(self)
        self.move_lines_up_action.setShortcut("Alt+Up")
        self.move_lines_up_action.triggered.connect(self.editor.move_lines_up)
        self.move_lines_down_action = QAction(self)
        self.move_lines_down_action.setShortcut("Alt+Down")
        self.move_lines_down_action.triggered.connect(self.editor.move_lines_down)
        self.bold_menu_action = QAction(self)
        self.bold_menu_action.setShortcut("Ctrl+B")
        self.bold_menu_action.triggered.connect(self.editor.format_bold)
        self.italic_menu_action = QAction(self)
        self.italic_menu_action.setShortcut("Ctrl+I")
        self.italic_menu_action.triggered.connect(self.editor.format_italic)
        self.underline_menu_action = QAction(self)
        self.underline_menu_action.triggered.connect(self.editor.format_underline)
        self.inline_code_menu_action = QAction(self)
        self.inline_code_menu_action.triggered.connect(self.editor.format_inline_code)
        self.code_block_menu_action = QAction(self)
        self.code_block_menu_action.setShortcut("Ctrl+Shift+K")
        self.code_block_menu_action.triggered.connect(self.editor.format_code_block)
        self.heading1_action = QAction(self)
        self.heading1_action.setShortcut("Ctrl+1")
        self.heading1_action.triggered.connect(lambda: self._insert_line_prefix("# "))
        self.heading2_action = QAction(self)
        self.heading2_action.setShortcut("Ctrl+2")
        self.heading2_action.triggered.connect(lambda: self._insert_line_prefix("## "))
        self.heading3_action = QAction(self)
        self.heading3_action.setShortcut("Ctrl+3")
        self.heading3_action.triggered.connect(lambda: self._insert_line_prefix("### "))
        self.heading4_action = QAction(self)
        self.heading4_action.setShortcut("Ctrl+4")
        self.heading4_action.triggered.connect(lambda: self._insert_line_prefix("#### "))
        self.bullet_list_action = QAction(self)
        self.bullet_list_action.setShortcut("Ctrl+Shift+L")
        self.bullet_list_action.triggered.connect(lambda: self._insert_line_prefix("- "))
        self.numbered_list_action = QAction(self)
        self.numbered_list_action.setShortcut("Ctrl+Shift+O")
        self.numbered_list_action.triggered.connect(lambda: self._insert_line_prefix("1. "))
        self.blockquote_action = QAction(self)
        self.blockquote_action.triggered.connect(lambda: self._insert_line_prefix("> "))
        self.horizontal_rule_action = QAction(self)
        self.horizontal_rule_action.triggered.connect(self._insert_horizontal_rule)
        self.date_menu_action = QAction(self)
        self.date_menu_action.setShortcut("Ctrl+Alt+D")
        self.date_menu_action.triggered.connect(self.editor.insert_current_date)
        self.time_menu_action = QAction(self)
        self.time_menu_action.setShortcut("Ctrl+Alt+T")
        self.time_menu_action.triggered.connect(self.editor.insert_current_time)
        self.date_time_menu_action = QAction(self)
        self.date_time_menu_action.triggered.connect(self.editor.insert_current_date_time)
        self.link_menu_action = QAction(self)
        self.link_menu_action.triggered.connect(self.insert_link)
        self.image_menu_action = QAction(self)
        self.image_menu_action.triggered.connect(self.insert_image)
        self.base64_encode_menu_action = QAction(self)
        self.base64_encode_menu_action.triggered.connect(self._transform_editor_base64_encode)
        self.base64_decode_menu_action = QAction(self)
        self.base64_decode_menu_action.triggered.connect(self._transform_editor_base64_decode)
        self.url_encode_menu_action = QAction(self)
        self.url_encode_menu_action.triggered.connect(self._transform_editor_url_encode)
        self.url_decode_menu_action = QAction(self)
        self.url_decode_menu_action.triggered.connect(self._transform_editor_url_decode)
        self.format_json_menu_action = QAction(self)
        self.format_json_menu_action.triggered.connect(self._transform_editor_format_json)
        self.guess_markdown_menu_action = QAction(self)
        self.guess_markdown_menu_action.triggered.connect(self._transform_editor_guess_markdown)
        self.text_tool_action = QAction(self)
        self.text_tool_action.triggered.connect(self.open_text_tool)
        self.diff_action = QAction(self)
        self.diff_action.triggered.connect(self.open_diff_window)
        self.send_to_diff_a_action = QAction(self)
        self.send_to_diff_a_action.triggered.connect(lambda: self.send_editor_text_to_diff("a"))
        self.send_to_diff_b_action = QAction(self)
        self.send_to_diff_b_action.triggered.connect(lambda: self.send_editor_text_to_diff("b"))

        self.font_size_menu = QMenu(self)
        self.font_size_group = QActionGroup(self)
        self.font_size_group.setExclusive(True)
        self.font_size_actions = {}
        for size in (10, 11, 12, 13, 14):
            action = QAction(str(size), self)
            action.setCheckable(True)
            action.triggered.connect(lambda checked=False, s=size: self._set_editor_font_size(s))
            self.font_size_group.addAction(action)
            self.font_size_menu.addAction(action)
            self.font_size_actions[size] = action

        self.indent_style_menu = QMenu(self)
        self.indent_style_group = QActionGroup(self)
        self.indent_style_group.setExclusive(True)
        self.indent_style_actions = {}
        for style in ("spaces2", "spaces4", "tabs"):
            action = QAction(self)
            action.setCheckable(True)
            action.triggered.connect(lambda checked=False, s=style: self._set_indent_style(s))
            self.indent_style_group.addAction(action)
            self.indent_style_menu.addAction(action)
            self.indent_style_actions[style] = action

        self.light_mode_action = QAction(self)
        self.light_mode_action.setCheckable(True)
        self.light_mode_action.triggered.connect(lambda: self._set_theme_mode("light"))
        self.dark_mode_action = QAction(self)
        self.dark_mode_action.setCheckable(True)
        self.dark_mode_action.triggered.connect(lambda: self._set_theme_mode("dark"))
        self.theme_group = QActionGroup(self)
        self.theme_group.setExclusive(True)
        self.theme_group.addAction(self.light_mode_action)
        self.theme_group.addAction(self.dark_mode_action)
        self.action_split_view = QAction(self)
        self.action_split_view.setCheckable(True)
        self.action_split_view.setShortcut("Ctrl+Shift+E")
        self.action_split_view.triggered.connect(self.set_split_mode)

        self.open_workspace_action = QAction(self)
        self.open_workspace_action.triggered.connect(self.open_workspace)

        self.save_action = QAction(self)
        self.save_action.setShortcut("Ctrl+S")
        self.save_action.triggered.connect(self.save_file)

        self.save_as_action = QAction(self)
        self.save_as_action.setShortcut("Ctrl+Shift+S")
        self.save_as_action.triggered.connect(self.save_file_as)

        self.version_history_action = QAction(self)
        self.version_history_action.triggered.connect(lambda: self.show_version_history())

        self.export_md_action = QAction(self)
        self.export_md_action.triggered.connect(lambda: self.export_text_copy("md"))

        self.export_txt_action = QAction(self)
        self.export_txt_action.triggered.connect(lambda: self.export_text_copy("txt"))

        self.export_pdf_action = QAction(self)
        self.export_pdf_action.triggered.connect(self.export_pdf)
        self.quit_action = QAction(self)
        self.quit_action.setShortcut("Ctrl+Q")
        self.quit_action.triggered.connect(self.close)

        self.file_menu.addAction(self.new_action)
        self.file_menu.addAction(self.new_folder_action)
        self.file_menu.addAction(self.open_action)
        self.file_menu.addAction(self.open_workspace_action)
        self.file_menu.addSeparator()
        self.file_menu.addAction(self.save_action)
        self.file_menu.addAction(self.save_as_action)
        self.file_menu.addAction(self.version_history_action)
        self.file_menu.addSeparator()
        self.file_menu.addAction(self.export_md_action)
        self.file_menu.addAction(self.export_txt_action)
        self.file_menu.addAction(self.export_pdf_action)
        self.file_menu.addSeparator()
        self.file_menu.addAction(self.quit_action)

        self.edit_menu.addAction(self.undo_action)
        self.edit_menu.addAction(self.redo_action)
        self.edit_menu.addSeparator()
        self.edit_menu.addAction(self.copy_line_action)
        self.edit_menu.addAction(self.cut_line_action)
        self.edit_menu.addAction(self.duplicate_lines_action)
        self.edit_menu.addAction(self.move_lines_up_action)
        self.edit_menu.addAction(self.move_lines_down_action)

        self.transform_menu.addAction(self.base64_encode_menu_action)
        self.transform_menu.addAction(self.base64_decode_menu_action)
        self.transform_menu.addSeparator()
        self.transform_menu.addAction(self.url_encode_menu_action)
        self.transform_menu.addAction(self.url_decode_menu_action)
        self.transform_menu.addSeparator()
        self.transform_menu.addAction(self.format_json_menu_action)
        self.transform_menu.addAction(self.guess_markdown_menu_action)

        self.format_menu.addAction(self.bold_menu_action)
        self.format_menu.addAction(self.italic_menu_action)
        self.format_menu.addAction(self.underline_menu_action)
        self.format_menu.addAction(self.inline_code_menu_action)
        self.format_menu.addAction(self.code_block_menu_action)
        self.format_menu.addSeparator()
        self.format_menu.addAction(self.heading1_action)
        self.format_menu.addAction(self.heading2_action)
        self.format_menu.addAction(self.heading3_action)
        self.format_menu.addAction(self.heading4_action)
        self.format_menu.addSeparator()
        self.format_menu.addAction(self.bullet_list_action)
        self.format_menu.addAction(self.numbered_list_action)
        self.format_menu.addAction(self.blockquote_action)
        self.format_menu.addAction(self.horizontal_rule_action)
        self.insert_menu.addAction(self.date_menu_action)
        self.insert_menu.addAction(self.time_menu_action)
        self.insert_menu.addAction(self.date_time_menu_action)
        self.insert_menu.addSeparator()
        self.insert_menu.addAction(self.link_menu_action)
        self.insert_menu.addAction(self.image_menu_action)

        self.view_menu.addAction(self.action_split_view)
        self.view_menu.addSeparator()
        self.view_menu.addMenu(self.font_size_menu)
        self.view_menu.addMenu(self.indent_style_menu)
        self.view_menu.addSeparator()
        self.view_menu.addAction(self.light_mode_action)
        self.view_menu.addAction(self.dark_mode_action)

        self.tools_menu.addAction(self.text_tool_action)
        self.tools_menu.addAction(self.diff_action)
        self.tools_menu.addAction(self.send_to_diff_a_action)
        self.tools_menu.addAction(self.send_to_diff_b_action)

        self.language_action_group = QActionGroup(self)
        self.language_action_group.setExclusive(True)
        self.english_action = QAction(self)
        self.english_action.setCheckable(True)
        self.english_action.triggered.connect(lambda: self._set_language("en"))
        self.swedish_action = QAction(self)
        self.swedish_action.setCheckable(True)
        self.swedish_action.triggered.connect(lambda: self._set_language("sv"))
        self.language_action_group.addAction(self.english_action)
        self.language_action_group.addAction(self.swedish_action)
        self.language_menu.addAction(self.english_action)
        self.language_menu.addAction(self.swedish_action)

        self.about_action = QAction(self)
        self.about_action.setMenuRole(QAction.MenuRole.AboutRole)
        self.about_action.triggered.connect(self.show_about)
        self.help_menu.addAction(self.about_action)

    def _setup_toolbar(self):
        self.toolbar = QToolBar("Formatting")
        self.toolbar.setMovable(False)
        self.toolbar.setIconSize(self.toolbar.iconSize().expandedTo(self.toolbar.iconSize()))
        self.toolbar.setStyleSheet(self._toolbar_stylesheet())
        self.addToolBar(self.toolbar)

        self.toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.toolbar.setIconSize(QSize(18, 18))

        self.toolbar_bold_action = QAction(self)
        self.toolbar_bold_action.triggered.connect(self.editor.format_bold)
        self.toolbar.addAction(self.toolbar_bold_action)

        self.toolbar_italic_action = QAction(self)
        self.toolbar_italic_action.triggered.connect(self.editor.format_italic)
        self.toolbar.addAction(self.toolbar_italic_action)

        self.toolbar_underline_action = QAction(self)
        self.toolbar_underline_action.triggered.connect(self.editor.format_underline)
        self.toolbar.addAction(self.toolbar_underline_action)

        self.toolbar.addSeparator()

        # One "Heading" button whose menu holds the four heading levels.
        self.toolbar_h1_action = QAction(self)
        self.toolbar_h1_action.triggered.connect(lambda: self._insert_line_prefix("# "))
        self.toolbar_h2_action = QAction(self)
        self.toolbar_h2_action.triggered.connect(lambda: self._insert_line_prefix("## "))
        self.toolbar_h3_action = QAction(self)
        self.toolbar_h3_action.triggered.connect(lambda: self._insert_line_prefix("### "))
        self.toolbar_h4_action = QAction(self)
        self.toolbar_h4_action.triggered.connect(lambda: self._insert_line_prefix("#### "))
        self.toolbar_heading_button = QToolButton()
        self.toolbar_heading_button.setObjectName("headingButton")
        self.toolbar_heading_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.toolbar_heading_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        heading_menu = QMenu(self.toolbar_heading_button)
        for heading_action in (self.toolbar_h1_action, self.toolbar_h2_action, self.toolbar_h3_action, self.toolbar_h4_action):
            heading_menu.addAction(heading_action)
        self.toolbar_heading_button.setMenu(heading_menu)
        self.toolbar.addWidget(self.toolbar_heading_button)

        self.toolbar.addSeparator()

        self.toolbar_bullet_action = QAction(self)
        self.toolbar_bullet_action.triggered.connect(lambda: self._insert_line_prefix("- "))
        self.toolbar.addAction(self.toolbar_bullet_action)

        self.toolbar_numbered_action = QAction(self)
        self.toolbar_numbered_action.triggered.connect(lambda: self._insert_line_prefix("1. "))
        self.toolbar.addAction(self.toolbar_numbered_action)

        self.toolbar_checklist_action = QAction(self)
        self.toolbar_checklist_action.triggered.connect(lambda: self._insert_line_prefix("- [ ] "))
        self.toolbar.addAction(self.toolbar_checklist_action)

        self.toolbar_hr_action = QAction(self)
        self.toolbar_hr_action.triggered.connect(self._insert_horizontal_rule)
        self.toolbar.addAction(self.toolbar_hr_action)

        # The status drop-down and tags field live in the note header, styled as a pill and chips.
        self.status_combo = QComboBox()
        self.status_combo.setObjectName("statusPill")
        self.status_combo.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.status_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        for status in TESTLOG_STATUS_OPTIONS:
            self.status_combo.addItem(TESTLOG_STATUS_LABELS[status], status)
        self.status_combo.currentIndexChanged.connect(self._on_status_combo_changed)
        self.status_combo.currentIndexChanged.connect(lambda _index: self._style_status_pill())
        self.note_header_layout.addWidget(self.status_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        self._set_status_combo(self.current_status)

        self.tags_edit = TagLineEdit()
        self.tags_completer = TagCompleter(self.tags_edit)
        self.tags_completer.setModel(QStringListModel(self.tags_completer))
        self.tags_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.tags_edit.setCompleter(self.tags_completer)
        self.tags_edit.focused.connect(self._refresh_tag_suggestions)
        self.tags_edit.editingFinished.connect(self._on_tags_edit_finished)
        self.tags_edit.editingFinished.connect(self._end_tag_edit)
        self.tags_chips = QWidget()
        self.tags_chips_layout = QHBoxLayout(self.tags_chips)
        self.tags_chips_layout.setContentsMargins(0, 0, 0, 0)
        self.tags_chips_layout.setSpacing(6)
        self.tags_add_button = QToolButton()
        self.tags_add_button.setObjectName("tagAddButton")
        self.tags_add_button.clicked.connect(self._begin_tag_edit)
        self.tags_stack = QStackedWidget()
        self.tags_stack.addWidget(self.tags_chips)
        self.tags_stack.addWidget(self.tags_edit)
        self.note_header_layout.addWidget(self.tags_stack, 0, Qt.AlignmentFlag.AlignVCenter)
        self._refresh_tag_chips()

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.toolbar.addWidget(spacer)

        self.toolbar_text_tool_action = QAction(self)
        self.toolbar_text_tool_action.triggered.connect(self.open_text_tool)
        self.toolbar.addAction(self.toolbar_text_tool_action)

        self.toolbar_diff_action = QAction(self)
        self.toolbar_diff_action.triggered.connect(self.open_diff_window)
        self.toolbar.addAction(self.toolbar_diff_action)
        for action in (self.toolbar_text_tool_action, self.toolbar_diff_action):
            button = self.toolbar.widgetForAction(action)
            button.setObjectName("labelledToolButton")
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setFixedHeight(30)

        # Edit / Split / Preview switch; set_view applies a choice, _sync_view_switch follows
        # changes made elsewhere (Ctrl+E, F11, View > Split View).
        self.view_switch = QWidget()
        self.view_switch.setObjectName("viewSwitch")
        view_switch_layout = QHBoxLayout(self.view_switch)
        view_switch_layout.setContentsMargins(2, 2, 2, 2)
        view_switch_layout.setSpacing(2)
        self.view_switch_group = QButtonGroup(self)
        self.view_switch_group.setExclusive(True)
        self.view_switch_buttons = {}
        for view_name in ("edit", "split", "preview"):
            button = QToolButton()
            button.setCheckable(True)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            button.setFixedHeight(26)
            button.clicked.connect(lambda checked=False, name=view_name: self.set_view(name))
            self.view_switch_group.addButton(button)
            view_switch_layout.addWidget(button)
            self.view_switch_buttons[view_name] = button
        # The gap before the switch is a real widget: a style sheet margin on the switch would
        # move its painted background but not its buttons, so the first button stuck out.
        view_switch_gap = QWidget()
        view_switch_gap.setFixedWidth(8)
        self.toolbar.addWidget(view_switch_gap)
        self.toolbar.addWidget(self.view_switch)

        self.editor_preview_shortcut = QShortcut(QKeySequence("Ctrl+E"), self)
        self.editor_preview_shortcut.activated.connect(self.toggle_editor_preview)
        self.editor_preview_f11_shortcut = QShortcut(QKeySequence(Qt.Key.Key_F11), self)
        self.editor_preview_f11_shortcut.activated.connect(self.toggle_editor_preview)
        self.increase_font_shortcut = QShortcut(QKeySequence("Ctrl++"), self)
        self.increase_font_shortcut.activated.connect(self._increase_editor_font_size)
        self.increase_font_equal_shortcut = QShortcut(QKeySequence("Ctrl+="), self)
        self.increase_font_equal_shortcut.activated.connect(self._increase_editor_font_size)
        self.decrease_font_shortcut = QShortcut(QKeySequence("Ctrl+-"), self)
        self.decrease_font_shortcut.activated.connect(self._decrease_editor_font_size)
        self.search_shortcut = QShortcut(QKeySequence("Ctrl+Shift+F"), self)
        self.search_shortcut.activated.connect(self.open_fulltext_search)
        self.recent_switcher_shortcut = QShortcut(QKeySequence("Ctrl+R"), self)
        self.recent_switcher_shortcut.activated.connect(self.open_recent_switcher)
        self.focus_sidebar_search_shortcut = QShortcut(QKeySequence("Ctrl+L"), self)
        self.focus_sidebar_search_shortcut.activated.connect(self.focus_sidebar_search)
        self.focus_file_tree_shortcut = QShortcut(QKeySequence("Ctrl+0"), self)
        self.focus_file_tree_shortcut.activated.connect(self.focus_file_tree)
        # Alt+Left/Right move between the panels as they are laid out: tree left, editor right.
        self.focus_tree_left_shortcut = QShortcut(QKeySequence("Alt+Left"), self)
        self.focus_tree_left_shortcut.activated.connect(self.focus_file_tree)
        self.focus_editor_right_shortcut = QShortcut(QKeySequence("Alt+Right"), self)
        self.focus_editor_right_shortcut.activated.connect(self.focus_editor_panel)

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

    # Pill colours per theme and status: background, border, text.
    STATUS_PILL_COLORS = {
        "light": {
            "doing": ("#e8f6ec", "#b7e1c4", "#116329"),
            "todo": ("#fff5d6", "#ecd28a", "#7a5400"),
            "done": ("#eef1f4", "#d0d7de", "#57606a"),
        },
        "dark": {
            "doing": ("#1d3325", "#2f5d37", "#7ee2a8"),
            "todo": ("#3a2f12", "#6b5520", "#e3b341"),
            "done": ("#2d333b", "#444c56", "#adbac7"),
        },
    }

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

    def _refresh_tag_chips(self):
        if not hasattr(self, "tags_chips_layout"):
            return
        while self.tags_chips_layout.count():
            widget = self.tags_chips_layout.takeAt(0).widget()
            if widget is not None and widget is not self.tags_add_button:
                widget.deleteLater()
        for tag in normalize_testlog_tags(self.tags_edit.text()):
            chip = QToolButton()
            chip.setObjectName("tagChip")
            chip.setText(tag)
            chip.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            chip.setToolTip(self._tr("Tags"))
            chip.clicked.connect(self._begin_tag_edit)
            self.tags_chips_layout.addWidget(chip)
        self.tags_chips_layout.addWidget(self.tags_add_button)

    def _begin_tag_edit(self):
        self.tags_stack.setMinimumWidth(max(self.tags_chips.width(), 220))
        self.tags_stack.setCurrentWidget(self.tags_edit)
        self.tags_edit.setFocus(Qt.FocusReason.OtherFocusReason)
        self.tags_edit.end(False)

    def _end_tag_edit(self):
        # Runs after _on_tags_edit_finished (connected first) has written the tags to the note.
        if self.tags_stack.currentWidget() is self.tags_edit:
            self.tags_stack.setCurrentWidget(self.tags_chips)
            self.tags_stack.setMinimumWidth(0)
        self._refresh_tag_chips()

    def _refresh_note_header(self):
        if hasattr(self, "version_history_action"):
            self.version_history_action.setEnabled(bool(self.current_file))
        if not hasattr(self, "note_header_title"):
            return
        if not self.current_file:
            self.note_header_folder.setText("")
            self.note_header_title.setText(self._tr("Untitled"))
            return
        folder = os.path.dirname(os.path.abspath(self.current_file))
        workspace_abs = os.path.abspath(self.workspace_dir) if self.workspace_dir else ""
        in_workspace = bool(workspace_abs) and (
            os.path.normcase(folder) == os.path.normcase(workspace_abs)
            or os.path.normcase(folder).startswith(os.path.normcase(workspace_abs) + os.sep)
        )
        if in_workspace:
            relative = os.path.relpath(folder, workspace_abs)
            folder_text = "" if relative == "." else relative.replace(os.sep, " / ")
        else:
            folder_text = folder
        self.note_header_folder.setText(folder_text)
        self.note_header_folder.setVisible(bool(folder_text))
        self.note_header_title.setText(Path(self.current_file).stem)

    def _sync_status_from_editor(self):
        status = get_testlog_status(self.editor.toPlainText())
        if status == self.current_status:
            return
        self.current_status = status
        self._set_status_combo(status)

    def _replace_editor_text_preserving_cursor(self, text):
        cursor = self.editor.textCursor()
        cursor_position = min(cursor.position(), len(text))
        self.editor.setPlainText(text)
        cursor.setPosition(cursor_position)
        self.editor.setTextCursor(cursor)

    def _on_status_combo_changed(self):
        status = self.status_combo.currentData() or DEFAULT_TESTLOG_STATUS
        if status == self.current_status and get_testlog_status(self.editor.toPlainText()) == status:
            return

        self.current_status = status
        updated_text = set_testlog_status(self.editor.toPlainText(), status)
        if updated_text != self.editor.toPlainText():
            self._replace_editor_text_preserving_cursor(updated_text)
            self.editor.document().setModified(True)
            self.timer.start()
            self.autosave_timer.start()

    def _on_tags_edit_finished(self):
        tags = normalize_testlog_tags(self.tags_edit.text())
        self.tags_edit.setText(format_testlog_tags(tags))
        current_text = self.editor.toPlainText()
        if tags == get_testlog_tags(current_text):
            return

        self._replace_editor_text_preserving_cursor(set_testlog_tags(current_text, tags))
        self.editor.document().setModified(True)
        self.timer.start()
        self.autosave_timer.start()

    def _apply_pending_tags_edit(self):
        # Shortcuts and menu actions do not end editing in the field, so typed tags would
        # otherwise be applied later to whichever note is open by then.
        if hasattr(self, "tags_edit") and self.tags_edit.isModified():
            self._on_tags_edit_finished()

    def _sync_tags_from_editor(self):
        # Follow edits to the header, but never overwrite tags the user is still typing.
        if not hasattr(self, "tags_edit") or (self.tags_edit.hasFocus() and self.tags_edit.isModified()):
            return
        text = format_testlog_tags(get_testlog_tags(self.editor.toPlainText()))
        if self.tags_edit.text() != text:
            self.tags_edit.blockSignals(True)
            self.tags_edit.setText(text)
            self.tags_edit.blockSignals(False)
            self._refresh_tag_chips()

    def _refresh_tag_suggestions(self):
        self.tags_completer.model().setStringList(self._known_workspace_tags())

    def _known_workspace_tags(self):
        if not self.workspace_dir or not os.path.isdir(self.workspace_dir):
            return []

        workspace_abs = os.path.abspath(self.workspace_dir)
        archive_dirs = {os.path.join(workspace_abs, name) for name in (ARCHIVE_DIR_NAME, *LEGACY_ARCHIVE_DIR_NAMES)}
        tags = set()
        for root, dirs, files in os.walk(workspace_abs):
            skip_trash_dirs(workspace_abs, root, dirs)
            if root == workspace_abs:
                dirs[:] = [name for name in dirs if os.path.join(workspace_abs, name) not in archive_dirs]
            for name in files:
                if name.endswith(".testlog"):
                    tags.update(self.fs_model.tags_for_path(os.path.join(root, name)))
        return sorted(tags)

    def show_about(self):
        info = get_version_info()
        lines = [
            f"<b>{html_escape(self._tr('TestLog Editor'))}</b>",
            f"{html_escape(self._tr('Version'))}: {html_escape(info['version'])}",
            f"{html_escape(self._tr('Commit'))}: {html_escape(info['commit'])}",
        ]
        if info.get("build_date"):
            lines.append(f"{html_escape(self._tr('Built'))}: {html_escape(info['build_date'])}")
        else:
            lines.append(html_escape(self._tr("Running from source")))
        QMessageBox.about(self, self._tr("About TestLog Editor"), "<br>".join(lines))

    def _retranslate_ui(self):
        self.file_menu.setTitle(self._with_mnemonic(self._tr("File")))
        self.edit_menu.setTitle(self._with_mnemonic(self._tr("Edit")))
        self.transform_menu.setTitle(self._with_mnemonic(self._tr("Transform")))
        self.format_menu.setTitle(self._with_mnemonic(self._tr("Format")))
        self.insert_menu.setTitle(self._with_mnemonic(self._tr("Insert")))
        self.view_menu.setTitle(self._with_mnemonic(self._tr("View")))
        self.tools_menu.setTitle(self._with_mnemonic(self._tr("Tools")))
        self.language_menu.setTitle(self._with_mnemonic(self._tr("Language")))
        self.help_menu.setTitle(self._with_mnemonic(self._tr("Help")))

        self.new_action.setText(self._tr("New"))
        self.open_action.setText(self._tr("Open..."))
        self.open_workspace_action.setText(self._tr("Open Workspace..."))
        self.save_action.setText(self._tr("Save"))
        self.save_as_action.setText(self._tr("Save As..."))
        self.version_history_action.setText(self._tr("Version History..."))
        self.export_md_action.setText(self._tr("Export as Markdown..."))
        self.export_txt_action.setText(self._tr("Export as Text..."))
        self.export_pdf_action.setText(self._tr("Export as PDF..."))
        self.quit_action.setText(self._tr("Quit"))

        self.undo_action.setText(self._tr("Undo"))
        self.redo_action.setText(self._tr("Redo"))
        self.copy_line_action.setText(self._tr("Copy Line"))
        self.cut_line_action.setText(self._tr("Cut Line"))
        self.duplicate_lines_action.setText(self._tr("Duplicate Line/Block"))
        self.move_lines_up_action.setText(self._tr("Move Line/Block Up"))
        self.move_lines_down_action.setText(self._tr("Move Line/Block Down"))
        self.base64_encode_menu_action.setText(self._tr("To Base64"))
        self.base64_decode_menu_action.setText(self._tr("From Base64"))
        self.url_encode_menu_action.setText(self._tr("To URL"))
        self.url_decode_menu_action.setText(self._tr("From URL"))
        self.format_json_menu_action.setText(self._tr("Format JSON"))
        self.guess_markdown_menu_action.setText(self._tr("Guess Markdown From Plain Text"))
        self.text_tool_action.setText(self._tr("Text Tool"))
        self.diff_action.setText(self._tr("Diff..."))
        self.send_to_diff_a_action.setText(self._tr("Send Current Text to Diff A"))
        self.send_to_diff_b_action.setText(self._tr("Send Current Text to Diff B"))

        self.bold_menu_action.setText(self._tr("Bold"))
        self.italic_menu_action.setText(self._tr("Italic"))
        self.underline_menu_action.setText(self._tr("Underline"))
        self.inline_code_menu_action.setText(self._tr("Inline Code"))
        self.code_block_menu_action.setText(self._tr("Code Block"))
        self.heading1_action.setText(self._tr("Heading 1"))
        self.heading2_action.setText(self._tr("Heading 2"))
        self.heading3_action.setText(self._tr("Heading 3"))
        self.heading4_action.setText(self._tr("Heading 4"))
        self.bullet_list_action.setText(self._tr("Bullet List"))
        self.numbered_list_action.setText(self._tr("Numbered List"))
        self.blockquote_action.setText(self._tr("Blockquote"))
        self.horizontal_rule_action.setText(self._tr("Horizontal Rule"))
        self.date_menu_action.setText(self._tr("Insert Date"))
        self.time_menu_action.setText(self._tr("Insert Time"))
        self.date_time_menu_action.setText(self._tr("Insert Date & Time"))
        self.link_menu_action.setText(self._tr("Insert Link..."))
        self.image_menu_action.setText(self._tr("Insert Image..."))
        self.font_size_menu.setTitle(self._tr("Font Size"))
        self.indent_style_menu.setTitle(self._tr("Indentation"))
        self.indent_style_actions["spaces2"].setText(self._tr("2 Spaces"))
        self.indent_style_actions["spaces4"].setText(self._tr("4 Spaces"))
        self.indent_style_actions["tabs"].setText(self._tr("Tabs"))
        self.action_split_view.setText(self._tr("Split View"))
        self.light_mode_action.setText(self._tr("Light Mode"))
        self.dark_mode_action.setText(self._tr("Dark Mode"))
        for size, action in self.font_size_actions.items():
            action.setChecked(size == self.editor_font_size)
        for style, action in self.indent_style_actions.items():
            action.setChecked(style == self.indent_style)
        self.light_mode_action.setChecked(self.theme_mode == "light")
        self.dark_mode_action.setChecked(self.theme_mode == "dark")

        self.english_action.setText(self._tr("English"))
        self.swedish_action.setText(self._tr("Swedish"))
        self.about_action.setText(self._tr("About TestLog Editor"))
        self.tags_edit.setPlaceholderText(self._tr("Tags"))
        if hasattr(self, "fs_model"):
            self.fs_model.trash_label = self._tr("Trash")
            # The menu's "Archive" is the verb ("Arkivera"); the folder is labelled with the noun.
            self.fs_model.archive_label = "Arkiv" if self.current_language == "sv" else ARCHIVE_DIR_NAME
            self.tree.viewport().update()
        self.english_action.setChecked(self.current_language == "en")
        self.swedish_action.setChecked(self.current_language == "sv")

        self.toolbar.setWindowTitle(self._tr("Formatting"))
        self.toolbar_bold_action.setText(self._tr("Bold (Ctrl+B)"))
        self.toolbar_bold_action.setToolTip(self._tr("Bold (Ctrl+B)"))
        self.toolbar_italic_action.setText(self._tr("Italic (Ctrl+I)"))
        self.toolbar_italic_action.setToolTip(self._tr("Italic (Ctrl+I)"))
        self.toolbar_underline_action.setText(self._tr("Underline tooltip"))
        self.toolbar_underline_action.setToolTip(self._tr("Underline tooltip"))
        # A tab in a menu item's text shows the rest right-aligned, where menus show shortcuts.
        self.toolbar_h1_action.setText(self._tr("Heading 1") + "\tCtrl+1")
        self.toolbar_h2_action.setText(self._tr("Heading 2") + "\tCtrl+2")
        self.toolbar_h3_action.setText(self._tr("Heading 3") + "\tCtrl+3")
        self.toolbar_h4_action.setText(self._tr("Heading 4") + "\tCtrl+4")
        self.toolbar_heading_button.setText(self._tr("Heading"))
        self.toolbar_heading_button.setToolTip(self._tr("Heading (Ctrl+1 to Ctrl+4)"))
        self.toolbar_bullet_action.setText(self._tr("Bullet List"))
        self.toolbar_bullet_action.setToolTip(self._tr("Bullet List"))
        self.toolbar_numbered_action.setText(self._tr("Numbered List"))
        self.toolbar_numbered_action.setToolTip(self._tr("Numbered List"))
        self.toolbar_checklist_action.setText(self._tr("Checklist"))
        self.toolbar_checklist_action.setToolTip(self._tr("Checklist"))
        self.toolbar_hr_action.setText(self._tr("Horizontal Rule"))
        self.toolbar_hr_action.setToolTip(self._tr("Horizontal Rule"))
        self.toolbar_text_tool_action.setText(self._tr("Text Tool"))
        self.toolbar_text_tool_action.setToolTip(self._tr("Text Tool"))
        self.toolbar_diff_action.setText(self._tr("Diff"))
        self.toolbar_diff_action.setToolTip(self._tr("Diff..."))
        for index in range(self.status_combo.count()):
            status = self.status_combo.itemData(index)
            self.status_combo.setItemText(index, self._tr(TESTLOG_STATUS_LABELS[status]))
        self.status_combo.setToolTip(self._tr("Status"))
        self.tags_add_button.setText(self._tr("+ tag"))
        self.tags_add_button.setToolTip(self._tr("Add or edit tags"))
        self.tags_edit.setPlaceholderText(self._tr("Tags, separated by commas"))
        self._refresh_tag_chips()
        self._refresh_note_header()
        view_labels = {
            "edit": (self._tr("Edit"), self._tr("Editor only (Ctrl+E or F11 switches)")),
            "split": (self._tr("Split"), self._tr("Editor and preview side by side (Ctrl+Shift+E)")),
            "preview": (self._tr("Preview"), self._tr("Preview only (Ctrl+E or F11 switches)")),
        }
        for view_name, (label, tooltip) in view_labels.items():
            self.view_switch_buttons[view_name].setText(label)
            self.view_switch_buttons[view_name].setToolTip(tooltip)

        self.btn_new_file.setText(self._tr("+ New note"))
        self.btn_new_folder.setAccessibleName(self._tr("+ Folder"))
        self.btn_new_file.setToolTip(self._tr("New note in the selected folder (Ctrl+N)"))
        self.btn_new_folder.setToolTip(self._tr("New folder in the selected folder (Ctrl+Shift+N)"))
        self.new_folder_action.setText(self._tr("New Folder..."))
        self.btn_sort.setToolTip(self._tr("Sorting"))
        self.action_sort_name.setText(self._tr("Name (A-Z)"))
        self.action_sort_modified.setText(self._tr("Last Modified"))
        self.action_sort_created.setText(self._tr("Created"))
        self.action_sort_status.setText(self._tr("Status"))
        self._update_sort_button()
        self.sidebar_search.setPlaceholderText(self._tr("Search Files..."))
        self.find_bar.retranslate_ui()
        self.editor.setPlaceholderText(self._tr("Write Markdown here..."))
        self._update_editor_counts()
        self.refresh_pinned()

        title_suffix = os.path.basename(self.current_file) if self.current_file else None
        self.setWindowTitle(self._window_title(title_suffix))
        if hasattr(self, "text_tool_dialog") and self.text_tool_dialog is not None:
            self.text_tool_dialog.retranslate_ui()
        if self.diff_window is not None:
            self.diff_window.retranslate_ui()
        if self.history_window is not None and self.history_window.isVisible():
            self._refresh_history_window()

    def _setup_ui(self):
        # Yttre splitter: sidebar | höger
        self.outer_splitter = QSplitter(Qt.Horizontal)

        # --- Sidebar ---
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(10, 10, 10, 0)
        sidebar_layout.setSpacing(8)

        self.sidebar_search = QLineEdit()
        self.sidebar_search.setPlaceholderText(self._tr("Search Files..."))
        self.sidebar_search.setToolTip(self._tr("Filter files (Ctrl+L). #tag filters by tag, ↓ moves to the list, Enter opens the first match. Ctrl+0 or Alt+← jumps to the file tree, Alt+→ back to the editor."))
        self.sidebar_search.setClearButtonEnabled(True)
        self.sidebar_search.textChanged.connect(lambda text: self._schedule_sidebar_search(text))
        sidebar_layout.addWidget(self.sidebar_search)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        self.btn_new_file = QPushButton("+ Ny anteckning")
        self.btn_new_file.setObjectName("newNoteButton")
        self.btn_new_file.clicked.connect(self.new_file_in_workspace)
        self.btn_new_folder = QPushButton()
        self.btn_new_folder.setObjectName("newFolderButton")
        self.btn_new_folder.setFixedWidth(36)
        self.btn_new_folder.clicked.connect(self.new_folder_in_workspace)
        self.btn_sort = QToolButton()
        self.btn_sort.setToolTip(self._tr("Sorting"))
        self.btn_sort.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_sort.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)

        sort_menu = QMenu(self.btn_sort)
        self.action_sort_name = QAction("Namn (A-Ö)", self)
        self.action_sort_name.setCheckable(True)
        self.action_sort_modified = QAction("Senast ändrad", self)
        self.action_sort_modified.setCheckable(True)
        self.action_sort_created = QAction("Skapad", self)
        self.action_sort_created.setCheckable(True)
        self.action_sort_status = QAction("Status", self)
        self.action_sort_status.setCheckable(True)

        self.sort_group = QActionGroup(self)
        self.sort_group.addAction(self.action_sort_name)
        self.sort_group.addAction(self.action_sort_modified)
        self.sort_group.addAction(self.action_sort_created)
        self.sort_group.addAction(self.action_sort_status)
        self.sort_group.setExclusive(True)

        self.action_sort_name.setChecked(True)
        sort_menu.addAction(self.action_sort_name)
        sort_menu.addAction(self.action_sort_modified)
        sort_menu.addAction(self.action_sort_created)
        sort_menu.addAction(self.action_sort_status)
        self.btn_sort.setMenu(sort_menu)

        self.action_sort_name.triggered.connect(lambda checked=False: self.set_sort(SortMode.NAME))
        self.action_sort_modified.triggered.connect(lambda checked=False: self.set_sort(SortMode.MODIFIED))
        self.action_sort_created.triggered.connect(lambda checked=False: self.set_sort(SortMode.CREATED))
        self.action_sort_status.triggered.connect(lambda checked=False: self.set_sort(SortMode.STATUS))

        btn_row.addWidget(self.btn_new_file)
        btn_row.addWidget(self.btn_new_folder)
        btn_row.addWidget(self.btn_sort)
        sidebar_layout.addLayout(btn_row)

        file_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)
        self.fs_model = WorkspaceFileSystemModel(self.pinned_paths, file_icon=file_icon)
        self._apply_tree_icons()
        self.fs_model.translate = self._tr
        self.fs_proxy_model = WorkspaceSortProxyModel(self.fs_model, self.pinned_paths, self)
        self.fs_model.setNameFilters(["*.testlog"])
        self.fs_model.setNameFilterDisables(True)  # Visar mappar, gråar ut andra filer
        self.fs_model.directoryLoaded.connect(self._on_tree_directory_loaded)
        self.fs_model.setFilter(QDir.AllDirs | QDir.Files | QDir.NoDotAndDotDot)

        self.tree = QTreeView()
        self.tree.setModel(self.fs_proxy_model)
        self.tree_delegate = WorkspaceTreeItemDelegate(self.tree)
        self.tree.setItemDelegate(self.tree_delegate)
        self.tree.setHeaderHidden(True)
        self.tree.setSortingEnabled(True)
        # File-manager selection: Shift+click/arrows for a range, Ctrl+click/Ctrl+Space to toggle.
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        # Dölj kolumner utom namn
        self.tree.hideColumn(1)
        self.tree.hideColumn(2)
        self.tree.hideColumn(3)
        self.tree.clicked.connect(self.tree_item_clicked)
        self.tree.doubleClicked.connect(self.tree_item_double_clicked)
        self.tree.customContextMenuRequested.connect(self.show_context_menu)
        self.delete_tree_item_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.tree)
        self.delete_tree_item_shortcut.activated.connect(self.delete_selected_tree_item)
        # Only while the tree has focus, so F2 in the editor never renames a file.
        self.rename_tree_item_shortcut = QShortcut(QKeySequence(Qt.Key.Key_F2), self.tree)
        self.rename_tree_item_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.rename_tree_item_shortcut.activated.connect(self.rename_selected_tree_item)
        sidebar_layout.addWidget(self.tree)

        sidebar.setMinimumWidth(200)
        sidebar.setMaximumWidth(350)

        # --- Inre splitter: editor | preview ---
        self.inner_splitter = QSplitter(Qt.Horizontal)

        self.editor = Editor(
            on_image_paste=self.handle_image_paste,
            translate=self._tr,
            link_base_path=self._editor_link_base_path,
            indent_text=INDENT_STYLE_TEXT[self.indent_style],
        )
        self.editor.setPlaceholderText("Skriv Markdown här...")
        self._apply_editor_font()
        self.editor_highlighter = MarkdownHighlighter(self.editor.document(), theme_mode=self.theme_mode)
        self._setup_find_bar()

        # The preview is added as the splitter's second widget by _ensure_preview when first shown.
        self.inner_splitter.addWidget(self.editor_panel)
        self.inner_splitter.setSizes([550, 550])

        self.outer_splitter.addWidget(sidebar)
        # The note header (folder, name, status, tags) sits above both the editor and the preview.
        self.note_header = QWidget()
        self.note_header.setObjectName("noteHeader")
        self.note_header_layout = QHBoxLayout(self.note_header)
        self.note_header_layout.setContentsMargins(24, 8, 16, 8)
        self.note_header_layout.setSpacing(10)
        note_header_names = QVBoxLayout()
        note_header_names.setSpacing(0)
        self.note_header_folder = QLabel()
        self.note_header_folder.setObjectName("noteHeaderFolder")
        self.note_header_title = QLabel()
        self.note_header_title.setObjectName("noteHeaderTitle")
        self.note_header_title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        # A long name must not force the window wider; the labels may be cut off instead.
        for label in (self.note_header_folder, self.note_header_title):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        note_header_names.addWidget(self.note_header_folder)
        note_header_names.addWidget(self.note_header_title)
        self.note_header_layout.addLayout(note_header_names, 1)
        main_column = QWidget()
        main_column_layout = QVBoxLayout(main_column)
        main_column_layout.setContentsMargins(0, 0, 0, 0)
        main_column_layout.setSpacing(0)
        main_column_layout.addWidget(self.note_header)
        main_column_layout.addWidget(self.inner_splitter, 1)
        self.outer_splitter.addWidget(main_column)
        self.outer_splitter.setSizes([260, 1100])

        self.setCentralWidget(self.outer_splitter)
        self.editor_count_label = QLabel()
        self.statusBar().addPermanentWidget(self.editor_count_label)

        outer_splitter_state = self.settings.value("outer_splitter")
        if outer_splitter_state:
            self.outer_splitter.restoreState(outer_splitter_state)

        inner_splitter_state = self.settings.value("inner_splitter")
        if inner_splitter_state:
            self.inner_splitter.restoreState(inner_splitter_state)

        self.timer = QTimer()
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.update_preview)

        # Changes to the open note made elsewhere: reload it when that is safe, otherwise ask
        # (_check_open_note_on_disk). One check after a burst of events from a sync tool.
        self.note_watcher = QFileSystemWatcher(self)
        self.note_watch_timer = QTimer(self)
        self.note_watch_timer.setSingleShot(True)
        self.note_watch_timer.setInterval(400)
        self.note_watch_timer.timeout.connect(self._check_open_note_on_disk)
        self.note_watcher.fileChanged.connect(lambda _path: self.note_watch_timer.start())
        self._note_watch_retried = False

        self.autosave_timer = QTimer()
        self.autosave_timer.setInterval(2000)
        self._save_failure_reported = False
        self.autosave_timer.timeout.connect(self.autosave)

        # A keystroke fires textChanged and cursorPositionChanged (and selectionChanged); count once after all.
        self.editor_counts_timer = QTimer(self)
        self.editor_counts_timer.setSingleShot(True)
        self.editor_counts_timer.setInterval(0)
        self.editor_counts_timer.timeout.connect(self._update_editor_counts)

        self.editor.textChanged.connect(self.timer.start)
        self.editor.textChanged.connect(self.autosave_timer.start)
        self.editor.textChanged.connect(self.editor_counts_timer.start)
        self.editor.textChanged.connect(self._sync_status_from_editor)
        self.editor.textChanged.connect(self._sync_tags_from_editor)
        self.editor.cursorPositionChanged.connect(self.editor_counts_timer.start)
        self.editor.selectionChanged.connect(self.editor_counts_timer.start)
        self.editor.verticalScrollBar().valueChanged.connect(self._sync_preview_scroll)

        self.sidebar_search_timer = QTimer(self)
        self.sidebar_search_timer.setSingleShot(True)
        self.sidebar_search_timer.setInterval(180)
        self.sidebar_search_timer.timeout.connect(lambda: self._apply_sidebar_search())
        self._update_editor_counts()

    def _setup_find_bar(self):
        self.editor_panel = QWidget()
        editor_layout = QVBoxLayout(self.editor_panel)
        editor_layout.setContentsMargins(0, 0, 0, 0)
        editor_layout.setSpacing(4)
        editor_layout.addWidget(self.editor)

        self.find_bar = DocumentFindBar(
            self.editor,
            translate=self._tr,
            action_parent=self,
            shortcut_parent=self.editor_panel,
            apply_highlights=lambda editor, selections: editor.setExtraSelections(selections),
            clear_highlights=lambda editor: editor.setExtraSelections([]),
            on_match_state_changed=self._apply_editor_stylesheet,
            parent=self.editor_panel,
        )
        self.find_input = self.find_bar.find_input
        editor_layout.addWidget(self.find_bar)

    def _configure_focus_navigation(self):
        self.menuBar().setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.toolbar.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.sidebar_search.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.btn_new_file.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.btn_new_folder.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.btn_sort.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.tree.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.editor.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        toolbar_widgets = [
            self.toolbar.widgetForAction(self.toolbar_bold_action),
            self.toolbar.widgetForAction(self.toolbar_italic_action),
            self.toolbar.widgetForAction(self.toolbar_underline_action),
            self.toolbar_heading_button,
            self.toolbar.widgetForAction(self.toolbar_bullet_action),
            self.toolbar.widgetForAction(self.toolbar_numbered_action),
            self.toolbar.widgetForAction(self.toolbar_checklist_action),
            self.toolbar.widgetForAction(self.toolbar_hr_action),
            self.toolbar.widgetForAction(self.toolbar_text_tool_action),
            self.toolbar.widgetForAction(self.toolbar_diff_action),
            *self.view_switch_buttons.values(),
        ]
        focus_chain = [self.menuBar()] + [widget for widget in toolbar_widgets if widget is not None]
        for widget in focus_chain:
            widget.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        # A text field must also take focus from a click.
        self.tags_edit.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.status_combo.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.tags_add_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        focus_chain.extend([
            self.sidebar_search, self.btn_new_file, self.btn_new_folder, self.btn_sort, self.tree,
            self.status_combo, self.tags_add_button, self.tags_edit, self.editor,
        ])
        for current_widget, next_widget in zip(focus_chain, focus_chain[1:]):
            self.setTabOrder(current_widget, next_widget)

        # Keyboard navigation between the sidebar search, the file tree and the editor.
        self.sidebar_search.installEventFilter(self)
        self.tree.installEventFilter(self)
        self.tree.viewport().installEventFilter(self)

        # Moving through the tree with the keyboard shows the highlighted note after a short
        # pause, so arrowing quickly past notes does not open (and save) each one.
        self.tree_preview_timer = QTimer(self)
        self.tree_preview_timer.setSingleShot(True)
        self.tree_preview_timer.setInterval(300)
        self.tree_preview_timer.timeout.connect(self._preview_tree_selection)

    def _preview_tree_selection(self):
        if not self.tree.hasFocus():
            return
        index = self.tree.currentIndex()
        if not index.isValid():
            return
        path = self.fs_model.filePath(self.fs_proxy_model.mapToSource(index))
        if not path.endswith(".testlog") or not os.path.isfile(path):
            return
        if self.current_file and os.path.abspath(path) == os.path.abspath(self.current_file):
            return
        # An unsaved new note would raise the "save changes?" question while browsing; leave
        # that to an explicit Enter or click.
        if not self.current_file and self._editor_has_unsaved_changes() and self.editor.toPlainText().strip():
            return
        if not self._flush_pending_changes():
            return
        self.open_testlog(path, remember=False)

    def focus_sidebar_search(self):
        self.sidebar_search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.sidebar_search.selectAll()

    def focus_file_tree(self):
        # Land on the open note when it is visible, otherwise keep the tree's own position.
        if self.current_file:
            self._select_file_in_tree(self.current_file)
        if not self.tree.currentIndex().isValid():
            first = self._first_visible_tree_file()
            if first is not None:
                self.tree.setCurrentIndex(first)
        self.tree.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _open_keyboard_context_menu(self):
        self._keyboard_menu_opened_at = time.monotonic()
        self.show_context_menu_for_current_item()

    def focus_editor_panel(self):
        # In preview-only mode the editor is hidden; go to the preview instead.
        target = self.editor if self.editor.isVisible() or self.preview is None else self.preview
        target.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _first_visible_tree_file(self):
        # Depth-first through expanded folders, as the rows appear on screen.
        def walk(parent):
            for row in range(self.fs_proxy_model.rowCount(parent)):
                index = self.fs_proxy_model.index(row, 0, parent)
                path = self.fs_model.filePath(self.fs_proxy_model.mapToSource(index))
                if path.endswith(".testlog") and os.path.isfile(path):
                    return index
                if self.tree.isExpanded(index):
                    found = walk(index)
                    if found is not None:
                        return found
            return None

        return walk(self.tree.rootIndex())

    def _open_tree_index(self, index):
        path = self.fs_model.filePath(self.fs_proxy_model.mapToSource(index))
        if os.path.isdir(path):
            self.tree.setExpanded(index, not self.tree.isExpanded(index))
            return
        if not path.endswith(".testlog"):
            return
        self.tree.setCurrentIndex(index)
        self.tree_item_clicked(index)
        if self.current_file and os.path.abspath(self.current_file) == os.path.abspath(path):
            self.editor.setFocus(Qt.FocusReason.OtherFocusReason)

    def eventFilter(self, obj, event):
        if obj is self.tree and event.type() == event.Type.KeyPress:
            if event.key() == Qt.Key.Key_F10 and event.modifiers() == Qt.KeyboardModifier.ShiftModifier:
                self._open_keyboard_context_menu()
                return True
        if obj in (self.tree, self.tree.viewport()) and event.type() == event.Type.ContextMenu:
            # A keyboard-triggered menu (Windows sends one for the Menu key) has no click position;
            # use the highlighted row, and skip it right after the key press already opened one.
            if event.reason() == event.Reason.Keyboard:
                if time.monotonic() - getattr(self, "_keyboard_menu_opened_at", 0.0) > 0.5:
                    self._open_keyboard_context_menu()
                return True
        if event.type() == event.Type.KeyPress and event.modifiers() in (
            Qt.KeyboardModifier.NoModifier,
            Qt.KeyboardModifier.KeypadModifier,
        ):
            key = event.key()
            if obj is self.sidebar_search:
                if key == Qt.Key.Key_Down:
                    first = self._first_visible_tree_file()
                    if first is not None:
                        self.tree.setCurrentIndex(first)
                    self.tree.setFocus(Qt.FocusReason.OtherFocusReason)
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self.sidebar_search_timer.stop()
                    self._apply_sidebar_search()
                    first = self._first_visible_tree_file()
                    if first is not None:
                        self._open_tree_index(first)
                    return True
                if key == Qt.Key.Key_Escape:
                    if self.sidebar_search.text():
                        self.sidebar_search.clear()
                    else:
                        self.editor.setFocus(Qt.FocusReason.OtherFocusReason)
                    return True
            elif obj is self.tree:
                if key in TREE_NAVIGATION_KEYS:
                    self.tree_preview_timer.start()
                if key == Qt.Key.Key_Menu:
                    self._open_keyboard_context_menu()
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.tree.currentIndex().isValid():
                    self.tree_preview_timer.stop()
                    self._open_tree_index(self.tree.currentIndex())
                    return True
                if key == Qt.Key.Key_Escape:
                    self.editor.setFocus(Qt.FocusReason.OtherFocusReason)
                    return True
        return super().eventFilter(obj, event)

    def set_sort(self, mode):
        self.sort_mode = mode
        if mode == SortMode.NAME:
            sort_column = 0
            sort_order = Qt.SortOrder.AscendingOrder
            self.action_sort_name.setChecked(True)
        elif mode == SortMode.MODIFIED:
            sort_column = 3
            sort_order = Qt.SortOrder.AscendingOrder
            self.action_sort_modified.setChecked(True)
        elif mode == SortMode.STATUS:
            sort_column = 0
            sort_order = Qt.SortOrder.AscendingOrder
            self.action_sort_status.setChecked(True)
        else:
            sort_column = 0
            sort_order = Qt.SortOrder.AscendingOrder
            self.action_sort_created.setChecked(True)

        self.fs_proxy_model.set_sort_mode(mode.value)
        self.tree.sortByColumn(sort_column, sort_order)
        self.settings.setValue("sort_mode", mode.value)
        self._update_sort_button()

    def _update_sort_button(self):
        if self.sort_mode == SortMode.MODIFIED:
            self.btn_sort.setText(self._tr("New-Old"))
            return
        if self.sort_mode == SortMode.CREATED:
            self.btn_sort.setText(self._tr("Created"))
            return
        if self.sort_mode == SortMode.STATUS:
            self.btn_sort.setText(self._tr("Status"))
            return
        self.btn_sort.setText(self._tr("A-Z"))

    def _schedule_sidebar_search(self, text):
        self.sidebar_search_timer.start()

    def _apply_sidebar_search(self):
        text = self.sidebar_search.text()
        has_search = bool(text)
        # Remember the open folders once per search; an empty set (nothing open) counts as remembered.
        if has_search and getattr(self, "_tree_expanded_paths_before_search", None) is None:
            self._tree_expanded_paths_before_search = self._expanded_tree_paths()
        self.fs_proxy_model.set_search(text)
        self._set_tree_workspace_root()
        if has_search:
            self.tree.expandAll()
        elif getattr(self, "_tree_expanded_paths_before_search", None) is not None:
            self._restore_expanded_tree_paths(self._tree_expanded_paths_before_search)
            self._tree_expanded_paths_before_search = None
        self.tree.viewport().update()

    def _on_tree_directory_loaded(self, _path):
        # Folders load lazily; while searching, expand matches that arrive after expandAll().
        if self.sidebar_search.text():
            self.tree.expandAll()

    def _expanded_tree_paths(self):
        expanded_paths = set()

        def walk(parent_index):
            for row in range(self.fs_proxy_model.rowCount(parent_index)):
                index = self.fs_proxy_model.index(row, 0, parent_index)
                if not index.isValid():
                    continue
                source_index = self.fs_proxy_model.mapToSource(index)
                if not source_index.isValid():
                    continue
                if self.tree.isExpanded(index):
                    expanded_paths.add(self.fs_model.filePath(source_index))
                    walk(index)

        walk(self.tree.rootIndex())
        return expanded_paths

    def _restore_expanded_tree_paths(self, expanded_paths):
        def walk(parent_index):
            for row in range(self.fs_proxy_model.rowCount(parent_index)):
                index = self.fs_proxy_model.index(row, 0, parent_index)
                if not index.isValid():
                    continue
                source_index = self.fs_proxy_model.mapToSource(index)
                if not source_index.isValid():
                    continue
                path = self.fs_model.filePath(source_index)
                if path in expanded_paths:
                    self.tree.expand(index)
                    walk(index)

        # Collapse first: folders the search opened inside collapsed parents would otherwise stay open.
        self.tree.collapseAll()
        walk(self.tree.rootIndex())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_F10:
            menubar = self.menuBar()
            menubar.setFocus(Qt.FocusReason.ShortcutFocusReason)
            menubar.setActiveAction(self.file_menu.menuAction())
            event.accept()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.modal_overlay is not None and self.modal_overlay.isVisible():
            self.modal_overlay.setGeometry(self.rect())

    def closeEvent(self, event):
        if not self._flush_pending_changes():
            event.ignore()
            return
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("outer_splitter", self.outer_splitter.saveState())
        if self.view_mode == ViewMode.SPLIT:
            self.settings.setValue("inner_splitter", self.inner_splitter.saveState())
            self.settings.setValue("inner_splitter_sizes", self.inner_splitter.saveState())
        self.settings.setValue("view_mode", self.view_mode.value)
        shutil.rmtree(self.session_dir, ignore_errors=True)
        super().closeEvent(event)

    def toggle_editor_preview(self):
        if self.view_mode != ViewMode.SINGLE:
            return
        if self.editor_panel.isVisible():
            self.editor_panel.setVisible(False)
            self._ensure_preview().setVisible(True)
            self.update_preview()
        else:
            self.editor_panel.setVisible(True)
            if self.preview is not None:
                self.preview.setVisible(False)
            self.editor.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self._sync_view_switch()

    def set_split_mode(self, enabled):
        if enabled:
            self.view_mode = ViewMode.SPLIT
            self.editor_panel.setVisible(True)
            self._ensure_preview().setVisible(True)
            sizes = self.settings.value("inner_splitter_sizes")
            if sizes:
                self.inner_splitter.restoreState(sizes)
            else:
                total = self.inner_splitter.width()
                half = max(1, total // 2)
                self.inner_splitter.setSizes([half, half])
            self.update_preview()
        else:
            if self.view_mode == ViewMode.SPLIT:
                self.settings.setValue("inner_splitter_sizes", self.inner_splitter.saveState())
            self.view_mode = ViewMode.SINGLE
            self.editor_panel.setVisible(True)
            if self.preview is not None:
                self.preview.setVisible(False)
        if self.action_split_view.isChecked() != enabled:
            self.action_split_view.setChecked(enabled)
        self.settings.setValue("view_mode", self.view_mode.value)
        self._sync_view_switch()

    def set_view(self, name):
        if name == "split":
            self.set_split_mode(True)
            return
        if self.view_mode == ViewMode.SPLIT:
            self.set_split_mode(False)
        # isHidden, not isVisible: this also runs before the window is shown.
        if (name == "preview") != self.editor_panel.isHidden():
            self.toggle_editor_preview()
        self._sync_view_switch()

    def _sync_view_switch(self):
        if not hasattr(self, "view_switch_buttons"):
            return
        if self.view_mode == ViewMode.SPLIT:
            current = "split"
        else:
            current = "preview" if self.editor_panel.isHidden() else "edit"
        self.view_switch_buttons[current].setChecked(True)

    def _editor_selected_or_all_text(self):
        cursor = self.editor.textCursor()
        if cursor.hasSelection():
            return cursor.selectedText().replace("\u2029", "\n"), True
        return self.editor.toPlainText(), False

    def _replace_editor_selected_or_all_text(self, text, replace_selection):
        cursor = self.editor.textCursor()
        if replace_selection and cursor.hasSelection():
            cursor.insertText(text)
            self.editor.setTextCursor(cursor)
        else:
            self.editor.setPlainText(text)

    def open_find_bar(self):
        self.find_bar.open_bar()

    def close_find_bar(self):
        self.find_bar.close_bar()

    def open_fulltext_search(self):
        if not self.workspace_dir or not os.path.isdir(self.workspace_dir):
            self.statusBar().showMessage(self._tr("Select workspace first"), 3000)
            return

        if self.fulltext_search_dialog is None:
            self.fulltext_search_dialog = FullTextSearchDialog(self)
            self.fulltext_search_dialog.apply_theme(self._theme_palette(), self.theme_mode)
            self.fulltext_search_dialog.resultActivated.connect(self._open_fulltext_search_result)

        self.fulltext_search_dialog.open_for_workspace(
            self.workspace_dir,
            self.fulltext_index,
            indexing_active=self.fulltext_indexing,
            progress=self.fulltext_index_progress,
        )

    def open_recent_switcher(self):
        if not self.workspace_dir or not os.path.isdir(self.workspace_dir):
            self.statusBar().showMessage(self._tr("Select workspace first"), 3000)
            return

        if self.recent_files_switcher is None:
            self.recent_files_switcher = RecentFilesSwitcher(self)
        self.recent_files_switcher.apply_theme(self._theme_palette(), self.theme_mode)

        self.recent_files_switcher.open_for_workspace(self.workspace_dir)

    def _open_find_bar_with_term(self, term):
        self.find_bar.open_bar(term)
        QTimer.singleShot(0, self.editor.setFocus)

    def _start_fulltext_indexing(self):
        if not self.workspace_dir or not os.path.isdir(self.workspace_dir):
            self.fulltext_index = {}
            self.fulltext_indexing = False
            self.fulltext_index_progress = (0, 0)
            return

        self.fulltext_index_generation += 1
        generation = self.fulltext_index_generation
        self.fulltext_indexing = True
        self.fulltext_index_progress = (0, 0)
        self.fulltext_index_overrides = {}

        indexer = Indexer(
            self.workspace_dir,
            on_progress=lambda current, total: self.fulltext_index_signals.progress.emit(generation, current, total),
            on_complete=lambda index: self.fulltext_index_signals.complete.emit(generation, index),
        )
        indexer.start()

        if self.fulltext_search_dialog is not None:
            self.fulltext_search_dialog.update_progress(*self.fulltext_index_progress)

    @Slot(int, int, int)
    def _on_fulltext_index_progress(self, generation, current, total):
        if generation != self.fulltext_index_generation:
            return
        self.fulltext_index_progress = (current, total)
        if self.fulltext_search_dialog is not None:
            self.fulltext_search_dialog.update_progress(current, total)

    @Slot(int, dict)
    def _on_fulltext_index_complete(self, generation, index):
        if generation != self.fulltext_index_generation:
            return

        merged_index = dict(index)
        for path, note_text in self.fulltext_index_overrides.items():
            if note_text is None:
                merged_index.pop(path, None)
            else:
                merged_index[path] = note_text

        self.fulltext_index = merged_index
        self.fulltext_indexing = False
        self.fulltext_index_progress = (self.fulltext_index_progress[1], self.fulltext_index_progress[1])
        if self.fulltext_search_dialog is not None:
            self.fulltext_search_dialog.update_index(self.fulltext_index)
            self.fulltext_search_dialog.mark_index_complete()

    def _record_fulltext_index_override(self, path, note_text):
        if self.fulltext_indexing:
            self.fulltext_index_overrides[path] = note_text

    def _update_fulltext_index_for_file(self, path):
        if not path or not path.endswith(".testlog"):
            return
        if not self.workspace_dir:
            return

        workspace_abs = os.path.abspath(self.workspace_dir)
        try:
            common_path = os.path.commonpath([os.path.abspath(path), workspace_abs])
        except ValueError:
            return
        if common_path != workspace_abs:
            return

        note_text = read_testlog_note_text(path)
        if note_text is None:
            self.fulltext_index.pop(path, None)
        else:
            self.fulltext_index[path] = note_text
        self._record_fulltext_index_override(path, note_text)

        if self.fulltext_search_dialog is not None:
            self.fulltext_search_dialog.update_index(self.fulltext_index)

    def _remove_fulltext_index_entries_for_path(self, path):
        normalized_path = os.path.abspath(path)
        remaining_index = {}
        for indexed_path, text in self.fulltext_index.items():
            indexed_abs = os.path.abspath(indexed_path)
            if indexed_abs == normalized_path or indexed_abs.startswith(normalized_path + os.sep):
                self._record_fulltext_index_override(indexed_path, None)
                continue
            remaining_index[indexed_path] = text
        self.fulltext_index = remaining_index

        if self.fulltext_search_dialog is not None:
            self.fulltext_search_dialog.update_index(self.fulltext_index)

    def _open_fulltext_search_result(self, path, query):
        if self.current_file and os.path.abspath(path) == os.path.abspath(self.current_file):
            self._open_find_bar_with_term(query)
            return

        if not self._flush_pending_changes():
            return

        self.open_testlog(path)
        self._open_find_bar_with_term(query)

    def _transform_editor_base64_encode(self):
        text, replace_selection = self._editor_selected_or_all_text()
        encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
        self._replace_editor_selected_or_all_text(encoded, replace_selection)

    def _transform_editor_base64_decode(self):
        text, replace_selection = self._editor_selected_or_all_text()
        try:
            decoded = decode_base64_text(text)
        except TransformError as error:
            QMessageBox.warning(self, self._tr("Transform"), self._tr(str(error)))
            return
        self._replace_editor_selected_or_all_text(decoded, replace_selection)

    def _transform_editor_url_encode(self):
        text, replace_selection = self._editor_selected_or_all_text()
        self._replace_editor_selected_or_all_text(encode_url_component(text), replace_selection)

    def _transform_editor_url_decode(self):
        text, replace_selection = self._editor_selected_or_all_text()
        try:
            decoded = decode_url_component(text)
        except TransformError as error:
            QMessageBox.warning(self, self._tr("Transform"), self._tr(str(error)))
            return
        self._replace_editor_selected_or_all_text(decoded, replace_selection)

    def _transform_editor_format_json(self):
        text, replace_selection = self._editor_selected_or_all_text()
        formatted, valid, error = format_json_best_effort(text)
        self._replace_editor_selected_or_all_text(
            formatted,
            replace_selection,
        )
        if not valid:
            self.statusBar().showMessage(
                self._tr("Best-effort JSON formatting applied: {error}").format(error=error),
                5000,
            )

    def _transform_editor_guess_markdown(self):
        text, replace_selection = self._editor_selected_or_all_text()
        guessed = guess_markdown_from_plain_text(text)
        self._replace_editor_selected_or_all_text(guessed, replace_selection)

    def _insert_line_prefix(self, prefix):
        cursor = self.editor.textCursor()
        cursor.beginEditBlock()
        start = cursor.selectionStart()
        end = cursor.selectionEnd()

        if cursor.hasSelection():
            cursor.setPosition(start)
            first_block = cursor.block().blockNumber()
            cursor.setPosition(end)
            if cursor.positionInBlock() == 0 and end > start:
                last_block = max(first_block, cursor.block().blockNumber() - 1)
            else:
                last_block = cursor.block().blockNumber()
        else:
            first_block = cursor.block().blockNumber()
            last_block = first_block

        doc = self.editor.document()
        all_prefixed = True
        for block_number in range(first_block, last_block + 1):
            if not doc.findBlockByNumber(block_number).text().startswith(prefix):
                all_prefixed = False
                break

        for block_number in range(first_block, last_block + 1):
            block = doc.findBlockByNumber(block_number)
            line_cursor = self.editor.textCursor()
            line_cursor.setPosition(block.position())

            if all_prefixed:
                for _ in range(len(prefix)):
                    line_cursor.deleteChar()
            else:
                line_cursor.insertText(prefix)

        cursor.endEditBlock()
        self.editor.setFocus()

    def _insert_horizontal_rule(self):
        cursor = self.editor.textCursor()
        cursor.insertText("\n---\n")
        self.editor.setTextCursor(cursor)
        self.editor.setFocus()

    def insert_link(self):
        selected_text = self.editor.textCursor().selectedText().replace("\u2029", "\n")
        initial_text = selected_text
        initial_url = ""
        if self._looks_like_url(selected_text):
            initial_text = ""
            initial_url = selected_text.strip()

        dialog = QDialog(self)
        dialog.setWindowTitle(self._tr("Insert Link..."))
        dialog.resize(460, dialog.sizeHint().height())
        layout = QVBoxLayout(dialog)
        form_layout = QFormLayout()

        text_input = QLineEdit(dialog)
        text_input.setText(initial_text)
        url_input = QLineEdit(dialog)
        url_input.setText(initial_url)

        form_layout.addRow(self._tr("Text:"), text_input)
        form_layout.addRow(self._tr("URL:"), url_input)
        layout.addLayout(form_layout)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=dialog,
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        url = url_input.text().strip()
        text = text_input.text().strip()
        if not url:
            return
        if not text:
            text = url

        self.editor.insert_markdown_text(f"[{text}]({url})")
        self.editor.setFocus()

    def insert_image(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(self._tr("Insert Image..."))
        dialog.resize(520, dialog.sizeHint().height())
        layout = QVBoxLayout(dialog)
        form_layout = QFormLayout()

        alt_input = QLineEdit(dialog)
        selected_text = self.editor.textCursor().selectedText().replace("\u2029", "\n").strip()
        if selected_text and not self._looks_like_url(selected_text):
            alt_input.setText(selected_text)

        source_input = QLineEdit(dialog)
        browse_button = QPushButton(self._tr("Browse..."), dialog)
        copy_checkbox = QCheckBox(self._tr("Copy image into note"), dialog)
        copy_checkbox.setChecked(True)

        source_row = QHBoxLayout()
        source_row.setContentsMargins(0, 0, 0, 0)
        source_row.addWidget(source_input, 1)
        source_row.addWidget(browse_button)

        form_layout.addRow(self._tr("Alt text:"), alt_input)
        form_layout.addRow(self._tr("Path or URL:"), source_row)
        form_layout.addRow("", copy_checkbox)
        layout.addLayout(form_layout)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=dialog,
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        def choose_image_file():
            path, _ = QFileDialog.getOpenFileName(
                self,
                self._tr("Select image"),
                "",
                self._tr("Image Files (*.png *.jpg *.jpeg *.gif *.bmp *.webp *.svg)"),
            )
            if not path:
                return
            source_input.setText(path)
            if not alt_input.text().strip():
                alt_input.setText(Path(path).stem.replace("-", " ").replace("_", " "))
            copy_checkbox.setChecked(True)

        browse_button.clicked.connect(choose_image_file)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        source_value = source_input.text().strip()
        if not source_value:
            return

        alt_text = alt_input.text().strip()
        markdown_source = source_value
        if self._should_copy_inserted_image(source_value, copy_checkbox.isChecked()):
            markdown_source = self._copy_image_into_note(source_value)
            if markdown_source is None:
                return

        self.editor.insert_markdown_text(f"![{alt_text}]({markdown_source})")
        self.editor.setFocus()

    def _looks_like_url(self, text):
        candidate = text.strip()
        return bool(candidate) and re.match(r"^(https?|ftp|file)://\S+$", candidate) is not None

    def _should_copy_inserted_image(self, source_value, copy_requested):
        if not copy_requested:
            return False
        if self._looks_like_url(source_value):
            return False
        return os.path.exists(source_value)

    def _copy_image_into_note(self, source_path):
        source_abs = os.path.abspath(source_path)
        images_abs = os.path.abspath(self.images_dir)
        if source_abs.startswith(images_abs + os.sep):
            return f"images/{url_quote(os.path.basename(source_abs))}"

        base_name = os.path.basename(source_abs)
        candidate_name = base_name
        stem = Path(base_name).stem
        suffix = Path(base_name).suffix
        counter = 2
        destination = os.path.join(self.images_dir, candidate_name)
        while os.path.exists(destination):
            candidate_name = f"{stem}-{counter}{suffix}"
            destination = os.path.join(self.images_dir, candidate_name)
            counter += 1

        try:
            shutil.copy2(source_abs, destination)
        except OSError:
            QMessageBox.warning(
                self,
                self._tr("Insert Image..."),
                self._tr("Could not copy image into note"),
            )
            return None
        return f"images/{url_quote(candidate_name)}"

    def open_workspace(self):
        path = QFileDialog.getExistingDirectory(self, self._tr("Select workspace"))
        if not path:
            return
        self._set_workspace(path)

    def open_text_tool(self):
        if not hasattr(self, "text_tool_dialog") or self.text_tool_dialog is None:
            self.text_tool_dialog = TextToolDialog(self._tr, self)
            self.text_tool_dialog.apply_theme(self._theme_palette())
        self.text_tool_dialog.show()
        self.text_tool_dialog.raise_()
        self.text_tool_dialog.activateWindow()

    def open_diff_window(self):
        if self.diff_window is None:
            self.diff_window = DiffWindow(self._tr, self._theme_palette(), self.editor.font(), self)
        self.diff_window.show()
        self.diff_window.raise_()
        self.diff_window.activateWindow()

    def send_editor_text_to_diff(self, pane_name):
        self.open_diff_window()
        self.diff_window.set_pane_text(pane_name, self.editor.toPlainText())

    def show_version_history(self, path=None):
        """Earlier versions of the open note, or of `path` after opening it."""
        if path and not self._is_open_file(path):
            if not self._flush_pending_changes() or not self.open_testlog(path):
                return
        if not self.current_file:
            return
        # Save first, so "Current" is what is on disk and the list holds the newest version.
        if not self._flush_pending_changes():
            return
        if self.history_window is None:
            self.history_window = VersionHistoryWindow(self._tr, self._theme_palette(), self.editor.font(), self)
            self.history_window.restore_requested.connect(self._restore_version)
            self.history_window.compare_requested.connect(self._compare_version)
        self._refresh_history_window(force=True)
        self.history_window.show()
        self.history_window.raise_()
        self.history_window.activateWindow()

    def _refresh_history_window(self, force=False):
        window = getattr(self, "history_window", None)
        if window is None or not (force or window.isVisible()):
            return
        name = Path(self.current_file).stem if self.current_file else ""
        versions = note_history.read_versions_from_dir(self.history_dir) if self.current_file else []
        window.set_versions(name, versions, self.editor.toPlainText(), pinned_stamp=self._session_start_stamp)

    def _restore_version(self, text, label=""):
        # Save what was typed since the last autosave first, so it is in the version kept below.
        if self._editor_has_unsaved_changes() and not self.save_file():
            return
        if text == self.editor.toPlainText():
            return
        # The text being replaced is kept as a version on the save below, whatever the timing.
        self._force_history_record = True
        cursor = self.editor.textCursor()
        position = cursor.position()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(text)
        cursor.endEditBlock()
        cursor.setPosition(min(position, len(self.editor.toPlainText())))
        self.editor.setTextCursor(cursor)
        self._sync_status_from_editor()
        self._sync_tags_from_editor()
        if self.save_file():
            self.statusBar().showMessage(
                self._tr("Restored the version from {time}. Ctrl+Z undoes it.").format(time=label), 8000
            )

    def _compare_version(self, text, label=""):
        self.open_diff_window()
        self.diff_window.set_pane_text("a", text)
        self.diff_window.set_pane_text("b", self.editor.toPlainText())

    def refresh_pinned(self):
        valid_paths = [path for path in self.pinned_files if os.path.exists(path)]
        if valid_paths != self.pinned_files:
            self.pinned_files = valid_paths
            self._save_pinned_files()

        self.pinned_paths.clear()
        self.pinned_paths.update(self.pinned_files)
        self.fs_proxy_model.invalidate()
        self.set_sort(self.sort_mode)
        self.tree.viewport().update()

    def show_context_menu(self, pos):
        self._show_tree_context_menu(self.tree.indexAt(pos), self.tree.viewport().mapToGlobal(pos))

    def show_context_menu_for_current_item(self):
        # Keyboard (Menu key, Shift+F10): open the menu for the highlighted row, just below it.
        index = self.tree.currentIndex()
        if not index.isValid():
            return
        self.tree.scrollTo(index)
        rect = self.tree.visualRect(index)
        self._show_tree_context_menu(index, self.tree.viewport().mapToGlobal(rect.bottomLeft() + QPoint(16, 0)))

    def _show_tree_context_menu(self, index, global_pos):
        if not index.isValid():
            return

        source_index = self.fs_proxy_model.mapToSource(index)
        path = self.fs_model.filePath(source_index)
        is_file = path.endswith(".testlog") and os.path.isfile(path)
        is_dir = os.path.isdir(path)
        if not is_file and not is_dir:
            return

        selected = self._selected_tree_paths()
        if path not in selected:
            # Right-click outside the selection makes that row the only selection, as in file
            # managers, so the menu never acts on rows the user did not point at.
            self.tree.selectionModel().setCurrentIndex(
                index,
                QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
            )
            selected = [path]
        if len(selected) > 1:
            self._show_multi_item_menu(selected, global_pos)
            return

        menu = QMenu(self)

        if self._is_trash_root(path):
            empty_action = menu.addAction(self._tr("Empty Trash"))
            if menu.exec(global_pos) == empty_action:
                self.empty_workspace_trash()
            return

        if self._is_trashed_item(path):
            restore_action = menu.addAction(self._tr("Restore"))
            delete_action = menu.addAction(self._tr("Delete"))
            chosen = menu.exec(global_pos)
            if chosen == restore_action:
                self.restore_item(path)
            elif chosen == delete_action:
                self.delete_item(path)
            return

        rename_action = menu.addAction(self._tr("Rename"))
        delete_action = menu.addAction(self._tr("Delete"))
        move_action = menu.addAction(self._tr("Move To..."))
        if is_file:
            status_menu = menu.addMenu(self._tr("Status"))
            status_actions = {}
            current_status = get_testlog_status(self.editor.toPlainText()) if self.current_file and os.path.abspath(path) == os.path.abspath(self.current_file) else read_testlog_status_from_archive(path)
            for status in TESTLOG_STATUS_OPTIONS:
                action = status_menu.addAction(self._tr(TESTLOG_STATUS_LABELS[status]))
                action.setCheckable(True)
                action.setChecked(status == current_status)
                status_actions[action] = status
            tags_action = menu.addAction(self._tr("Tags..."))
            history_action = menu.addAction(self._tr("Version History..."))
            menu.addSeparator()
            pin_action = menu.addAction(self._tr("Unpin") if path in self.pinned_paths else self._tr("Pin to Top"))
            menu.addSeparator()
            archive_action = menu.addAction(self._tr("Archive"))
        else:
            status_actions = {}
            tags_action = None
            history_action = None
            pin_action = None
            archive_action = None

        chosen = menu.exec(global_pos)
        if chosen == rename_action:
            self.rename_item(path)
        elif chosen == delete_action:
            self.delete_item(path)
        elif chosen == move_action:
            self.move_item(path)
        elif chosen in status_actions:
            self.set_file_status(path, status_actions[chosen])
        elif chosen == tags_action:
            self.edit_file_tags(path)
        elif chosen == history_action:
            self.show_version_history(path)
        elif chosen == pin_action:
            self.toggle_pin(path)
        elif chosen == archive_action:
            self.archive_item(path)

    def _show_multi_item_menu(self, paths, global_pos):
        menu = QMenu(self)
        header = menu.addAction(self._tr("{count} items selected").format(count=len(paths)))
        header.setEnabled(False)
        menu.addSeparator()

        if all(self._is_trashed_item(path) for path in paths):
            restore_action = menu.addAction(self._tr("Restore"))
            delete_action = menu.addAction(self._tr("Delete"))
            chosen = menu.exec(global_pos)
            if chosen == restore_action:
                self.bulk_restore(paths)
            elif chosen == delete_action:
                self.bulk_delete(paths)
            return

        # Status, tags, pin and archive apply to notes outside Trash; Move To... and Delete to
        # everything selected (folders included).
        outside_trash = [path for path in paths if not (self.workspace_dir and is_in_trash(self.workspace_dir, path))]
        notes = self._notes_in(outside_trash)

        status_menu = menu.addMenu(self._tr("Status"))
        status_actions = {}
        statuses = {get_testlog_status(self.editor.toPlainText()) if self._is_open_file(path) else read_testlog_status_from_archive(path) for path in notes}
        for status in TESTLOG_STATUS_OPTIONS:
            action = status_menu.addAction(self._tr(TESTLOG_STATUS_LABELS[status]))
            action.setCheckable(True)
            action.setChecked(statuses == {status})
            status_actions[action] = status
        status_menu.setEnabled(bool(notes))
        add_tags_action = menu.addAction(self._tr("Add tags..."))
        remove_tags_action = menu.addAction(self._tr("Remove tags..."))
        menu.addSeparator()
        any_unpinned = not notes or any(path not in self.pinned_files for path in notes)
        pin_action = menu.addAction(self._tr("Pin to Top") if any_unpinned else self._tr("Unpin"))
        menu.addSeparator()
        move_action = menu.addAction(self._tr("Move To..."))
        archive_action = menu.addAction(self._tr("Archive"))
        delete_action = menu.addAction(self._tr("Delete"))
        for action in (add_tags_action, remove_tags_action, pin_action, archive_action):
            action.setEnabled(bool(notes))
        move_action.setEnabled(bool(outside_trash))

        chosen = menu.exec(global_pos)
        if chosen in status_actions:
            self.bulk_set_status(notes, status_actions[chosen])
        elif chosen == add_tags_action:
            self.bulk_add_tags(notes)
        elif chosen == remove_tags_action:
            self.bulk_remove_tags(notes)
        elif chosen == pin_action:
            self.bulk_toggle_pin(notes)
        elif chosen == move_action:
            self.bulk_move(outside_trash)
        elif chosen == archive_action:
            self.bulk_archive(notes)
        elif chosen == delete_action:
            self.bulk_delete(paths)

    def _selected_tree_paths(self):
        # Selected notes and folders in on-screen order. Rows hidden inside a collapsed folder
        # stay selected in Qt's model but must not be acted on, so they are left out.
        rows = [index for index in self.tree.selectionModel().selectedRows() if self._tree_row_visible(index)]
        if not rows and self.tree.currentIndex().isValid():
            rows = [self.tree.currentIndex()]
        rows.sort(key=lambda index: self.tree.visualRect(index).top())
        paths = []
        for index in rows:
            path = self.fs_model.filePath(self.fs_proxy_model.mapToSource(index))
            if self._is_tree_item(path) and path not in paths:
                paths.append(path)
        return paths

    def _tree_row_visible(self, index):
        parent = index.parent()
        while parent.isValid() and parent != self.tree.rootIndex():
            if not self.tree.isExpanded(parent):
                return False
            parent = parent.parent()
        return True

    def _is_tree_item(self, path):
        if not path or (self.workspace_dir and os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(self.workspace_dir))):
            return False
        return (path.endswith(".testlog") and os.path.isfile(path)) or os.path.isdir(path)

    def _selected_tree_item_path(self):
        index = self.tree.currentIndex()
        if not index.isValid():
            return None

        source_index = self.fs_proxy_model.mapToSource(index)
        path = self.fs_model.filePath(source_index)
        is_file = path.endswith(".testlog") and os.path.isfile(path)
        is_dir = os.path.isdir(path)
        return path if is_file or is_dir else None

    def delete_selected_tree_item(self):
        paths = self._selected_tree_paths()
        if len(paths) > 1:
            self.bulk_delete(paths)
            return
        path = self._selected_tree_item_path()
        if path:
            self.delete_item(path)

    def rename_selected_tree_item(self):
        # Renaming several items at once has no sensible meaning.
        if len(self._selected_tree_paths()) > 1:
            return
        path = self._selected_tree_item_path()
        if path:
            self.rename_item(path)

    def set_file_status(self, path, status):
        normalized_status = normalize_testlog_status(status)
        if not path.endswith(".testlog") or not os.path.isfile(path):
            return False

        if self.current_file and os.path.abspath(path) == os.path.abspath(self.current_file):
            self.current_status = normalized_status
            self._set_status_combo(normalized_status)
            updated_text = set_testlog_status(self.editor.toPlainText(), normalized_status)
            if updated_text != self.editor.toPlainText():
                self._replace_editor_text_preserving_cursor(updated_text)
            return self.save_file()

        try:
            self._write_status_to_testlog(path, normalized_status)
        except Exception:
            logger.exception("Could not change status of %s", path)
            self.statusBar().showMessage(self._tr("Could not save {name}").format(name=os.path.basename(path)))
            return False
        self._update_fulltext_index_for_file(path)
        self.fs_model.refresh_status(path)
        self._refresh_sidebar_sort()
        return True

    def _write_status_to_testlog(self, path, status):
        rewrite_testlog_status(path, status)

    def _is_open_file(self, path):
        return bool(self.current_file) and os.path.abspath(path) == os.path.abspath(self.current_file)

    def edit_file_tags(self, path):
        current = get_testlog_tags(self.editor.toPlainText()) if self._is_open_file(path) else self.fs_model.tags_for_path(path)
        text, accepted = QInputDialog.getText(
            self,
            self._tr("Tags"),
            self._tr("Tags (comma-separated):"),
            text=format_testlog_tags(current),
        )
        if accepted:
            self.set_file_tags(path, text)

    def set_file_tags(self, path, tags):
        normalized_tags = normalize_testlog_tags(tags)
        if not path.endswith(".testlog") or not os.path.isfile(path):
            return False

        if self._is_open_file(path):
            updated_text = set_testlog_tags(self.editor.toPlainText(), normalized_tags)
            if updated_text != self.editor.toPlainText():
                self._replace_editor_text_preserving_cursor(updated_text)
            return self.save_file()

        try:
            rewrite_testlog_tags(path, normalized_tags)
        except Exception:
            logger.exception("Could not change tags of %s", path)
            self.statusBar().showMessage(self._tr("Could not save {name}").format(name=os.path.basename(path)))
            return False
        self._update_fulltext_index_for_file(path)
        self.fs_model.refresh_status(path)
        self._refresh_sidebar_sort()
        return True

    def _check_item_name(self, name, title):
        # An invalid name used to leave a new note that could never be saved, and with it a
        # window that could not be closed.
        if is_valid_item_name(name):
            return True
        QMessageBox.warning(
            self,
            title,
            self._tr('"{name}" is not a valid name. Avoid < > : " / \\ | ? * and a trailing dot or space.').format(name=name),
        )
        return False

    def _is_trash_root(self, path):
        return bool(self.workspace_dir) and os.path.normcase(os.path.abspath(path)) == os.path.normcase(trash_dir(self.workspace_dir))

    def _is_trashed_item(self, path):
        return bool(self.workspace_dir) and is_in_trash(self.workspace_dir, path) and not self._is_trash_root(path)

    def _restore_one(self, path):
        # Returns (restored path, None) or (None, error message); no dialogs.
        try:
            new_path = restore_from_trash(self.workspace_dir, path)
        except (TrashError, OSError):
            logger.exception("Could not restore %s from Trash", path)
            return None, self._tr("Could not restore {name}.").format(name=os.path.basename(path))
        self._update_tracked_paths(path, new_path)
        return new_path, None

    def restore_item(self, path):
        new_path, error = self._restore_one(path)
        if error:
            QMessageBox.warning(self, self._tr("Restore"), error)
            return
        self.refresh_pinned()
        # Unlike delete and archive, reveal the item: the user went to Trash to get it back.
        self._select_file_in_tree(new_path, retry_attempts=6)
        self._start_fulltext_indexing()

    def empty_workspace_trash(self):
        answer = QMessageBox.question(
            self,
            self._tr("Empty Trash"),
            self._tr("Permanently delete everything in Trash? This cannot be undone."),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        trash = trash_dir(self.workspace_dir)
        was_open_in_trash = bool(self.current_file) and is_in_trash(self.workspace_dir, self.current_file)
        try:
            empty_trash(self.workspace_dir)
        except OSError:
            logger.exception("Could not empty Trash in %s", self.workspace_dir)
            QMessageBox.warning(self, self._tr("Empty Trash"), self._tr("Could not empty Trash."))
        self._remove_tracked_paths(trash)
        self.refresh_pinned()
        if was_open_in_trash and self.current_file is None:
            self.editor.clear()
            self.tree.clearSelection()
            self.setWindowTitle(self._window_title())

    def rename_item(self, path):
        if self._is_trash_root(path):
            return
        current_name = Path(path).name if os.path.isdir(path) else Path(path).stem
        dialog = QInputDialog(self)
        dialog.setInputMode(QInputDialog.InputMode.TextInput)
        dialog.setWindowTitle(self._tr("Rename"))
        dialog.setLabelText(self._tr("Filename (without .testlog):"))
        dialog.setTextValue(current_name)
        dialog.resize(460, dialog.sizeHint().height())
        QTimer.singleShot(0, lambda: self._position_rename_dialog_cursor(dialog, current_name))

        if dialog.exec() != QInputDialog.DialogCode.Accepted:
            return

        new_name = dialog.textValue()
        if not new_name.strip():
            return
        if not self._check_item_name(new_name.strip(), self._tr("Rename")):
            return

        new_path = os.path.join(
            os.path.dirname(path),
            new_name.strip() if os.path.isdir(path) else new_name.strip() + ".testlog",
        )
        if new_path == path:
            return
        if self._path_taken_by_other_item(path, new_path):
            self._warn_item_exists(self._tr("Rename"), new_path)
            return

        current_abs = os.path.abspath(self.current_file) if self.current_file else None
        path_abs = os.path.abspath(path)

        try:
            if not os.path.isdir(path) and current_abs == path_abs:
                # Save in place, then rename like any other file. Writing to the new name and
                # removing the old one deleted the note on a letter-case-only rename on Windows
                # (both names are the same file there) and left a copy when the removal failed.
                self.autosave_timer.stop()
                # A declined or failed save (a change made elsewhere, "Decide later") stops the
                # rename; the text stays in the editor.
                if self._editor_has_unsaved_changes() and not self._write_testlog(path):
                    return
            os.rename(path, new_path)
        except OSError:
            QMessageBox.warning(
                self,
                self._tr("Rename"),
                self._tr("Could not rename {name}.").format(name=os.path.basename(path)),
            )
            return

        self._update_tracked_paths(path, new_path)

        self.refresh_pinned()
        if current_abs == path_abs:
            self.current_file = new_path
            self.setWindowTitle(self._window_title(os.path.basename(new_path)))
            self._watch_open_note()
        self._select_file_in_tree(new_path, retry_attempts=6)
        self._start_fulltext_indexing()

    def _position_rename_dialog_cursor(self, dialog, current_name):
        line_edit = dialog.findChild(QLineEdit)
        if line_edit is None:
            return
        line_edit.setFocus(Qt.FocusReason.OtherFocusReason)
        line_edit.deselect()
        line_edit.setCursorPosition(len(current_name))

    def delete_item(self, path):
        # Outside Trash, Delete moves the item to Trash; inside it, Delete removes it for good.
        if self._is_trash_root(path):
            return
        permanent = not self.workspace_dir or is_in_trash(self.workspace_dir, path)
        # Look up the neighbour before the item disappears from the tree.
        next_path = self._next_file_in_same_folder(path)
        was_open = bool(self.current_file) and self._is_inside_folder(os.path.abspath(self.current_file), os.path.abspath(path))
        filename = os.path.basename(path)
        if permanent:
            question = (
                "Delete Folder {filename}? This cannot be undone."
                if os.path.isdir(path)
                else "Delete {filename}? This cannot be undone."
            )
        else:
            question = "Move folder {filename} to Trash?" if os.path.isdir(path) else "Move {filename} to Trash?"
        answer = QMessageBox.question(
            self,
            self._tr("Confirm Delete"),
            self._tr(question).format(filename=filename),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        # Save the open note first so Trash holds its latest text.
        if not permanent and was_open and not self._flush_pending_changes():
            return
        error = self._trash_or_delete_one(path, permanent)
        if error:
            QMessageBox.warning(self, self._tr("Confirm Delete"), error)
            return
        self.refresh_pinned()
        # Stay in the same folder, as archiving does.
        if was_open:
            if next_path and os.path.isfile(next_path):
                self.open_testlog(next_path)
            else:
                self.editor.clear()
                self.tree.clearSelection()
                self.setWindowTitle(self._window_title())
        elif next_path:
            self._select_file_in_tree(next_path)
        else:
            self.tree.clearSelection()
        self._start_fulltext_indexing()

    def _trash_or_delete_one(self, path, permanent):
        # Moves one item to Trash (or deletes it for good inside Trash) and forgets it in pins,
        # recent files and the search index. Returns None or an error message; no dialogs.
        # Callers save the open note first when it is being trashed.
        name = os.path.basename(path)
        try:
            if permanent:
                if os.path.isdir(path):
                    shutil.rmtree(path)
                else:
                    os.remove(path)
            else:
                move_to_trash(self.workspace_dir, path)
        except (TrashError, OSError):
            logger.exception("Could not %s %s", "delete" if permanent else "trash", path)
            if permanent:
                return self._tr("Could not delete {name}.").format(name=name)
            return self._tr("Could not move {name} to Trash.").format(name=name)
        self._remove_tracked_paths(path)
        self._remove_fulltext_index_entries_for_path(path)
        return None

    def _move_one(self, path, destination):
        # Moves one item into destination unless the name is taken. Returns None or an error
        # message; no dialogs.
        new_path = os.path.join(destination, os.path.basename(path))
        if os.path.abspath(new_path) == os.path.abspath(path):
            return None
        if self._path_taken_by_other_item(path, new_path):
            return self._tr("{name} already exists.").format(name=os.path.basename(new_path))
        try:
            os.rename(path, new_path)
        except OSError:
            logger.exception("Could not move %s", path)
            return self._tr("Could not move {name}.").format(name=os.path.basename(path))
        self._update_tracked_paths(path, new_path)
        return None

    def move_item(self, path):
        destination = QFileDialog.getExistingDirectory(
            self,
            self._tr("Move Item"),
            self._selected_directory_for_new_items(),
        )
        if not destination:
            return

        new_path = os.path.join(destination, os.path.basename(path))
        if os.path.abspath(new_path) == os.path.abspath(path):
            return
        error = self._move_one(path, destination)
        if error:
            QMessageBox.warning(self, self._tr("Move Item"), error)
            return
        self.refresh_pinned()
        self._select_file_in_tree(new_path)
        self._start_fulltext_indexing()

    def archive_item(self, path):
        if not self.workspace_dir or not path.endswith(".testlog") or not os.path.isfile(path):
            return

        was_open = bool(self.current_file) and os.path.abspath(path) == os.path.abspath(self.current_file)
        if was_open and not self._flush_pending_changes():
            return

        if self._is_inside_folder(os.path.abspath(path), archive_dir(self.workspace_dir)):
            return

        # Look up the neighbour before the move, while the archived file is still in the tree.
        next_path = self._next_file_in_same_folder(path)
        error = self._archive_one(path)
        if error:
            QMessageBox.warning(self, self._tr("Archive"), error)
            return
        self.refresh_pinned()

        # Stay in the current folder instead of revealing the file inside the archive folder.
        if was_open:
            if next_path:
                self.open_testlog(next_path)
            else:
                self.current_file = None
                self.editor.clear()
                self.tree.clearSelection()
                self.setWindowTitle(self._window_title())
        elif next_path:
            self._select_file_in_tree(next_path)
        else:
            self.tree.clearSelection()
        self._start_fulltext_indexing()

    # Bulk actions on the tree selection. Each runs the dialog-free "_one" part for every item,
    # asks at most once beforehand, and reports all failures in one summary afterwards.

    @staticmethod
    def _notes_in(paths):
        return [path for path in paths if path.endswith(".testlog") and os.path.isfile(path)]

    def _affects_open_note(self, paths):
        if not self.current_file:
            return False
        current = os.path.abspath(self.current_file)
        return any(self._is_inside_folder(current, os.path.abspath(path)) for path in paths)

    def _report_bulk_result(self, title, total, failures):
        if not failures:
            return
        lines = [self._tr("{done} of {total} changed.").format(done=total - len(failures), total=total)]
        lines += failures[:5]
        if len(failures) > 5:
            lines.append(self._tr("and {count} more").format(count=len(failures) - 5))
        QMessageBox.warning(self, title, "\n".join(lines))

    def _after_items_left_folder(self, was_open, next_path):
        # Same follow-up as the single-item delete and archive: stay in the folder, and open
        # the next note there if the open note went away.
        self.refresh_pinned()
        if was_open:
            if next_path and os.path.isfile(next_path):
                self.open_testlog(next_path)
            else:
                self.current_file = None
                self.editor.clear()
                self.tree.clearSelection()
                self.setWindowTitle(self._window_title())
        elif next_path:
            self._select_file_in_tree(next_path)
        else:
            self.tree.clearSelection()
        self._start_fulltext_indexing()

    def bulk_set_status(self, paths, status):
        notes = self._notes_in(paths)
        failures = [
            self._tr("Could not save {name}").format(name=os.path.basename(path))
            for path in notes
            if not self.set_file_status(path, status)
        ]
        self._report_bulk_result(self._tr("Status"), len(notes), failures)

    def _current_tags(self, path):
        if self._is_open_file(path):
            return get_testlog_tags(self.editor.toPlainText())
        return self.fs_model.tags_for_path(path)

    def bulk_add_tags(self, paths):
        notes = self._notes_in(paths)
        if not notes:
            return
        text, accepted = QInputDialog.getText(self, self._tr("Add tags..."), self._tr("Tags to add (comma-separated):"))
        if accepted and normalize_testlog_tags(text):
            self._bulk_edit_tags(notes, add=[text])

    def bulk_remove_tags(self, paths):
        notes = self._notes_in(paths)
        present = []
        for path in notes:
            present += [tag for tag in self._current_tags(path) if tag not in present]
        if not present:
            return
        label = self._tr("Tags to remove (comma-separated):") + "\n" + format_testlog_tags(sorted(present))
        text, accepted = QInputDialog.getText(self, self._tr("Remove tags..."), label)
        if accepted and normalize_testlog_tags(text):
            self._bulk_edit_tags(notes, remove=[text])

    def _bulk_edit_tags(self, notes, add=(), remove=()):
        failures = []
        for path in notes:
            current = self._current_tags(path)
            merged = merge_testlog_tags(current, add=add, remove=remove)
            if merged != current and not self.set_file_tags(path, merged):
                failures.append(self._tr("Could not save {name}").format(name=os.path.basename(path)))
        self._report_bulk_result(self._tr("Tags"), len(notes), failures)

    def bulk_toggle_pin(self, paths):
        notes = self._notes_in(paths)
        if not notes:
            return
        if any(path not in self.pinned_files for path in notes):
            self.pinned_files += [path for path in notes if path not in self.pinned_files]
        else:
            self.pinned_files = [path for path in self.pinned_files if path not in notes]
        self._save_pinned_files()
        self.refresh_pinned()

    def bulk_archive(self, paths):
        if not self.workspace_dir:
            return
        archive = archive_dir(self.workspace_dir)
        notes = [path for path in self._notes_in(paths) if not self._is_inside_folder(os.path.abspath(path), archive)]
        if not notes:
            return
        was_open = self._affects_open_note(notes)
        if was_open and not self._flush_pending_changes():
            return
        next_path = self._next_file_in_same_folder(notes[0], exclude=notes)
        failures = [error for error in (self._archive_one(path) for path in notes) if error]
        self._after_items_left_folder(was_open, next_path)
        self._report_bulk_result(self._tr("Archive"), len(notes), failures)

    def bulk_move(self, paths):
        items = top_level_paths([path for path in paths if not self._is_trash_root(path)])
        if not items:
            return
        destination = QFileDialog.getExistingDirectory(self, self._tr("Move Item"), self._selected_directory_for_new_items())
        if not destination:
            return
        failures = []
        moved = []
        for path in items:
            if os.path.isdir(path) and self._is_inside_folder(os.path.abspath(destination), os.path.abspath(path)):
                # A folder cannot be moved into itself or one of its sub-folders.
                failures.append(self._tr("Could not move {name}.").format(name=os.path.basename(path)))
                continue
            error = self._move_one(path, destination)
            if error:
                failures.append(error)
            else:
                moved.append(os.path.join(destination, os.path.basename(path)))
        self.refresh_pinned()
        if moved:
            self._select_file_in_tree(moved[0], retry_attempts=6)
        self._start_fulltext_indexing()
        self._report_bulk_result(self._tr("Move Item"), len(items), failures)

    def bulk_delete(self, paths):
        items = top_level_paths([path for path in paths if self._is_tree_item(path) and not self._is_trash_root(path)])
        if not items:
            return
        if len(items) == 1:
            # One item left (for example a folder plus notes inside it): use the single-item
            # dialog, which names it.
            self.delete_item(items[0])
            return
        permanent = {path: not self.workspace_dir or is_in_trash(self.workspace_dir, path) for path in items}
        # One question for all; if anything would be deleted for good, say so.
        question = (
            "Delete {count} items? This cannot be undone."
            if any(permanent.values())
            else "Move {count} items to Trash?"
        )
        answer = QMessageBox.question(self, self._tr("Confirm Delete"), self._tr(question).format(count=len(items)))
        if answer != QMessageBox.StandardButton.Yes:
            return
        was_open = self._affects_open_note(items)
        # Save the open note first if it goes to Trash, so Trash holds its latest text.
        trashing_open_note = any(self._affects_open_note([path]) and not permanent[path] for path in items)
        if trashing_open_note and not self._flush_pending_changes():
            return
        next_path = self._next_file_in_same_folder(items[0], exclude=items)
        failures = [error for error in (self._trash_or_delete_one(path, permanent[path]) for path in items) if error]
        self._after_items_left_folder(was_open and self.current_file is None, next_path)
        self._report_bulk_result(self._tr("Confirm Delete"), len(items), failures)

    def bulk_restore(self, paths):
        items = top_level_paths([path for path in paths if self._is_trashed_item(path)])
        failures = []
        restored = []
        for path in items:
            new_path, error = self._restore_one(path)
            if error:
                failures.append(error)
            else:
                restored.append(new_path)
        self.refresh_pinned()
        if restored:
            self._select_file_in_tree(restored[0], retry_attempts=6)
        self._start_fulltext_indexing()
        self._report_bulk_result(self._tr("Restore"), len(items), failures)

    def _archive_one(self, path):
        # Marks one note done and moves it into Archive. Returns None or an error message; no
        # dialogs. Callers save the open note first.
        was_open = bool(self.current_file) and os.path.abspath(path) == os.path.abspath(self.current_file)
        target_dir = archive_dir(self.workspace_dir)
        name = os.path.basename(path)
        try:
            os.makedirs(target_dir, exist_ok=True)
        except OSError:
            logger.exception("Could not create the archive folder %s", target_dir)
            return self._tr("Could not move {name}.").format(name=name)

        # Archiving means finished. Mark it done before moving, and leave the file where
        # it is if that fails, so an archived note never keeps a stale status.
        current_status = self.current_status if was_open else read_testlog_status_from_archive(path)
        if current_status != "done" and not self.set_file_status(path, "done"):
            if was_open:
                # The editor already switched to "done"; put the old status back so a later
                # autosave does not mark a note that was never archived as done.
                self.current_status = current_status
                self._set_status_combo(current_status)
                self._replace_editor_text_preserving_cursor(
                    set_testlog_status(self.editor.toPlainText(), current_status)
                )
            return self._tr("Could not save {name}").format(name=name)

        new_path = self._available_path(os.path.join(target_dir, name))
        try:
            os.rename(path, new_path)
        except OSError:
            logger.exception("Could not move %s to the archive", path)
            if current_status != "done":
                self.set_file_status(path, current_status)
            return self._tr("Could not move {name}.").format(name=name)
        self._update_tracked_paths(path, new_path)
        return None

    def _next_file_in_same_folder(self, path, exclude=()):
        excluded = {os.path.normcase(os.path.abspath(p)) for p in exclude}
        index = self.fs_proxy_model.mapFromSource(self.fs_model.index(path))
        if not index.isValid():
            return None

        parent = index.parent()
        row = index.row()
        row_count = self.fs_proxy_model.rowCount(parent)
        # Prefer the file below in the tree's current sort order, then the one above.
        for candidate_row in [*range(row + 1, row_count), *range(row - 1, -1, -1)]:
            source_index = self.fs_proxy_model.mapToSource(self.fs_proxy_model.index(candidate_row, 0, parent))
            candidate_path = self.fs_model.filePath(source_index)
            if (
                candidate_path.endswith(".testlog")
                and os.path.isfile(candidate_path)
                and os.path.normcase(os.path.abspath(candidate_path)) not in excluded
            ):
                return candidate_path
        return None

    @staticmethod
    def _path_taken_by_other_item(path, new_path):
        # samefile lets a case-only rename ("Foo" -> "foo") through on case-insensitive filesystems.
        return os.path.exists(new_path) and not os.path.samefile(path, new_path)

    def _warn_item_exists(self, title, new_path):
        QMessageBox.warning(
            self,
            title,
            self._tr("{name} already exists.").format(name=os.path.basename(new_path)),
        )


    def _available_path(self, path):
        return available_path(path)
    def toggle_pin(self, path):
        if path in self.pinned_files:
            self.pinned_files = [p for p in self.pinned_files if p != path]
        else:
            self.pinned_files.append(path)
        self._save_pinned_files()
        self.refresh_pinned()

    def _selected_directory_for_new_items(self):
        if not hasattr(self, "tree"):
            return self.workspace_dir or ""

        index = self.tree.currentIndex()
        if not index.isValid():
            return self.workspace_dir or ""

        source_index = self.fs_proxy_model.mapToSource(index)
        path = self.fs_model.filePath(source_index)
        if os.path.isdir(path):
            return path
        return os.path.dirname(path) or self.workspace_dir or ""

    def _update_tracked_paths(self, old_path, new_path):
        old_abs = os.path.abspath(old_path)
        new_abs = os.path.abspath(new_path)

        updated_pins = []
        changed = False
        for pinned in self.pinned_files:
            pinned_abs = os.path.abspath(pinned)
            if pinned_abs == old_abs or pinned_abs.startswith(old_abs + os.sep):
                suffix = pinned_abs[len(old_abs):]
                updated_pins.append(new_abs + suffix)
                changed = True
            else:
                updated_pins.append(pinned)
        if changed:
            self.pinned_files = updated_pins
            self._save_pinned_files()

        self._rewrite_recent_paths(old_path, new_path)

        if self.current_file:
            current_abs = os.path.abspath(self.current_file)
            if current_abs == old_abs or current_abs.startswith(old_abs + os.sep):
                suffix = current_abs[len(old_abs):]
                self.current_file = new_abs + suffix
                self.setWindowTitle(self._window_title(os.path.basename(self.current_file)))
                # A move keeps the name (and so the window title), but the folder changes.
                self._refresh_note_header()
                self._watch_open_note()

    def _remove_tracked_paths(self, deleted_path):
        deleted_abs = os.path.abspath(deleted_path)
        new_pins = [
            p for p in self.pinned_files
            if not (os.path.abspath(p) == deleted_abs or os.path.abspath(p).startswith(deleted_abs + os.sep))
        ]
        if new_pins != self.pinned_files:
            self.pinned_files = new_pins
            self._save_pinned_files()

        if self.current_file:
            current_abs = os.path.abspath(self.current_file)
            if current_abs == deleted_abs or current_abs.startswith(deleted_abs + os.sep):
                self.current_file = None
                self._refresh_note_header()
                self._watch_open_note()

    def new_file_in_workspace(self):
        if not self.workspace_dir:
            QFileDialog.getExistingDirectory(self, self._tr("Select workspace first"))
            return
        if not self._flush_pending_changes():
            return
        dialog = QInputDialog(self)
        dialog.setInputMode(QInputDialog.InputMode.TextInput)
        dialog.setWindowTitle(self._tr("New file"))
        dialog.setLabelText(self._tr("Filename (without .testlog):"))
        dialog.resize(460, dialog.sizeHint().height())

        if dialog.exec() != QInputDialog.DialogCode.Accepted:
            return

        name = dialog.textValue()
        if not name.strip():
            return
        if not self._check_item_name(name.strip(), self._tr("New file")):
            return
        target_dir = self._selected_directory_for_new_items()
        path = os.path.join(target_dir, name.strip() + ".testlog")
        if os.path.exists(path):
            # Saving would replace the existing note's content.
            self._warn_item_exists(self._tr("New file"), path)
            return
        self.current_file = path
        self._new_session()
        self._end_history_session()
        self.current_status = DEFAULT_TESTLOG_STATUS
        self._set_status_combo(self.current_status)
        self.editor.setPlainText(set_testlog_status(f"# {name.strip()}\n", self.current_status))
        self.save_file()
        self._select_file_in_tree(path)
        self.tree.setFocus()
        self.setWindowTitle(self._window_title(f"{name.strip()}.testlog"))

    def new_folder_in_workspace(self):
        if not self.workspace_dir:
            return
        dialog = QInputDialog(self)
        dialog.setInputMode(QInputDialog.InputMode.TextInput)
        dialog.setWindowTitle(self._tr("New folder"))
        dialog.setLabelText(self._tr("Folder name:"))
        dialog.resize(460, dialog.sizeHint().height())

        if dialog.exec() != QInputDialog.DialogCode.Accepted:
            return

        name = dialog.textValue()
        if not name.strip():
            return
        if not self._check_item_name(name.strip(), self._tr("New folder")):
            return
        target_dir = self._selected_directory_for_new_items()
        new_path = os.path.join(target_dir, name.strip())
        try:
            os.makedirs(new_path, exist_ok=True)
        except OSError:
            logger.exception("Could not create folder %s", new_path)
            QMessageBox.warning(self, self._tr("New folder"), self._tr("Could not create {name}.").format(name=name.strip()))
            return
        self._select_file_in_tree(new_path)
        self.tree.setFocus()

    def tree_item_clicked(self, index):
        # Shift+click and Ctrl+click only build a selection; opening (and saving) notes while
        # selecting would be surprising.
        if QApplication.keyboardModifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier):
            return
        source_index = self.fs_proxy_model.mapToSource(index)
        path = self.fs_model.filePath(source_index)
        if path.endswith(".testlog"):
            if self.current_file and os.path.abspath(path) == os.path.abspath(self.current_file):
                # Clicking (or Enter on) a note that is only being previewed keeps it.
                self._add_to_recent(path)
                return
            if not self._flush_pending_changes():
                return
            self.open_testlog(path)

    def tree_item_double_clicked(self, index):
        source_index = self.fs_proxy_model.mapToSource(index)
        path = self.fs_model.filePath(source_index)
        if path.endswith(".testlog") and os.path.isfile(path):
            self.rename_item(path)

    @staticmethod
    def _is_inside_folder(path, folder):
        try:
            return os.path.commonpath([folder, path]) == folder
        except ValueError:
            # Different drives on Windows.
            return False

    def _open_most_recent_testlog(self):
        if not self.workspace_dir:
            return

        # Reopen the note that was open last; modification times also change on status
        # changes and archiving, so they are only a fallback for a workspace with no history.
        workspace_abs = os.path.abspath(self.workspace_dir)
        for recent_path in self._recent_files():
            recent_abs = os.path.abspath(recent_path)
            if (
                recent_abs.endswith(".testlog")
                and os.path.isfile(recent_abs)
                and self._is_inside_folder(recent_abs, workspace_abs)
                and not is_in_trash(workspace_abs, recent_abs)
                and self.open_testlog(recent_abs)
            ):
                return

        archive_dirs = {os.path.join(workspace_abs, name) for name in (ARCHIVE_DIR_NAME, *LEGACY_ARCHIVE_DIR_NAMES)}
        latest_path = None
        latest_mtime = -1.0

        for root, dirs, files in os.walk(self.workspace_dir):
            skip_trash_dirs(workspace_abs, root, dirs)
            if os.path.abspath(root) == workspace_abs:
                dirs[:] = [name for name in dirs if os.path.join(workspace_abs, name) not in archive_dirs]
            for name in files:
                if not name.endswith(".testlog"):
                    continue

                path = os.path.join(root, name)
                try:
                    mtime = os.path.getmtime(path)
                except OSError:
                    continue

                if mtime > latest_mtime:
                    latest_mtime = mtime
                    latest_path = path

        if latest_path:
            self.open_testlog(latest_path)

    def handle_image_paste(self, image: QImage):
        filename = f"screenshot-{uuid.uuid4().hex[:8]}.png"
        filepath = os.path.join(self.images_dir, filename)
        image.save(filepath, "PNG")
        cursor = self.editor.textCursor()
        cursor.insertText(f"\n![{filename}](images/{filename})\n")

    def _ensure_preview(self):
        """Create the preview on first use. Loading Qt WebEngine (Chromium) is the slowest part of
        starting the app, so a launch in Edit mode never does it."""
        if self.preview is not None:
            return self.preview
        import preview_view

        preview = preview_view.create_web_view(allow_javascript=True, page_class=preview_view.PreviewPage)
        preview.page().linkHovered.connect(self._show_preview_link_hover)
        self.preview_channel = preview_view.QWebChannel(preview.page())
        self.preview_bridge = PreviewBridge(
            self._copy_preview_text,
            self.toggle_checkbox_from_preview,
            preview,
        )
        self.preview_channel.registerObject("previewBridge", self.preview_bridge)
        preview.page().setWebChannel(self.preview_channel)
        preview.loadFinished.connect(self._on_preview_loaded)
        preview.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        preview.customContextMenuRequested.connect(self._show_preview_context_menu)
        self.preview_copy_action = QAction(preview)
        self.preview_copy_action.setShortcut(QKeySequence.StandardKey.Copy)
        self.preview_copy_action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.preview_copy_action.triggered.connect(
            lambda: preview.triggerPageAction(preview_view.copy_web_action())
        )
        preview.addAction(self.preview_copy_action)
        preview.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        # Hidden until the caller shows it, so adding it does not flash a second pane.
        preview.setVisible(False)
        self.preview = preview
        self.inner_splitter.addWidget(preview)
        self.setTabOrder(self.editor, preview)
        self._style_preview(self._theme_palette())
        self._preview_loaded = False
        self._preview_shell_key = None
        self._preview_stale = True
        return preview

    def _preview_shown(self):
        # isHidden, not isVisible: view switching also runs before the window is shown.
        return self.preview is not None and not self.preview.isHidden()

    def _style_preview(self, palette):
        if self.preview is None:
            return
        self.preview.setStyleSheet(
            f"background: {palette['panel_bg']}; border: none; border-left: 1px solid {palette['panel_border']};"
        )
        self.preview.page().setBackgroundColor(QColor(palette["panel_bg"]))

    def update_preview(self):
        self.timer.stop()
        if not self._preview_shown():
            # Rendered when the preview is shown; no work for a hidden view while typing.
            self._preview_stale = True
            return
        self._preview_stale = False
        source_max = self.editor.verticalScrollBar().maximum()
        self._pending_preview_scroll_ratio = 0.0 if source_max <= 0 else self.editor.verticalScrollBar().value() / source_max
        self._pending_preview_body_html = self._build_preview_body_html(interactive=True)
        self._load_preview_shell()
        self._apply_preview_content()

    def toggle_checkbox_from_preview(self, index, checked):
        checkbox_lines = getattr(self, "_preview_checkbox_lines", [])
        if not 0 <= index < len(checkbox_lines):
            return
        text = self.editor.toPlainText()
        lines = text.split("\n")
        line_index = checkbox_lines[index]
        # Allows blockquote markers ("> - [ ] item"); if the line no longer is a task item the
        # preview is stale, so leave the text alone and let the next render catch up.
        checkbox_pattern = re.compile(r'^(\s*(?:>\s*)*(?:[-+*]|\d+[.)])\s+\[)( |x|X)(\].*)$')
        match = checkbox_pattern.match(lines[line_index]) if line_index < len(lines) else None
        if not match:
            self.update_preview()
            return

        editor_view_state = self.editor._capture_view_state()
        cursor = self.editor.textCursor()
        cursor_position = cursor.position()
        anchor_position = cursor.anchor()
        self._pending_preview_scroll_ratio = self._scroll_ratio(self.editor.verticalScrollBar())

        marker = "x" if checked else " "
        lines[line_index] = f"{match.group(1)}{marker}{match.group(3)}"
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText("\n".join(lines))
        cursor.setPosition(anchor_position)
        cursor.setPosition(cursor_position, QTextCursor.MoveMode.KeepAnchor)
        cursor.endEditBlock()
        self.editor.setTextCursor(cursor)
        self.editor._restore_view_state(editor_view_state)

    def _update_editor_counts(self):
        # str.split() drops exactly the characters str.isspace() matches, and runs in C, so this
        # stays fast on large notes where a per-character loop made every keystroke lag.
        text = self.editor.toPlainText()
        text_without_whitespace = "".join(text.split())

        selected_text = self.editor.textCursor().selectedText().replace("\u2029", "\n")
        selected_without_whitespace = "".join(selected_text.split())

        self.editor_count_label.setText(
            format_editor_counts(
                self._tr,
                self.current_language,
                len(text),
                len(text_without_whitespace),
                len(selected_text),
                len(selected_without_whitespace),
            )
        )

    def _sync_preview_scroll(self, value):
        source_max = self.editor.verticalScrollBar().maximum()
        self._pending_preview_scroll_ratio = 0.0 if source_max <= 0 else value / source_max
        if not self.editor.should_sync_preview_scroll():
            return
        self._set_preview_scroll_ratio(self._pending_preview_scroll_ratio)

    def _scroll_ratio(self, scrollbar):
        maximum = scrollbar.maximum()
        if maximum <= 0:
            return 0.0
        return scrollbar.value() / maximum

    def _on_preview_loaded(self, ok):
        if not ok:
            return
        # On its first load the view creates an inner widget as its focus proxy, which drops the
        # preview out of the Tab order set in _ensure_preview; put it back after the editor.
        self.setTabOrder(self.editor, self.preview)
        self._preview_loaded = True
        self._apply_preview_content()
        self._set_preview_scroll_ratio(self._pending_preview_scroll_ratio)

    def _set_preview_scroll_ratio(self, ratio):
        if self.preview is None:
            return
        clamped_ratio = max(0.0, min(1.0, ratio))
        self.preview.page().runJavaScript(
            "window.setPreviewScrollRatio(%f);" % clamped_ratio
        )

    def _editor_has_unsaved_changes(self):
        return self.editor.document().isModified()

    def _flush_pending_changes(self):
        self._apply_pending_tags_edit()
        if not self._editor_has_unsaved_changes():
            return True

        self.autosave_timer.stop()

        if self.current_file:
            return self.save_file()

        if not self.editor.toPlainText().strip():
            return True

        answer = QMessageBox.question(
            self,
            self._tr("Unsaved Changes"),
            self._tr("Save changes before leaving this file?"),
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Discard:
            return True
        return self.save_file()

    def autosave(self):
        self.autosave_timer.stop()
        if not self.current_file or not self._editor_has_unsaved_changes():
            return
        if self._disk_conflict_pending:
            # The user chose "Decide later"; Ctrl+S, switching notes or closing asks again.
            return
        if self.save_file():
            self.statusBar().showMessage(self._tr("Autosaved"), 2000)

    def new_note_from_shortcut(self):
        # With a workspace open, Ctrl+N creates a named note in the selected folder like the
        # "+ New note" button (saved and autosaved from the start), then puts the cursor in it.
        if not self.workspace_dir:
            self.new_file()
            return
        previous_file = self.current_file
        self.new_file_in_workspace()
        if self.current_file and self.current_file != previous_file:
            cursor = self.editor.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            self.editor.setTextCursor(cursor)
            self.editor.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def new_file(self):
        if not self._flush_pending_changes():
            return
        self.autosave_timer.stop()
        self.current_status = DEFAULT_TESTLOG_STATUS
        self._set_status_combo(self.current_status)
        self.editor.setPlainText(set_testlog_status("", self.current_status))
        self.current_file = None
        self._new_session()
        self._end_history_session()
        self._watch_open_note()
        self._refresh_history_window()
        self.editor.document().setModified(False)
        self.update_preview()
        self.setWindowTitle(self._window_title())

    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, self._tr("Open testlog"), "", self._tr("TestLog Files (*.testlog)")
        )
        if path:
            if not self._flush_pending_changes():
                return
            self.open_testlog(path)

    def open_testlog(self, path, remember=True):
        self.autosave_timer.stop()
        self.close_find_bar()
        # Before reading: if the file changes during the read, the next check sees a new
        # signature and compares the text, instead of trusting a baseline newer than the editor.
        signature_before_read = file_signature(path)
        try:
            session_dir, note_content = extract_testlog_archive(path)
        except TestlogArchiveError:
            logger.warning("Could not open %s", path, exc_info=True)
            QMessageBox.warning(
                self,
                self._tr("Open testlog"),
                self._tr("Could not open {name}. The file may be damaged.").format(name=os.path.basename(path)),
            )
            if self._editor_has_unsaved_changes():
                self.autosave_timer.start()
            return False

        same_note = bool(self.current_file) and os.path.normcase(os.path.abspath(self.current_file)) == os.path.normcase(os.path.abspath(path))
        self._new_session(session_dir)
        if not same_note:
            self._end_history_session()
        elif self._session_start_stamp and not os.path.exists(os.path.join(self.history_dir, self._session_start_stamp + ".md")):
            # Reloaded with a history that no longer has our pinned version (saved elsewhere with
            # its own history): the next text change records a new start version.
            self._session_start_stamp = None

        self.current_status = DEFAULT_TESTLOG_STATUS
        self._set_status_combo(self.current_status)
        self.editor.clear()
        if note_content is not None:
            self.current_status = get_testlog_status(note_content)
            note_content = set_testlog_status(note_content, self.current_status)
            self._set_status_combo(self.current_status)
            self.editor.setPlainText(note_content)

        self.current_file = path
        # From the same read that filled the editor: a second read could see a newer version.
        self._disk_baseline = DiskBaseline(signature_before_read, note_content) if signature_before_read else None
        self.editor.document().setModified(False)
        self.autosave_timer.stop()
        self.update_preview()
        self.setWindowTitle(self._window_title(os.path.basename(path)))
        self._select_file_in_tree(path)
        # A note shown by arrowing through the tree only becomes "recent" once it is edited,
        # clicked or opened with Enter, so browsing does not flood the recent-files list.
        if remember:
            self._add_to_recent(path)
        self._watch_open_note()
        self._refresh_history_window()
        return True

    def _select_file_in_tree(self, path, retry_attempts=0):
        source_index = self.fs_model.index(path)
        if not source_index.isValid():
            if retry_attempts > 0:
                QTimer.singleShot(
                    100,
                    lambda path=path, retry_attempts=retry_attempts - 1: self._select_file_in_tree(path, retry_attempts),
                )
            return

        index = self.fs_proxy_model.mapFromSource(source_index)
        if not index.isValid():
            if self.sidebar_search.text():
                self.sidebar_search.clear()
                index = self.fs_proxy_model.mapFromSource(source_index)
            if not index.isValid():
                if retry_attempts > 0:
                    QTimer.singleShot(
                        100,
                        lambda path=path, retry_attempts=retry_attempts - 1: self._select_file_in_tree(path, retry_attempts),
                    )
                return

        parent = index.parent()
        while parent.isValid():
            self.tree.expand(parent)
            parent = parent.parent()

        self.tree.setCurrentIndex(index)
        self.tree.selectionModel().select(
            index,
            QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
        )
        self.tree.scrollTo(index)

    def save_file(self):
        self._apply_pending_tags_edit()
        if self.current_file:
            return self._try_write_testlog(self.current_file)
        else:
            return self.save_file_as()

    def save_file_as(self):
        path, _ = QFileDialog.getSaveFileName(
            self, self._tr("Save testlog"), self.workspace_dir or "", self._tr("TestLog Files (*.testlog)")
        )
        if not path:
            return False
        if not path.endswith(".testlog"):
            path += ".testlog"
        previous_path = self.current_file
        if not self._try_write_testlog(path):
            return False
        self.current_file = path
        if previous_path and os.path.abspath(previous_path) != os.path.abspath(path):
            if os.path.exists(previous_path):
                self._update_fulltext_index_for_file(previous_path)
            else:
                self._remove_fulltext_index_entries_for_path(previous_path)
        self.setWindowTitle(self._window_title(os.path.basename(path)))
        return True

    def _try_write_testlog(self, path, *, force=False):
        # Any failure keeps the text in the editor and returns False, which also stops
        # closing the window or switching files from discarding the unsaved changes.
        try:
            return self._write_testlog(path, force=force)
        except Exception:
            logger.exception("Could not save %s", path)
            self._report_save_failure(path)
            return False

    def _report_save_failure(self, path):
        name = os.path.basename(path)
        self.statusBar().showMessage(self._tr("Could not save {name}").format(name=name))
        # Autosave retries every few seconds while typing; only the first failure gets a dialog.
        if self._save_failure_reported:
            return
        self._save_failure_reported = True
        QMessageBox.warning(
            self,
            self._tr("Save"),
            self._tr("Could not save {name}. Your changes are still in the editor. Details were written to the log.").format(name=name),
        )

    def _write_testlog(self, path, *, force=False):
        note_content = set_testlog_status(self.editor.toPlainText(), self.current_status)
        if not force and self._is_open_file(path):
            # Never overwrite a version of the open note that someone else saved meanwhile.
            state, baseline = check_note_on_disk(path, self._disk_baseline)
            if state == DiskState.CHANGED and not self._editor_has_unsaved_changes():
                # Nothing of ours to keep (Ctrl+S, a rename or the same status again just after
                # a change elsewhere): show the newer version instead of asking.
                if not self._reload_open_note():
                    return False
                self.statusBar().showMessage(
                    self._tr("Reloaded {name}: it was changed elsewhere.").format(name=os.path.basename(path)), 4000
                )
                return True
            if state != DiskState.UNCHANGED:
                # Keep the old baseline until the user has chosen: remembering the other
                # version's signature here would let the next save overwrite it unasked.
                return self._resolve_disk_conflict(state, path, note_content)
            self._disk_baseline = baseline
        recorded, pruned = None, []
        start_before = self._session_start_stamp
        if not force and self._is_open_file(path) and self._disk_baseline is not None:
            try:
                recorded, pruned = self._record_history_version(self._disk_baseline.note_text, note_content)
            except OSError:
                # Never let the history stop the note itself from being saved.
                logger.warning("Could not keep a version of %s", path, exc_info=True)
                self._undo_history_record(recorded, pruned, start_before)
                recorded, pruned = None, []
        try:
            write_testlog_archive(path, note_content, self.images_dir, history_dir=self.history_dir)
        except BaseException:
            # The note on disk is unchanged, so the history must be as it was before this save.
            self._undo_history_record(recorded, pruned, start_before)
            raise
        self._force_history_record = False
        self._disk_baseline = baseline_after_write(path, note_content)
        if self._is_open_file(path):
            self._refresh_history_window()
        self._disk_conflict_pending = False
        # The atomic save replaced the file, which ends a watch on Linux.
        self._watch_open_note()
        self._save_failure_reported = False
        self._add_to_recent(path)
        self.editor.document().setModified(False)
        self.autosave_timer.stop()
        self._update_fulltext_index_for_file(path)
        self.fs_model.refresh_status(path)
        self._refresh_sidebar_sort()
        return True

    def _history_now(self):
        return datetime.now(timezone.utc)

    def _end_history_session(self):
        # A different note (or none) is open: the old session's start version is no longer pinned.
        self._session_start_stamp = None
        self._force_history_record = False

    def _record_history_version(self, previous_text, note_content):
        """Keep the text a save is about to replace as a version, when the rules say so
        (note_history.should_record). Returns the new version's stamp, or None."""
        versions = note_history.read_versions_from_dir(self.history_dir)
        session_started = self._session_start_stamp is not None
        if not note_history.should_record(
            versions,
            self._history_now(),
            previous_text=previous_text,
            new_text=note_content,
            session_started=session_started,
            forced=self._force_history_record,
        ):
            if (
                not session_started
                and versions
                and previous_text is not None
                and not note_history.same_body(previous_text, note_content)
                and note_history.same_body(previous_text, versions[0].text)
            ):
                # Unchanged since that version was kept, so it is the state before this session.
                self._session_start_stamp = versions[0].stamp
            return None, []
        stamp = note_history.add_version(self.history_dir, previous_text, self._history_now())
        if self._session_start_stamp is None:
            self._session_start_stamp = stamp
        pruned = note_history.prune_dir(self.history_dir, {self._session_start_stamp})
        return stamp, pruned

    def _undo_history_record(self, recorded, pruned, start_before):
        # Puts the session's history/ back as it was before _record_history_version.
        if recorded:
            try:
                os.remove(os.path.join(self.history_dir, recorded + ".md"))
            except OSError:
                pass
        for version in pruned:
            try:
                note_history.write_version_file(self.history_dir, version.stamp, version.text)
            except OSError:
                logger.warning("Could not put back version %s", version.stamp, exc_info=True)
        self._session_start_stamp = start_before

    def bring_to_front(self, activation_token=""):
        """Another launch of the app asked for this window (single_instance.py)."""
        logger.info(
            "Another launch asked this window to come to the front (%s activation token)",
            "with" if activation_token else "without",
        )
        # On GNOME Wayland a window may not take focus when another process asks; GNOME shows
        # a "TestLog Editor is ready" notification instead, which brings it forward when clicked.
        # Using the second launch's activation token would need Qt's private setter, and showing
        # the window afresh to make Qt read it broke the title bar and resizing (see
        # docs/plans/data-loss-protection.md), so the token is only logged.
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        # Where the desktop refuses to switch windows, at least ask for attention.
        QApplication.alert(self)

    def _watch_open_note(self):
        watched = self.note_watcher.files()
        if watched:
            self.note_watcher.removePaths(watched)
        if self.current_file and os.path.exists(self.current_file):
            self.note_watcher.addPath(self.current_file)

    def changeEvent(self, event):
        super().changeEvent(event)
        # Coming back to the window: a cheap check that also covers network drives, where the
        # file watcher can miss changes.
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.note_watch_timer.start()

    def _check_open_note_on_disk(self):
        """The open note may have changed on disk. Reload it when nothing is unsaved; otherwise
        ask now, through the same check every save makes."""
        self._watch_open_note()
        path = self.current_file
        if not path or self._disk_baseline is None or self._disk_conflict_pending:
            return
        if QApplication.activeModalWidget() is not None or not self.isActiveWindow():
            # Native file dialogs are not seen by activeModalWidget; checked again when this
            # window is active (changeEvent), so nothing pops up over another window.
            return
        state, baseline = check_note_on_disk(path, self._disk_baseline)
        if state == DiskState.UNREADABLE:
            # Usually a sync tool in the middle of writing; look once more a little later.
            if not self._note_watch_retried:
                self._note_watch_retried = True
                self.note_watch_timer.start(1000)
            return
        self._note_watch_retried = False
        name = os.path.basename(path)
        if state == DiskState.UNCHANGED:
            self._disk_baseline = baseline
        elif state == DiskState.CHANGED and not self._editor_has_unsaved_changes():
            self._reload_open_note()
            self.statusBar().showMessage(
                self._tr("Reloaded {name}: it was changed elsewhere.").format(name=name), 4000
            )
        elif state == DiskState.CHANGED:
            # Unsaved changes on both sides: ask now rather than at the next autosave.
            self.autosave_timer.stop()
            self._try_write_testlog(path)
        elif state == DiskState.MISSING and not self._editor_has_unsaved_changes():
            # Saving is the moment to decide; a sync may just be moving the file.
            self.statusBar().showMessage(
                self._tr("{name} was moved or deleted by another program.").format(name=name), 8000
            )

    def _reload_open_note(self):
        view_state = self.editor._capture_view_state()
        cursor_position = self.editor.textCursor().position()
        if not self.open_testlog(self.current_file, remember=False):
            return False
        cursor = self.editor.textCursor()
        cursor.setPosition(min(cursor_position, len(self.editor.toPlainText())))
        self.editor.setTextCursor(cursor)
        self.editor._restore_view_state(view_state)
        return True

    def _resolve_disk_conflict(self, state, path, my_note_content):
        """The open note changed on disk (or vanished) since we read or wrote it. Ask what to do;
        every answer keeps both versions. Returns True when the note was saved."""
        name = os.path.basename(path)
        if state == DiskState.UNREADABLE:
            # Usually a sync tool in the middle of writing: try again on the next keystroke.
            self.statusBar().showMessage(
                self._tr("Not saved yet: {name} is being changed by another program.").format(name=name)
            )
            return False

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        if state == DiskState.MISSING:
            box.setWindowTitle(self._tr("Note missing"))
            box.setText(
                self._tr("\u201c{name}\u201d was moved or deleted by another program. Your text is still in the editor.").format(name=name)
            )
            save_again = box.addButton(self._tr("Save it here again"), QMessageBox.ButtonRole.AcceptRole)
            later = box.addButton(self._tr("Decide later"), QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(save_again)
            box.setEscapeButton(later)
            box.exec()
            if box.clickedButton() is save_again:
                return self._write_testlog(path, force=True)
            return self._postpone_disk_conflict(name)

        box.setWindowTitle(self._tr("Note changed elsewhere"))
        box.setText(
            self._tr(
                "\u201c{name}\u201d was changed by another program or another TestLog Editor window, "
                "and you have changes that are not saved yet. Both versions will be kept."
            ).format(name=name)
        )
        keep_mine = box.addButton(self._tr("Keep mine"), QMessageBox.ButtonRole.AcceptRole)
        use_other = box.addButton(self._tr("Use the other version"), QMessageBox.ButtonRole.DestructiveRole)
        later = box.addButton(self._tr("Decide later"), QMessageBox.ButtonRole.RejectRole)
        keep_mine.setToolTip(self._tr("Saves your text under this name and keeps the other version as a copy next to it."))
        use_other.setToolTip(self._tr("Opens the other version and keeps your text as a copy next to it."))
        box.setDefaultButton(keep_mine)
        box.setEscapeButton(later)
        box.exec()
        clicked = box.clickedButton()
        if clicked not in (keep_mine, use_other):
            return self._postpone_disk_conflict(name)

        copy_path = conflict_copy_path(path, self._tr("changed elsewhere"), datetime.now())
        copy_name = os.path.basename(copy_path)
        if clicked is keep_mine:
            shutil.copy2(path, copy_path)
            if not self._write_testlog(path, force=True):
                return False
            self.statusBar().showMessage(
                self._tr("Saved. The other version is kept as {copy}.").format(copy=copy_name), 8000
            )
        else:
            write_testlog_archive(copy_path, my_note_content, self.images_dir, history_dir=self.history_dir)
            if not self._reload_open_note():
                return False
            self.statusBar().showMessage(
                self._tr("Opened the other version. Your text is kept as {copy}.").format(copy=copy_name), 8000
            )
        self._update_fulltext_index_for_file(copy_path)
        return True

    def _postpone_disk_conflict(self, name):
        self._disk_conflict_pending = True
        self.autosave_timer.stop()
        self.statusBar().showMessage(
            self._tr("Not saved: {name} changed elsewhere. Press Ctrl+S to choose.").format(name=name)
        )
        return False

    def _refresh_sidebar_sort(self):
        self.fs_proxy_model.invalidate()
        if self.sort_mode == SortMode.MODIFIED:
            sort_column = 3
            sort_order = Qt.SortOrder.AscendingOrder
        elif self.sort_mode == SortMode.CREATED:
            sort_column = 0
            sort_order = Qt.SortOrder.AscendingOrder
        else:
            sort_column = 0
            sort_order = Qt.SortOrder.AscendingOrder
        self.tree.sortByColumn(sort_column, sort_order)

    def _suggest_filename_from_heading(self):
        """Extract first heading from editor to use as filename."""
        return suggest_filename_from_heading(self.editor.toPlainText())

    def _default_export_path(self, extension):
        if self.current_file:
            filename = Path(self.current_file).with_suffix(f".{extension}").name
        else:
            filename = self._suggest_filename_from_heading() + f".{extension}"
        return os.path.join(self.workspace_dir or "", filename)

    def export_text_copy(self, extension):
        extension = extension.lower().lstrip(".")
        if extension == "md":
            title = self._tr("Export as Markdown")
            file_filter = self._tr("Markdown Files (*.md)")
            success_message = self._tr("Markdown exported")
        elif extension == "txt":
            title = self._tr("Export as Text")
            file_filter = self._tr("Text Files (*.txt)")
            success_message = self._tr("Text exported")
        else:
            return

        path, _ = QFileDialog.getSaveFileName(
            self, title, self._default_export_path(extension), file_filter
        )
        if not path:
            return
        if not path.lower().endswith(f".{extension}"):
            path += f".{extension}"

        text = strip_testlog_front_matter(self.editor.toPlainText())
        if extension == "md":
            # The note's images live in its temporary session folder; copy them along.
            text = export_note_images(text, self.images_dir, path)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        self.statusBar().showMessage(success_message, 3000)

    def _embed_images_as_base64(self, html):
        def replace_src(match):
            path = self._resolve_preview_image_path(match.group(1))
            if not path:
                return match.group(0)
            if os.path.exists(path):
                with open(path, "rb") as f:
                    data = base64.b64encode(f.read()).decode("utf-8")
                # "image/svg" or "image/jpg" are not real types; the PDF renderer drops such images.
                mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
                return f'src="data:{mime};base64,{data}"'
            return match.group(0)

        return re.sub(r'src="([^"]+)"', replace_src, html)

    def _resolve_preview_image_path(self, src):
        return resolve_preview_image_path(src, self.session_dir)

    def _build_preview_body_html(self, interactive=False, theme_mode=None):
        text = self.editor.toPlainText()
        md = strip_testlog_front_matter(text)
        tokens = self.md_parser.parse(md)
        # The preview's checkboxes appear in the same order as task-list items in the token stream;
        # remember each one's source line so a click edits exactly that line, whatever is around it.
        header_lines = text.count("\n") - md.count("\n")
        self._preview_checkbox_lines = [
            token.map[0] + header_lines
            for token in tokens
            if token.type == "list_item_open" and token.map and "task-list-item" in (token.attrGet("class") or "")
        ]
        rendered = self.md_parser.renderer.render(tokens, self.md_parser.options, {})
        rendered = self._linkify_preview_bare_urls(rendered)
        rendered = self._style_headings(rendered, theme_mode=theme_mode)
        rendered = self._style_code_blocks(rendered, interactive=interactive)
        return self._sanitize_preview_html(rendered)

    def _linkify_preview_bare_urls(self, html):
        linkifier = PreviewBareUrlLinkifier()
        linkifier.feed(html)
        linkifier.close()
        return linkifier.result()

    def _build_preview_html(self, interactive=False, theme_mode=None):
        body_html = self._build_preview_body_html(interactive=interactive, theme_mode=theme_mode)
        html = PREVIEW_STYLE + self._preview_theme_assets(theme_mode=theme_mode)
        if interactive:
            html += self._preview_interaction_assets(theme_mode=theme_mode)
        return html + body_html

    def _build_preview_shell_html(self, theme_mode=None):
        body_html = self._pending_preview_body_html or ""
        return (
            PREVIEW_STYLE
            + self._preview_theme_assets(theme_mode=theme_mode)
            + self._preview_interaction_assets(theme_mode=theme_mode)
            + "<div id=\"preview-content\"></div>"
            + f"<script>window.renderPreviewContent({json.dumps(body_html)});</script>"
        )

    def _current_preview_base_url(self):
        return QUrl.fromLocalFile(os.path.join(self.session_dir, ""))

    def _load_preview_shell(self, force=False):
        if self.preview is None:
            return
        base_url = self._current_preview_base_url()
        shell_key = (base_url.toString(), self.theme_mode, self.current_language)
        if not force and self._preview_loaded and self._preview_base_url == base_url and self._preview_shell_key == shell_key:
            return
        self._preview_loaded = False
        self._preview_base_url = base_url
        self._preview_shell_key = shell_key
        self.preview.setHtml(self._build_preview_shell_html(theme_mode=self.theme_mode), base_url)

    def _apply_preview_content(self):
        if self.preview is None or not self._preview_loaded:
            return
        content_json = json.dumps(self._pending_preview_body_html or "")
        self.preview.page().runJavaScript(
            f"window.renderPreviewContent({content_json});"
            f"window.setPreviewScrollRatio({self._pending_preview_scroll_ratio:.12f});"
        )

    def _pdf_typography_assets(self):
        return """
<style>
  body {
    font-size: 15px;
    line-height: 1.28;
  }

  p, li, td, th, blockquote {
    font-size: 15px;
    line-height: 1.28;
  }

  table {
    font-size: 0.95em;
  }
</style>
"""

    def _preview_theme_assets(self, theme_mode=None):
        palette = self._theme_palette(theme_mode=theme_mode)
        heading_colors = self._preview_heading_colors(theme_mode=theme_mode)
        return f"""
<style>
  meta[http-equiv="Content-Security-Policy"] {{
    display: none;
  }}
  html, body {{
    background: {palette["panel_bg"]};
  }}
  body, p, li, td, th, blockquote {{
    color: {palette["text"]};
  }}
  h1 {{
    color: {heading_colors[1]};
  }}
  h2 {{
    color: {heading_colors[2]};
  }}
  h3 {{
    color: {heading_colors[3]};
  }}
  h4 {{
    color: {heading_colors[4]};
  }}
  code, .code-wrapper {{
    background: {palette["code_bg"]} !important;
    color: {palette["code_text"]} !important;
    border-color: {palette["code_border"]} !important;
  }}
  th {{
    background: {palette["table_header_bg"]};
  }}
  tr:nth-child(even) {{
    background: {palette["table_alt_bg"]};
  }}
  td, th {{
    border-color: {palette["panel_border"]};
  }}
  blockquote {{
    color: {palette["muted_text"]};
    border-left-color: {palette["blockquote_border"]};
  }}
  hr {{
    border-top-color: {palette["hr"]};
  }}
  a {{
    color: {palette["link"]};
    text-decoration: underline;
  }}
  {self._preview_scrollbar_css(theme_mode=theme_mode)}
</style>
"""

    def _preview_interaction_assets(self, theme_mode=None):
        palette = self._theme_palette(theme_mode=theme_mode)
        copy_label = self._tr("Copy")
        copied_label = self._tr("Copied")
        return f"""
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data: file:; style-src 'unsafe-inline'; script-src 'unsafe-inline' qrc:; connect-src 'none'; object-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'">
<style>
  .code-wrapper {{
    position: relative;
  }}
  .copy-btn {{
    position: absolute;
    top: 8px;
    right: 8px;
    padding: 3px 10px;
    font-size: 0.75em;
    background: {palette["copy_button_bg"]};
    color: {palette["text"]};
    border: 1px solid {palette["copy_button_border"]};
    border-radius: 4px;
    cursor: pointer;
    opacity: 0.7;
  }}
  .copy-btn:hover {{
    opacity: 1;
  }}
  input[type="checkbox"] {{
    cursor: pointer;
  }}
</style>
<script src="qrc:///qtwebchannel/qwebchannel.js"></script>
<script>
  window.previewBridge = null;

  function syncImageAttributes(target, source) {{
    Array.from(target.attributes).forEach(function(attr) {{
      if (!source.hasAttribute(attr.name)) {{
        target.removeAttribute(attr.name);
      }}
    }});

    Array.from(source.attributes).forEach(function(attr) {{
      target.setAttribute(attr.name, attr.value);
    }});
  }}

  function reuseExistingImages(fragment, container) {{
    const imagesBySrc = new Map();
    container.querySelectorAll('img').forEach(function(img) {{
      const src = img.getAttribute('src') || '';
      if (!imagesBySrc.has(src)) {{
        imagesBySrc.set(src, []);
      }}
      imagesBySrc.get(src).push(img);
    }});

    fragment.querySelectorAll('img').forEach(function(img) {{
      const src = img.getAttribute('src') || '';
      const matches = imagesBySrc.get(src);
      if (!matches || matches.length === 0) {{
        return;
      }}

      const existing = matches.shift();
      syncImageAttributes(existing, img);
      img.replaceWith(existing);
    }});
  }}

  function bindCopyButtons() {{
    document.querySelectorAll('.copy-btn').forEach(function(btn) {{
      if (btn.dataset.bound === '1') return;
      btn.dataset.bound = '1';
      btn.addEventListener('click', function() {{
        const targetId = btn.getAttribute('data-copy-target');
        const pre = document.getElementById(targetId);
        if (!pre || !window.previewBridge) return;
        window.previewBridge.copyText(pre.innerText);
        btn.textContent = {copied_label!r};
        setTimeout(function() {{
          btn.textContent = {copy_label!r};
        }}, 1200);
      }});
    }});
  }}

  function bindCheckboxes() {{
    document.querySelectorAll('input[type="checkbox"]').forEach(function(cb, index) {{
      cb.removeAttribute('disabled');
      if (cb.dataset.bound === '1') return;
      cb.dataset.bound = '1';
      cb.addEventListener('change', function() {{
        if (!window.previewBridge) return;
        window.previewBridge.toggleCheckbox(index, cb.checked);
      }});
    }});
  }}

  function bindLinks() {{
    document.querySelectorAll('a[href]').forEach(function(link) {{
      if (link.dataset.boundLinkCopy === '1') return;
      link.dataset.boundLinkCopy = '1';
      link.addEventListener('click', function(event) {{
        if (link.protocol === 'file:') {{
          event.preventDefault();
          event.stopPropagation();
          if (event.altKey && window.previewBridge) {{
            window.previewBridge.copyText(link.href);
          }}
          return;
        }}
        if (!event.altKey || !window.previewBridge) return;
        event.preventDefault();
        event.stopPropagation();
        window.previewBridge.copyText(link.href);
      }});
    }});
  }}

  window.setPreviewScrollRatio = function(ratio) {{
    const scrollMax = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
    window.scrollTo(0, scrollMax * ratio);
  }};

  window.renderPreviewContent = function(html) {{
    const container = document.getElementById('preview-content');
    if (!container) return;
    const template = document.createElement('template');
    template.innerHTML = html;
    reuseExistingImages(template.content, container);
    container.replaceChildren(...Array.from(template.content.childNodes));
    bindCopyButtons();
    bindCheckboxes();
    bindLinks();
  }};

  document.addEventListener('DOMContentLoaded', function() {{
    new QWebChannel(qt.webChannelTransport, function(channel) {{
      window.previewBridge = channel.objects.previewBridge;
      bindCopyButtons();
      bindCheckboxes();
      bindLinks();
    }});
  }});
</script>
"""

    def _show_preview_context_menu(self, pos):
        import preview_view

        request = self.preview.lastContextMenuRequest()
        link_url = request.linkUrl() if request is not None else QUrl()
        has_link = link_url.isValid() and not link_url.isEmpty()
        is_image = preview_view.is_image_context_request(request)

        menu = QMenu(self)
        open_link_action = None
        copy_link_action = None
        copy_image_action = None
        if has_link:
            open_link_action = menu.addAction(self._tr("Open Link"))
            copy_link_action = menu.addAction(self._tr("Copy Link"))
            open_link_action.setEnabled(link_url.scheme().lower() != "file")
            menu.addSeparator()
        if is_image:
            copy_image_action = menu.addAction(self._tr("Copy Image"))
            menu.addSeparator()
        copy_text_action = menu.addAction(self._tr("Copy"))
        chosen = menu.exec(self.preview.mapToGlobal(pos))

        if chosen == open_link_action:
            QDesktopServices.openUrl(link_url)
        elif chosen == copy_link_action:
            QApplication.clipboard().setText(link_url.toString())
        elif chosen == copy_image_action:
            self.preview.triggerPageAction(preview_view.copy_image_web_action())
        elif chosen == copy_text_action:
            self.preview.triggerPageAction(preview_view.copy_web_action())

    def _copy_preview_text(self, text):
        QApplication.clipboard().setText(text)

    def _show_preview_link_hover(self, url):
        if url:
            self.statusBar().showMessage(url)
        else:
            self.statusBar().clearMessage()

    def _preview_heading_colors(self, theme_mode=None):
        dark = (theme_mode or self.theme_mode) == "dark"
        return {
            1: "#93c5fd" if dark else "#1d4ed8",
            2: "#7dd3fc" if dark else "#2563eb",
            3: "#5eead4" if dark else "#0f766e",
            4: "#c4b5fd" if dark else "#7c3aed",
        }

    def _style_headings(self, html, theme_mode=None):
        heading_colors = self._preview_heading_colors(theme_mode=theme_mode)
        heading_styles = {
            "h1": "font-size: 24px; font-family: 'Source Sans 3', 'Noto Sans', Arial, sans-serif; "
                  f"font-weight: 700; color: {heading_colors[1]}; margin-top: 1.2em; margin-bottom: 0.3em;",
            "h2": "font-size: 20px; font-family: 'Source Sans 3', 'Noto Sans', Arial, sans-serif; "
                  f"font-weight: 700; color: {heading_colors[2]}; margin-top: 1.1em; margin-bottom: 0.25em;",
            "h3": "font-size: 18px; font-family: 'Source Sans 3', 'Noto Sans', Arial, sans-serif; "
                  f"font-weight: 700; color: {heading_colors[3]}; margin-top: 1em; margin-bottom: 0.2em;",
            "h4": "font-size: 17px; font-family: 'Source Sans 3', 'Noto Sans', Arial, sans-serif; "
                  f"font-weight: 600; color: {heading_colors[4]}; margin-top: 0.9em; margin-bottom: 0.2em;",
        }

        for tag, style in heading_styles.items():
            html = re.sub(
                rf"<{tag}>(.*?)</{tag}>",
                rf'<p style="{style}">\1</p>',
                html,
                flags=re.DOTALL,
            )
        return html

    def _style_code_blocks(self, html, interactive=False):
        """Wrap fenced code blocks in Qt-friendly markup with reliable padding."""
        def replace_code_block(match):
            code_content = match.group(1)
            pre_id = f"code-block-{uuid.uuid4().hex}"
            button_html = ""
            wrapper_style = (
                'margin: 1.5em 0; border: 1px solid #6b7280; '
                'background: #4b5563; border-radius: 4px; padding: 14px 18px;'
            )
            if interactive:
                button_html = (
                    f'<button class="copy-btn" data-copy-target="{pre_id}" type="button">'
                    f'{self._tr("Copy")}</button>'
                )
            return (
                f'<div class="code-wrapper" style="{wrapper_style}">'
                f'{button_html}'
                f'<pre id="{pre_id}" style="margin: 0; white-space: pre-wrap; '
                'font-family: \'Courier New\', Courier, monospace; '
                'font-size: 0.88em; line-height: 1.45; color: #f8fafc;">'
                f'{code_content}'
                '</pre>'
                '</div>'
            )

        return re.sub(
            r'<pre><code(?: class="[^"]*")?>(.*?)</code></pre>',
            replace_code_block,
            html,
            flags=re.DOTALL,
        )

    def export_pdf(self):
        """Export current document to PDF."""
        suggested_name = self._suggest_filename_from_heading()
        default_path = os.path.join(self.workspace_dir or "", suggested_name + ".pdf")
        path, _ = QFileDialog.getSaveFileName(
            self, self._tr("Export as PDF"), default_path, self._tr("PDF Files (*.pdf)")
        )
        if not path:
            return
        if not path.endswith(".pdf"):
            path += ".pdf"

        html = self._build_preview_html(theme_mode="light") + self._pdf_typography_assets()
        html = self._embed_images_as_base64(html)

        import preview_view

        self._pdf_path = path
        self._web_view = preview_view.create_web_view()
        self._web_view.loadFinished.connect(self._on_page_loaded)
        self._web_view.setHtml(html, QUrl("about:blank"))

    def _on_page_loaded(self, ok):
        if not ok:
            self.statusBar().showMessage(self._tr("PDF export failed"), 3000)
            self._web_view = None
            return

        self._web_view.page().pdfPrintingFinished.connect(self._on_pdf_done)
        page_layout = QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Portrait, QMarginsF(15, 15, 15, 15))
        self._web_view.page().printToPdf(self._pdf_path, page_layout)

    def _on_pdf_done(self, path, success):
        if success:
            self.statusBar().showMessage(self._tr("PDF exported"), 3000)
        else:
            self.statusBar().showMessage(self._tr("PDF export failed"), 3000)
        self._web_view = None


def _user_name():
    # getpass fails without a passwd entry (some containers and services).
    try:
        return getpass.getuser()
    except Exception:
        return os.environ.get("USERNAME") or os.environ.get("USER") or "user"


if __name__ == "__main__":
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("testlog.editor")
        except Exception:
            pass

    # Qt WebEngine is imported late (when the preview is first shown); Qt requires this
    # attribute to be set before the QApplication exists for that to work.
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv)
    app.setOrganizationName("TestLog Editor")
    app.setApplicationName("TestLog Editor")
    # Ties the window to its launcher (the Wayland app ID), so GNOME groups it with the launcher
    # and, while it runs, clicking the launcher switches to this window instead of starting
    # another copy. GNOME names the launcher it used in GIO_LAUNCHED_DESKTOP_FILE.
    # GIO_LAUNCHED_DESKTOP_FILE is inherited by child processes (a terminal started from its own
    # launcher passes it on), so only trust it when GNOME launched this very process.
    launched_from = ""
    if os.environ.get("GIO_LAUNCHED_DESKTOP_FILE_PID") == str(os.getpid()):
        launched_from = os.path.basename(os.environ.get("GIO_LAUNCHED_DESKTOP_FILE", ""))
    app.setDesktopFileName(launched_from.removesuffix(".desktop") if launched_from.endswith(".desktop") else "testlog-editor")

    # One running app per settings file: a second launch brings the first window forward and
    # exits, so two windows never autosave the same notes. --new-instance skips this (development).
    # Decided before the window is built (which can take seconds), so a quick second launch
    # cannot slip in while nobody is listening yet.
    log_path = setup_logging()
    single_instance = None
    activation_requests = []
    if "--new-instance" not in sys.argv:
        settings_file = QSettings("TestLog Editor", "TestLog Editor").fileName()
        single_instance = SingleInstance(instance_key(_user_name(), settings_file))
        if not single_instance.acquire(os.environ.get("XDG_ACTIVATION_TOKEN", "")):
            sys.exit(0)
        # Requests that arrive while the window is being built are answered once it is shown.
        single_instance.activation_requested.connect(activation_requests.append)

    logger.info("Desktop file name: %s", app.desktopFileName())
    app.setWindowIcon(multi_icon_from_svg(APP_ICON_SVG))
    window = MainWindow()

    def show_error(path):
        QMessageBox.critical(
            window,
            "TestLog Editor",
            window._tr("Something went wrong. Details were written to {path}.").format(path=path or "stderr"),
        )

    install_excepthook(show_error, log_path)
    window.show()
    if single_instance is not None:
        single_instance.activation_requested.disconnect(activation_requests.append)
        single_instance.activation_requested.connect(window.bring_to_front)
        for token in activation_requests:
            window.bring_to_front(token)
    sys.exit(app.exec())
