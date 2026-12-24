"""The Version History window: earlier versions of the open note (note_history.py)."""

from datetime import datetime, timedelta

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QTextCursor, QTextFormat
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from diff_utils import compute_line_diff_states
from diff_window import DiffTextEdit

# The Diff window's colours for changed and removed lines, so both windows read the same.
_LINE_COLORS = {
    "replace": ("#fff3cd", "#4a3b00"),
    "delete": ("#ffd7d7", "#5f1d1d"),
}
_VERSION_ROLE = Qt.ItemDataRole.UserRole


def version_label(tr, saved_at, now=None):
    """'Today 14:05', 'Yesterday 09:12' or '2026-12-20 09:12', in local time."""
    local = saved_at.astimezone()
    now = (now or datetime.now().astimezone()).astimezone()
    time_text = local.strftime("%H:%M")
    if local.date() == now.date():
        return tr("Today {time}").format(time=time_text)
    if local.date() == now.date() - timedelta(days=1):
        return tr("Yesterday {time}").format(time=time_text)
    return local.strftime("%Y-%m-%d %H:%M")


def short_time(saved_at, now=None):
    """'14:05' today, otherwise '2026-12-20 14:05' (for messages)."""
    local = saved_at.astimezone()
    now = (now or datetime.now().astimezone()).astimezone()
    return local.strftime("%H:%M") if local.date() == now.date() else local.strftime("%Y-%m-%d %H:%M")


def _lines(text):
    # As the text edit splits blocks, so highlights land on the right lines.
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


class VersionHistoryWindow(QDialog):
    restore_requested = Signal(str, str)  # text, time it was kept (for messages)
    compare_requested = Signal(str, str)  # text, time it was kept

    def __init__(self, translate, palette, editor_font, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self._tr = translate
        self._note_name = ""
        self._current_text = ""
        self.resize(1000, 640)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.version_list = QListWidget()
        self.version_list.currentItemChanged.connect(self._show_selected)
        splitter.addWidget(self.version_list)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)
        self.summary_label = QLabel("")
        right_layout.addWidget(self.summary_label)
        self.text_view = DiffTextEdit()
        self.text_view.setReadOnly(True)
        self.text_view.setFont(editor_font)
        right_layout.addWidget(self.text_view, 1)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([260, 740])
        root.addWidget(splitter, 1)

        buttons = QHBoxLayout()
        self.restore_button = QPushButton()
        self.restore_button.clicked.connect(lambda: self._emit_selected(self.restore_requested))
        self.compare_button = QPushButton()
        self.compare_button.clicked.connect(lambda: self._emit_selected(self.compare_requested))
        self.close_button = QPushButton()
        self.close_button.clicked.connect(self.close)
        buttons.addWidget(self.restore_button)
        buttons.addWidget(self.compare_button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        root.addLayout(buttons)

        self.retranslate_ui()
        self.apply_theme(palette)
        self._update_buttons()

    # Content

    def set_versions(self, note_name, versions, current_text, *, pinned_stamp=None):
        """versions: note_history.NoteVersion list, newest first."""
        self._note_name = note_name or ""
        self._current_text = current_text or ""
        selected = self._selected_stamp()
        self.version_list.blockSignals(True)
        self.version_list.clear()
        current_item = QListWidgetItem(self._tr("Current"))
        current_item.setData(_VERSION_ROLE, None)
        self.version_list.addItem(current_item)
        select_row = 0
        for version in versions:
            label = version_label(self._tr, version.saved_at)
            item = QListWidgetItem(label)
            item.setData(_VERSION_ROLE, (version.stamp, version.text, short_time(version.saved_at)))
            if version.stamp == pinned_stamp:
                item.setText(f"{label} \u00b7 {self._tr('before this session')}")
                font = QFont(item.font())
                font.setBold(True)
                item.setFont(font)
                item.setToolTip(self._tr("Kept until you switch to another note or close the app."))
            self.version_list.addItem(item)
            if version.stamp == selected:
                select_row = self.version_list.count() - 1
        if not versions:
            empty = QListWidgetItem(self._tr("No earlier versions yet"))
            empty.setFlags(Qt.ItemFlag.NoItemFlags)
            self.version_list.addItem(empty)
        self.version_list.blockSignals(False)
        self.version_list.setCurrentRow(select_row)
        self._show_selected()
        self.retranslate_ui()

    def _selected_data(self):
        item = self.version_list.currentItem()
        return item.data(_VERSION_ROLE) if item is not None else None

    def _selected_stamp(self):
        data = self._selected_data()
        return data[0] if data else None

    def select_stamp(self, stamp):
        for row in range(self.version_list.count()):
            data = self.version_list.item(row).data(_VERSION_ROLE)
            if data and data[0] == stamp:
                self.version_list.setCurrentRow(row)
                return True
        return False

    def _show_selected(self, *_args):
        data = self._selected_data()
        if not data:
            self.text_view.setPlainText(self._current_text)
            self.text_view.set_diff_selections([])
            self.summary_label.setText(self._tr("The text as it is now in the editor."))
            self._update_buttons()
            return
        _, text, _ = data
        self.text_view.setPlainText(text)
        version_lines = _lines(text)
        states, current_states = compute_line_diff_states(version_lines, _lines(self._current_text))
        selections = []
        for line_number, state in enumerate(states):
            colors = _LINE_COLORS.get(state)
            block = self.text_view.document().findBlockByNumber(line_number)
            if colors is None or not block.isValid():
                continue
            selection = QTextEdit.ExtraSelection()
            selection.cursor = QTextCursor(block)
            selection.format.setBackground(QColor(colors[0]))
            selection.format.setForeground(QColor(colors[1]))
            selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            selections.append(selection)
        self.text_view.set_diff_selections(selections)
        self.summary_label.setText(self._summary(states, current_states))
        self._update_buttons()

    def _summary(self, version_states, current_states):
        # Lines of this version that are gone or different now (highlighted), and lines the
        # current text has that this version does not (not shown here).
        changed = sum(1 for state in version_states if state != "equal")
        added = sum(1 for state in current_states if state == "insert")
        if not changed and not added:
            return self._tr("Same as the current text")
        parts = []
        if changed == 1:
            parts.append(self._tr("1 line here is changed or removed now"))
        elif changed:
            parts.append(self._tr("{count} lines here are changed or removed now").format(count=changed))
        if added == 1:
            parts.append(self._tr("1 line was added since"))
        elif added:
            parts.append(self._tr("{count} lines were added since").format(count=added))
        return "; ".join(parts)

    def _update_buttons(self):
        has_version = bool(self._selected_data())
        self.restore_button.setEnabled(has_version)
        self.compare_button.setEnabled(has_version)

    def _emit_selected(self, signal):
        data = self._selected_data()
        if data:
            _, text, label = data
            signal.emit(text, label)

    # Look and language

    def retranslate_ui(self):
        if self._note_name:
            self.setWindowTitle(self._tr("Version History \u2013 {name}").format(name=self._note_name))
        else:
            self.setWindowTitle(self._tr("Version History"))
        self.restore_button.setText(self._tr("Restore This Version"))
        self.compare_button.setText(self._tr("Compare in Diff"))
        self.close_button.setText(self._tr("Close"))

    def apply_editor_font(self, font):
        self.text_view.setFont(font)

    def apply_theme(self, palette):
        self.setStyleSheet(
            f"""
            QDialog, QWidget {{
                background: {palette["window_bg"]};
                color: {palette["text"]};
            }}
            QLabel {{
                color: {palette["muted_text"]};
                font-weight: 600;
            }}
            QPushButton {{
                background: {palette["control_bg"]};
                color: {palette["text"]};
                border: 1px solid {palette["control_border"]};
                border-radius: 6px;
                min-height: 26px;
                max-height: 26px;
                padding: 0 10px;
            }}
            QPushButton:hover {{
                background: {palette["chrome_hover"]};
            }}
            QPushButton:disabled {{
                color: {palette["muted_text"]};
            }}
            QListWidget {{
                background: {palette["panel_bg"]};
                color: {palette["text"]};
                border: 1px solid {palette["panel_border"]};
                outline: 0;
            }}
            QListWidget::item {{
                padding: 6px 8px;
            }}
            QListWidget::item:selected {{
                background: {palette["selection_bg"]};
                color: {palette["selection_text"]};
            }}
            QPlainTextEdit {{
                background: {palette["panel_bg"]};
                color: {palette["text"]};
                border: 1px solid {palette["panel_border"]};
                selection-background-color: {palette["selection_bg"]};
                selection-color: {palette["selection_text"]};
            }}
            """
        )
        self.text_view.set_chrome_colors(palette["chrome_bg"], palette["muted_text"], palette["current_line_bg"])
        self.text_view.line_number_area.update()
        self.text_view.viewport().update()
