"""The main window's preview and export: creating the preview on first use, building its HTML, scrolling it with the editor, and exporting Markdown, text and PDF.

A mixin of MainWindow (main.py): its methods use the window through self. Qt WebEngine and
preview_view are imported only inside these methods, never at the top (see AGENTS.md, Preview)."""

import base64
import json
import mimetypes
import os
from pathlib import Path
import re
from urllib.parse import quote as url_quote, unquote as url_unquote, urlparse
import uuid

from PySide6.QtCore import QMarginsF, Qt, QUrl
from PySide6.QtGui import QAction, QColor, QDesktopServices, QKeySequence, QPageLayout, QPageSize, QTextCursor
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu

from preview_support import PreviewBareUrlLinkifier, PreviewBridge, WINDOWS_DRIVE_PATH_PATTERN
from styles import PREVIEW_STYLE
from testlog_archive import export_note_images
from testlog_utils import (
    resolve_preview_image_path,
    strip_testlog_front_matter,
    suggest_filename_from_heading,
)


class PreviewMixin:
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
