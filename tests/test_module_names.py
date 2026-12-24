"""Every app module only uses names it defines, imports or gets from builtins.

Guards moving code between modules (docs/plans/split-main.md): a moved function that still
refers to a name left behind in its old module would only fail with a NameError when it runs,
which a test may never reach. Uses only the standard library (symtable), no linter.
"""

import builtins
import glob
import os
import symtable

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULE_IMPLICIT = {"__file__", "__spec__", "__doc__", "__builtins__", "__loader__", "__package__", "__path__"}
BUILTIN_NAMES = set(dir(builtins)) | MODULE_IMPLICIT

# Names a module may use without defining them, with the reason. Keep empty unless needed.
ALLOWED = {}


def _app_modules():
    return sorted(
        path for path in glob.glob(os.path.join(REPO_ROOT, "*.py")) if not os.path.basename(path).startswith("_build_info")
    )


def _module_level_names(table):
    names = set()
    for symbol in table.get_symbols():
        if symbol.is_assigned() or symbol.is_imported() or symbol.is_namespace():
            names.add(symbol.get_name())
    return names


def _declared_global_assignments(table):
    names = set()
    for child in table.get_children():
        for symbol in child.get_symbols():
            if symbol.is_declared_global() and symbol.is_assigned():
                names.add(symbol.get_name())
        names |= _declared_global_assignments(child)
    return names


def _global_uses(table, where):
    """(scope path, name) for every name a nested scope reads from module level."""
    uses = []
    for child in table.get_children():
        path = f"{where}.{child.get_name()}" if where else child.get_name()
        for symbol in child.get_symbols():
            if symbol.is_referenced() and symbol.is_global():
                uses.append((path, symbol.get_name()))
        uses += _global_uses(child, path)
    return uses


def undefined_names(path):
    with open(path, encoding="utf-8") as f:
        source = f.read()
    top = symtable.symtable(source, path, "exec")
    defined = _module_level_names(top) | _declared_global_assignments(top) | BUILTIN_NAMES
    allowed = ALLOWED.get(os.path.basename(path), set())
    problems = []
    for symbol in top.get_symbols():
        name = symbol.get_name()
        if symbol.is_referenced() and name not in defined and name not in allowed:
            problems.append(("<module>", name))
    for scope, name in _global_uses(top, ""):
        if name not in defined and name not in allowed:
            problems.append((scope, name))
    return sorted(set(problems))


@pytest.mark.parametrize("path", _app_modules(), ids=os.path.basename)
def test_module_uses_only_names_it_has(path):
    problems = undefined_names(path)
    assert not problems, "\n".join(f"{os.path.basename(path)}: {scope} uses undefined {name!r}" for scope, name in problems)


def test_the_check_finds_an_undefined_name(tmp_path):
    broken = tmp_path / "broken.py"
    broken.write_text(
        "import os\n\nclass Thing:\n    def method(self):\n        return os.sep + helper_left_behind()\n",
        encoding="utf-8",
    )
    assert undefined_names(str(broken)) == [("Thing.method", "helper_left_behind")]
