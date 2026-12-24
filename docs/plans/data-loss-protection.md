# Never overwrite a note that changed elsewhere, and keep the app to one window

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document must be maintained in accordance with `tests/PLANS.md` (the ExecPlan rules for this repository; the file lives in the `tests/` folder even though `AGENTS.md` refers to it simply as `PLANS.md`).


## Purpose / Big Picture

TestLog Editor autosaves the open note two seconds after the last keystroke. Today it writes the editor's text over the file without looking at what is on disk. Anything that changed the file in the meantime is silently lost. This happens in three realistic ways. Starting the app a second time from the launcher opens a second, independent window, and both windows autosave the same note over each other. A workspace in a synced folder (Dropbox, OneDrive, Syncthing, a network drive) can receive an edit made on another computer while the note is open here. And any other program that rewrites a `.testlog` file has its change overwritten by the next autosave.

After this change, three things hold. First, before every save of the open note, the app checks whether the note on disk still holds the text it last read or wrote. If someone else changed it, the app does not overwrite. It asks, and every answer keeps both versions: yours under the note's name and the other as a copy next to it, or the other way round. Second, a note open with no unsaved changes simply reloads when it changes on disk, so you see the latest text before you start typing. Third, starting the app while it is already running brings the running window to the front instead of opening a second one.

How to see it working: open a note, type something, and before two seconds pass change the same note from another program (the plan's scripted check uses a second `MainWindow`; by hand, a second copy of the app started with `--new-instance` does the same). The app shows "Note changed elsewhere" instead of saving. Choose "Keep mine": the note keeps your text and a copy named like `Login tests (changed elsewhere 2026-12-24 09.15).testlog` holds the other text. Separately, start the app from the launcher while it is running: the running window comes to the front and no second window appears.


## Progress

- [x] (2026-12-24) Plan written after reading the save, open, rename, move and status/tags paths in `main.py` and the archive helpers in `testlog_archive.py`.
- [x] (2026-12-24) Milestone 1: `read_testlog_raw_note_text` in `testlog_archive.py`; `note_disk_guard.py` (`file_signature`, `DiskBaseline`, `baseline_after_write`, `read_baseline`, `DiskState`, `check_note_on_disk`, `conflict_copy_path`); 11 tests in `tests/test_note_disk_guard.py`; 239 passed.
- [x] (2026-12-24) Milestone 2: `_write_testlog(path, *, force=False)` checks the open note with `check_note_on_disk` before writing; `_resolve_disk_conflict` ("Note changed elsewhere": Keep mine / Use the other version / Decide later; "Note missing": Save it here again / Decide later; unreadable: status bar only) and `_postpone_disk_conflict`; baseline set in `open_testlog` and `_write_testlog`, reset in `_new_session`; autosave paused while a conflict is pending; 15 Swedish strings. Scripted check: 25 of 25 PASS in English and in Swedish (see `Artifacts and Notes`); 239 passed.
- [x] (2026-12-24) Milestone 3: `note_watcher` (`QFileSystemWatcher`) and `note_watch_timer` (400 ms); `_watch_open_note` called from `open_testlog`, `_write_testlog`, `rename_item`, `_update_tracked_paths`, `_remove_tracked_paths` and `new_file`; `changeEvent` checks when the window becomes active; `_check_open_note_on_disk` and `_reload_open_note` (keeps cursor and scroll; also used by "Use the other version"); 2 Swedish strings. Scripted watcher check 10 of 10 PASS; Milestone 2 check still 25 of 25; 239 passed.
- [x] (2026-12-24) Milestone 4: `single_instance.py` (`instance_key`, `SingleInstance` with `notify_running_instance` and `listen`, stale-socket cleanup), 3 tests; `__main__` exits a second launch after notifying the first, `--new-instance` skips the check; `MainWindow.bring_to_front`; `app.setDesktopFileName` from `GIO_LAUNCHED_DESKTOP_FILE` (default `testlog-editor`), so GNOME ties the window to its launcher and a launcher click switches to the running window. Part C scripted with real processes all as expected; desktop tests by the user on GNOME 50 Wayland through a temporary "TestLog Editor (test)" menu entry (removed afterwards): second launch from the menu switches straight to the running window, no second window, no spinner. 242 passed.
- [x] (2026-12-24) Milestone 5: packaged build of the branch (built into a scratch folder so the installed app stayed untouched): a second launch exits with status 0 and the first is asked to come forward; `AGENTS.md` (file list, "Disk Changes", "Single Window", scripted-check notes) and `README.md` updated; final run 242 passed, scripted checks 25/25 and 10/10; retrospective written.
- [x] (2026-12-24) Milestone 6 (independent review): a fresh read-only review agent on a different model (Sonnet 5.6) reviewed the branch. Its findings were verified and, with the user's agreement, all six fixed. (1) The startup race (two simultaneous launches both ran) is fixed by a `QLockFile` taken before the window is built, `SingleInstance.acquire`, and queued activation requests. (2) `rename_item` stops when the save is declined. (3) With nothing unsaved, a changed note is reloaded instead of asking. (4) `open_testlog` takes the baseline from the same read as the editor, with the signature taken first; line-ending-only differences are no conflict. (5) The launcher name is trusted only when `GIO_LAUNCHED_DESKTOP_FILE_PID` is this process, `_user_name()` has a fallback, the socket is user-only, and the message is read robustly. (6) No disk checks while another window or a native file dialog is in front. New committed tests: `tests/test_disk_conflicts.py` (15 scenarios through `tests/_disk_conflict_driver.py`) and a rewritten `tests/test_single_instance.py` (4, with real processes). Each fix was checked by putting the bug back into a copy of the code: every one was caught. 260 passed; the packaged build starts one window in three simultaneous double launches.
- [ ] Remaining: commit and merge (the user's decision), rebuild and reinstall the daily packaged app from `main` after merging, and a check on Windows (named-pipe single instance, conflict dialogs).


## Surprises & Discoveries

- Observation (Milestone 6): starting to listen only after building the window left a gap of up to seconds (cold start) in which a second launch started a full second app; with simultaneous launches the later `listen()` even deleted the first one's live socket. Reproduced: two `python main.py` started together both kept running. A lock file taken first, owned by the process (`QLockFile` reclaims it when the owner died, also after `os._exit`), decides it; the socket only carries the message. Five simultaneous double launches afterwards: one window each time.
- Observation (Milestone 6): `extract_testlog_archive` reads `note.md` in text mode (`\r\n` becomes `\n`), while `read_testlog_raw_note_text` decodes bytes. Taking the baseline from the extract (fix 4) would have made every note with Windows line endings a false conflict; `note_disk_guard` now compares text with line endings normalised (unit test `test_line_endings_alone_are_not_a_change` and scenario `windows_line_endings_are_not_a_conflict`).
- Observation (Milestone 6): the committed scenario tests run `MainWindow` in a separate process and replace `main.QSettings` with a scratch `.ini` file, because `XDG_CONFIG_HOME` does not redirect settings on Windows (registry). The full test run went from about 1.5 s to about 16 s, mostly the process-based tests.
- Observation (Milestone 4, user's desktop: Ubuntu, GNOME Shell 50.1, Wayland, PySide6 6.11.1): a second launch from the app menu does get an `XDG_ACTIVATION_TOKEN`, and passing it to the first window works (log: "Another launch asked this window to come to the front (with activation token)"). But `raise_()` plus `activateWindow()` with the token put into the environment only made GNOME show a "TestLog Editor (test) is ready" notification. Qt's Wayland plugin (`plugins/wayland-shell-integration/libxdg-shell.so`) reads `XDG_ACTIVATION_TOKEN` only when it creates a window's surface, and its token setter (`QtWaylandClient::QWaylandShellSurface::setXdgActivationToken`) is private C++ that Python cannot call.
- Observation (Milestone 4): hiding the window and showing it again, so that Qt creates a new surface and reads the token, did bring the window forward ("works ok"), but broke the window in three ways. (1) Shown maximized straight away, the window took the screen size as its normal size. A scripted test on the desktop showed `showNormal()` returning to 1534x888 instead of 900x600, and resizing before showing fixed only the scripted case. (2) GNOME restores the size it first saw when a window is dragged out of maximized, so the user could not make it smaller. (3) Showing it normal first and maximizing 150 ms later left Qt's client-side title bar with greyed-out close/minimize buttons, and horizontal resizing still failed. The workaround was removed; see the `Decision Log`.
- Observation (Milestone 4): GNOME connects a window to its launcher by the Wayland app ID, which Qt takes from `QGuiApplication.setDesktopFileName`. The app never set it, so GNOME treated the launcher and the running window as different apps and started a new process on each launcher click. That process now exits at once, so GNOME showed a busy spinner for about 10 s and a "… is ready" notification. With `setDesktopFileName` set to the launcher's name (GNOME puts the launcher's path in `GIO_LAUNCHED_DESKTOP_FILE`; the fallback is `testlog-editor`, the installed launcher's name), GNOME switches to the running window itself, with no new process, no spinner and no notification. The single-instance check remains for other ways of starting the app (terminal, file manager, other desktops).
- Observation (Milestone 4): windows started with a scratch `XDG_CONFIG_HOME` and `XDG_DATA_HOME` draw their title bar with greyed-out ("disabled"-looking) buttons on GNOME Wayland, even the unchanged installed build from `main`. The variables also hide the user's desktop settings from Qt's client-side title bar. It is a test-setup effect, not a bug. It was found by elimination: four variants (main from source, this branch, this branch without the app ID, this branch without the activation check) all looked disabled, and the installed app looked normal until started with the same scratch folders.
- Observation (Milestone 4): with the app ID set, Qt prints "qt.qpa.services: Failed to register with host portal … Connection already associated with an application ID" at startup when run from source. It is harmless: the portal had already associated the connection with an ID.
- Observation (Milestone 2): the first version stored the baseline returned by `check_note_on_disk` even when the state was `CHANGED`. That baseline holds the other version's signature, so after "Decide later" the next save (closing the window, Ctrl+S) saw "unchanged" and overwrote the other version without asking: the very loss this plan prevents. The scripted check caught it ("Decide later: closing asks again and stays open" failed). `_write_testlog` now stores the refreshed baseline only when the state is `UNCHANGED`; the conflict handling sets it after its own write or reopen.
- Observation (Milestone 2): the scratch settings had no `language`, so the app followed `LANG=sv_…` and the dialogs came up in Swedish, which the script's English button names did not match. Scripts should set `language=en` (or look button texts up through `window._tr`, as the final check does).
- Observation (Milestone 1): pytest tries to collect any imported name starting with `Test` as a test class, so importing `TestlogArchiveError` into a test module gives a `PytestCollectionWarning`. The new test imports it as `ArchiveError`.
- Observation (while planning): every write of the open note goes through `MainWindow._write_testlog(path)`, called by `_try_write_testlog`, which is called by `save_file` and `save_file_as`. Autosave, Ctrl+S, switching notes (`_flush_pending_changes`), closing the window (`closeEvent` → `_flush_pending_changes`), and changing the open note's status or tags from the sidebar (`set_file_status` and `set_file_tags` edit the editor text and call `save_file` for the open note) all end there. So one check in `_write_testlog` covers every save of the open note.
- Observation (while planning): `read_testlog_note_text` in `testlog_archive.py` strips the front matter (the `---` block with `status:` and `tags:`) and returns `None` on any error. The disk check needs the exact stored text, including front matter, and must tell "file missing" from "file unreadable", so it needs its own reader.
- Observation (while planning): renaming the open note (`rename_item`, `os.rename`) and moving it (`_move_one`, `_archive_one`, `_restore_one`, all ending in `_update_tracked_paths`) change `self.current_file` but not the file's content. The check must therefore follow `self.current_file` and must not raise a conflict merely because the file's modification time changed. See the `Decision Log` for comparing text, not just time.


## Decision Log

- Decision: work in this order: the save-time check first, then the file watcher, then the single-window rule.
  Rationale: the save-time check alone prevents the data loss in every scenario (second window, sync, other programs). The watcher only makes it rarer to reach a conflict. The single-window rule removes the most likely cause, but it does not help with sync, and it is the part with platform uncertainty (window activation on Wayland).
  Date/Author: 2026-12-24 / Claude, following the user's choice of "data loss protection" as the next work.
- Decision: decide "changed elsewhere" by comparing the note's text, not by modification time alone. The cheap check is the file's modification time and size (its "signature"). Only when that differs does the app read the note text from the archive and compare it with the text it last read or wrote. Equal text with a new signature is not a conflict; the app just remembers the new signature.
  Rationale: sync tools, backup tools, renames across file systems and our own status/tag rewrites can change the time without changing the text. A conflict dialog for those would teach the user to click it away.
  Date/Author: 2026-12-24 / Claude.
- Decision: no button in the conflict dialogs throws text away. "Keep mine" saves the editor's text under the note's name and keeps the other version as a copy. "Use the other version" keeps the editor's text as a copy and opens the other version. "Decide later" saves nothing and pauses autosave for that note. There is deliberately no "Overwrite" button; keeping both and deleting the copy afterwards does the same thing safely.
  Rationale: the user uses the app daily, and losing text is the problem being solved. A dialog that appears mid-typing will sometimes be answered in a hurry, so every answer must be safe.
  Date/Author: 2026-12-24 / Claude.
- Decision: the copy goes next to the note and is named `<name> (changed elsewhere YYYY-MM-DD HH.MM).testlog`, with the words translated in Swedish (`(ändrad på annat håll …)`). If that name is taken, ` 2`, ` 3`, … is added before `.testlog`.
  Rationale: next to the note is where the user will look. The time tells the versions apart. Unlike the `Trash` and `Archive` folders, the app never looks the copy up by name, so translating it is safe. Periods in the time keep the name valid on Windows, which forbids `:`.
  Date/Author: 2026-12-24 / Claude.
- Decision: "one running app" is decided per settings file. The local-socket name is built from the user name and `QSettings().fileName()`. Two launches that share settings (the packaged app and `python main.py` from the repository, on the same account) are the same app. A launch with a scratch `XDG_CONFIG_HOME` (scripted checks) or a redirected `.ini` (Windows checks) is a different app and starts normally. `--new-instance` skips the rule for development.
  Rationale: two windows with the same settings also share the workspace, pins and recent files, which is the dangerous case. Scripted checks must not be blocked by, or bring forward, the user's daily window.
  Date/Author: 2026-12-24 / Claude.


- Decision: on GNOME Wayland, a second launch leaves the first window where it is and lets GNOME show its "… is ready" notification (clicking it brings the window forward). `bring_to_front` only calls `showNormal` (if minimized), `raise_`, `activateWindow` and `QApplication.alert`, and it logs whether an activation token came along. X11 and Windows bring the window forward directly.
  Rationale: the alternatives were calling Qt's private C++ token setter (fragile across Qt versions) or recreating the window's surface, which broke the title bar buttons and resizing in the user's test. A broken daily window is worse than a notification. The data-loss protection, never two windows, works the same either way.
  Date/Author: 2026-12-24 / Claude, after the user's desktop tests.


## Outcomes & Retrospective

(2026-12-24, after Milestone 5.) The open note can no longer be overwritten silently. Every save checks whether the note on disk still holds what the app last read or wrote. If not, the user chooses, and every choice keeps both versions. An unedited note reloads by itself when it changes elsewhere. Starting the app again no longer opens a second window: on GNOME a launcher click switches to the running window, and other launches hand over to it and exit.

What did not work as planned: bringing the window forward on GNOME Wayland when another process asks. Qt reads the activation token only when a window is first shown, and recreating the window to use it broke its title bar and resizing. Setting the app ID, so GNOME itself switches to the running window, solved the real need, launcher clicks, and is better than the planned approach.

Lessons. The scripted checks found the one real data-loss bug (storing the other version's signature during a conflict), which reading the diff had missed. Desktop behaviour needed the user's eyes, and test setups can mislead: the scratch `XDG_*` folders made every window's title bar look disabled, and only comparing against the unchanged installed app showed that the code was not the cause. Elimination with side-by-side variants found it in one round instead of several.


## Context and Orientation

TestLog Editor is a PySide6 (the Python bindings for the Qt toolkit) desktop Markdown editor. Almost all of the window lives in `main.py` in the class `MainWindow`. The app starts in the block `if __name__ == "__main__":` at the end of `main.py`. That block sets `Qt.ApplicationAttribute.AA_ShareOpenGLContexts`, creates the `QApplication`, sets the organization and application name ("TestLog Editor" for both, which is what `QSettings` uses), sets up logging, creates `MainWindow()`, shows it and runs the event loop.

A note is a `.testlog` file. It is a zip archive holding `note.md` (the Markdown text) and an `images/` folder. `testlog_archive.py` reads and writes it. `extract_testlog_archive(path)` unpacks a note into a fresh temporary "session" folder and returns `(session_dir, note_text)`; it raises `TestlogArchiveError` for a damaged file. `write_testlog_archive(path, note_content, images_dir)` writes atomically: it writes a hidden temporary file next to the note and renames it over the note, so the note is never half-written. A side effect is that the file on disk is a new file (a new inode on Linux) after every save. The text starts with a front-matter block (lines between `---`) holding `status:` and optionally `tags:`; `testlog_utils.py` reads and changes those.

The open note in `MainWindow`:

`self.current_file` is the open note's path, or `None` for an untitled note. `self.session_dir` and `self.images_dir` hold its unpacked images (set by `_new_session`). The editor is `self.editor` (class `Editor`, a `QTextEdit`). `self.editor.document().isModified()` (wrapped by `_editor_has_unsaved_changes`) tells whether there are unsaved changes.

`open_testlog(path, remember=True)` unpacks the note, puts its text in the editor (after `set_testlog_status`, which makes sure a status line exists), sets `current_file`, and clears the modified flag. `new_file()` starts an untitled note. `new_file_in_workspace()` creates a named note and saves it at once.

Saving: `self.autosave_timer` (2 s, restarted on each keystroke) calls `autosave()`, which calls `save_file()` when the note has a path and unsaved changes. `save_file()` calls `_try_write_testlog(current_file)`, or `save_file_as()` for an untitled note. `_try_write_testlog(path)` calls `_write_testlog(path)` and turns an exception into a logged error and a one-time warning dialog (`_report_save_failure`), returning `False`. `_write_testlog(path)` builds `note_content = set_testlog_status(self.editor.toPlainText(), self.current_status)`, calls `write_testlog_archive`, clears the modified flag, stops the autosave timer and refreshes the search index and the sidebar. `_flush_pending_changes()` saves before switching notes or closing. It returns `False` to cancel the switch or close, which `closeEvent` uses with `event.ignore()`.

Path changes of the open note: `rename_item` (around the line `self.current_file = new_path`) and `_update_tracked_paths(old_path, new_path)` (used after move, archive, restore and legacy-archive merges) update `self.current_file`; `_remove_tracked_paths` sets it to `None` when the open note is deleted.

Sidebar status and tags: `set_file_status(path, status)` and `set_file_tags(path, tags)` change the editor text and call `save_file()` when `path` is the open note. Otherwise they rewrite the closed note directly with `rewrite_testlog_status` or `rewrite_testlog_tags` from `testlog_archive.py`.

Translations: `translations.py` holds `TRANSLATIONS = {"sv": {"English text": "Swedish text", ...}}`, and `MainWindow._tr(text)` looks strings up there. Every new user-visible string needs a Swedish entry.

Line numbers drift; search for the names.

Terms used in this plan:

The "disk check" compares the open note on disk with what the app last read or wrote. Its "baseline" is that remembered state: the file's signature and the full stored note text. A "signature" is the pair (modification time in nanoseconds, size in bytes) from `os.stat`. A "conflict" means the note text on disk differs from the baseline text while the editor has unsaved changes. A "conflict copy" is the extra note the app writes so that both versions are kept.

`QFileSystemWatcher` is a Qt class that emits `fileChanged(path)` when a watched file changes. When a file is replaced by rename (as our atomic save does, and as most sync tools do), Linux drops the watch, so the path must be added again after each event.

`QLocalServer` and `QLocalSocket` (module `PySide6.QtNetwork`) are Qt's local inter-process channel: a named socket on Linux and a named pipe on Windows. They are used here so that a second launch can tell the first one to come to the front.

Testing conventions in this repo (from `AGENTS.md`): unit tests run with `python -m pytest` in the virtual environment. UI behaviour is checked with throwaway scripts that drive `MainWindow` with `QT_QPA_PLATFORM=offscreen`, with `XDG_CONFIG_HOME`, `XDG_DATA_HOME` and `TMPDIR` pointed at a scratch folder so the user's real settings and notes are untouched. In such scripts, replace `QMessageBox` calls with functions that return a chosen button, look tree indexes up again after the model changes, and run Python with `-u` and `timeout`.


## Plan of Work

### Milestone 1: the disk check, without Qt

This milestone adds the logic as plain Python with unit tests. Nothing in the app uses it yet.

In `testlog_archive.py`, add `read_testlog_raw_note_text(path)`. It returns the exact text of `note.md` (front matter included), or `None` if the archive has no `note.md`. It raises `FileNotFoundError` if the file does not exist and `TestlogArchiveError` if the file exists but cannot be read as a note archive (bad zip, bad UTF-8, other `OSError`).

Create `note_disk_guard.py` (no Qt imports) with:

`file_signature(path)`, which returns `(st.st_mtime_ns, st.st_size)` or `None` if the file does not exist.

A frozen dataclass `DiskBaseline(signature, note_text)`.

`baseline_after_write(path, note_text)`, which returns `DiskBaseline(file_signature(path), note_text)`. It is used after we write, so it needs no read.

`read_baseline(path)`, which returns `DiskBaseline(file_signature(path), read_testlog_raw_note_text(path))` and lets the reader's exceptions through.

An enum `DiskState` with `UNCHANGED`, `CHANGED`, `MISSING`, `UNREADABLE`.

`check_note_on_disk(path, baseline)`, which returns `(state, refreshed_baseline)`. With `baseline is None` it returns `UNCHANGED`, because no baseline means a note we have not read or written yet, such as a brand-new file. If the file is missing it returns `MISSING`. If the signature equals the baseline's, it returns `UNCHANGED` without reading. Otherwise it reads the text. A read error gives `UNREADABLE`, because a sync tool may be in the middle of writing. Text equal to the baseline gives `UNCHANGED` with a refreshed baseline (new signature, same text). Different text gives `CHANGED` with the disk's baseline.

`conflict_copy_path(path, label, when)`. With `path` `/w/Login tests.testlog`, `label` `"changed elsewhere"` and `when` a `datetime`, it returns `/w/Login tests (changed elsewhere 2026-12-24 09.15).testlog`. If that name exists, it returns the first free name with ` 2`, ` 3`, … added before `.testlog`.

Add `tests/test_note_disk_guard.py` using `tmp_path` and `write_testlog_archive`. It should cover: unchanged file; touched file with the same text (`os.utime` with a new time) giving `UNCHANGED` plus a new signature; rewritten text giving `CHANGED`; a deleted file giving `MISSING`; a file replaced by garbage bytes giving `UNREADABLE`; a `None` baseline giving `UNCHANGED`; `conflict_copy_path` with a free name and with taken names; and the raw reader keeping front matter, raising `FileNotFoundError`, and raising `TestlogArchiveError` on garbage.

Acceptance: `python -m pytest -q` passes, including the new tests.

### Milestone 2: check before every save of the open note

In `MainWindow.__init__`, next to the other per-note fields, add `self._disk_baseline = None` and `self._disk_conflict_pending = False`.

Set the baseline wherever the open note's disk state becomes known. In `open_testlog`, after a successful extract, set `self._disk_baseline = read_baseline(path)`, guarded with `try/except (OSError, TestlogArchiveError)` that sets it to `None` (the extract just succeeded, so this is only a race). In `_write_testlog`, after `write_testlog_archive`, set `self._disk_baseline = baseline_after_write(path, note_content)`. In `new_file` and `_new_session`, set it to `None` and clear `_disk_conflict_pending`. `new_file_in_workspace` and `save_file_as` write through `_write_testlog`, which sets it. Renames and moves keep the baseline. The signature survives `os.rename`, and if it does not (a move across file systems), the text comparison finds no change.

In `_write_testlog(path)`, before writing, run the check only when `path` is the open note: `self._is_open_file(path)`, `self._disk_baseline is not None`, and `force` false. `save_file_as` to a new path skips it, because the target is a different file and the existing "file exists" handling of the save dialog applies. Add a keyword `force=False` to `_write_testlog` and `_try_write_testlog` for the conflict handling below. If the state is `UNCHANGED`, store the refreshed baseline and write as today. Otherwise call `self._resolve_disk_conflict(state, path, note_content)`; it returns `True` when it has saved, so `_write_testlog` returns its result.

Add `MainWindow._resolve_disk_conflict(state, path, my_note_content)`, which shows a `QMessageBox` with the note's name.

For `CHANGED`, the title is "Note changed elsewhere". The text is "“{name}” was changed by another program or another TestLog Editor window, and you have changes that are not saved yet. Both versions will be kept." The buttons are "Keep mine" (default), "Use the other version" and "Decide later" (the Escape button). "Keep mine" copies the disk file to `conflict_copy_path(path, self._tr("changed elsewhere"), datetime.now())` with `shutil.copy2`, then writes the editor's text to `path` with `force=True`. "Use the other version" writes the editor's text to the copy path, using `write_testlog_archive(copy_path, my_note_content, self.images_dir)` directly, then reopens `path` with `open_testlog(path, remember=False)` and keeps the editor's scroll position through `self.editor._capture_view_state()` and `_restore_view_state`. Both show a status bar message "Saved. The other version is kept as {copy}." or "Opened the other version. Your text is kept as {copy}." and refresh the tree. "Decide later" sets `self._disk_conflict_pending = True`, shows a status bar message without timeout, "Not saved: {name} changed elsewhere. Press Ctrl+S to choose.", and returns `False`.

For `MISSING`, the title is "Note missing". The text is "“{name}” was moved or deleted by another program. Your text is still in the editor." The buttons are "Save it here again" (default, writes with `force=True`) and "Decide later" (Escape, as above).

For `UNREADABLE`, show no dialog. Return `False`, keep the modified flag so autosave tries again on the next keystroke, and show "Not saved yet: {name} is being changed by another program." in the status bar. If it is still unreadable on an explicit Ctrl+S, offer the `MISSING` dialog's "Save it here again" with this text instead.

In `autosave()`, return early while `self._disk_conflict_pending` is true, so autosave never shows the dialog twice. An explicit `save_file()` (Ctrl+S), `_flush_pending_changes` (switching notes) and `closeEvent` still go through `_write_testlog` and show the dialog again. There, "Decide later" returns `False`, which cancels the switch or the close exactly as a failed save does today. Clear `_disk_conflict_pending` whenever a write succeeds or another note is opened.

Add the Swedish strings to `translations.py`: "Note changed elsewhere": "Anteckningen ändrades på annat håll"; "Keep mine": "Behåll min"; "Use the other version": "Använd den andra versionen"; "Decide later": "Bestäm senare"; "changed elsewhere": "ändrad på annat håll"; "Note missing": "Anteckningen saknas"; "Save it here again": "Spara den här igen"; plus the longer texts and status messages, translated in the same plain style as the existing entries.

Acceptance is the scripted check in `Validation and Acceptance`, part A.

### Milestone 3: watch the open note and reload it when it is safe

In `MainWindow.__init__`, create `self.note_watcher = QFileSystemWatcher(self)` and connect `fileChanged` to a single-shot `QTimer` (`self.note_watch_timer`, 400 ms). Rapid events from a sync tool writing in pieces then cause one check. Add `_watch_open_note()`: remove all watched files and add `self.current_file` if it exists. Call it at the end of `open_testlog`, `_write_testlog`, `rename_item` and `_update_tracked_paths` (when the open note moved), and from `_remove_tracked_paths` and `new_file` (which leave no file to watch).

Add `_check_open_note_on_disk()`, run by the timer and also from `changeEvent` when the window becomes active (`QEvent.Type.ActivationChange` with `self.isActiveWindow()`). The activation check is a cheap `stat` that covers network drives, where the watcher may miss events. It always re-adds the watch first. It does nothing without an open note, while a dialog is open (`QApplication.activeModalWidget()`), or while `_disk_conflict_pending` is set. It runs `check_note_on_disk`.

`UNCHANGED` stores the refreshed baseline. `CHANGED` without unsaved changes reloads: capture the view state, `open_testlog(path, remember=False)`, restore the view state, and show "Reloaded {name}: it was changed elsewhere." for 4 s. `CHANGED` with unsaved changes calls `_resolve_disk_conflict` at once, rather than waiting for autosave, so the user learns about it while the context is fresh. `MISSING` without unsaved changes shows "{name} was moved or deleted by another program." and leaves the editor as is. Saving is the moment to decide, and the user may be in the middle of a sync. `UNREADABLE` restarts the timer once (1 s) to try again.

Our own atomic save triggers `fileChanged` too. That is harmless: `_write_testlog` stores a baseline with the new signature before the timer fires, so the check sees `UNCHANGED` without reading.

Acceptance is the scripted check in `Validation and Acceptance`, part B.

### Milestone 4: one running app (starts with a prototype)

Prototype first (scratch script, not committed). It checks what a second process can do to bring the first window forward on this machine's desktop session (Wayland) and on X11 (`QT_QPA_PLATFORM=xcb`). Process A creates a `QLocalServer`, shows a small window, and on a message calls `showNormal()`, `raise_()` and `activateWindow()`. Process B, started while A's window is behind another window, connects, sends the message and exits. Then repeat with B forwarding its `XDG_ACTIVATION_TOKEN` environment variable (set by Wayland launchers for the newly started app) and A setting it in its own environment before `activateWindow()`, and record whether that brings A's window forward. This needs the user's desktop and shows small test windows for a moment; ask the user before running it. Record the results in `Surprises & Discoveries`. If no variant brings the window forward on Wayland, call `QApplication.alert(window)` so the window asks for attention (taskbar highlight), and record that this is the best Wayland allows.

Then create `single_instance.py` with:

`instance_key(user, settings_file_name)`, which returns `"testlog-editor-" + sha256(f"{user}\n{settings_file_name}").hexdigest()[:16]`. It is pure and unit-tested.

A class `SingleInstance(QObject)` with a signal `activation_requested = Signal(str)` (the activation token, possibly empty) and these methods. `notify_running_instance(token="")` connects a `QLocalSocket` to the key with a 500 ms timeout. If that succeeds it writes `b"activate\n" + token`, flushes, waits for the bytes to be written and returns `True`; otherwise it returns `False`. `listen()` starts a `QLocalServer` on the key. If `listen` fails with `QAbstractSocket.SocketError.AddressInUseError`, which happens on Linux when a crashed app left its socket file behind, it calls `QLocalServer.removeServer(key)` and tries once more. It emits `activation_requested` for each message received.

In `main.py`'s `__main__`, after the `QApplication` and its names are set, and before logging and the window: unless `"--new-instance"` is in `sys.argv`, build the key from `getpass.getuser()` and `QSettings("TestLog Editor", "TestLog Editor").fileName()`. If `notify_running_instance(os.environ.get("XDG_ACTIVATION_TOKEN", ""))` returns `True`, exit with status 0 before creating any window. Otherwise call `listen()` after creating `MainWindow` and connect `activation_requested` to a new `MainWindow.bring_to_front(token)`, which does what the prototype showed works. If listening fails for another reason, log a warning and continue: one window is still better than none.

Add unit tests for `instance_key` in `tests/test_single_instance.py`: different settings files give different keys, and the same inputs give the same key. Add one Qt test that runs two `SingleInstance` objects with a unique key under `QT_QPA_PLATFORM=offscreen` and checks that the second's `notify_running_instance` returns `True` and the first emits `activation_requested`.

Acceptance is in `Validation and Acceptance`, part C.

### Milestone 5: packaging, documentation, user check

Run `SKIP_PIP_INSTALL=1 ./build.sh` on this branch. Start the packaged app twice with scratch settings (offscreen): the second process must exit within a second with status 0. `PySide6.QtNetwork` is not in `EXCLUDED_QT_MODULES` in `testlog.spec`, so PyInstaller should include it; if it does not, add it to `hiddenimports`.

Add to `AGENTS.md` a "Disk Changes" section: the baseline, the check in `_write_testlog`, the no-data-loss rule for the dialogs, the watcher re-adding paths, and the fact that code changing the open note's file must go through `_write_testlog` or update `_disk_baseline`. Also add a line to "Scripted UI Checks": a scripted `python main.py` with the user's real settings now only brings the user's window forward, so use scratch settings or `--new-instance`. In `README.md` add a highlight: changes made elsewhere are never overwritten; both versions are kept.

Then ask the user to check on the desktop: open a note in the daily app, edit the same note in a second window started with `python main.py --new-instance`, and see the dialog; start the app from the launcher while it runs and see the window come forward. The daily app is the packaged build (`dist/TestLog Editor`, started by `~/.local/share/applications/testlog-editor.desktop`). Rebuild it from `main` only after the branch is merged.


## Concrete Steps

All commands run from the repository root, `/home/daniel/workspace/testlog-editor`, on the branch `feature/data-loss-protection`, with the virtual environment active:

    git switch feature/data-loss-protection
    source .venv/bin/activate
    python -m pytest -q

The expected result before this work is `228 passed`. After Milestone 1 it is 228 plus the new disk-guard tests; after Milestone 4 it adds the single-instance tests.

Scratch setup for scripted checks (never inside the repository, never the user's real settings):

    S=$(mktemp -d)
    mkdir -p "$S/cfg/TestLog Editor" "$S/data" "$S/tmp" "$S/ws"
    printf '[General]\nlast_workspace=%s\nview_mode=single\n' "$S/ws" > "$S/cfg/TestLog Editor/TestLog Editor.conf"
    S=$S XDG_CONFIG_HOME=$S/cfg XDG_DATA_HOME=$S/data TMPDIR=$S/tmp QT_QPA_PLATFORM=offscreen timeout 120 python -u $S/check.py

Create the test note in the script with `write_testlog_archive(path, "---\nstatus: doing\n---\n# Login tests\n\nfirst line\n", "/nonexistent")`. Simulate "another program" by calling `write_testlog_archive` on the same path from the script. Simulate "another window" by creating a second `MainWindow` in the same script and typing and saving in it.


## Validation and Acceptance

Unit tests: `python -m pytest -q` passes, with the new tests in `tests/test_note_disk_guard.py` and `tests/test_single_instance.py`.

Part A, save-time check (Milestone 2), scripted:

Open the note, type "mine" and, before autosave, rewrite the file with text containing "theirs". Replace `QMessageBox.exec` (through a `main.QMessageBox` subclass, as `AGENTS.md` describes for menus) so it picks "Keep mine". Call `window.autosave()`. Expect the note on disk to contain "mine", and exactly one `* (changed elsewhere *).testlog` next to it containing "theirs".

Repeat with "Use the other version": the editor shows "theirs", the note on disk contains "theirs", and the copy contains "mine".

Repeat with "Decide later": nothing is written, the editor still contains "mine" and is still modified, and a second `autosave()` shows no dialog (count dialog calls) and writes nothing. `window.close()` shows the dialog again, and "Decide later" keeps the window open (`window.isVisible()` stays true).

Delete the file while there are unsaved changes, then autosave and pick "Save it here again": the file exists again with the editor's text.

No false conflicts: change the open note's status from the sidebar (`set_file_status(path, "done")`), rename the open note (`rename_item` with `QInputDialog.getText` replaced), move it to another folder, and `os.utime` it to a new time without changing the text. Then type and autosave. No dialog appears, and the file holds the typed text.

Two windows: create two `MainWindow`s on the same note, type in both, autosave the first, then autosave the second. The second shows "Note changed elsewhere".

Part B, watcher (Milestone 3), scripted: open the note with no unsaved changes, rewrite it from the script, and process events for 1 s. The editor shows the new text without a dialog, and the status bar says it was reloaded. Then type something and rewrite the file again: within 1 s the conflict dialog appears without any autosave. Our own saves cause no reload; count `open_testlog` calls during five autosaves and expect zero.

Part C, one running app (Milestone 4). Scripted, with scratch settings: start `python main.py` offscreen in the background, wait 3 s, then start it again. The second process exits with status 0 within 2 s, and the first logs or prints that it was asked to come forward. `python main.py --new-instance` with the same settings starts a second window (it keeps running until killed). A run with a different `XDG_CONFIG_HOME` starts normally. On the user's desktop: with the daily app open behind another window, starting TestLog Editor from the launcher brings the window forward, or on Wayland at least highlights it, as recorded in Milestone 4. No second window appears.


## Idempotence and Recovery

All work happens on the branch `feature/data-loss-protection`; `main` is untouched until the user merges. Scripted checks create their notes in a scratch folder and can be rerun any number of times. Conflict copies are ordinary notes; deleting them is safe. If the single-window rule ever blocks starting the app, for example because a stale socket cannot be removed, `--new-instance` starts it anyway, and the bug goes in `Surprises & Discoveries`. On Linux the stale socket is a file in the system temp folder named after the key, and deleting it is safe while no TestLog Editor is running.


## Artifacts and Notes

Milestone 2 scripted check (offscreen, scratch settings, one note `Login tests.testlog`; "theirs" written with `write_testlog_archive` from the script, or by a second `MainWindow`), all PASS in `language=en` and `language=sv`:

    Keep mine: one dialog [('Note changed elsewhere', ['Keep mine', 'Decide later', 'Use the other version'])]
    Keep mine: note on disk has my text; copy holds the other text ['Login tests (changed elsewhere 2026-12-24 08.00).testlog']
    Keep mine: editor saved; later autosaves work without a dialog
    Use other: editor shows the other version; note on disk has the other text; copy holds my text; same note open, nothing unsaved
    Decide later: nothing written; my text still in editor, unsaved; autosave pauses without asking again
    Decide later: status bar says so ('Not saved: Login tests.testlog changed elsewhere. Press Ctrl+S to choose.')
    Decide later: closing asks again and stays open; Ctrl+S after Decide later asks and saves both; conflict cleared after choosing
    Missing: saved here again
    Unreadable: no dialog, still unsaved ('Not saved yet: Login tests.testlog is being changed by another program.')
    Unreadable then restored with the same text: saves without a dialog
    rename and move followed: .../ws/Sub/Renamed.testlog; no dialog after status change, rename, move and touch; all edits saved
    two windows: first save goes through; second window asks; both texts kept

Milestone 3 scripted check (same setup; autosave interval set to 10 minutes so only the watcher acts), all PASS:

    watch: unchanged editor reloads the other version without a dialog
    watch: status bar says reloaded ('Reloaded Login tests.testlog: it was changed elsewhere.')
    watch: cursor kept, nothing unsaved
    watch: five own saves cause no reload (0) and no dialog
    watch: unsaved changes ask at once; Keep mine from the watcher keeps both
    watch: follows rename and move (Sub/Renamed.testlog)
    watch: activating the window catches a missed change (active=True)
    watch: half-written then complete file reloads
    watch: deleted note keeps editor text and says so

In Swedish the dialog reads 'Anteckningen ändrades på annat håll' with ['Behåll min', 'Bestäm senare', 'Använd den andra versionen'] and the copy is named 'Login tests (ändrad på annat håll 2026-12-24 08.00).testlog'.


## Interfaces and Dependencies

No new third-party dependencies. `PySide6.QtNetwork` (part of PySide6, already installed and not excluded by `testlog.spec`) provides `QLocalServer` and `QLocalSocket`. `QFileSystemWatcher` is in `PySide6.QtCore`.

In `testlog_archive.py`:

    def read_testlog_raw_note_text(path) -> str | None   # raises FileNotFoundError, TestlogArchiveError

New module `note_disk_guard.py` (no Qt):

    def file_signature(path) -> tuple[int, int] | None
    @dataclass(frozen=True)
    class DiskBaseline:
        signature: tuple[int, int] | None
        note_text: str | None
    def baseline_after_write(path, note_text) -> DiskBaseline
    def read_baseline(path) -> DiskBaseline
    class DiskState(Enum): UNCHANGED, CHANGED, MISSING, UNREADABLE
    def check_note_on_disk(path, baseline: DiskBaseline | None) -> tuple[DiskState, DiskBaseline | None]
    def conflict_copy_path(path, label: str, when: datetime) -> str

New module `single_instance.py`:

    def instance_key(user: str, settings_file_name: str) -> str
    class SingleInstance(QObject):
        activation_requested = Signal(str)
        def __init__(self, key: str, parent=None)
        def notify_running_instance(self, token: str = "") -> bool
        def listen(self) -> bool

New or changed in `main.MainWindow`:

    self._disk_baseline: DiskBaseline | None
    self._disk_conflict_pending: bool
    self.note_watcher: QFileSystemWatcher
    self.note_watch_timer: QTimer
    def _write_testlog(self, path, *, force=False) -> bool
    def _try_write_testlog(self, path, *, force=False) -> bool
    def _resolve_disk_conflict(self, state, path, my_note_content) -> bool
    def _watch_open_note(self) -> None
    def _check_open_note_on_disk(self) -> None
    def bring_to_front(self, token: str = "") -> None

New tests: `tests/test_note_disk_guard.py`, `tests/test_single_instance.py`.


Revision note (2026-12-24): Milestones 1–5 carried out. Changes from the original plan: activation on Wayland ended as "GNOME switches via the app ID" (`setDesktopFileName`) instead of passing the activation token (see `Surprises & Discoveries` and `Decision Log`); "Use the other version" and the watcher's reload share `_reload_open_note`; the baseline is stored only for `UNCHANGED` (data-loss bug found by the scripted check).
