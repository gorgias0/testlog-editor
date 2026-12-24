# Split main.py into smaller modules without changing what the app does

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document must be maintained in accordance with `tests/PLANS.md`, the ExecPlan rules for this repository. The file lives in the `tests/` folder even though `AGENTS.md` calls it simply `PLANS.md`.


## Purpose / Big Picture

`main.py` is 7,139 lines. It holds the editor widget, the syntax highlighter, the search and recent-files dialogs, several small widgets, and `MainWindow`, which alone is about 4,800 lines with 241 methods. Every change to the app means finding your way around this one file. Every review (human or model) has to read far more than the change touches, and two changes in different areas still collide in the same file. The user writes in this app every day, so the goal is to make the next features cheaper and safer to build, not to change anything they can see.

After this change the app looks and behaves exactly as before. Nothing the user sees, no setting and no file format changes. `main.py` is cut to roughly a third of its size. The standalone classes live in their own modules, and three large, self-contained areas of `MainWindow` (preview and export, sidebar tree actions, theme and styling) live in their own modules too. A static check committed as a test makes sure no moved code refers to a name its new module does not define or import, which is the one kind of mistake a move like this can introduce that the existing tests might miss.

How to see it working: the full test suite passes unchanged in what it checks (only the import lines of a few tests change). `wc -l main.py` drops from about 7,100 to about 2,500 lines. The app started from source and the packaged build behave as before in a short hand check.


## Progress

- [x] (2026-12-24) Plan written after listing every class and every `MainWindow` method in `main.py` with its line number, the names the tests import or replace on `main`, and the dialog classes the standalone classes use (none).
- [x] (2026-12-24) Milestone 1: `tests/test_module_names.py` checks the 23 app modules in the repository root plus a planted mistake (24 tests); it passes on the unchanged tree with an empty allow list, and finds a removed `import base64` in a copy of `main.py`.
- [x] (2026-12-24) Milestone 2: `preview_support.py`, `editor.py`, `markdown_highlighter.py`, `sidebar_widgets.py`, `recent_files_switcher.py`, `fulltext_search_dialog.py`; `main.py` 7,139 → 5,043 lines. Moved with a scratch script that cuts whole definitions using `ast` and writes only the imports each module uses (`/tmp/claude-1000/s/556679989445/scratchpad/split/mover.py`; not committed). Test imports changed to the new modules. One non-move change: `is_inside_folder` (see `Decision Log`). Offscreen smoke run of note open, recent switcher, full-text search, Split view and save. 347 passed.
- [x] (2026-12-24) Milestone 3: both drivers patch through `patch_app_modules`; `main_theme.py` (`ThemeMixin`, 14 methods), `main_preview.py` (`PreviewMixin`, 36), `main_tree_actions.py` (`TreeActionsMixin`, 57); `class MainWindow(ThemeMixin, PreviewMixin, TreeActionsMixin, QMainWindow)`. `MainWindow`'s callables were identical before and after each mixin (634, 240 defined by the app). `main.py` 5,043 → 2,787 lines. Offscreen smoke run: open, Split view, save, dark and light theme, move, archive, Version History. 350 passed.
- [x] (2026-12-24) Milestone 4: `AGENTS.md` (layout, mixins, no module imports `main`, WebEngine rule now covers `main_preview.py`, `patch_app_modules`, the name check); `README.md` needed no change. Packaged build of the branch (1.0.130, scratch folder) contains all nine new modules and starts cleanly. Retrospective written.
- [x] (2026-12-24) Independent review by a different model (Sonnet): compared 430 moved definitions with `main` via `ast`; identical except the three intended changes; no name resolves differently, WebEngine still not loaded by `import main`. With the user's agreement: the drivers' fixed module list became `tests/_driver_support.py`, which finds every loaded app module (it also reaches `diff_window.py` and `text_tool_dialog.py`, which use `QMessageBox` and were never patched, on `main` either); two `AGENTS.md` wordings updated. The reviewer's other point (mixin calls to window methods are not checked by a test) was left: the method-list comparison covered this refactor.
- [ ] Remaining: merging and reinstalling (the user's decision), and fixing the recent-files switcher crash found in Milestone 2 on its own branch.


## Surprises & Discoveries

- Observation (while planning): the two window test drivers replace names *on the `main` module*: `main.QMessageBox`, `main.QInputDialog`, `main.QSettings`, `main.write_testlog_archive` and `main.extract_testlog_archive` (`tests/_disk_conflict_driver.py`, `tests/_history_driver.py`). Replacing a name on a module only affects code *in that module*. Once a method moves to another module, the replacement stops reaching it. A scripted dialog would then become a real dialog that waits forever, or a patched failure would not happen. This decides which code may move (see the `Decision Log`) and how the drivers patch (Milestone 3).
  Evidence: `grep -n "main\.\w\+ = " tests/_*_driver.py`.
- Observation (while planning): the standalone classes before `MainWindow` (lines 124–2239) use none of `QMessageBox`, `QInputDialog`, `QSettings`, `QMenu`, `write_testlog_archive` or `extract_testlog_archive`, so moving them cannot break any patch.
  Evidence: `awk 'NR>=163 && NR<2240' main.py | grep -o "QMessageBox\|QInputDialog\|QSettings\|QMenu\b\|write_testlog_archive\|extract_testlog_archive"` prints nothing.
- Observation (while planning): tests import from `main` directly: `Editor`, `MarkdownHighlighter`, `utf16_length` (`tests/test_editor_smart_enter.py`), `format_editor_counts` (`tests/test_editor_counts.py`), and `PreviewBareUrlLinkifier`, `WINDOWS_DRIVE_PATH_PATTERN` (`tests/test_preview_linkify.py`). `tests/test_lazy_preview.py` checks that `import main` does not load Qt WebEngine, so no new module may import `PySide6.QtWebEngine*` or `preview_view` at the top.
- Observation (while planning): no linter (pyflakes, ruff, flake8) is installed, and adding one would add a dependency. Python's standard library module `symtable` can list, for each function, the global names it uses, which is enough to find names a module uses but never defines or imports.


- Observation (Milestone 2): the recent-files switcher crashes the first time it opens, on `main` too (not caused by this work). `RecentFilesSwitcher.__init__` calls `apply_theme` with a small built-in palette that lacks `status_todo`, `status_doing` and `status_done`, which `apply_theme` reads since the UI refresh (commit 73d15a9, "Refresh the theme, sidebar, tree and status bar"). Left unfixed here (pure moves only); to be fixed on its own branch.
  Evidence: `KeyError: 'status_todo'` from `RecentFilesSwitcher.apply_theme`, the same in a worktree of `main`.
- Observation (Milestone 2): the automatic import cleanup also dropped names `main.py` imported but never used before this work (`QIntValidator`, `QStatusBar`, `icon_from_svg`, `QDate`, `QTime` and others). Harmless; the name check and the tests confirm nothing needs them.


## Decision Log

- Decision (Milestone 2): `MainWindow._is_inside_folder`, a static path check, becomes a plain function `is_inside_folder` in `testlog_utils.py` (with a unit test); the static method stays as a one-line wrapper so `MainWindow` keeps the same methods.
  Rationale: `RecentFilesSwitcher` called `MainWindow._is_inside_folder(...)` by name, so moving it as it was would have needed `import main` in the new module, a circular import. This is the only change in Milestone 2 that is not a pure move.
  Date/Author: 2026-12-24 / Claude.

- Decision: move code without changing it. Each step cuts a whole class or a whole group of methods and pastes it into a new module, then adds the imports that module needs. No renames, no reformatting, no "while I am here" fixes.
  Rationale: a pure move can be checked mechanically (the new module defines the same names, and `MainWindow` still has the same methods). Mixing in other changes would make both the review and any later bug hunt much harder. Fixes found along the way are written down under `Surprises & Discoveries` for a later branch.
  Date/Author: 2026-12-24 / Claude.
- Decision: split `MainWindow` with mixins (classes that only hold methods and are combined into `MainWindow` through inheritance: `class MainWindow(PreviewMixin, TreeActionsMixin, ThemeMixin, QMainWindow)`), not with separate controller objects.
  Rationale: a mixin method keeps `self` meaning the window, so the moved code works unchanged, and every caller (`self.update_preview()`, signal connections, the test drivers calling `window.rename_item(...)`) keeps working. Separate controller objects would be a cleaner design but mean rewriting every `self.` reference in the moved code, which is exactly the risky kind of change this plan avoids. Controllers can come later, one area at a time, once the code is in smaller files.
  Date/Author: 2026-12-24 / Claude.
- Decision: the save, open, disk-check and version history code (`open_testlog`, `save_file`, `_write_testlog`, `_resolve_disk_conflict`, `_record_history_version` and their helpers, about 500 lines) stays in `main.py` in this plan.
  Rationale: this is the code that protects the user's text, it was just reviewed and tested (`tests/test_disk_conflicts.py`, `tests/test_note_history_window.py`), and the drivers replace names on `main` that this code uses. Moving it brings risk and no benefit for now.
  Date/Author: 2026-12-24 / Claude.
- Decision: the test drivers patch dialog classes on every app module that has them, through a small helper in each driver (`patch_app_modules(name, value)`, which sets the name on `main` and on each mixin module that defines it). Tests keep importing what they need, but from the new modules.
  Rationale: once tree actions move to their own module, its `rename_item` uses that module's `QInputDialog`, so patching only `main` would leave a real dialog in the scenario `rename_stops_when_the_save_is_declined`. Patching every module that has the name is simple and stays correct as more code moves.
  Date/Author: 2026-12-24 / Claude.


- Decision (Milestone 3): some methods stayed in `main.py` although they sit in the ranges named in `Context and Orientation`: `_show_modal_overlay`/`_hide_modal_overlay` (not styling), `_update_editor_counts` (word counts, not preview), `show_error` (used everywhere), and `_is_open_file` (used by the save path, which stays in `main.py`). The three `_sanitize_preview_*` methods went to `PreviewMixin` rather than `ThemeMixin`. The bases are listed in the order the mixins were made; no two of them define the same name, so the order does not matter.
  Rationale: each mixin should hold one area; helpers the core save path uses stay with it.
  Date/Author: 2026-12-24 / Claude.


## Outcomes & Retrospective

(2026-12-24, after Milestone 4.) `main.py` went from 7,139 to 2,787 lines without a change in behaviour. Six standalone modules hold the editor, highlighter, preview helpers, sidebar widgets, recent-files switcher and search dialog, and three mixins hold theme, preview/export and tree actions. The open/save, disk-check and version history code stayed in `main.py` on purpose. All 316 tests from before still pass unchanged in what they check. Each mixin was verified by `MainWindow` having exactly the same methods, and a new name check guards future moves.

What did not go as planned: one class could not move as it was (the switcher called `MainWindow._is_inside_folder` by name), which needed one small non-move change. A smoke run found a crash that has been on `main` since the UI refresh: the recent-files switcher fails the first time it opens. It was left for its own fix, as the plan's "moves only" rule says. `main.py` ended at about 2,800 lines rather than the estimated 2,500, because a few helpers stayed with the core.

Lessons: moving code by script (cut whole `ast` definitions and give each module exactly the imports it uses) made every step repeatable and kept the diff honest; the method-list comparison and the name check caught nothing, which is the point. Smoke-running the parts the tests do not reach is what found the one real problem.


## Context and Orientation

TestLog Editor is a desktop Markdown editor written in Python with PySide6 (the Qt GUI toolkit for Python). Run it with `python main.py` from the repository root inside the virtual environment `.venv`. Tests run with `python -m pytest`. A git pre-commit hook in `.githooks/` runs them before every commit, which takes about 20 seconds.

`main.py` today, in order: imports (lines 1–123); `SortMode`, `format_editor_counts`, `ViewMode` and indent/line-height constants (124–162); `Editor`, the `QTextEdit` subclass with all typing behaviour such as smart Enter, Tab and image paste (163–1109); `MarkdownHighlighter` (1110–1279); `PreviewBridge`, the `utf16_length`/`python_index_from_utf16` helpers and `WINDOWS_DRIVE_PATH_PATTERN`/`TREE_NAVIGATION_KEYS` (1280–1326); `PreviewBareUrlLinkifier` (1327–1376); `FullTextIndexSignals`, `Indexer` (a background thread that indexes note text) and `FullTextSearchDialog` (1377–1731); `RecentFileItemDelegate` and `WorkspaceTreeItemDelegate` (1732–1903); `RecentFilesSwitcher` (1904–2220); `TagLineEdit` and `TagCompleter` (2221–2239); `MainWindow` (2240–7074); `_user_name()` and the `if __name__ == "__main__":` block (7075–end). Line numbers drift as work proceeds; find classes with `grep -n "^class " main.py`.

Inside `MainWindow`, three areas are large and talk to the rest of the window only through `self`:

Preview and export, about 900 lines: `_ensure_preview` through `_set_preview_scroll_ratio` (around lines 5954–6100) and `_suggest_filename_from_heading` through `show_error` (around 6586–7130, except the disk and history methods listed in the Decision Log, which sit before 6586). This includes `update_preview`, the preview HTML and CSS builders, `export_text_copy` and `export_pdf`. Qt WebEngine must still be imported only inside these functions (`AGENTS.md`, "Preview").

Sidebar tree actions, about 1,000 lines: `refresh_pinned` through `_open_most_recent_testlog` (around 4931–5946). This covers the context menus, rename, delete, move, archive, restore, the bulk actions, pins, new note and new folder.

Theme and styling, about 550 lines: `_theme_palette` through `_sanitize_preview_tag` (around 2330–2601) and `_set_theme_mode` through `_hide_modal_overlay` (around 2733–3023), plus `_set_status_combo` through `_status_dot_icon` (around 3512–3583).

"Mixin" means a class with no `__init__` and no state of its own that only holds methods, combined into `MainWindow` by listing it among its base classes. Python looks up `self.some_method` on `MainWindow` first and then on each base in order. Methods keep working unchanged because `self` is still the window.


## Plan of Work

### Milestone 1: a check that every module only uses names it has

Create `tests/test_module_names.py`. For each Python file in the repository root (the app's modules: `main.py`, `editor.py` and so on; list them with `glob`), parse it with `symtable.symtable(source, path, "exec")`. Walk every function and class scope and collect the names marked global (`symbol.is_global()`) and referenced (`symbol.is_referenced()`). Collect too the names the module itself defines at top level: assignments, `def`, `class`, `import`, `from … import`, and names bound by `for`/`with`/`except` at top level (the top-level `symtable` scope's symbols that are `is_assigned()` or `is_imported()`, plus its own `def`/`class` names). Fail with a message naming the file, function and name for any used global that is neither defined in the module nor a builtin (`dir(builtins)`). Names that are deliberately set from outside are allowed only through an explicit list in the test, which should start empty.

Run it on today's tree first. It must pass on the unchanged `main.py`. If it reports something, that is a real latent bug (a `NameError` waiting to happen): write it under `Surprises & Discoveries`, and add it to the allow list with a comment rather than fixing it in this branch. To prove the check works, add a throwaway function using an undefined name to a copy of a module and see the test fail (record the output in `Artifacts and Notes`).

### Milestone 2: move the standalone classes

Move, as whole blocks and unchanged:

`Editor` together with `DEFAULT_INDENT_STYLE`, `INDENT_STYLE_TEXT`, `EDITOR_LINE_HEIGHT_PERCENT` and `EDITOR_LINE_HEIGHT_TYPE` go to a new `editor.py`. `MarkdownHighlighter` goes to `markdown_highlighter.py`. `PreviewBridge`, `ASTRAL_CHARACTER_PATTERN`, `utf16_length`, `python_index_from_utf16`, `WINDOWS_DRIVE_PATH_PATTERN` and `PreviewBareUrlLinkifier` go to `preview_support.py`. This module must not import Qt WebEngine; `PreviewBridge` only needs `QtCore`. `FullTextIndexSignals`, `Indexer` and `FullTextSearchDialog` go to `fulltext_search_dialog.py`. `RecentFileItemDelegate` and `RecentFilesSwitcher` go to `recent_files_switcher.py`. `WorkspaceTreeItemDelegate`, `TREE_NAVIGATION_KEYS`, `TagLineEdit` and `TagCompleter` go to `sidebar_widgets.py`. `SortMode`, `ViewMode` and `format_editor_counts` stay in `main.py`; they are small and used only there.

For each new module, copy the import lines it needs from the top of `main.py` (only those it uses), then remove the block from `main.py` and import the moved names back into `main.py` with `from editor import Editor, DEFAULT_INDENT_STYLE, ...`, so everything in `main.py` that uses them keeps working. A class may use a helper that stays in `main.py` or moves to another new module. If so, import it from where it now lives. New modules must never import `main` (that would be a circular import, and `main.py` starts the app when run). Then remove imports from `main.py` that nothing in it uses any more; the Milestone 1 check does not catch unused imports, so find them with `grep -c` for each imported name, and leave any you are unsure about.

Change the tests' imports to the new modules: `tests/test_editor_smart_enter.py` imports `Editor` from `editor`, `MarkdownHighlighter` from `markdown_highlighter` and `utf16_length` from `preview_support`. `tests/test_preview_linkify.py` imports from `preview_support`. `tests/test_editor_counts.py` keeps `from main import format_editor_counts`.

After each moved module: run `python -m pytest -q`; all tests pass, including `tests/test_lazy_preview.py` and the new name check. Commit after each module or after the whole milestone, whichever keeps commits readable.

### Milestone 3: move three areas of MainWindow into mixins

First change both test drivers to patch through a helper defined at their top:

    APP_MODULES = ("main", "main_preview", "main_tree_actions", "main_theme")

    def patch_app_modules(name, value):
        for module_name in APP_MODULES:
            module = sys.modules.get(module_name) or __import__(module_name)
            if hasattr(module, name):
                setattr(module, name, value)

Use it for `QMessageBox`, `QInputDialog`, `QSettings`, `write_testlog_archive` and `extract_testlog_archive` (including where a scenario puts the original back). Before the mixin modules exist, `__import__` fails, so either create them first as empty files or skip names that do not import (`importlib.util.find_spec`). Run the tests: all pass.

Then create the mixins one at a time, in this order. Theme goes first (fewest dependencies), then preview and export, then tree actions. Each one is a new module with one class:

`main_theme.py` holds `class ThemeMixin:` with the theme and styling methods listed in `Context and Orientation`. `main_preview.py` holds `class PreviewMixin:` with the preview and export methods. `main_tree_actions.py` holds `class TreeActionsMixin:` with the tree action methods.

For each: cut the methods (whole `def` blocks, with their decorators and comments) out of `MainWindow` and paste them into the mixin class unchanged. Copy the imports they need. Add the mixin to `MainWindow`'s bases, *before* `QMainWindow`: `class MainWindow(TreeActionsMixin, PreviewMixin, ThemeMixin, QMainWindow):`. Mixin methods that use class attributes of `MainWindow` (for example `STATUS_PILL_COLORS`) refer to them as `self.STATUS_PILL_COLORS`, which keeps working through inheritance; check with `grep -n "MainWindow\." main_*.py` that no moved code names `MainWindow` directly, and if one does, change only that reference to `type(self)` and record it.

After each mixin, check three things. First, `MainWindow` has exactly the same set of methods as before: write the sorted list of names from `[n for n in dir(main.MainWindow) if callable(getattr(main.MainWindow, n))]` to a scratch file before the milestone and compare after each mixin (it must be identical). Second, the full test suite passes, including the name check and both window drivers. Third, a short offscreen smoke script opens a scratch workspace, opens a note, switches to Split view (which creates the preview), changes the theme, and renames and archives a note through the tree methods, without errors in the log.

### Milestone 4: documentation and packaged build

Update the "Repository Layout" in `AGENTS.md`: list the new modules, and say that `main.py` holds `MainWindow`'s core (setup, menus, session, open/save, disk checks, version history) while the mixins hold preview/export, tree actions and theme. Add to "Notes For Future Agents" that new code for those areas goes in the mixin modules, that test drivers patch through `patch_app_modules`, and that `tests/test_module_names.py` guards moves. Update the "Preview" section's note about where Qt WebEngine is imported (`main_preview.py`). Build the packaged app into a scratch folder (copy the tracked files there and run `SKIP_PIP_INSTALL=1 ./build.sh` with a link to `.venv`, as the previous plans did, so the installed daily app is untouched), and check that it starts and that the new modules are in `build/testlog/PYZ-00.toc`. Offer the user the optional independent review described in `AGENTS.md`. Write the retrospective.


## Concrete Steps

From the repository root `/home/daniel/workspace/testlog-editor`:

    source .venv/bin/activate
    git branch --show-current          # expect: refactor/split-main
    python -m pytest -q                # before starting: expect 316 passed
    wc -l main.py                      # before: 7139

Method list snapshot before Milestone 3 (repeat the second command after each mixin and diff):

    QT_QPA_PLATFORM=offscreen python -c "import main; print('\n'.join(sorted(n for n in dir(main.MainWindow) if callable(getattr(main.MainWindow, n)))))" > /tmp/claude-1000/s/556679989445/scratchpad/split/methods-before.txt

Expected at the end: `python -m pytest -q` passes, with the 316 existing tests plus the name check, and `wc -l main.py` shows about 2,500.


## Validation and Acceptance

Accepted when all of the following hold. The full test suite passes, and the only test changes are import lines, the drivers' patch helper, and the new name check. The name check fails on a deliberately broken copy, which proves it works. `MainWindow` has the same set of methods before and after. `import main` still does not load Qt WebEngine. The offscreen smoke script of Milestone 3 runs without errors. The packaged build of the branch starts. By hand, the user's daily flow is unchanged in the app from source with scratch settings: open a note, type, see autosave, switch to Split and Preview, right-click a note and rename it, switch theme, and open Version History.


## Idempotence and Recovery

Every milestone is a sequence of moves, each followed by a test run, so a failed step is found right away. If a move goes wrong, `git checkout -- main.py <new module>` returns to the last commit. Nothing touches the user's notes or settings. Scripts and smoke checks use scratch folders under `/tmp/claude-1000/s/556679989445/scratchpad/split/`.


## Artifacts and Notes

Milestone 1, the check on a copy of `main.py` without `import base64`:

    [('MainWindow._embed_images_as_base64.replace_src', 'base64'), ('MainWindow._transform_editor_base64_encode', 'base64')]


## Interfaces and Dependencies

No new dependencies. New modules, none of which imports `main`:

    editor.py                 Editor, DEFAULT_INDENT_STYLE, INDENT_STYLE_TEXT, EDITOR_LINE_HEIGHT_PERCENT, EDITOR_LINE_HEIGHT_TYPE
    markdown_highlighter.py   MarkdownHighlighter
    preview_support.py        PreviewBridge, ASTRAL_CHARACTER_PATTERN, utf16_length, python_index_from_utf16,
                              WINDOWS_DRIVE_PATH_PATTERN, PreviewBareUrlLinkifier
    fulltext_search_dialog.py FullTextIndexSignals, Indexer, FullTextSearchDialog
    recent_files_switcher.py  RecentFileItemDelegate, RecentFilesSwitcher
    sidebar_widgets.py        WorkspaceTreeItemDelegate, TREE_NAVIGATION_KEYS, TagLineEdit, TagCompleter
    main_theme.py             class ThemeMixin
    main_preview.py           class PreviewMixin
    main_tree_actions.py      class TreeActionsMixin

In `main.py`:

    class MainWindow(TreeActionsMixin, PreviewMixin, ThemeMixin, QMainWindow)

Test files: `tests/test_module_names.py` (new); import lines in `tests/test_editor_smart_enter.py` and `tests/test_preview_linkify.py`; `patch_app_modules` in `tests/_disk_conflict_driver.py` and `tests/_history_driver.py`.
