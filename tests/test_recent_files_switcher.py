import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

from recent_files_switcher import RecentFilesSwitcher
from testlog_archive import write_testlog_archive


def _app():
    return QApplication.instance() or QApplication(sys.argv)


class StandInWindow(QWidget):
    # What the switcher uses of MainWindow.
    def __init__(self, recent=()):
        super().__init__()
        self.recent = list(recent)
        self.resize(800, 600)

    def _recent_files(self):
        return self.recent

    def _show_modal_overlay(self):
        pass

    def _hide_modal_overlay(self):
        pass


def test_switcher_opens_before_the_window_themes_it(tmp_path):
    # Crashed with KeyError 'status_todo' since the theme refresh (commit 73d15a9): its own
    # starting colours lacked the status colours apply_theme reads.
    _app()
    note = str(tmp_path / "Note.testlog")
    write_testlog_archive(note, "---\nstatus: doing\n---\n# Note\n", "/nonexistent")
    parent = StandInWindow([note])
    switcher = RecentFilesSwitcher(parent)
    switcher.open_for_workspace(str(tmp_path))
    QApplication.processEvents()
    assert switcher.isVisible()
    switcher.close()


def test_switcher_takes_the_window_palette_in_both_themes():
    _app()
    parent = StandInWindow()
    switcher = RecentFilesSwitcher(parent)
    palette = {
        "panel_bg": "#111111",
        "panel_border": "#222222",
        "text": "#eeeeee",
        "muted_text": "#999999",
        "chrome_hover": "#333333",
        "status_todo": "#c69026",
        "status_doing": "#57ab5a",
        "status_done": "#768390",
    }
    for mode in ("dark", "light"):
        switcher.apply_theme(palette, mode)
        assert switcher.item_delegate.colors["status"]["doing"] == "#57ab5a"
