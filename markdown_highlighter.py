"""Syntax highlighting for Markdown in the note editor."""

import re

from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat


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
