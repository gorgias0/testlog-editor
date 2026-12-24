"""The note editor: a QTextEdit with the Markdown typing helpers (smart Enter, Tab and Shift+Tab, lists, code blocks, links) and image paste."""

import os
import re
from urllib.parse import unquote as url_unquote, urlparse

from PySide6.QtCore import QDate, Qt, QTime, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QImage, QTextBlockFormat, QTextCursor
from PySide6.QtWidgets import QApplication, QTextEdit

from preview_support import python_index_from_utf16, utf16_length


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
