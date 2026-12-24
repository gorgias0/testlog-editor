"""Preview helpers that need no Qt WebEngine: the JavaScript bridge object, UTF-16 offsets and bare-URL linkifying.

Kept free of PySide6.QtWebEngine imports, so importing main does not load Chromium (see preview_view.py)."""

from html import escape as html_escape
from html.parser import HTMLParser
import re

from PySide6.QtCore import QObject, Slot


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
