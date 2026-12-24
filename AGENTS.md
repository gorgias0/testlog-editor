# AGENTS.md

## Project Overview

TestLog Editor is a small desktop Markdown editor built with PySide6. The main application lives in `main.py` and provides:

- a workspace tree for `.testlog` files
- a split editor/preview UI
- autosave while a file is open
- Markdown conveniences such as smart list continuation and code block helpers
- image paste support for embedded markdown images

## Repository Layout

- `main.py`: application entrypoint and almost all UI/editor behavior
- `styles.py`: HTML/CSS used by the preview pane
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
- Prefer small, targeted edits. `main.py` is currently monolithic, so avoid opportunistic rewrites.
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

- Colours come from `MainWindow._theme_palette()` (one dictionary for light, one for dark); `_apply_theme()` builds the window style sheet from it and restyles the toolbar, tree icons, status dots and status pill. Add new colours as palette keys in both dictionaries rather than hard-coding them.
- The Text Tool and Diff windows style themselves in their own `apply_theme(palette)`, which `_apply_theme()` calls when the theme changes; they use the same palette keys.
- Tree and toolbar icons are SVG templates in `icons.py` with a `{stroke}` (and for pins `{accent}`) placeholder, rendered by `themed_icon()` and re-rendered by `_apply_theme()` so they follow the theme.
- The note header above the editor holds `status_combo` (styled as a pill by `_style_status_pill`) and `tags_edit` (behind tag chips in `tags_stack`); `_refresh_note_header()` follows `windowTitleChanged`, so code that changes the open file should keep updating the window title.
- Do not put style sheet margins on container widgets that lay out children: Qt moves the painted background but not the children (this made the Edit / Split / Preview switch look broken). Use a spacer widget or layout margins instead.
- Check UI changes in both themes. Windows renders differently from Linux; the Windows Python in the Windows checkout can render the window with the native style without showing it (`Qt.WidgetAttribute.WA_DontShowOnScreen`), with `QSettings` redirected to a temporary `.ini` file so the real settings in the registry are untouched.

## Preview

- The preview is a `QWebEngineView` (Chromium), the slowest part of starting the app, so it is created the first time it is shown (Split, Preview, Ctrl+E) by `MainWindow._ensure_preview()`; until then `self.preview` is `None`. A launch in Edit mode never loads Qt WebEngine (`tests/test_lazy_preview.py` checks that `import main` does not).
- Never import `PySide6.QtWebEngine*` or `preview_view` at the top of `main.py`; import `preview_view` inside the function that needs it (as `_ensure_preview`, `export_pdf` and `_show_preview_context_menu` do). `__main__` sets `Qt.AA_ShareOpenGLContexts` before the `QApplication`, which Qt requires for this late import.
- Code that touches the preview checks `self.preview is None` (or runs only after `_ensure_preview`). `update_preview` only marks a hidden preview stale (`_preview_stale`); showing it renders it.
- On its first page load the view swaps in an inner focus widget, which drops it out of the Tab order; `_on_preview_loaded` puts it back after the editor.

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
- Look up tree indexes (`fs_model.index(path)`, `fs_proxy_model.mapFromSource(...)`) again after anything that can change the model, including waiting for file changes; a kept `QModelIndex` goes stale and reads as zero rows or crashes the script.
- PySide6 ignores replacing `QMenu.exec` on the class; to script context menus, replace `main.QMenu` with a subclass that overrides `exec`.

## File And State Side Effects

- App state is written through `QSettings`.
- Temporary session data is created under the operating system temp directory with a `testlog_*` prefix.
- `.testlog` files are written atomically by `testlog_archive.py`: a hidden `.<name>.testlog.<random>.tmp` file appears next to the note during a save and is renamed over it. A leftover `.tmp` after a crash is safe to delete.
- Errors are logged by `app_logging.py` to `testlog-editor.log` (rotated, 1 MB x 3) in Qt's `AppDataLocation`, e.g. `~/.local/share/TestLog Editor/TestLog Editor/` on Linux and `%APPDATA%\TestLog Editor\TestLog Editor\` on Windows.
- Sample documents may live inside the chosen workspace and should not be rewritten unless the task calls for it.

## Notes For Future Agents

- Check the current git diff before editing; this repo may have local work in progress.
- Always work on a branch, never commit directly to `main`. Before the first edit, create a branch from `main` named after the kind of change (`feature/<name>`, `fix/<name>`, `refactor/<name>`, as the existing branches do), and commit there. Merging into `main` is the user's decision.
- Avoid deleting user files in the chosen workspace during testing.
- If you add dependencies or commands, update both this file and `README.md`.
- If you add dependencies make sure to update requirements.txt and testlog.spec if needed.
- Windows packaging should use the committed `testlog.spec` one-directory build, and packaged output remains ignored via `build/` and `dist/`.

# ExecPlans

When writing complex features or significant refactors, use an ExecPlan (as described in PLANS.md) from design to implementation.