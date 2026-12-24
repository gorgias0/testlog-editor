"""Drives MainWindow through the version history scenarios; run by tests/test_note_history_window.py.

Runs in its own process with a scratch folder (argv[1]) for settings, workspace and temp files,
so the user's real settings and notes are never touched. Prints one JSON line per scenario:
{"name": ..., "ok": true/false, "detail": ...}. Not collected by pytest (no test_ prefix).
See docs/plans/version-history.md.
"""

import glob
import json
import os
import shutil
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone

SCRATCH = sys.argv[1]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["TMPDIR"] = os.path.join(SCRATCH, "tmp")
os.makedirs(os.environ["TMPDIR"], exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtGui import QTextCursor  # noqa: E402
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox  # noqa: E402

import main  # noqa: E402
from note_history import MAX_VERSIONS, read_versions_from_archive, read_versions_from_dir, same_body  # noqa: E402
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
CLOCK = [datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)]


def tick(minutes):
    CLOCK[0] += timedelta(minutes=minutes)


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


def clear_workspace():
    for path in glob.glob(os.path.join(WORKSPACE, "**", "*.testlog"), recursive=True):
        os.remove(path)


def make(name="Login tests", text=NOTE):
    path = os.path.join(WORKSPACE, name + ".testlog")
    write_testlog_archive(path, text, "/nonexistent")
    return path


def fresh(text=NOTE, name="Login tests"):
    clear_workspace()
    return make(name, text)


def disk(path):
    return read_testlog_raw_note_text(path) or ""


def versions(path):
    return read_versions_from_archive(path)


def texts(path):
    return [v.text for v in versions(path)]


def type_text(text):
    window.editor.moveCursor(QTextCursor.MoveOperation.End)
    window.editor.insertPlainText(text)


def save():
    # What autosave does, without its "nothing unsaved" shortcut being in the way of the checks.
    assert window._editor_has_unsaved_changes(), "nothing to save"
    assert window.save_file(), "save failed"


def edit_and_save(text, minutes=0):
    tick(minutes)
    type_text(text)
    save()


def open_note(path):
    assert window.open_testlog(path)
    window.activateWindow()
    spin(0.05)


def new_session_on(path):
    # Switch to another note and back: the session ends and a new one starts.
    other = make("Other note")
    open_note(other)
    open_note(path)


window = main.MainWindow()
window.autosave_timer.setInterval(600000)  # the scenarios save themselves
window._history_now = lambda: CLOCK[0]
window.show()
spin(0.5)
window.activateWindow()
spin(0.1)

SCENARIOS = []


def scenario(function):
    SCENARIOS.append(function)
    return function


@scenario
def first_save_keeps_the_text_from_before():
    path = fresh()
    open_note(path)
    edit_and_save("mine\n")
    assert texts(path) == [NOTE], texts(path)
    assert window._session_start_stamp == versions(path)[0].stamp


@scenario
def autosaves_within_ten_minutes_add_nothing():
    path = fresh()
    open_note(path)
    edit_and_save("one\n")
    for n in range(3):
        edit_and_save(f"more {n}\n", minutes=2)
    assert len(versions(path)) == 1, texts(path)


@scenario
def ten_minutes_later_adds_one():
    path = fresh()
    open_note(path)
    edit_and_save("one\n")
    edit_and_save("two\n", minutes=5)
    before_third = disk(path)
    edit_and_save("three\n", minutes=6)  # eleven minutes after the first version
    assert len(versions(path)) == 2, texts(path)
    assert versions(path)[0].text == before_third


@scenario
def reopening_counts_as_a_new_start():
    path = fresh()
    open_note(path)
    edit_and_save("one\n")
    new_session_on(path)
    before = disk(path)
    edit_and_save("two\n", minutes=1)
    assert len(versions(path)) == 2, texts(path)
    assert versions(path)[0].text == before
    assert window._session_start_stamp == versions(path)[0].stamp


@scenario
def session_start_is_kept_through_a_long_session():
    path = fresh()
    open_note(path)
    edit_and_save("start\n")
    for n in range(15):
        edit_and_save(f"step {n}\n", minutes=11)
    kept = texts(path)
    assert len(kept) == MAX_VERSIONS, len(kept)
    assert NOTE in kept, "the version from before the session was dropped"
    assert kept[-1] == NOTE


@scenario
def pin_ends_with_the_session():
    path = fresh()
    open_note(path)
    edit_and_save("start\n")
    for n in range(12):
        edit_and_save(f"step {n}\n", minutes=11)
    assert NOTE in texts(path)
    new_session_on(path)
    for n in range(11):
        edit_and_save(f"later {n}\n", minutes=11)
    assert NOTE not in texts(path), "the old session's start version should rotate out"
    assert len(versions(path)) == MAX_VERSIONS
    assert window._session_start_stamp in [v.stamp for v in versions(path)]


@scenario
def status_change_records_nothing():
    path = fresh()
    open_note(path)
    assert window.set_file_status(path, "done")
    assert window.set_file_status(path, "todo")
    assert window.set_file_tags(path, "meet")
    assert versions(path) == [], texts(path)
    assert window._session_start_stamp is None
    before = disk(path)
    edit_and_save("real edit\n", minutes=1)
    assert texts(path) == [before], texts(path)


@scenario
def pin_survives_a_reload():
    path = fresh()
    open_note(path)
    edit_and_save("start\n")
    pinned = window._session_start_stamp
    # Changed elsewhere with the same history (another computer, synced), nothing unsaved here.
    history_copy = os.path.join(SCRATCH, "history_copy")
    shutil.rmtree(history_copy, ignore_errors=True)
    shutil.copytree(window.history_dir, history_copy)
    write_testlog_archive(path, disk(path) + "theirs\n", "/nonexistent", history_dir=history_copy)
    assert wait_for(lambda: "theirs" in window.editor.toPlainText()), "not reloaded"
    assert window._session_start_stamp == pinned, "the reload ended the session"
    for n in range(15):
        edit_and_save(f"step {n}\n", minutes=11)
    assert pinned in [v.stamp for v in versions(path)], "the start version was dropped after a reload"


@scenario
def reload_without_the_pin_starts_again():
    path = fresh()
    open_note(path)
    edit_and_save("start\n")
    write_testlog_archive(path, disk(path) + "theirs\n", "/nonexistent")  # no history at all
    assert wait_for(lambda: "theirs" in window.editor.toPlainText()), "not reloaded"
    assert window._session_start_stamp is None
    before = disk(path)
    edit_and_save("mine\n", minutes=1)
    assert texts(path) == [before], texts(path)
    assert window._session_start_stamp == versions(path)[0].stamp


@scenario
def big_paste_keeps_a_version_at_once():
    body = "".join(f"line {n} of the test session notes\n" for n in range(40))
    path = fresh(text="---\nstatus: doing\n---\n" + body)
    open_note(path)
    edit_and_save("x\n")
    before_paste = disk(path)
    tick(1)
    cursor = window.editor.textCursor()
    start = window.editor.toPlainText().index("line 5 ")
    end = window.editor.toPlainText().index("line 30 ")
    cursor.setPosition(start)
    cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
    cursor.insertText("pasted over\n")
    save()
    assert len(versions(path)) == 2, texts(path)
    assert versions(path)[0].text == before_paste
    edit_and_save("small\n", minutes=1)
    assert len(versions(path)) == 2, "a small edit within ten minutes added a version"


@scenario
def history_survives_status_change_rename_and_move():
    path = fresh()
    open_note(path)
    edit_and_save("one\n")
    kept = texts(path)
    assert window.set_file_status(path, "done")
    RENAME["to"] = "Renamed"
    window.rename_item(window.current_file)
    spin()
    sub = os.path.join(WORKSPACE, "Sub")
    os.makedirs(sub, exist_ok=True)
    assert window._move_one(window.current_file, sub) is None
    spin()
    assert window._archive_one(window.current_file) is None
    spin()
    assert "Archive" in window.current_file, window.current_file
    assert texts(window.current_file) == kept
    edit_and_save("after the moves\n", minutes=1)
    assert texts(window.current_file) == kept, "a moved note must keep its session"


@scenario
def status_change_of_a_closed_note_keeps_history():
    path = fresh()
    open_note(path)
    edit_and_save("one\n")
    kept = texts(path)
    open_note(make("Other note"))
    assert window.set_file_status(path, "done")
    assert "status: done" in disk(path)
    assert texts(path) == kept


@scenario
def conflict_copy_keeps_history():
    path = fresh()
    open_note(path)
    edit_and_save("one\n")
    kept = texts(path)
    type_text("mine\n")
    write_testlog_archive(path, NOTE + "theirs\n", "/nonexistent")
    ANSWER["text"] = "Use the other version"
    window.autosave()
    found = glob.glob(os.path.join(WORKSPACE, "*(changed elsewhere *).testlog"))
    assert len(found) == 1, found
    assert "mine" in disk(found[0])
    assert texts(found[0]) == kept, texts(found[0])


@scenario
def failed_save_leaves_no_phantom_version():
    path = fresh()
    open_note(path)
    real = main.write_testlog_archive
    calls = {"n": 0}

    def failing(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disk full")
        return real(*args, **kwargs)

    patch_app_modules("write_testlog_archive", failing)
    try:
        type_text("mine\n")
        assert not window.save_file()
        assert read_versions_from_dir(window.history_dir) == [], "a version was kept for a save that failed"
        assert window._session_start_stamp is None
        assert window.save_file()
    finally:
        patch_app_modules("write_testlog_archive", real)
    assert texts(path) == [NOTE], texts(path)


@scenario
def old_file_without_history_works():
    path = fresh()
    assert versions(path) == []
    open_note(path)
    edit_and_save("mine\n")
    assert texts(path) == [NOTE]
    assert "mine" in disk(path)
    assert same_body(disk(path), window.editor.toPlainText())




@scenario
def failed_save_with_a_full_history_keeps_all_ten():
    # Review finding 1: pruning before a write that then failed lost the oldest version.
    path = fresh()
    open_note(path)
    edit_and_save("start\n")
    for n in range(12):
        edit_and_save(f"step {n}\n", minutes=11)
    kept = [v.stamp for v in versions(path)]
    assert len(kept) == MAX_VERSIONS
    real = main.write_testlog_archive

    def failing(*args, **kwargs):
        raise OSError("disk full")

    tick(11)
    type_text("will fail\n")
    patch_app_modules("write_testlog_archive", failing)
    try:
        assert not window.save_file()
    finally:
        patch_app_modules("write_testlog_archive", real)
    assert [v.stamp for v in read_versions_from_dir(window.history_dir)] == kept, "the session history changed"
    window.editor.undo()  # back to the saved text: the next save keeps no version
    window.editor.document().setModified(True)
    assert window.save_file()
    assert [v.stamp for v in versions(path)] == kept, "a version was lost"


@scenario
def history_error_does_not_block_saving():
    # Review finding 2: an error while keeping a version must not stop the note being saved.
    path = fresh()
    open_note(path)
    real = main.note_history.add_version

    def failing(*args, **kwargs):
        raise OSError("temp folder full")

    main.note_history.add_version = failing
    try:
        type_text("mine\n")
        assert window.save_file(), "the note was not saved"
    finally:
        main.note_history.add_version = real
    assert "mine" in disk(path)
    assert window._session_start_stamp is None
    edit_and_save("more\n", minutes=1)
    assert len(versions(path)) == 1, "the next save should keep the start version"


@scenario
def restore_keeps_text_typed_just_before():
    # Review finding 4: text typed in the last two seconds was in no version after a restore.
    path = fresh()
    open_note(path)
    edit_and_save("one\n")
    window.show_version_history()
    tick(1)
    type_text("typed just now\n")
    window.history_window.select_stamp(versions(path)[-1].stamp)
    window.history_window.restore_button.click()
    assert window.editor.toPlainText() == NOTE
    assert any("typed just now" in t for t in texts(path)), texts(path)
    window.history_window.close()


# The Version History window (Milestone 3)


def history_rows():
    hw = window.history_window
    return [hw.version_list.item(row) for row in range(hw.version_list.count())]


def row_stamps():
    return [(item.data(main.Qt.ItemDataRole.UserRole) or (None,))[0] for item in history_rows()]


def three_versions():
    path = fresh()
    open_note(path)
    edit_and_save("one\n")
    edit_and_save("two\n", minutes=11)
    edit_and_save("three\n", minutes=11)
    assert len(versions(path)) == 3, texts(path)
    return path


@scenario
def window_lists_current_and_versions():
    path = three_versions()
    window.show_version_history()
    hw = window.history_window
    assert hw.isVisible()
    rows = history_rows()
    assert rows[0].text() == "Current", rows[0].text()
    assert row_stamps()[1:] == [v.stamp for v in versions(path)], row_stamps()
    pinned = [item.text() for item in rows if "before this session" in item.text()]
    assert len(pinned) == 1 and row_stamps()[-1] == window._session_start_stamp, [i.text() for i in rows]
    assert "Login tests" in hw.windowTitle()
    assert not hw.restore_button.isEnabled(), "Current is selected: nothing to restore"
    hw.select_stamp(versions(path)[-1].stamp)
    assert hw.restore_button.isEnabled()
    assert hw.text_view.toPlainText() == NOTE
    assert hw.summary_label.text() == "3 lines were added since", hw.summary_label.text()


@scenario
def restore_puts_text_back_and_keeps_the_replaced_text():
    path = three_versions()
    window.show_version_history()
    hw = window.history_window
    replaced = window.editor.toPlainText()
    tick(1)  # within ten minutes: the restore must keep a version anyway
    hw.select_stamp(versions(path)[-1].stamp)
    hw.restore_button.click()
    assert window.editor.toPlainText() == NOTE
    assert disk(path) == NOTE, "the restored text was not saved"
    assert texts(path)[0] == replaced, "the replaced text was not kept as a version"
    assert row_stamps()[1] == versions(path)[0].stamp, "the window did not show the new version"
    assert "Ctrl+Z" in window.statusBar().currentMessage()


@scenario
def ctrl_z_undoes_a_restore():
    path = three_versions()
    window.show_version_history()
    before = window.editor.toPlainText()
    window.history_window.select_stamp(versions(path)[-1].stamp)
    window.history_window.restore_button.click()
    assert window.editor.toPlainText() == NOTE
    window.editor.undo()
    assert window.editor.toPlainText() == before, "one Ctrl+Z did not bring the text back"


@scenario
def restore_brings_back_images():
    clear_workspace()
    images = os.path.join(SCRATCH, "seed_images")
    os.makedirs(images, exist_ok=True)
    with open(os.path.join(images, "shot.png"), "wb") as f:
        f.write(b"\x89PNG fake")
    with_image = NOTE + "![shot](images/shot.png)\n"
    path = os.path.join(WORKSPACE, "With image.testlog")
    write_testlog_archive(path, with_image, images)
    open_note(path)
    cursor = window.editor.textCursor()
    cursor.select(QTextCursor.SelectionType.Document)
    cursor.insertText(NOTE + "no image any more\n")
    save()
    import zipfile

    assert "images/shot.png" in zipfile.ZipFile(path).namelist(), "an image a version links to was dropped"
    window.show_version_history()
    window.history_window.select_stamp(versions(path)[0].stamp)
    window.history_window.restore_button.click()
    assert "images/shot.png" in window.editor.toPlainText()
    assert os.path.exists(os.path.join(window.images_dir, "shot.png"))
    assert "images/shot.png" in zipfile.ZipFile(path).namelist()


@scenario
def history_from_the_sidebar_opens_the_note():
    path = three_versions()
    other = make("Other note")
    open_note(other)
    window.show_version_history(path)
    assert window.current_file == path
    assert row_stamps()[1:] == [v.stamp for v in versions(path)]


@scenario
def compare_fills_the_diff_window():
    path = three_versions()
    window.show_version_history()
    window.history_window.select_stamp(versions(path)[-1].stamp)
    window.history_window.compare_button.click()
    assert window.diff_window is not None and window.diff_window.isVisible()
    assert window.diff_window.pane_a.toPlainText() == NOTE
    assert window.diff_window.pane_b.toPlainText() == window.editor.toPlainText()
    window.diff_window.close()


@scenario
def window_follows_the_open_note():
    path = three_versions()
    window.show_version_history()
    other = make("Other note")
    open_note(other)
    rows = history_rows()
    assert [item.text() for item in rows] == ["Current", "No earlier versions yet"], [i.text() for i in rows]
    assert "Other note" in window.history_window.windowTitle()
    open_note(path)
    assert row_stamps()[1:] == [v.stamp for v in versions(path)]
    window.history_window.close()


for function in SCENARIOS:
    DIALOGS.clear()
    tick(24 * 60)
    try:
        function()
        result = {"name": function.__name__, "ok": True, "detail": ""}
    except Exception:
        result = {"name": function.__name__, "ok": False, "detail": traceback.format_exc()}
    print(json.dumps(result), flush=True)
    window._disk_conflict_pending = False
    window.editor.document().setModified(False)
    window._save_failure_reported = False

window.close()
