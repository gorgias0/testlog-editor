# Keep earlier versions of each note and let the user look back and restore them

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document must be maintained in accordance with `tests/PLANS.md`, the ExecPlan rules for this repository. The file lives in the `tests/` folder even though `AGENTS.md` calls it simply `PLANS.md`.


## Purpose / Big Picture

TestLog Editor autosaves the open note two seconds after the last keystroke, and each save replaces the previous content. There is no undo once the note is closed. A paragraph deleted by mistake, a block pasted over the wrong text, or a test session's notes tidied away too eagerly is gone for good, unless a backup tool happened to catch it. The user writes in the app every day, so this is a real risk. The previous plan (`docs/plans/data-loss-protection.md`) made sure that *other* programs cannot overwrite the user's text. This plan protects the user from their own edits.

After this change, each note keeps its own earlier versions inside its `.testlog` file. While the user edits, the app quietly keeps the text as it was before the edits started, then at most one version every ten minutes of editing, and also right away before a save that removes a lot of text at once (such as pasting over a section by mistake). Saves that only change the status or tags keep no version. The version from before the edits started is pinned for as long as the note stays open: it is never dropped until the user switches to another note or closes the app. The versions in between rotate: at most ten versions are kept in all, and when there is no room the oldest unpinned one is dropped. "Version History…" (in the File menu and in the note's right-click menu in the sidebar) opens a window that lists the versions by date and time. Selecting one shows its text, with the lines that differ from the current text highlighted. "Restore This Version" puts that text back into the editor. Restoring is itself undoable with Ctrl+Z, and the text it replaces is kept as a version first, so restoring never loses anything. "Compare in Diff" opens the version and the current text side by side in the existing Diff window.

How to see it working: open a note and type a line, wait for "Autosaved", close the note and open it again, then delete the line and wait for "Autosaved". Open File → Version History…. The list shows "Current" and one older version from a moment ago. Select it: the deleted line is highlighted. Click "Restore This Version": the line is back in the editor, and the list now also holds the version without the line.


## Progress

- [x] (2026-12-24) Plan written after reading the save, open, reload, conflict and status/tags paths in `main.py`, `testlog_archive.py`, `diff_utils.py`, `diff_window.py` and `tests/_disk_conflict_driver.py`.
- [x] (2026-12-24) Milestone 1: `note_history.py` (`stamp_for`, `parse_stamp`, `read_versions_from_dir`/`_archive`, `history_file_names`, `same_body`, `is_big_removal`, `should_record`, `add_version`, `versions_to_keep`, `prune_dir`, `referenced_images`); `write_testlog_archive(..., history_dir=None)` packs `history/` and the images only versions link to; 28 tests in `tests/test_note_history.py`; 288 passed.
- [x] (2026-12-24) Milestone 2: `MainWindow.history_dir` (set in `_new_session`), `_session_start_stamp` and `_force_history_record` (set in `__init__`), `_history_now`, `_end_history_session` (called by `open_testlog` for a different note, `new_file`, `new_file_in_workspace`), `_record_history_version` (called by `_write_testlog` before the write, undone if the write fails); `write_testlog_archive(..., history_dir=self.history_dir)` for the note and for the "Use the other version" copy. 15 scenarios in `tests/_history_driver.py` / `tests/test_note_history_window.py`, all passing; nine bugs put back one at a time into a copy of the code were each caught. 303 passed.
- [x] (2026-12-24) Milestone 3: `history_window.py` (`VersionHistoryWindow`, `version_label`, `short_time`), File → Version History… and the note's right-click entry, `show_version_history`, `_refresh_history_window` (after opening a note, a new note, and each save of the open note), `_restore_version` (one undoable edit, forced version, saved at once), `_compare_version`; theme, font and language follow the main window; 16 Swedish strings. 7 more scenarios (22 in the history driver); four bugs put back were each caught. Screenshots in light, dark and Swedish sent to the user. 310 passed.
- [x] (2026-12-24) Milestone 4: `AGENTS.md` (file list, "Version History" section) and `README.md` updated; the branch's packaged build (1.0.124, built in a scratch folder so the installed app stayed untouched) contains `note_history` and `history_window` and starts cleanly offscreen with scratch settings; retrospective written.
- [x] (2026-12-24) Independent review by a different model (Sonnet): nothing that loses the note's text or images; seven findings, of which the user agreed to fix 1–5 and document 6. Fixed: (1) a failed save after pruning lost the oldest version, now put back by `_undo_history_record` (`prune_dir` returns what it deleted); (2) an error while keeping a version blocked the save, now logged and the note saved anyway; (3) `is_big_removal` used a quadratic line diff (1.5 s at 10,000 repetitive lines, on every autosave), now a linear multiset count; (4) restoring did not save text typed since the last autosave first; (5) a version stamped in the future (wrong clock) blocked recording and broke the order, now treated as old enough and new versions are always stamped after the newest. (6) documented in `AGENTS.md`: a reload of a note replaced elsewhere takes the new file's history. 3 scenarios and 4 unit tests added; each fix put back into a copy of the code was caught.
- [ ] Remaining: merging into `main` and reinstalling the daily app (the user's decision), and a first real save with the installed build to confirm `history/` entries appear (`python -c` command in `Concrete Steps`).


## Surprises & Discoveries

- Observation (while planning): `extract_testlog_archive` in `testlog_archive.py` unpacks *every* entry of the `.testlog` zip into the note's temporary session folder, but `write_testlog_archive` packs back only `note.md` and the images the note still links to. Any other entry is silently dropped on the next save. Two consequences shape this plan. First, history entries placed in the zip will be unpacked into the session folder for free (into `<session>/history/`), so the editor only needs to pack them back. Second, an *older* build of the app (for example an un-updated copy on another computer that opens the same synced workspace) will drop the whole history the first time it saves the note. The note itself stays intact; only its history is lost. This is recorded in `AGENTS.md` and `README.md` in Milestone 4.
  Evidence: `write_testlog_archive` writes `zf.writestr(NOTE_ENTRY, note_content)` and then only `images/<name>` for names in `collect_referenced_image_filenames(note_content)`.
- Observation (while planning): `rewrite_testlog_note` (used by the sidebar's Status and Tags actions on notes that are *not* open) already copies every other zip entry unchanged, so it keeps the history without any change. `shutil.copy2`, used by the "Keep mine" conflict answer to make the copy, also keeps it.
- Observation (while planning): when `_write_testlog` is about to write the open note and the disk check (`check_note_on_disk`) says `UNCHANGED`, `self._disk_baseline.note_text` is exactly the text that is on disk right now. That is the text about to be replaced, so recording a version needs no extra read of the file.


## Decision Log

- Decision: store the versions inside the note's own `.testlog` file, as zip entries `history/<UTC time>.md`, each holding the full `note.md` text of that version (front matter included, so the status at that time is kept).
  Rationale: the history then follows the note everywhere the note goes without extra code: rename, Move To…, Archive, Trash and Restore, conflict copies, sync tools and backups, and copying the file to someone else. A separate history folder or a store in the app's data folder would need its own bookkeeping for every one of those paths, and would break the day the user renames a note in a file manager. The cost is a larger file. Note text compresses well (zip deflate), and at most ten versions are kept, so a 20 KB note grows by roughly 50 KB at most.
  Date/Author: 2026-12-24 / Claude.
- Decision: a version is the text *being replaced* by a save, and it is recorded only (a) on the first save after the note was opened, or (b) when the newest kept version is at least ten minutes old. Restoring a version always records one (see below).
  Rationale: autosave writes every couple of seconds while typing; one version per autosave would bury the useful states in noise and grow the file quickly. Recording the text being replaced means the list always holds states that really existed on disk, and rule (a) guarantees "the note as it was before today's edits" is always there, which is the state the user most often wants back.
  Date/Author: 2026-12-24 / Claude.
- Decision: keep at most ten versions of each note (`MAX_VERSIONS = 10`), and pin the session's start version. The "session" is the time a note stays open in the window: it starts when the note is opened and ends when the user switches to another note, starts a new one, or closes the app. The version recorded on the session's first save (the note as it was before the session's edits) is pinned: while the session lasts, pruning never deletes it. The other versions rotate: when a new version is recorded and there are more than ten, the oldest *unpinned* versions are deleted until ten remain. When the session ends, the pin ends with it, and that version becomes an ordinary one that rotates out in its turn. Nothing else ever deletes history.
  Rationale: the user said about ten versions back is enough. A plain count is easy to explain and to predict, and it keeps files small. The first draft of this plan thinned by age instead (all of the last day, one per day for a month, one per week beyond, up to 300); the user chose the simpler rule. Because pruning only happens when a version is recorded, a note nobody edits keeps its ten versions as they are. A plain count alone had one weakness, which the user pointed out: in a long session (more than about an hour and a half at one version per ten minutes) the in-between versions would push out the most useful one, the note as it was before the session started. Pinning that version for the whole session fixes it; the other nine slots rotate. The pin lives only in the window's memory (`MainWindow._session_start_stamp`), not in the file, because it only has to last while the note is open; a crash simply ends the pin early, and the version is still there as an ordinary one.
  Date/Author: 2026-12-24 / the user, recorded by Claude.
- Decision: the history window works on the open note only. Choosing "Version History…" on another note in the sidebar first opens that note (through the normal path that saves pending changes), then shows its history.
  Rationale: restoring means putting text into the editor, where it is saved, guarded against changes elsewhere and undoable. A second path that rewrites closed notes would need its own conflict handling for no real gain.
  Date/Author: 2026-12-24 / Claude.
- Decision: "Restore This Version" replaces the editor text through a single text-cursor edit (select all, insert text) so one Ctrl+Z undoes it, and sets a flag so the next save records the replaced text as a version regardless of the ten-minute rule.
  Rationale: the user must always be able to go back from a restore, both right away (Ctrl+Z) and later (the history list).
  Date/Author: 2026-12-24 / Claude.
- Decision: images referenced only by kept versions stay in the zip's `images/` folder. When pruning drops the last version that links to an image (and the current text does not link to it either), the image is dropped on that save.
  Rationale: a restored version must show its screenshots. Today removing an image link drops the image at the next save; with this change it is dropped once no kept version needs it.
  Date/Author: 2026-12-24 / Claude.
- Decision: no history is recorded by forced writes after a conflict ("Keep mine", "Save it here again"), by "Save As…" to a new name, or for a brand-new note.
  Rationale: in the conflict cases the other version is already kept as a separate copy, and in the others there is no earlier text on disk.
  Date/Author: 2026-12-24 / Claude.
- Decision: a save that changes only the front matter (status or tags) records no version, and two versions are "the same" when their text below the front matter is the same (line endings normalised). The session's start version is recorded by the session's first save that changes the note text, not by its first save of any kind.
  Rationale: changing the status of the open note saves it. Without this rule a few status clicks would fill the ten slots with versions that differ only in the header and push out real text. Status and tags are easy to set again by hand; text is not.
  Date/Author: 2026-12-24 / the user, on Claude's suggestion.
- Decision: the session (and its pin) survives reopening the same note: `_reload_open_note` (used when an unedited note changed elsewhere and by "Use the other version") keeps `_session_start_stamp`. Only opening a different note, a new note, or closing the app ends the session. If the reloaded file no longer contains the pinned version (another computer saved the note with a different history), the pin is cleared, so the next save that changes the text records a new start version.
  Rationale: a reload is not the user leaving the note; losing the pin there would drop the "before this session" version in exactly the situation where the note is being changed from two places.
  Date/Author: 2026-12-24 / the user, on Claude's suggestion.
- Decision: a save that removes a lot of text at once records the text it replaces right away, regardless of the ten-minute rule. "A lot" means at least 20 lines, or at least a third of the note's characters (and at least 200 characters), removed or replaced, measured on the text below the front matter with `difflib.SequenceMatcher` over lines.
  Rationale: between two ten-minute versions the user could still lose up to ten minutes of work by selecting a section and pasting over it, then typing on. A large removal in one save is the signature of that mistake. The thresholds keep ordinary editing (a few lines rewritten) from triggering it; the 200-character floor keeps tiny notes from triggering it on every edit.
  Date/Author: 2026-12-24 / the user, on Claude's suggestion.


- Decision (Milestone 3): the pinned row is shown in bold with the suffix "· before this session" and a tooltip, not with a pin icon. The window summary counts both directions: lines of the version that are changed or removed now (highlighted) and lines added since (only in the current text, so not shown).
  Rationale: the icons in `icons.py` are note and folder icons with a pin, which would read as "a pinned note" in a list of times; bold text is clearer. The first summary counted only the version's side and said "0 lines differ" for a version the current text had only added to, which was found in the screenshots.
  Date/Author: 2026-12-24 / Claude.


- Decision (review): `is_big_removal` counts removed lines as a multiset difference (lines of the old body the new body no longer has) instead of a line diff.
  Rationale: the diff was quadratic on notes with many repeated lines (pasted logs) and runs on every autosave; the multiset count is linear and gives the same answer for the case that matters (a section replaced or deleted). It ignores lines that were only moved, which is right for this purpose.
  Date/Author: 2026-12-24 / Claude, after the independent review, with the user's agreement.
- Decision (review): a new version is always stamped after the newest kept one, so two versions in the same second get consecutive seconds rather than a "-2" suffix (the suffix code stays as a fallback).
  Rationale: the order of versions, and therefore pruning and the ten-minute rule, follow the stamps; a stamp from a wrong clock must not put a newer version behind an older one.
  Date/Author: 2026-12-24 / Claude.


## Outcomes & Retrospective

(2026-12-24, after Milestone 4.) Each note now keeps up to ten earlier versions inside its own file. The note as it was before the current session's edits is pinned until the user leaves the note, the versions in between rotate, saves that only change status or tags keep nothing, and a big removal keeps a version at once. The Version History window shows the versions with the differences highlighted, restores one as a single undoable edit, and compares one in the Diff window. 310 tests pass, including 28 unit tests and 22 window scenarios for this feature, and each of the 13 bugs put back into a copy of the code was caught by at least one test.

What changed along the way: the user simplified the thinning (ten versions instead of age-based tiers), then asked for the pinned "before" version; reviewing the plan added three rules (no versions for status/tag saves, the pin surviving a reload, big removals). The screenshots found one real problem the tests did not: the summary said "0 lines differ" when lines had only been added since a version.

Lessons: the plan's decision to store versions inside the zip paid off at once. Rename, move, archive, trash, the closed-note status rewrite and the "Keep mine" copy all kept history without any code, and the scenarios proved it. Screenshots are worth taking even when every test passes: they are the only check on what the window says.


## Context and Orientation

TestLog Editor is a desktop Markdown editor written in Python with PySide6 (the Qt GUI toolkit for Python). Almost all of the window's code is in `main.py`, class `MainWindow`. Notes are `.testlog` files. A `.testlog` file is a zip archive (a compressed folder in a single file) that holds `note.md`, the Markdown text, and an `images/` folder with pasted screenshots. `note.md` starts with a "front matter" block between two `---` lines that holds `status:` and optionally `tags:`; helpers for it are in `testlog_utils.py`.

Reading and writing the zip lives in `testlog_archive.py`. `extract_testlog_archive(path)` unpacks the whole zip into a fresh temporary "session folder" (`tempfile.mkdtemp(prefix="testlog_")`) and returns `(session_dir, note_text)`. `write_testlog_archive(path, note_content, images_dir)` writes a new zip with `note.md` and the referenced images and swaps it in atomically (it writes a hidden temporary file next to the note and renames it over the note, so a crash never leaves half a file). `rewrite_testlog_note(path, update_fn)` rewrites `note.md` of a note that is not open and copies every other entry unchanged.

In `main.py`, `MainWindow._new_session(session_dir)` sets `self.session_dir` and `self.images_dir` (`<session>/images`) and deletes the previous session folder. `open_testlog(path)` extracts the note, fills the editor (`self.editor`, a `QTextEdit` subclass named `Editor`), and records the "disk baseline" (`self._disk_baseline`, a `note_disk_guard.DiskBaseline` holding the file's modification time and size plus the note text as stored). Every save of the open note goes through `_write_testlog(path, *, force=False)`: autosave, Ctrl+S, switching notes, closing the window, and status or tag changes from the sidebar on the open note. Before writing, `_write_testlog` calls `check_note_on_disk(path, self._disk_baseline)`. If the file changed elsewhere it asks the user (`_resolve_disk_conflict`) instead of writing. `force=True` skips the check and is used only by that conflict handling. `_reload_open_note()` opens the current note again, keeping the cursor and scroll position.

The Diff window is `diff_window.py`, class `DiffWindow`, opened by `MainWindow.open_diff_window()`; `self.diff_window.set_pane_text("a" or "b", text)` fills one side. `diff_utils.compute_line_diff_states(lines_a, lines_b)` returns, for each line of each side, `"equal"`, `"replace"`, `"delete"` or `"insert"`. User-visible strings go through `self._tr("English text")`; Swedish translations are in `translations.py` in the `"sv"` dictionary. Colours come from `MainWindow._theme_palette()`; secondary windows style themselves in an `apply_theme(palette)` method that `_apply_theme()` calls when the theme changes (see `DiffWindow.apply_theme`).

Tests run with `python -m pytest` from the repository root inside the virtual environment `.venv`. Qt-free logic gets plain unit tests. Window behaviour is checked by `tests/test_disk_conflicts.py`, which runs `tests/_disk_conflict_driver.py` in a separate process with a scratch folder (settings are redirected by replacing `main.QSettings` with a subclass that uses a scratch `.ini` file; message boxes are replaced by a scripted subclass that clicks a button by its text). The driver prints one JSON line per scenario, and the test file lists the expected scenario names in `SCENARIOS`. This plan adds a second driver of the same kind for history rather than growing the conflict driver further.

Terms used in this plan: a "version" is one earlier text of a note, kept as a zip entry `history/<stamp>.md`. A "stamp" is the UTC time the version was replaced, written as `YYYYMMDDTHHMMSSZ` (for example `20261224T091500Z`), which sorts by time as plain text and is valid in file names on every platform. "Pruning" means deleting the oldest versions beyond ten when a new one is added. A "session" is the time a note stays open in the window, from opening it until switching to another note, starting a new one, or closing the app. The session's "start version" is the note as it was before the session's first save; it is "pinned", meaning pruning skips it while the session lasts.


## Plan of Work

### Milestone 1: the history rules and the archive format, without any window code

At the end of this milestone the repository has a Qt-free module `note_history.py` and `testlog_archive.py` can carry history entries through a save. Nothing in the app records versions yet. The proof is a set of unit tests.

Create `note_history.py`. It defines `HISTORY_DIR = "history"`, `RECORD_INTERVAL = timedelta(minutes=10)` and `MAX_VERSIONS = 10`, and a frozen dataclass `NoteVersion(stamp: str, saved_at: datetime, text: str)` where `saved_at` is timezone-aware UTC. It has these functions:

`stamp_for(when)` turns an aware datetime into the stamp string. `parse_stamp(name)` turns a file name like `20261224T091500Z.md` (or `20261224T091500Z-2.md`, see below) into an aware UTC datetime, and returns `None` for any other name, so stray files are ignored rather than crashing. `read_versions_from_dir(history_dir)` reads every `*.md` file with a valid stamp in a folder (the session folder's `history/`) as UTF-8 and returns `NoteVersion`s newest first; a missing folder gives an empty list. `read_versions_from_archive(path)` does the same straight from a `.testlog` zip (used by tests and by anything that needs history of a note without extracting it).

`same_body(a, b)` compares two note texts below the front matter (`testlog_utils.strip_testlog_front_matter`) with line endings normalised. `is_big_removal(previous_text, new_text)` returns True when, comparing the bodies line by line with `difflib.SequenceMatcher`, the lines of `previous_text` in `delete` and `replace` blocks number at least `BIG_REMOVAL_LINES = 20`, or their characters are at least a third of the previous body and at least `BIG_REMOVAL_MIN_CHARS = 200`.

`should_record(versions, now, *, previous_text, new_text, session_started, forced)` decides whether to keep `previous_text` (the text about to be replaced). It returns False when `same_body(previous_text, new_text)` (a save that changed only status or tags, or nothing) or when `previous_text` has the same body as the newest version (no duplicates). Otherwise it returns True when `forced`, when not `session_started` (no start version recorded in this session yet), when `is_big_removal(previous_text, new_text)`, or when there is no version or the newest is at least `RECORD_INTERVAL` older than `now`. All recording rules live in this one function.

`add_version(history_dir, previous_text, now)` writes `<history_dir>/<stamp>.md` (creating the folder), adding `-2`, `-3`, … before `.md` if that name exists, and returns the new file name. `versions_to_keep(versions, pinned=frozenset())` returns the versions to keep: every version whose stamp is in `pinned`, plus the newest unpinned ones, so that at most `MAX_VERSIONS` remain in all (the list is newest first). `prune_dir(history_dir, pinned=frozenset())` applies it to the folder and deletes the files not kept.

`referenced_images(history_dir)` returns the set of image file names linked from all kept versions, using `testlog_utils.collect_referenced_image_filenames` on each text.

In `testlog_archive.py`, give `write_testlog_archive` a keyword parameter `history_dir=None`. When it is given and exists, pack each valid `history/<stamp>.md` file from it into the zip under the same name, and add `note_history.referenced_images(history_dir)` to the set of images packed. When it is `None` the function behaves exactly as today. `testlog_archive.py` may import `note_history`; `note_history.py` must not import `testlog_archive` except inside `read_versions_from_archive` (to avoid a circular import, it can simply open the zip with `zipfile` itself and not need `testlog_archive` at all, which is preferred).

Tests go in a new `tests/test_note_history.py`: stamps round-trip and odd names are ignored; `should_record` for the session's first change, under and over ten minutes, forced, identical text, a status-only change (no version, also not as the session's first), and a big removal within ten minutes (a version); `is_big_removal` for 20 removed lines, a third of the text, a small note under 200 characters, and an ordinary few-line rewrite (not big); `add_version` adds `-2` on a clash; after recording twelve versions only the ten newest remain, and a folder with fewer than ten is left as it is; with the oldest version pinned, recording fifteen more keeps the pinned one plus the nine newest; after the pin is lifted, the next recording drops it like any other old version; images linked only from history survive `write_testlog_archive(..., history_dir=...)`, and are dropped once their version is pruned; `write_testlog_archive` without `history_dir` writes no history entries; `rewrite_testlog_status` keeps history entries (this already works; the test pins it).

### Milestone 2: record versions when the open note is saved

At the end of this milestone the app keeps versions while the user edits, though there is no window to see them yet. The proof is a scripted scenario that edits and saves a real `MainWindow` and then reads `history/` entries from the file.

In `MainWindow._new_session`, set `self.history_dir = os.path.join(self.session_dir, "history")` (do not create it; `add_version` does that). Add two attributes: `self._force_history_record = False` and `self._session_start_stamp = None` (the pinned version's stamp; `None` until the session's first text-changing save records one). `open_testlog` resets both only when the path it opens is not the note already open (compare `os.path.normcase(os.path.abspath(...))` of the new path and `self.current_file` before `current_file` is replaced), so `_reload_open_note` keeps the session. After a reload of the same note, if `self._session_start_stamp` is set but `<history_dir>/<stamp>.md` no longer exists, set it to `None`. Reset both in `new_file` and `new_file_in_workspace` too.

In `_write_testlog`, inside the branch where the check said `UNCHANGED` (after `self._disk_baseline = baseline`), and only when `not force` and the path is the open note, decide whether to record: the text being replaced is `self._disk_baseline.note_text` (it is `None` for a note without `note.md`, in which case record nothing). Call `should_record(read_versions_from_dir(self.history_dir), now, previous_text=self._disk_baseline.note_text, new_text=note_content, session_started=self._session_start_stamp is not None, forced=self._force_history_record)`, where `now = self._history_now()` (`datetime.now(timezone.utc)`), and when it says yes call `add_version`. If `self._session_start_stamp` was `None`, remember the returned stamp there. If it says no only because `previous_text` matches the newest version and the session has no start version yet, pin that newest version's stamp instead (the note was not edited since it was last kept, so that version *is* the state before this session). Then call `prune_dir(self.history_dir, pinned={self._session_start_stamp} if it is set)`. Then pass `history_dir=self.history_dir` to `write_testlog_archive`. After a successful write set `self._force_history_record = False`. If the write fails (an exception from `write_testlog_archive`), the new file in the session folder must not stay behind as if it were saved: remove the file `add_version` returned, restore `self._session_start_stamp` to its value before this save, then re-raise. Wrap only the archive write for this; `_try_write_testlog` still reports the failure.

In `_resolve_disk_conflict`, the "Use the other version" branch writes the user's text to the copy with `write_testlog_archive(copy_path, my_note_content, self.images_dir)`; pass `history_dir=self.history_dir` there too so the copy keeps the note's history (it is the user's line of work). The "Keep mine" branch uses `shutil.copy2`, which already keeps the other version's history in the copy.

Do not change `extract_testlog_archive`: it already unpacks `history/` into the session folder. Check that by a scenario rather than by reading code.

Add `tests/_history_driver.py` (copy the scaffolding of `tests/_disk_conflict_driver.py`: scratch folder from `argv[1]`, patched `main.QSettings` with `language=en`, scripted message box, JSON line per scenario) and `tests/test_note_history_window.py` that runs it once per module and is parametrized over its scenario names, exactly as `tests/test_disk_conflicts.py` does. Milestone 2 scenarios, each on its own note in the scratch workspace:

`first_save_keeps_the_text_from_before`: write a note with text A, open it, type, save; the file has one history entry holding A. `autosaves_within_ten_minutes_add_nothing`: after that, type and save three more times; still one entry. `ten_minutes_later_adds_one`: replace `main.datetime` (the driver can patch the `now` the window uses; to make this possible, have `MainWindow` call a small method `_history_now()` that returns `datetime.now(timezone.utc)`, and patch that method in the driver) to return a time eleven minutes later, type and save; two entries. `reopening_counts_as_a_new_start`: close and reopen the note (open another note and come back), type and save; a new entry even within ten minutes. `session_start_is_kept_through_a_long_session`: open a note holding text A, save once (records A), then with `_history_now` moved eleven minutes ahead each time, type and save fifteen times; the file holds ten versions, one of them A, and the other nine are the newest. `status_change_records_nothing`: open a note, change its status twice from the sidebar and set a tag; no history entry, and the next real edit records the start version. `pin_survives_a_reload`: after the start version is recorded, change the note on disk from outside while it has no unsaved changes (it reloads, as in the conflict driver's `watcher_reloads_an_unedited_note`), then record fifteen more versions; the start version is still kept. `big_paste_keeps_a_version_at_once`: in a 40-line note, one save after a recorded version, select 25 lines and replace them with one line, save within a minute; a new version holds the 40-line text. `pin_ends_with_the_session`: after that, open another note, come back, and record eleven more versions eleven minutes apart; A is gone and the newest of those sessions' start versions is kept instead. `history_survives_status_change_rename_and_move`: change the open note's status from the sidebar, rename it, move it to a folder, archive it and restore it; the entries are still in the file. `status_change_of_a_closed_note_keeps_history`: use `set_file_status` on a note that is not open; entries kept. `conflict_copy_keeps_history`: drive "Use the other version" as the conflict driver does; the copy has the note's entries. `failed_save_leaves_no_phantom_version`: patch `main.write_testlog_archive` to raise once; after the failure the session's `history/` holds the same entries as before. `old_file_without_history_works`: a note written by the plain `write_testlog_archive` (no history) opens, saves and gains its first entry.

Run the full test suite; the existing conflict scenarios must still pass, since `_write_testlog` changed.

### Milestone 3: the Version History window

At the end of this milestone the user can open the window, read old versions, restore one and compare one. The proof is scripted scenarios plus a look at the window by the user in both themes.

Create `history_window.py` with `class VersionHistoryWindow(QDialog)`, constructed as `VersionHistoryWindow(translate, palette, editor_font, parent)` like `DiffWindow`. It is non-modal (the user can keep it open beside the editor). It has `set_versions(note_name, versions, current_text)`, which fills a `QListWidget` on the left with a first row "Current" followed by one row per version, newest first, labelled with the local date and time (`Today 14:05`, `Yesterday 09:12`, otherwise `2026-12-20 09:12`; the words "Today" and "Yesterday" are translated). The row of the pinned version (`set_versions` takes a keyword `pinned_stamp`) gets a pin icon and the suffix "before this session", so the user can find the state from before today's edits at a glance. On the right, a read-only `QPlainTextEdit` in the editor font shows the selected text; lines that differ from the current text get the same background colours the Diff window uses, computed with `compute_line_diff_states(version_lines, current_lines)` (colour the version side's `replace` and `delete` lines; added lines exist only in the current text and are not shown). A label above it says how many lines differ ("12 lines differ from the current text" / "Same as the current text"). Buttons: "Restore This Version", "Compare in Diff", "Close". Both action buttons are disabled when "Current" is selected. It emits `restore_requested(str)` and `compare_requested(str)` with the selected version's text. Its window title is "Version History – <note name>". It has `apply_theme(palette)` using existing palette keys only.

In `main.py`, add `self.version_history_action` ("Version History…") to the File menu after "Save As…", enabled only when a note is open (update it where the window title is updated, `_refresh_note_header` follows `windowTitleChanged`, so connect there or next to it). In `_show_tree_context_menu`, for a single note outside Trash, add "Version History…" after "Tags…". Add `MainWindow.show_version_history(path=None)`: if `path` is given and is not the open note, call `_flush_pending_changes()` and `open_testlog(path)` first and stop if either fails. Then save pending changes of the open note (`_flush_pending_changes()`, so "Current" is what is on disk and the list includes the version that save just recorded). Create the window once (like `open_diff_window`), call `set_versions(name, read_versions_from_dir(self.history_dir), self.editor.toPlainText())`, show and raise it. When the open note changes (`open_testlog`, `new_file`) and the window is visible, refresh it the same way, or show an empty list with "No earlier versions yet" for a new note. After each successful `_write_testlog` of the open note, refresh it if visible, so new versions appear while it is open.

Restore: `restore_requested(text)` goes to `MainWindow._restore_version(text)`. If the window's text equals the editor's text, do nothing. Otherwise set `self._force_history_record = True`, then replace the editor text with one undoable edit: take `self.editor.textCursor()`, `beginEditBlock()`, `select(QTextCursor.SelectionType.Document)`, `insertText(text)`, `endEditBlock()`. Update `self.current_status` and the status combo from the restored text's front matter (`get_testlog_status`) and refresh the tags header the way `open_testlog` does. Save at once with `save_file()` so the old text becomes a version immediately, and show "Restored the version from {time}. Ctrl+Z undoes it." in the status bar.

Compare: `compare_requested(text)` opens the Diff window with the version in pane "a" and the editor text in pane "b".

Add the Swedish strings to `translations.py`: "Version History…" → "Versionshistorik…", "Version History – {name}" → "Versionshistorik – {name}", "Current" → "Nuvarande", "Today {time}" → "I dag {time}", "Yesterday {time}" → "I går {time}", "Restore This Version" → "Återställ den här versionen", "Compare in Diff" → "Jämför i Diff", "Close" (check whether it already exists), "{count} lines differ from the current text" → "{count} rader skiljer sig från den nuvarande texten", "1 line differs from the current text" → "1 rad skiljer sig från den nuvarande texten", "Same as the current text" → "Samma som den nuvarande texten", "before this session" → "före den här sessionen", "No earlier versions yet" → "Inga tidigare versioner än", "Restored the version from {time}. Ctrl+Z undoes it." → "Versionen från {time} är återställd. Ctrl+Z ångrar.".

Milestone 3 scenarios in `tests/_history_driver.py`: `window_lists_current_and_versions` (labels and order; the pinned version's row says "before this session"); `restore_puts_text_back_and_keeps_the_replaced_text` (after restore the editor holds the old text, the file holds it, and a new history entry holds the text that was replaced, even within ten minutes); `ctrl_z_undoes_a_restore` (one `editor.undo()` brings back the text from before the restore); `restore_brings_back_images` (a version linking an image that the current text no longer links; after restore the image file is in the session's `images/` and in the saved zip); `history_from_the_sidebar_opens_the_note` (call `show_version_history(other_path)`; the other note is open and the list is its history); `compare_fills_the_diff_window`; `window_follows_the_open_note`. Then ask the user to open the window by hand in light and dark theme and in Swedish, because layout and colours need human eyes.

### Milestone 4: documentation and packaged build

Update `AGENTS.md`: add `note_history.py` and `history_window.py` to the file list; add a section "Version History" saying where versions live (`history/<stamp>.md` in the zip, unpacked to `<session>/history/`), the recording rules (session start, ten minutes, big removals, never for status/tag-only saves), the ten-version limit and the pinned session start (`_session_start_stamp`, kept across reloads of the same note), that every write of the open note must pass `history_dir` to `write_testlog_archive` (or history is lost), that `rewrite_testlog_note` keeps unknown entries and must keep doing so, and that older builds drop history when they save. Mention `tests/_history_driver.py` next to the conflict driver. Update `README.md` with a one-line highlight. Build the branch's packaged app into a scratch folder (as the previous plan did, so the installed daily app is untouched) and check that a note saved by it contains history entries. Offer the user the optional independent review described in `AGENTS.md`. Write the retrospective.


## Concrete Steps

All commands run from the repository root, `/home/daniel/workspace/testlog-editor`, with the virtual environment active:

    source .venv/bin/activate
    git branch --show-current        # expect: feature/version-history
    python -m pytest -q              # before starting: expect 260 passed

After Milestone 1:

    python -m pytest -q tests/test_note_history.py
    python -m pytest -q              # all pass; count = 260 + the new tests

After Milestones 2 and 3:

    python -m pytest -q tests/test_note_history_window.py
    python -m pytest -q

To look at a version list by hand without touching real notes, run the app from source against a scratch workspace with scratch settings (title bars will look greyed out with scratch `XDG_*` folders on GNOME Wayland; that is a test-setup effect, see `AGENTS.md`):

    mkdir -p /tmp/claude-1000/s/556679989445/scratchpad/vh/{config,data,ws}
    XDG_CONFIG_HOME=/tmp/claude-1000/s/556679989445/scratchpad/vh/config \
    XDG_DATA_HOME=/tmp/claude-1000/s/556679989445/scratchpad/vh/data \
    python main.py --new-instance

To inspect a note's history from the command line:

    python -c "import sys, zipfile; print([n for n in zipfile.ZipFile(sys.argv[1]).namelist() if n.startswith('history/')])" path/to/note.testlog

Commit at the end of each milestone on `feature/version-history`; the pre-commit hook runs the test suite (about 20 seconds with the two process-based drivers). Do not merge into `main`: that is the user's decision.


## Validation and Acceptance

The feature is accepted when all of the following hold. The full test suite passes, including `tests/test_note_history.py` and every scenario in `tests/test_note_history_window.py`, and the existing `tests/test_disk_conflicts.py` scenarios still pass. Each new rule is shown to matter by putting the bug back into a copy of the code and seeing a test fail, as was done for the previous plan: recording on every autosave, never recording on the first save, recording status-only saves, resetting the pin on a reload, ignoring big removals, dropping history in `write_testlog_archive`, forgetting `history_dir` in the "Use the other version" branch, and restoring without recording the replaced text. By hand, in the app started from source with scratch settings, the walkthrough in `Purpose / Big Picture` behaves as described in English and in Swedish, the window is readable in light and dark theme, and Ctrl+Z after a restore brings the replaced text back. A note saved by the packaged build of the branch contains `history/` entries when listed with the command in `Concrete Steps`.


## Idempotence and Recovery

Every step is additive. Notes written before this change have no `history/` entries and open and save normally; they gain history from their next edit. Running the tests repeatedly is safe: the drivers work only in their scratch folder. If a milestone goes wrong, `git checkout -- <file>` or `git stash` on the branch returns to the last commit. The user's notes are only touched by the user's own app; never point a test or script at `~/Dokument/testlogs` or at the real settings in `~/.config/TestLog Editor`.

If a note's history ever needs to be removed by hand (for example to shrink a file), deleting the `history/` entries from the zip with any zip tool is safe; the note text is unaffected.


## Artifacts and Notes

(Test output and evidence are added here as milestones complete.)

Milestone 1:

    $ python -m pytest -q tests/test_note_history.py
    28 passed in 0.07s
    $ python -m pytest -q
    288 passed in 16s

Milestone 2 (each line: a bug put back into a copy of the code, and the tests that caught it):

    record every save: CAUGHT autosaves_within_ten_minutes_add_nothing, ten_minutes_later_adds_one, ...
    first save not special: CAUGHT reopening_counts_as_a_new_start, test_first_change_of_a_session_records
    status-only saves recorded: CAUGHT status_change_records_nothing, ...
    pin reset on reload: CAUGHT pin_survives_a_reload
    big removals ignored: CAUGHT big_paste_keeps_a_version_at_once, ...
    history dropped on save: CAUGHT first_save_keeps_the_text_from_before, ...
    copy without history: CAUGHT conflict_copy_keeps_history
    no rollback on failed save: CAUGHT failed_save_leaves_no_phantom_version
    pin not kept when pruning: CAUGHT session_start_is_kept_through_a_long_session, pin_ends_with_the_session, pin_survives_a_reload

Milestone 3:

    restore without keeping the replaced text: CAUGHT restore_puts_text_back_and_keeps_the_replaced_text
    restore not undoable: CAUGHT ctrl_z_undoes_a_restore
    window not following the note: CAUGHT window_follows_the_open_note
    history images not packed: CAUGHT restore_brings_back_images, and two unit tests


## Interfaces and Dependencies

No new third-party dependencies; only the Python standard library (`zipfile`, `datetime`, `dataclasses`, `os`) and PySide6, which the app already uses.

In `note_history.py` (no Qt imports):

    HISTORY_DIR = "history"
    RECORD_INTERVAL = timedelta(minutes=10)
    MAX_VERSIONS = 10

    @dataclass(frozen=True)
    class NoteVersion:
        stamp: str
        saved_at: datetime   # aware, UTC
        text: str

    def stamp_for(when: datetime) -> str
    def parse_stamp(name: str) -> datetime | None
    def read_versions_from_dir(history_dir: str) -> list[NoteVersion]        # newest first
    def read_versions_from_archive(path: str) -> list[NoteVersion]          # newest first
    BIG_REMOVAL_LINES = 20
    BIG_REMOVAL_MIN_CHARS = 200
    def same_body(a: str, b: str) -> bool
    def is_big_removal(previous_text: str, new_text: str) -> bool
    def should_record(versions, now, *, previous_text, new_text, session_started, forced) -> bool
    def add_version(history_dir: str, previous_text: str, now: datetime) -> str   # file name written
    def versions_to_keep(versions, pinned=frozenset()) -> list[NoteVersion]  # pinned + newest, at most ten
    def prune_dir(history_dir: str, pinned=frozenset()) -> None
    def referenced_images(history_dir: str) -> set[str]

In `testlog_archive.py`:

    def write_testlog_archive(path, note_content, images_dir, *, history_dir=None)

In `history_window.py`:

    class VersionHistoryWindow(QDialog):
        restore_requested = Signal(str)
        compare_requested = Signal(str)
        def __init__(self, translate, palette, editor_font, parent=None)
        def set_versions(self, note_name, versions, current_text, *, pinned_stamp=None)
        def apply_theme(self, palette)

In `main.py`, class `MainWindow`:

    self.history_dir                       # <session>/history, set in _new_session
    self._force_history_record, self._session_start_stamp
    def _history_now(self) -> datetime     # datetime.now(timezone.utc); patched by the driver
    def show_version_history(self, path=None)
    def _restore_version(self, text)
    self.version_history_action            # File menu


Revision note (2026-12-24): the user said about ten versions back is enough, so the age-based thinning (all of the last day, daily for a month, weekly beyond, cap 300) was replaced by keeping the ten newest versions. Updated: Purpose, Decision Log, Context (term "pruning"), Milestone 1 (`versions_to_keep`, `prune_dir` without a time, tests), Milestone 4 wording, and Interfaces.

Revision note (2026-12-24, later): the user asked that the version from before the edits is always kept until the session ends (switching notes or closing the app), with the versions in between rotating. Added the pinned session start (`_session_start_stamp`, `pinned` in `versions_to_keep` and `prune_dir`), its row label in the window, two Milestone 2 scenarios, a Swedish string, and the Decision Log entry; the ten-version limit now counts the pinned version.

Revision note (2026-12-24, review of the plan): the user agreed to three changes. Status/tag-only saves record no version (and do not start the session); the session and its pin survive a reload of the same note; a save that removes at least 20 lines or a third of the text records a version at once. Updated: Purpose, Decision Log (three entries), Milestone 1 (`same_body`, `is_big_removal`, new `should_record` signature, tests), Milestone 2 (attributes, reset only for a different note, failure handling, three scenarios), Milestone 4, Validation, Interfaces. `_saved_since_open` was dropped: `_session_start_stamp is None` now means "no start version yet".

Revision note (2026-12-24, after the independent review): recorded the review's fixes in Progress and two decisions; `AGENTS.md` gained two notes (reload takes the new file's history; history errors never block a save).
