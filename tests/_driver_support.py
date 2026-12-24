"""Shared by the window test drivers (tests/_disk_conflict_driver.py, tests/_history_driver.py).

Not collected by pytest (no test_ prefix).
"""

import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _app_modules():
    # Every loaded module that is one of the app's own files (main.py, its mixins, editor.py, ...).
    for module in list(sys.modules.values()):
        path = getattr(module, "__file__", None)
        if path and os.path.dirname(os.path.abspath(path)) == REPO_ROOT:
            yield module


def patch_app_modules(name, value):
    """Replace `name` in every app module that imported it (call after `import main`).

    Replacing a name on one module only reaches code in that module, and the window's code is
    spread over main.py, its mixins and other modules (docs/plans/split-main.md). The module that
    defines the name keeps its own (patching testlog_archive.write_testlog_archive itself would
    also replace it for code that must stay real).
    """
    if "main" not in sys.modules:
        raise RuntimeError("import main before patching, so every app module is loaded")
    for module in _app_modules():
        if not hasattr(module, name):
            continue
        current = getattr(module, name)
        if getattr(current, "__module__", None) == module.__name__ and getattr(value, "__module__", None) != module.__name__:
            continue
        setattr(module, name, value)
