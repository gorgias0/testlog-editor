"""Drives MainWindow through the "changed elsewhere" scenarios; run by tests/test_disk_conflicts.py.

Runs in its own process with a scratch folder (argv[1]) for settings, workspace and temp files,
so the user's real settings and notes are never touched. Prints one JSON line per scenario:
{"name": ..., "ok": true/false, "detail": ...}. Not collected by pytest (no test_ prefix).
"""

import glob
import json
import os
import sys
import time
import traceback

SCRATCH = sys.argv[1]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["TMPDIR"] = os.path.join(SCRATCH, "tmp")
os.makedirs(os.environ["TMPDIR"], exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox, QWidget  # noqa: E402

import main  # noqa: E402
from testlog_archive import read_testlog_raw_note_text, write_testlog_archive  # noqa: E402


# Code moves between modules (docs/plans/split-main.md): a name replaced only on main would not
# reach a method that now lives in a mixin module, so replace it wherever the app has it.
APP_MODULES = ("main", "main_theme", "main_preview", "main_tree_actions")


def patch_app_modules(name, value):
    import importlib
    import importlib.util

    for module_name in APP_MODULES:
        if module_name not in sys.modules and importlib.util.find_spec(module_name) is None:
            continue
        module = importlib.import_module(module_name)
        if hasattr(module, name):
            setattr(module, name, value)

WORKSPACE = os.path.join(SCRATCH, "ws")
os.makedirs(WORKSPACE, exist_ok=True)
SETTINGS_FILE = os.path.join(SCRATCH, "settings.ini")


class ScratchSettings(QSettings):
    # The app's own QSettings("TestLog Editor", "TestLog Editor") would be the registry on Windows.
    def __init__(self, *args, **kwargs):
        super().__init__(SETTINGS_FILE, QSettings.Format.IniFormat)


patch_app_modules("QSettings", ScratchSettings)
seed = ScratchSettings()
seed.setValue("language", "en")
seed.setValue("view_mode", "single")
seed.setValue("last_workspace", WORKSPACE)
seed.sync()

app = QApplication(sys.argv)

ANSWER = {"text": None}
DIALOGS = []


class ScriptedBox(QMessageBox):
    def exec(self):
        DIALOGS.append(self.windowTitle())
        for button in self.buttons():
            if button.text() == ANSWER["text"]:
                button.click()
                return 0
        raise AssertionError(f"no button {ANSWER['text']!r} in {[b.text() for b in self.buttons()]}")

    @staticmethod
    def question(*args, **kwargs):
        return QMessageBox.StandardButton.Discard

    @staticmethod
    def warning(*args, **kwargs):
        DIALOGS.append("warning")
        return QMessageBox.StandardButton.Ok


RENAME = {"to": None}


class ScriptedInput(QInputDialog):
    def exec(self):
        self.setTextValue(RENAME["to"])
        return QInputDialog.DialogCode.Accepted


patch_app_modules("QMessageBox", ScriptedBox)
patch_app_modules("QInputDialog", ScriptedInput)

NOTE = "---\nstatus: doing\n---\n# Login tests\n\nfirst line\n"


def spin(seconds=0.2):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.005)


def wait_for(condition, seconds=3.0):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.01)
        if condition():
            return True
    return condition()


def fresh(text=NOTE, name="Login tests"):
    for path in glob.glob(os.path.join(WORKSPACE, "**", "*.testlog"), recursive=True):
        os.remove(path)
    path = os.path.join(WORKSPACE, name + ".testlog")
    write_testlog_archive(path, text, "/nonexistent")
    return path


def disk(path):
    return read_testlog_raw_note_text(path) or ""


def copies():
    return sorted(glob.glob(os.path.join(WORKSPACE, "**", "*(changed elsewhere *).testlog"), recursive=True))


def type_text(window, text):
    window.editor.moveCursor(main.QTextCursor.MoveOperation.End)
    window.editor.insertPlainText(text)


def write_elsewhere(path, extra="theirs\n"):
    write_testlog_archive(path, NOTE + extra, "/nonexistent")


def open_note(window, path):
    window.open_testlog(path)
    window.activateWindow()
    spin(0.1)


window = main.MainWindow()
window.autosave_timer.setInterval(600000)  # the scenarios call autosave() themselves
window.show()
spin(0.5)
window.activateWindow()
spin(0.1)

SCENARIOS = []


def scenario(function):
    SCENARIOS.append(function)
    return function


@scenario
def keep_mine_keeps_both():
    path = fresh()
    open_note(window, path)
    type_text(window, "mine\n")
    write_elsewhere(path)
    ANSWER["text"] = "Keep mine"
    DIALOGS.clear()
    window.autosave()
    found = copies()
    assert DIALOGS == ["Note changed elsewhere"], DIALOGS
    assert "mine" in disk(path) and "theirs" not in disk(path)
    assert len(found) == 1 and "theirs" in disk(found[0]) and "mine" not in disk(found[0]), found
    type_text(window, "more\n")
    DIALOGS.clear()
    window.autosave()
    assert not DIALOGS and "more" in disk(path), "later saves must not ask again"


@scenario
def use_the_other_version_keeps_both():
    path = fresh()
    open_note(window, path)
    type_text(window, "mine\n")
    write_elsewhere(path)
    ANSWER["text"] = "Use the other version"
    window.autosave()
    found = copies()
    assert "theirs" in window.editor.toPlainText() and "mine" not in window.editor.toPlainText()
    assert "theirs" in disk(path)
    assert len(found) == 1 and "mine" in disk(found[0]), found
    assert not window._editor_has_unsaved_changes()


@scenario
def decide_later_never_overwrites():
    # The regression from the plan: the other version's signature must not become the baseline.
    path = fresh()
    open_note(window, path)
    type_text(window, "mine\n")
    write_elsewhere(path)
    ANSWER["text"] = "Decide later"
    DIALOGS.clear()
    window.autosave()
    assert len(DIALOGS) == 1 and "mine" not in disk(path) and not copies()
    type_text(window, "x")
    window.autosave()
    assert len(DIALOGS) == 1, "autosave must pause without asking again"
    window.close()
    spin()
    assert len(DIALOGS) == 2 and window.isVisible(), "closing must ask again and stay open"
    assert "mine" not in disk(path), "nothing may overwrite the other version"
    ANSWER["text"] = "Keep mine"
    window.save_file()
    assert "mine" in disk(path) and len(copies()) == 1 and not window._disk_conflict_pending


@scenario
def missing_note_can_be_saved_again():
    path = fresh()
    open_note(window, path)
    type_text(window, "mine\n")
    os.remove(path)
    ANSWER["text"] = "Save it here again"
    DIALOGS.clear()
    window.autosave()
    assert DIALOGS == ["Note missing"] and "mine" in disk(path), DIALOGS


@scenario
def half_written_note_is_retried_without_a_dialog():
    path = fresh()
    open_note(window, path)
    type_text(window, "mine\n")
    with open(path, "wb") as broken:
        broken.write(b"half written")
    DIALOGS.clear()
    window.autosave()
    assert not DIALOGS and window._editor_has_unsaved_changes()
    write_testlog_archive(path, NOTE, "/nonexistent")
    type_text(window, "y")
    window.autosave()
    assert not DIALOGS and "mine" in disk(path)


@scenario
def no_false_conflicts_after_status_rename_move_touch():
    path = fresh()
    open_note(window, path)
    DIALOGS.clear()
    window.set_file_status(path, "done")
    type_text(window, "after status\n")
    window.autosave()
    RENAME["to"] = "Renamed"
    window.rename_item(window.current_file)
    spin()
    type_text(window, "after rename\n")
    window.autosave()
    sub = os.path.join(WORKSPACE, "Sub")
    os.makedirs(sub, exist_ok=True)
    assert window._move_one(window.current_file, sub) is None
    spin()
    type_text(window, "after move\n")
    window.autosave()
    stat = os.stat(window.current_file)
    os.utime(window.current_file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 7_000_000_000))
    type_text(window, "after touch\n")
    window.autosave()
    text = disk(window.current_file)
    assert not DIALOGS, DIALOGS
    assert window.current_file.endswith(os.path.join("Sub", "Renamed.testlog")), window.current_file
    for part in ("status: done", "after status", "after rename", "after move", "after touch"):
        assert part in text, part


@scenario
def windows_line_endings_are_not_a_conflict():
    path = fresh(NOTE.replace("\n", "\r\n"))
    open_note(window, path)
    type_text(window, "mine\n")
    DIALOGS.clear()
    window.autosave()
    assert not DIALOGS and "mine" in disk(path), DIALOGS


@scenario
def two_windows_on_one_note_keep_both():
    path = fresh()
    open_note(window, path)
    second = main.MainWindow()
    second.open_testlog(path)
    type_text(window, "from window one\n")
    type_text(second, "from window two\n")
    ANSWER["text"] = "Keep mine"
    DIALOGS.clear()
    window.autosave()
    assert not DIALOGS, "the first save goes through"
    second.autosave()
    found = copies()
    second._flush_pending_changes()
    second.deleteLater()
    spin()
    assert DIALOGS == ["Note changed elsewhere"], DIALOGS
    assert "from window two" in disk(path) and len(found) == 1 and "from window one" in disk(found[0])


@scenario
def ctrl_s_without_changes_reloads_instead_of_asking():
    # Review finding 3: nothing unsaved, so there is nothing to ask about.
    path = fresh()
    open_note(window, path)
    window.note_watcher.removePaths(window.note_watcher.files())  # beat the watcher
    write_elsewhere(path)
    DIALOGS.clear()
    assert window.save_file()
    assert not DIALOGS and not copies(), DIALOGS
    assert "theirs" in window.editor.toPlainText() and "theirs" in disk(path)


@scenario
def rename_stops_when_the_save_is_declined():
    # Review finding 2: "Decide later" during a rename must not rename the other version.
    path = fresh()
    open_note(window, path)
    type_text(window, "mine\n")
    write_elsewhere(path)
    ANSWER["text"] = "Decide later"
    RENAME["to"] = "Renamed later"
    window.rename_item(path)
    spin()
    assert os.path.exists(path) and not os.path.exists(os.path.join(WORKSPACE, "Renamed later.testlog"))
    assert window.current_file == path and "mine" in window.editor.toPlainText()
    ANSWER["text"] = "Keep mine"
    window.save_file()
    assert "mine" in disk(path) and len(copies()) == 1


@scenario
def change_while_opening_is_not_overwritten():
    # Review finding 4: another program writes the note just after the app read it. The baseline
    # must describe what the editor shows, so the next save asks instead of overwriting.
    path = fresh()
    original = main.extract_testlog_archive

    def extract_then_changed_elsewhere(target):
        result = original(target)
        write_elsewhere(target, "written during open\n")
        return result

    patch_app_modules("extract_testlog_archive", extract_then_changed_elsewhere)
    try:
        window.open_testlog(path)
    finally:
        patch_app_modules("extract_testlog_archive", original)
    window.note_watcher.removePaths(window.note_watcher.files())  # only the save-time check acts
    type_text(window, "mine\n")
    ANSWER["text"] = "Keep mine"
    DIALOGS.clear()
    window.autosave()
    assert DIALOGS == ["Note changed elsewhere"], DIALOGS
    assert any("written during open" in disk(c) for c in copies()), copies()


@scenario
def watcher_reloads_an_unedited_note():
    path = fresh()
    open_note(window, path)
    cursor = window.editor.textCursor()
    cursor.setPosition(12)
    window.editor.setTextCursor(cursor)
    DIALOGS.clear()
    write_elsewhere(path)
    assert wait_for(lambda: "theirs" in window.editor.toPlainText()), "not reloaded"
    assert not DIALOGS and window.editor.textCursor().position() == 12
    assert not window._editor_has_unsaved_changes()


@scenario
def watcher_ignores_our_own_saves():
    path = fresh()
    open_note(window, path)
    calls = {"n": 0}
    original = window._reload_open_note

    def counting():
        calls["n"] += 1
        return original()

    window._reload_open_note = counting
    try:
        for i in range(3):
            type_text(window, f"own {i}\n")
            window.autosave()
            spin(0.6)
    finally:
        window._reload_open_note = original
    assert calls["n"] == 0 and not DIALOGS


@scenario
def watcher_asks_at_once_when_both_changed():
    path = fresh()
    open_note(window, path)
    type_text(window, "unsaved mine\n")
    ANSWER["text"] = "Keep mine"
    DIALOGS.clear()
    write_elsewhere(path, "theirs again\n")
    assert wait_for(lambda: len(DIALOGS) == 1), "no dialog"
    assert "unsaved mine" in disk(path) and any("theirs again" in disk(c) for c in copies())


@scenario
def watcher_waits_while_another_window_is_in_front():
    # Review finding 6: nothing pops up over a file dialog or another window.
    path = fresh()
    open_note(window, path)
    other = QWidget()
    other.show()
    other.activateWindow()
    assert wait_for(lambda: not window.isActiveWindow()), "could not make another window active"
    write_elsewhere(path)
    spin(1.0)
    assert "theirs" not in window.editor.toPlainText(), "reloaded while another window was in front"
    other.close()
    window.activateWindow()
    assert wait_for(lambda: "theirs" in window.editor.toPlainText()), "not reloaded on return"


for function in SCENARIOS:
    DIALOGS.clear()
    try:
        function()
        result = {"name": function.__name__, "ok": True, "detail": ""}
    except Exception:
        result = {"name": function.__name__, "ok": False, "detail": traceback.format_exc()}
    print(json.dumps(result), flush=True)
    window._disk_conflict_pending = False
    window.editor.document().setModified(False)

window.close()
