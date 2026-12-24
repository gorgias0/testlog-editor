# Start faster by creating the preview only when it is first shown

This ExecPlan is a living document. The sections `Progress`, `Surprises & Discoveries`, `Decision Log`, and `Outcomes & Retrospective` must be kept up to date as work proceeds.

This document must be maintained in accordance with `tests/PLANS.md` (the ExecPlan rules for this repository; the file lives in the `tests/` folder even though `AGENTS.md` refers to it simply as `PLANS.md`).


## Purpose / Big Picture

The user opens TestLog Editor every day and finds that starting it feels slow, especially the first launch after the computer has started. Most of that time is not spent in the app's own Python code but in loading Qt WebEngine, the copy of the Chromium browser engine that Qt ships and that this app uses to draw the Markdown preview. Its main library, `libQt6WebEngineCore.so.6`, is 195 MB on Linux; when it is not already in the operating system's disk cache, reading it from disk can take seconds. The app loads it, creates the preview, starts Chromium's helper processes and renders the open note into the preview on every launch, even though the user works in Edit mode (`view_mode=single`), where the preview is hidden.

After this change the preview, and with it all of Qt WebEngine, is created the first time it is needed: when the user switches to Split or Preview (toolbar switch, Ctrl+E, F11, Ctrl+Shift+E, View > Split View) or exports a PDF. A launch in Edit mode never loads Qt WebEngine, so the window appears sooner, uses less memory, and no `QtWebEngineProcess` helper processes run. The first switch to Split or Preview in a session takes a moment longer than today (the cost moves there), and after that everything behaves exactly as before. Users whose saved view is Split still get the preview at launch, as today.

As a side effect, typing in Edit mode no longer renders the note to HTML every 300 milliseconds for a preview nobody sees; the preview is brought up to date when it is shown.

How to see it working: with the saved view in Edit mode, start `python main.py`; the window appears and `ps` shows no `QtWebEngineProcess` child. Click Split in the toolbar: the preview appears with the open note rendered, in the current theme, and follows typing and scrolling as before.


## Progress

- [x] (2026-12-24) Startup measured and plan written (see `Surprises & Discoveries` for the numbers).
- [x] (2026-12-24) Milestone 1 (prototype): Qt WebEngine imported after `QApplication` exists, view created, `<p>hello</p>` loaded and read back, with and without `AA_ShareOpenGLContexts`, on offscreen, Wayland and X11 (xcb); no warnings from Qt WebEngine in any case. Accepted. Windows not tested here (see `Surprises & Discoveries`).
- [x] (2026-12-24) Milestone 2: `preview_view.py` holds `PreviewPage`, the security settings, `create_web_view` and the WebEngine action helpers; `main.py` no longer imports Qt WebEngine at the top; `MainWindow._ensure_preview`, `_preview_shown`, `_style_preview`; `update_preview` only marks a hidden preview stale; guards in the shell/content/scroll helpers; PDF export and the preview context menu import `preview_view` when used; `AA_ShareOpenGLContexts` set in `__main__`. New `tests/test_lazy_preview.py` failed before (`assert 'True' == 'False'`) and passes after; 228 passed.
- [x] (2026-12-24) Milestone 3: scripted UI check, 24 checks passed (see `Artifacts and Notes`); found and fixed the Tab order losing the preview after its first load (see `Surprises & Discoveries`); before/after startup and first-Split measurements recorded.
- [x] (2026-12-24) Milestone 4: `SKIP_PIP_INSTALL=1 ./build.sh` succeeded with no change to `testlog.spec` (PyInstaller found the imports inside functions); the packaged app started offscreen with Split saved runs 2 `QtWebEngineProcess` children and with Edit saved runs none, and logs no errors. `AGENTS.md` (new "Preview" section, `preview_view.py` in the layout) and `README.md` updated; 228 passed; retrospective written.
- [x] (2026-12-24) The user ran the app on the Linux desktop (Wayland) twice from source, used the preview including a link to the browser, and approved: "works fine". Committed on the branch `feature/lazy-preview`.
- [ ] Remaining: check on Windows, an optional cold-start comparison (see `Validation and Acceptance`), and merging the branch into `main` (the user's call).


## Surprises & Discoveries

- Observation: on a warm start (libraries already in the disk cache) the app's own work is small; the editor is drawn about 0.8 s after the process starts. Measured on the user's Linux machine with `QT_QPA_PLATFORM=offscreen`, a copy of the user's settings and of their 10-note workspace:

        109 ms  import QtWidgets
        287 ms  import main (incl. WebEngine, markdown)
        488 ms  QApplication
       1034 ms  MainWindow()   (with cProfile running; about 290 ms without)
       1559 ms  preview loaded

- Observation: skipping only the preview rendering (but still importing Qt WebEngine and creating the view) moved the first paint of the editor from about 800 ms to about 730 ms and lowered the main process's peak memory from 328 MB to 290 MB. The bigger expected gain, not loading the 195 MB library at all, matters most on a cold start and could not be measured without root (clearing the disk cache needs `sudo`).
- Observation: creating `QWebEngineView()` itself returns in under 1 ms; the expensive parts are loading the library (at import) and starting Chromium's processes (at the first `setHtml`). So the import, not just the construction, must move.
- Observation (Milestone 1): with PySide6 6.11.1 on Linux, importing Qt WebEngine after the `QApplication` exists works with or without `AA_ShareOpenGLContexts`, and Qt prints no warning either way; the late import takes 23–36 ms when the library is in the disk cache. The attribute is still set, because Qt's documentation requires it for a late import and other platforms or GL drivers may depend on it. Windows was not available from this Linux machine; the user's check on Windows is part of Milestone 4.
  Evidence (scratch script: set attribute or not, create `QApplication`, import, create view with `WA_DontShowOnScreen`, `setHtml("<p>hello</p>")`, read `document.body.innerText`):

        platform=offscreen        share=no   late import: 35 ms  loadFinished True text: 'hello'
        platform=offscreen        share=yes  late import: 36 ms  loadFinished True text: 'hello'
        platform=wayland          share=no   late import: 23 ms  loadFinished True text: 'hello'
        platform=wayland          share=yes  late import: 26 ms  loadFinished True text: 'hello'
        platform=xcb              share=no   late import: 34 ms  loadFinished True text: 'hello'
        platform=xcb              share=yes  late import: 25 ms  loadFinished True text: 'hello'

  (Offscreen also prints "This plugin does not support createPlatformVulkanInstance"; that comes from the offscreen platform, not from the late import.)
- Observation (Milestone 3): after the change the Tab order went editor → toolbar instead of editor → preview. When a `QWebEngineView` loads its first page it creates an inner widget and makes it its focus proxy, which takes the view out of the focus chain set earlier by `setTabOrder`. Before the change this happened during `_setup_ui`, before the focus chain was set, so it never showed. Fix: `_on_preview_loaded` calls `self.setTabOrder(self.editor, self.preview)` (harmless when the order is already right).
  Evidence (focus chain after the editor, offscreen):

        right after _ensure_preview:  editor -> QWidget -> QWebEngineView* -> QToolButton
        after the first load:         editor -> QWidget -> QToolButton -> QToolBar
        old code / after the fix:     editor -> QWidget -> QWebEngineView* -> QWidget* -> QToolButton

- Observation: offscreen runs print about a dozen Chromium errors ("Unable to initialize SkSurface", "context is marked as lost") once the preview loads. The old code prints the same number in the same situation; they come from Chromium's GPU code on the offscreen platform and do not affect rendering (the checks read the rendered text back).
- Observation: a scripted run that switches to Split saves `view_mode=split` to its settings, so the next run of the same script starts in Split with the preview already loaded. Reset `view_mode=single` in the scratch `.conf` before each run when measuring the first switch.
- Observation: the version lookup (`version.get_version_info`, three `git` calls) costs about 17 ms at startup from source and is cached; not worth changing in this plan.


## Decision Log

- Decision: keep Python and PySide6; do not rewrite the app in Rust for speed.
  Rationale: the measured startup cost is Qt and Chromium loading, not Python. A Rust app with a webview preview would load a comparable engine; deferring the preview gets most of the benefit for a small, targeted change.
  Date/Author: 2026-12-24 / Daniel Lindkvist (agreed with Claude's recommendation).
- Decision: create the preview lazily rather than replacing it with a lighter widget such as `QTextBrowser`.
  Rationale: the preview relies on JavaScript (clickable task-list checkboxes through `QWebChannel`, code-block copy buttons, scroll syncing via `window.setPreviewScrollRatio`) and on Chromium's CSS; `QTextBrowser` supports only a small HTML subset and would change how notes look and behave.
  Date/Author: 2026-12-24 / Claude.
- Decision: put the WebEngine-dependent classes (`PreviewPage`, the security settings and the view construction) in a new module `preview_view.py` that `main.py` imports only inside functions.
  Rationale: `PreviewPage` subclasses `QWebEnginePage`, so as long as it is defined at the top level of `main.py`, importing `main.py` loads Qt WebEngine. A separate module keeps every WebEngine import in one place and makes "does `import main` load WebEngine?" easy to test.
  Date/Author: 2026-12-24 / Claude.
- Decision: set `Qt.ApplicationAttribute.AA_ShareOpenGLContexts` before creating `QApplication` in `main.py`'s `__main__` block.
  Rationale: Qt WebEngine requires either being imported before the `QApplication` exists or this attribute being set before; with a lazy import only the attribute is possible. Milestone 1 verifies this.
  Date/Author: 2026-12-24 / Claude.
- Decision: while the preview is hidden (or not yet created), `update_preview` only marks the preview as out of date; showing the preview renders it.
  Rationale: avoids rendering Markdown every 300 ms during typing for a hidden view, and is needed anyway because the view may not exist.
  Date/Author: 2026-12-24 / Claude.


## Outcomes & Retrospective

(2026-12-24, after Milestone 4.) The app now starts in Edit mode without loading Qt WebEngine. On a warm start the editor is drawn after about 0.39 s instead of 0.60 s, the main process peaks at about 100 MB instead of 268 MB, and the two Chromium helper processes no longer start. The first switch to Split or Preview in a session pays the deferred cost (window busy about 0.22 s, preview shown after about 0.34 s); later switches are instant, and launches with Split saved behave as before. Typing in Edit mode no longer renders the note to HTML for a hidden preview.

The cold-start gain, the main reason for the work, is expected to be larger than the warm numbers because the 195 MB WebEngine library is no longer read from disk at launch, but it is not measured yet: it needs `sudo` to clear the disk cache (see `Validation and Acceptance`). Windows was not tested from this machine.

Lesson: moving widget creation later changes when Qt does its own internal set-up (here, the web view's focus proxy), so anything set once at start-up around that widget, such as the Tab order, has to be checked again. The scripted check caught it; a static review of the diff would not have.


## Context and Orientation

TestLog Editor is a PySide6 (the official Python bindings for the Qt toolkit) desktop Markdown editor. Almost all of the window lives in `main.py` in the class `MainWindow`. The app is launched by the block `if __name__ == "__main__":` at the end of `main.py`, which creates the `QApplication` (Qt's application object; there must be exactly one, and it must exist before any window), creates `MainWindow()` and shows it.

The window has a sidebar (file tree), and to its right `self.inner_splitter`, a `QSplitter` holding `self.editor_panel` (the editor, class `Editor`) and `self.preview`. The preview is a `QWebEngineView`: a widget that shows web pages using Qt WebEngine, Qt's embedded Chromium. Chromium runs its rendering in separate helper processes named `QtWebEngineProcess`, started when the first page is loaded.

Today, at the top of `main.py` (around lines 34–36):

    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWebEngineCore import QWebEngineContextMenuRequest, QWebEnginePage, QWebEngineSettings
    from PySide6.QtWebChannel import QWebChannel

These are the only imports of Qt WebEngine in the repository (`main.py` has about 20 references to WebEngine names; no other module uses them). The names are used in:

`PreviewPage(QWebEnginePage)` (around line 1277), a page subclass that blocks clicks on `file:` links and opens other links in the system browser. `PreviewBridge(QObject)` right after it is a plain QObject exposed to the page's JavaScript through `QWebChannel` (Qt's bridge that lets page JavaScript call Python slots); it does not need WebEngine itself.

`MainWindow._configure_web_view_security(web_view, *, allow_javascript=False)` (around line 2545), which sets `QWebEngineSettings` attributes on a view.

`MainWindow._setup_ui` (the preview part is around lines 3999–4024), which creates `self.preview`, sets its page, security, link-hover signal, `QWebChannel` with `PreviewBridge`, `loadFinished` → `_on_preview_loaded`, the custom context menu, a Copy action (`self.preview_copy_action`), calls `self._load_preview_shell(force=True)`, and adds the view to `self.inner_splitter`. Later in `_setup_ui` (around 4127 and 4151) the preview gets `StrongFocus` and is the last widget in the Tab focus chain after `self.editor`.

`MainWindow._apply_theme` (around line 2942) restyles the preview `if hasattr(self, "preview")`.

The view-switching methods `toggle_editor_preview`, `set_split_mode` and `set_view` (around lines 4412–4458) call `self.preview.setVisible(...)` and `self.update_preview()`. `self.view_mode` is `ViewMode.SINGLE` (one pane: Edit, or Preview when `editor_panel` is hidden) or `ViewMode.SPLIT`. Only `view_mode` is saved in `QSettings` (`view_mode=single` or `split`); whether Single shows Edit or Preview is not saved, so a Single launch always shows Edit. `MainWindow.__init__` calls `set_split_mode(self.view_mode == ViewMode.SPLIT)` before the window is shown.

`focus_editor_panel` (around line 4205) focuses the preview when the editor is hidden.

The preview pipeline (around lines 5902–5990 and 6299–6330): `self.timer` (300 ms, restarted on every `textChanged`) calls `update_preview`, which computes `self._pending_preview_scroll_ratio` and `self._pending_preview_body_html` (Markdown rendered to HTML by `_build_preview_body_html`), then calls `_load_preview_shell()` (loads the page skeleton with styles and scripts via `self.preview.setHtml(...)` when the session folder, theme or language changed; tracked by `self._preview_loaded`, `self._preview_base_url`, `self._preview_shell_key`, which `_new_session` resets) and `_apply_preview_content()` (pushes the body HTML in with `runJavaScript`). `_on_preview_loaded` runs when the skeleton finishes loading. `_sync_preview_scroll` (connected to the editor's vertical scrollbar) and `_set_preview_scroll_ratio` scroll the preview. `update_preview` is also called from `_set_theme_mode`, `new_file`-style code (around 6048), `open_testlog` (around 6090) and `toggle_checkbox_from_preview`.

`_show_preview_context_menu` (around line 6551) uses `QWebEngineContextMenuRequest` and `QWebEnginePage.WebAction`.

`export_pdf` and `_on_page_loaded` (around lines 6655–6690) create a separate, never-shown `QWebEngineView` (`self._web_view`) to print the note to PDF.

Line numbers drift; search for the names.

Packaging: `testlog.spec` (PyInstaller) finds imports by scanning the bytecode of every module, including imports inside functions, so moving imports into functions should keep Qt WebEngine in the build; Milestone 4 checks this.

Testing conventions in this repo (from `AGENTS.md`): unit tests run with `python -m pytest` in the virtual environment; UI behaviour is checked with throwaway scripts that drive `MainWindow` with `QT_QPA_PLATFORM=offscreen` and with `XDG_CONFIG_HOME`, `XDG_DATA_HOME` and `TMPDIR` pointed at a scratch folder so the user's real settings and files are untouched.


## Plan of Work

Milestone 1 (prototype) proves the one real risk: that Qt WebEngine works when imported after the `QApplication` exists. Write a scratch script (not committed) that sets `QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)`, creates a `QApplication`, then imports `PySide6.QtWebEngineWidgets`, creates a `QWebEngineView`, shows it, loads `<p>hello</p>` with `setHtml`, and waits for `loadFinished(True)`. Run it once with the attribute and once without, both offscreen and on the real display (the user's desktop session; the window may be shown briefly). Record in `Surprises & Discoveries` what Qt prints in each case. Accept the milestone when the version with the attribute loads the page with no warning. If it does not, stop and record the finding in the `Decision Log`: the fallback is to keep the top-level import and only defer creating the view and loading the page, which still saves the preview rendering and Chromium's processes but not the library loading.

Milestone 2 makes the change in the app.

Create `preview_view.py` holding everything that needs WebEngine: move `PreviewPage` there unchanged; move the body of `_configure_web_view_security` there as a module function `configure_web_view_security(web_view, *, allow_javascript=False)`; add `create_web_view(*, allow_javascript=False, page_class=None)` that builds a `QWebEngineView`, sets the page if given, and applies the security settings; add `copy_web_action()`, `copy_image_web_action()` returning `QWebEnginePage.WebAction.Copy` and `CopyImageToClipboard`, and `is_image_context_request(request)`; and re-export `QWebChannel`. Keep `PreviewBridge` in `main.py` (it is a plain QObject).

In `main.py`, delete the three top-level WebEngine/WebChannel imports. In `__main__`, before `QApplication(sys.argv)`, add `QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)` (import `QCoreApplication` from `PySide6.QtCore`), with a comment saying it is required because Qt WebEngine is imported late.

In `MainWindow.__init__` set `self.preview = None` next to the other preview fields, and add `self._preview_stale = True`. In `_setup_ui`, replace the preview block with nothing except a comment; the inner splitter then holds only `editor_panel` at launch. Remove `self.preview` from the focus-policy line and from the end of the focus chain. Keep the `inner_splitter.restoreState` calls: restoring a two-pane state onto one pane is harmless, and `set_split_mode` restores `inner_splitter_sizes` again after the preview is added.

Add `MainWindow._ensure_preview(self)`: if `self.preview` is not `None`, return it. Otherwise `import preview_view` inside the method, build the view exactly as the old `_setup_ui` block did (page, security with JavaScript on, link hover, `QWebChannel` with `PreviewBridge`, `loadFinished`, context menu, Copy action using `preview_view.copy_web_action()`), set `StrongFocus`, add it to `self.inner_splitter` as the second widget, call `self.setTabOrder(self.editor, self.preview)`, apply the theme colours by calling a new small helper `_style_preview(palette)` (extracted from the preview lines in `_apply_theme`), reset `self._preview_loaded = False`, and return it. Make `_apply_theme` call `_style_preview` only when `self.preview is not None` (replacing the `hasattr` check, which would be true for `None`).

Add `MainWindow._preview_shown(self)` returning `self.preview is not None and not self.preview.isHidden()` (use `isHidden`, not `isVisible`, because view switching also runs before the window is shown). Change `update_preview` so that after `self.timer.stop()` it does `if not self._preview_shown(): self._preview_stale = True; return`; otherwise it does today's work and sets `self._preview_stale = False`. Guard `_load_preview_shell`, `_apply_preview_content`, `_set_preview_scroll_ratio` and `_sync_preview_scroll`'s call to `_set_preview_scroll_ratio` with `if self.preview is None: return` (the scroll ratio is still recorded in `_pending_preview_scroll_ratio`, so it is applied when the preview loads). In `toggle_editor_preview` and `set_split_mode`, call `self._ensure_preview()` before `self.preview.setVisible(True)`; on the hiding paths use `if self.preview is not None: self.preview.setVisible(False)`. Both showing paths already call `update_preview()` after making the preview visible, which renders it. `focus_editor_panel` only reaches the preview when the editor is hidden, which means the preview was shown and exists; add a `None` check anyway for safety.

In `_show_preview_context_menu`, use `preview_view.is_image_context_request(request)` and the `preview_view` action helpers, importing `preview_view` inside the method. In `export_pdf`, replace `QWebEngineView()` plus `_configure_web_view_security` with `preview_view.create_web_view()` (imported inside the method); `_on_page_loaded` and `_on_pdf_done` stay the same. Delete `MainWindow._configure_web_view_security`. Search `main.py` for `QWebEngine`, `QWebChannel` and `self.preview` afterwards: every remaining use of `self.preview` must be either inside `_ensure_preview`, behind a `None` check, or on a path that only runs after `_ensure_preview`.

Add `tests/test_lazy_preview.py` with one test that runs `python -c "import sys, main; print(any(m.startswith('PySide6.QtWebEngine') for m in sys.modules))"` in a subprocess (`sys.executable`, working directory the repository root, environment with `QT_QPA_PLATFORM=offscreen`) and asserts the output is `False`. A subprocess is needed because other tests in the same pytest run may already have imported WebEngine. It fails before this milestone (prints `True`) and passes after.

Milestone 3 checks the behaviour with a scripted UI run (see `Validation and Acceptance`) and repeats the startup measurement from `Surprises & Discoveries` for comparison.

Milestone 4 runs `./build.sh` and starts the packaged app from `dist/TestLog Editor/`, switching to Split to prove the packaged build still contains Qt WebEngine. If PyInstaller left it out, add `"PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineCore", "PySide6.QtWebChannel"` to `hiddenimports` in `testlog.spec`. Then add a short paragraph to `AGENTS.md` (a "Preview" note: the preview is created on first use by `_ensure_preview`; never import Qt WebEngine at the top of `main.py`; check `self.preview is None`; WebEngine code goes in `preview_view.py`), and mention faster startup in Edit mode in `README.md` if it lists such behaviour.


## Concrete Steps

All commands run from the repository root, `/home/daniel/workspace/testlog-editor`, with the virtual environment active:

    source .venv/bin/activate

Before editing, check for local work in progress:

    git status --short

Run the tests before and after each milestone:

    python -m pytest -q

Expected after Milestone 2: all earlier tests pass plus the new `tests/test_lazy_preview.py` (one more test than before). Before Milestone 2 the new test fails with `assert 'True' == 'False'`.

Scratch folder for scripted checks (throwaway scripts and copies of data live here, never in the repository):

    S=$(mktemp -d)
    mkdir -p "$S/cfg/TestLog Editor" "$S/data" "$S/tmp"
    cp -r <a workspace with a few .testlog notes> "$S/ws"
    printf '[General]\nlast_workspace=%s\nview_mode=single\n' "$S/ws" > "$S/cfg/TestLog Editor/TestLog Editor.conf"
    XDG_CONFIG_HOME=$S/cfg XDG_DATA_HOME=$S/data TMPDIR=$S/tmp QT_QPA_PLATFORM=offscreen python -u $S/check.py

Startup measurement (record results in `Artifacts and Notes`): a script that prints `time.perf_counter()` offsets after importing `main`, after `QApplication`, after `MainWindow()`, and when the editor's viewport receives its first `QEvent.Paint`, run three times each with `view_mode=single` and `view_mode=split`.


## Validation and Acceptance

Unit tests: `python -m pytest -q` passes, including `tests/test_lazy_preview.py`.

Scripted UI check (offscreen, scratch settings with `view_mode=single`, a workspace with at least one note containing a task list `- [ ] item`, a fenced code block and a link):

After `MainWindow()` and `show()`, `window.preview is None` and no module name in `sys.modules` starts with `PySide6.QtWebEngine`. Type into the editor and wait 500 ms: still `None` (typing does not create it).

Call `window.set_view("split")`: `window.preview` exists and is visible; wait for `loadFinished`; `window.preview.page().runJavaScript("document.getElementById('preview-content').innerText", callback)` returns text containing the note's words. Type a new word, wait 500 ms, run the same check: the word appears.

Call `window.set_view("edit")` then `window.toggle_editor_preview()` (Ctrl+E): Preview-only mode shows the rendered note; `window.focus_editor_panel()` focuses the preview.

Switch theme with `window._set_theme_mode("dark")` while in Edit mode, then `set_view("split")`: the preview background is the dark palette's `panel_bg`. Repeat starting in dark and switching to light.

Toggle a task-list checkbox from the preview by calling `window.toggle_checkbox_from_preview(0, True)`: the editor line becomes `- [x] item`.

Restart with `view_mode=split` saved: `window.preview` exists right after `MainWindow()` and the splitter shows both panes at the saved sizes.

Export a PDF with `QFileDialog.getSaveFileName` replaced in the script by a function returning `($S/out.pdf, "")`: the file exists and is larger than 1 KB.

Manual check on the real desktop (the user): launch `python main.py` in Edit mode; `ps -ef | grep QtWebEngineProcess` shows nothing for this app. Click Split: preview appears and follows typing and scrolling; right-click in it shows the copy menu; clicking a checkbox in the preview ticks it in the editor; Tab from the editor reaches the preview. To compare cold starts, run `sudo sh -c 'sync; echo 3 > /proc/sys/vm/drop_caches'` before launching, once on the old commit and once on the new one, and time until the window appears.


## Idempotence and Recovery

All edits are ordinary source changes on a branch; `git diff` shows them and `git checkout -- <file>` undoes one. Scripted checks use a scratch copy of settings and workspace, so they can be run any number of times and never touch the user's real `~/.config/TestLog Editor` or their notes. If Milestone 1 shows that a late import does not work, the fallback in `Plan of Work` keeps every later step valid except the unit test, which would then be dropped and the reason logged.


## Artifacts and Notes

Startup numbers before the change are in `Surprises & Discoveries`.

Startup in Edit mode, warm disk cache, offscreen, copy of the user's settings and 10-note workspace, four runs each (`MainWindow() done` and `editor painted` are milliseconds since the process started; `maxrss` is the main process only, the Chromium helper processes come on top):

    before  import main 276–347 ms | MainWindow() done 542–623 ms | editor painted 564–644 ms | maxrss 268 MB | QtWebEngineProcess children 2
    after   import main 251–315 ms | MainWindow() done 341–401 ms | editor painted 363–424 ms | maxrss 100 MB | QtWebEngineProcess children 0

First switch to Split after an Edit-mode launch (new code): the window is busy for 209–233 ms and the rendered preview is there after 321–344 ms; later switches take about 3 ms.

Scripted UI check (offscreen, scratch settings and a one-note workspace with a task list, a code block and a link), all PASS:

    note opened at launch; Edit mode: no preview after launch; Edit mode: Qt WebEngine not imported;
    typing in Edit mode does not create the preview; Split: preview created and both panes shown;
    Split: splitter sizes [565, 564]; Split: preview shows the note including text typed while hidden;
    Split: typing updates the preview; Split: switch shows Split; Edit: preview hidden again, editor shown;
    Edit: typing marks the hidden preview as stale; Ctrl+E: preview-only mode;
    Ctrl+E: preview brought up to date when shown; Ctrl+E: switch shows Preview;
    focus_editor_panel focuses the preview; Ctrl+E again: back to the editor;
    theme dark: page background #22272e; theme light: page background #ffffff;
    checkbox toggled from preview ticks the editor line; Tab order: editor (and its viewport) -> preview;
    PDF export wrote 30808 bytes;
    restart with split saved: preview exists and shown at launch, note rendered, both panes have width [563, 562]


## Interfaces and Dependencies

No new dependencies. New module `preview_view.py` (imported only inside functions of `main.py`), providing:

    class PreviewPage(QWebEnginePage)               # moved unchanged from main.py
    def configure_web_view_security(web_view, *, allow_javascript=False) -> None
    def create_web_view(*, allow_javascript=False, page_class=None) -> QWebEngineView
    def copy_web_action() -> QWebEnginePage.WebAction
    def copy_image_web_action() -> QWebEnginePage.WebAction
    def is_image_context_request(request) -> bool
    QWebChannel                                      # re-exported from PySide6.QtWebChannel

New or changed in `main.MainWindow`:

    self.preview: QWebEngineView | None              # None until first shown
    self._preview_stale: bool
    def _ensure_preview(self) -> QWebEngineView
    def _preview_shown(self) -> bool
    def _style_preview(self, palette: dict) -> None
    # removed: _configure_web_view_security (moved to preview_view)

New test file `tests/test_lazy_preview.py`.


Revision note (2026-12-24): Milestones 1–4 carried out; progress, discoveries (late import works without warnings; Tab order fix; offscreen GPU messages; settings leaking between scripted runs), measurements and the retrospective added. No change to the planned design was needed apart from the Tab order fix in `_on_preview_loaded`.
