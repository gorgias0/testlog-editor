# AGENTS.md

## Project Overview

TestLog Editor is a small desktop Markdown editor built with PySide6. The window is `MainWindow` in `main.py` (with three mixin modules, see below) and provides:

- a workspace tree for `.testlog` files
- a split editor/preview UI
- autosave while a file is open
- Markdown conveniences such as smart list continuation and code block helpers
- image paste support for embedded markdown images

## Repository Layout

- `main.py`: application entrypoint and `MainWindow`'s core: setup, menus and toolbar, settings, session, open/save, the disk checks and version history recording
- `main_theme.py`, `main_preview.py`, `main_tree_actions.py`: mixins of `MainWindow` (classes that only hold methods; `self` is the window): colours and styling (`ThemeMixin`), preview and export (`PreviewMixin`), sidebar tree actions (`TreeActionsMixin`). Put new code for those areas there
- `editor.py`: the `Editor` widget (typing behaviour, smart Enter/Tab, image paste); `markdown_highlighter.py`: its syntax highlighting
- `qt_translations.py`: loads Qt's own Swedish texts (the editor's right-click menu, standard dialog buttons); `MainWindow` calls `install_qt_translation` at startup and in `_set_language`. The app's own texts are in `translations.py`
- `preview_support.py`: preview helpers without Qt WebEngine (JavaScript bridge, UTF-16 offsets, bare-URL linkifier)
- `sidebar_widgets.py`, `recent_files_switcher.py`, `fulltext_search_dialog.py`: the tree row painter and tags field, the recent-files switcher, and full-text search
- `styles.py`: HTML/CSS used by the preview pane
- `note_disk_guard.py`: Qt-free check whether the open note changed on disk since it was read or written (see "Disk Changes" below)
- `single_instance.py`: one running app per settings file; a second launch asks the first to come forward and exits
- `note_history.py`: Qt-free rules for a note's earlier versions (when a save keeps one, how many are kept); see "Version History" below
- `history_window.py`: the Version History window (list, highlighted differences, Restore, Compare in Diff)
- `preview_view.py`: everything that needs Qt WebEngine (the preview's page class, web view security settings); imported only inside functions, see "Preview" below
- `requirements.txt`: Python dependencies for running and packaging the app
- `build.sh`: PyInstaller build script for local packaging
- `testlog.spec`: PyInstaller build definition
- `testlog-editor.desktop`: desktop launcher template for Linux
- `install-desktop-entry.sh`: installs a per-user Linux desktop entry
- `README.md`: basic setup and run instructions

## Run The App

Use a virtual environment and launch the app directly:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

The project currently depends on `PySide6`, `markdown-it-py`, `mdit-py-plugins`, `Faker`, `pyinstaller`, and `pytest`. PySide6 is capped below 6.12 in `requirements.txt`: 6.12.0 crashes on Python 3.11 when the syntax highlighter runs (see the comment there).

## Packaging

Create distributable builds with:

```bash
source .venv/bin/activate
./build.sh
```

PyInstaller outputs the packaged app in `dist/TestLog Editor/`. Builds are platform-specific.
`testlog.spec` writes the version (`1.0.<commit count>`, short hash, build date) to the generated, git-ignored `_build_info.py`, which the packaged app reads; running from source asks git directly (`version.py`). There is no version number to bump by hand.
Prefer updating `testlog.spec` when packaging needs to change.

## Tests

Run the focused unit tests with:

```bash
source .venv/bin/activate
python -m pytest
```

To enforce tests before each commit in a local clone, run:

```bash
git config core.hooksPath .githooks
```

## Linux Launcher

Install a desktop launcher with:

```bash
./install-desktop-entry.sh source
```

Use `package` instead of `source` to target the packaged Linux app.

## Working Conventions

- Keep the app lightweight and local-first. There is no backend or service layer in this repo.
- Preserve the current single-window desktop flow unless a task explicitly asks for a larger refactor.
- Prefer small, targeted edits and avoid opportunistic rewrites. No module may import `main` (it starts the app and would be a circular import); move shared helpers to a Qt-free module instead, as `testlog_utils.is_inside_folder`.
- When changing editor shortcuts or typing behavior, verify that normal text entry still works in the `Editor` subclass.
- When changing preview rendering, keep `styles.py` and the markdown generation logic aligned.
- When changing workspace handling or window layout, remember that `QSettings` persists the last workspace, geometry, and splitter state.

## Manual Verification

There is now a small unit test suite for extracted helper logic, but UI behavior still relies on focused manual checks:

1. Launch `python main.py`.
2. Open a workspace containing `.testlog` files.
3. Edit a file and confirm autosave still works.
4. Verify Markdown preview updates correctly.
5. Smoke test editor helpers you touched, such as Enter, Tab, Shift+Tab, bold/italic, and pasted images.

## Note Header

- `note.md` starts with a front-matter block (`---` lines) holding `status:` and, optionally, `tags:` (lowercase, comma-separated single words). Helpers live in `testlog_utils.py` (`get/set_testlog_status`, `get/set_testlog_tags`); each setter keeps header lines it does not own, so add new keys the same way.
- The sidebar reads both through `WorkspaceFileSystemModel` (`TESTLOG_STATUS_ROLE`, `TESTLOG_TAGS_ROLE`, cached per file modification time). Sidebar search terms starting with `#` filter by tag; folder matches are decided from the files on disk because `QFileSystemModel` loads folders lazily.

## Look and Theme

- Colours come from `MainWindow._theme_palette()` (in `main_theme.py`, like `_apply_theme()`; one dictionary for light, one for dark); `_apply_theme()` builds the window style sheet from it and restyles the toolbar, tree icons, status dots and status pill. Add new colours as palette keys in both dictionaries rather than hard-coding them.
- The Text Tool and Diff windows style themselves in their own `apply_theme(palette)`, which `_apply_theme()` calls when the theme changes; they use the same palette keys.
- Tree and toolbar icons are SVG templates in `icons.py` with a `{stroke}` (and for pins `{accent}`) placeholder, rendered by `themed_icon()` and re-rendered by `_apply_theme()` so they follow the theme.
- The note header above the editor holds `status_combo` (styled as a pill by `_style_status_pill`) and `tags_edit` (behind tag chips in `tags_stack`); `_refresh_note_header()` follows `windowTitleChanged`, so code that changes the open file should keep updating the window title.
- Do not put style sheet margins on container widgets that lay out children: Qt moves the painted background but not the children (this made the Edit / Split / Preview switch look broken). Use a spacer widget or layout margins instead.
- Check UI changes in both themes. Windows renders differently from Linux; the Windows Python in the Windows checkout can render the window with the native style without showing it (`Qt.WidgetAttribute.WA_DontShowOnScreen`), with `QSettings` redirected to a temporary `.ini` file so the real settings in the registry are untouched.

## Preview

- The preview is a `QWebEngineView` (Chromium), the slowest part of starting the app, so it is created the first time it is shown (Split, Preview, Ctrl+E) by `MainWindow._ensure_preview()`; until then `self.preview` is `None`. A launch in Edit mode never loads Qt WebEngine (`tests/test_lazy_preview.py` checks that `import main` does not).
- Never import `PySide6.QtWebEngine*` or `preview_view` at the top of any module `main.py` imports (`main_preview.py` included); import `preview_view` inside the function that needs it (as `_ensure_preview`, `export_pdf` and `_show_preview_context_menu` in `main_preview.py` do). `__main__` sets `Qt.AA_ShareOpenGLContexts` before the `QApplication`, which Qt requires for this late import.
- Code that touches the preview checks `self.preview is None` (or runs only after `_ensure_preview`). `update_preview` only marks a hidden preview stale (`_preview_stale`); showing it renders it.
- On its first page load the view swaps in an inner focus widget, which drops it out of the Tab order; `_on_preview_loaded` puts it back after the editor.

## Disk Changes

- The open note is never overwritten when someone else changed it on disk (another window, a sync tool, another program). `MainWindow._disk_baseline` (a `note_disk_guard.DiskBaseline`: file signature plus the stored note text) is set by `open_testlog` and `_write_testlog`, and `_write_testlog` checks it with `check_note_on_disk` before every write of the open note. A changed file goes to `_resolve_disk_conflict`, which asks; every answer keeps both versions (one of them as `<name> (changed elsewhere <date time>).testlog` next to the note). Never add an "overwrite" answer, and never store the refreshed baseline unless the state is `UNCHANGED`: that would let the next save overwrite the other version unasked.
- `tests/test_disk_conflicts.py` runs these scenarios against a real `MainWindow` in a separate process (`tests/_disk_conflict_driver.py`, scratch settings through `patch_app_modules("QSettings", ...)`); add a scenario there when changing any save, open, rename or move path of the open note.
- Code that writes the open note must go through `_write_testlog` (or set `_disk_baseline` itself). Renames and moves need nothing: the check compares text, not just modification time.
- `note_watcher` (`QFileSystemWatcher`) and a check when the window becomes active (`changeEvent`) reload the open note when it has no unsaved changes, and ask at once when it has. Atomic saves replace the file, which ends a watch on Linux, so `_watch_open_note()` re-adds the path; call it wherever `current_file` changes.

## Single Window

- `__main__` takes a lock (`SingleInstance.acquire`, a `QLockFile` in the temp folder plus a local socket) before building the window; a later launch with the same settings file asks the running app to come forward and exits. `python main.py --new-instance` skips this for development. Runs with scratch `XDG_CONFIG_HOME` (or a redirected `.ini` on Windows) are separate apps.
- `app.setDesktopFileName` (from `GIO_LAUNCHED_DESKTOP_FILE`, default `testlog-editor`) ties the window to its launcher, so GNOME switches to the running window when the launcher is clicked. On GNOME Wayland a window cannot bring itself forward when another process asks; do not hide and re-show the window to use the activation token, which broke the title bar and resizing.

## Version History

- Each note keeps up to 10 earlier versions inside its `.testlog` file as `history/<UTC stamp>.md` (the full `note.md` text, front matter included). `extract_testlog_archive` unpacks them to `<session>/history/` (`MainWindow.history_dir`), and `write_testlog_archive(..., history_dir=...)` packs them back together with the images only they link to. Every write of the open note must pass `history_dir`, or its history is lost; `rewrite_testlog_note` keeps unknown entries and must keep doing so.
- `_write_testlog` calls `_record_history_version` before writing: it keeps the text being replaced when `note_history.should_record` says so (the session's first text change, ten minutes after the newest version, a big removal, or a restore), never for status- or tag-only saves. A failed write takes the new version back.
- The session's start version (`_session_start_stamp`) is pinned until another note is opened, a new note is started or the app closes; a reload of the same note (`_reload_open_note`) keeps it. Pruning keeps the pinned version plus the newest others.
- Older builds of the app drop the history when they save a note (they pack only `note.md` and images).
- When an unedited open note is replaced on disk (sync, another program, an older build), the reload takes the new file's history and the session's old `history/` is discarded with its session folder. No unsaved text is lost, but versions that only this session had are gone; keep that in mind before changing the reload path.
- `_record_history_version` must never stop the note from being saved: an `OSError` there is logged and the note is saved without a version. Pruning happens before the write, so a failed write puts the pruned versions back (`_undo_history_record`).
- `tests/test_note_history.py` tests the rules; `tests/test_note_history_window.py` runs `tests/_history_driver.py` (same setup as the conflict driver; `_history_now` is patched to control time). Add a scenario there when changing how the open note is saved, opened or restored.

## Tree Actions

- The file tree uses extended selection. `MainWindow._selected_tree_paths()` returns the visible selected items in on-screen order; `trash.top_level_paths` drops items inside a selected folder.
- Each tree action is split into a dialog-free per-item core (`_trash_or_delete_one`, `_move_one`, `_archive_one`, `_restore_one`, plus `set_file_status`/`set_file_tags`) that returns an error message instead of showing one, a single-item wrapper (`delete_item`, `move_item`, ...) that asks and moves the selection, and a bulk version (`bulk_*`) that asks once and reports all failures through `_report_bulk_result`. New actions should follow the same split.

## Trash

- Delete moves items to `<workspace>/Trash/`, keeping their path relative to the workspace; deleting inside Trash is permanent. The folder is named `Trash` on disk in every language; only its sidebar label is translated (`WorkspaceFileSystemModel.trash_label`).
- `Trash/.trashed.json` records when each item was trashed and where it came from (`/`-separated paths, Unix timestamps). `trash.purge_trash` removes items whose later of trash time and last modification is over 30 days old; it runs from `MainWindow._set_workspace`. A missing record only gives an item a fresh 30 days.
- All rules live in the Qt-free `trash.py` (tested in `tests/test_trash.py`). Any new code that walks the workspace with `os.walk` must call `trash.skip_trash_dirs` so trashed notes stay out of search, suggestions and similar features.

## Archive

- Archiving moves notes to `<workspace>/Archive/` in every language; the sidebar labels it "Arkiv" in Swedish (`WorkspaceFileSystemModel.archive_label`). Older versions created `Arkiv` in Swedish sessions; `archive_folder.merge_legacy_archives` folds it into `Archive` when a workspace opens (taken names get a number) and the window updates pins and recent files for the moved notes.

## Scripted UI Checks

- Throwaway scripts that drive `MainWindow` offscreen (`QT_QPA_PLATFORM=offscreen`, with `XDG_CONFIG_HOME`, `XDG_DATA_HOME` and `TMPDIR` pointed at a scratch folder) are the usual way to check UI behaviour here.
- With scratch `XDG_CONFIG_HOME`/`XDG_DATA_HOME`, GNOME Wayland title bars look greyed out (disabled) even for unchanged builds; judge the title bar only with the real settings. A scripted `python main.py` with the user's real settings only brings the user's running window forward; use scratch settings or `--new-instance`. Set `language=en` in scratch settings when a script matches English button texts.
- Look up tree indexes (`fs_model.index(path)`, `fs_proxy_model.mapFromSource(...)`) again after anything that can change the model, including waiting for file changes; a kept `QModelIndex` goes stale and reads as zero rows or crashes the script.
- PySide6 ignores replacing `QMenu.exec` on the class; to script context menus, replace `QMenu` with a subclass that overrides `exec`, in the module whose code opens the menu (the tree menus are in `main_tree_actions.py`).
- Replacing a name on a module (`main.QMessageBox = ...`) only reaches code in that module. The test drivers replace dialogs, `QSettings` and archive functions with `patch_app_modules(name, value)` from `tests/_driver_support.py` (call it after `import main`): it sets the name on every loaded app module that imported it, so new modules are covered without a list. Do the same in throwaway scripts.

## File And State Side Effects

- App state is written through `QSettings`.
- Temporary session data is created under the operating system temp directory with a `testlog_*` prefix.
- `.testlog` files are written atomically by `testlog_archive.py`: a hidden `.<name>.testlog.<random>.tmp` file appears next to the note during a save and is renamed over it. A leftover `.tmp` after a crash is safe to delete.
- Errors are logged by `app_logging.py` to `testlog-editor.log` (rotated, 1 MB x 3) in Qt's `AppDataLocation`, e.g. `~/.local/share/TestLog Editor/TestLog Editor/` on Linux and `%APPDATA%\TestLog Editor\TestLog Editor\` on Windows.
- Sample documents may live inside the chosen workspace and should not be rewritten unless the task calls for it.

## Notes For Future Agents

- Check the current git diff before editing; this repo may have local work in progress.
- `tests/test_module_names.py` fails when a module uses a name it neither defines nor imports; it guards moving code between modules (see `docs/plans/split-main.md`).
- Always work on a branch, never commit directly to `main`. Before the first edit, create a branch from `main` named after the kind of change (`feature/<name>`, `fix/<name>`, `refactor/<name>`, as the existing branches do), and commit there. Merging into `main` is the user's decision.
- Optional before merging into `main` or opening a pull/merge request: offer the user an independent review by a different model than the one that wrote the change (for example a fresh, read-only review agent on another model). Give it the diff against `main`, the ExecPlan if there is one, and what matters most for the change (for this app: anything that could lose the user's text); ask it to check each finding against the code and give a way to reproduce it. Verify the findings yourself, show them to the user, and fix only what the user agrees to.
- Avoid deleting user files in the chosen workspace during testing.
- If you add dependencies or commands, update both this file and `README.md`.
- If you add dependencies make sure to update requirements.txt and testlog.spec if needed.
- Windows packaging should use the committed `testlog.spec` one-directory build, and packaged output remains ignored via `build/` and `dist/`.

# ExecPlans

When writing complex features or significant refactors, use an ExecPlan (as described in PLANS.md) from design to implementation.