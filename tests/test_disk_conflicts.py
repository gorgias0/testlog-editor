"""The open note is never overwritten when it changed elsewhere (docs/plans/data-loss-protection.md).

The scenarios drive a real MainWindow, so they run in a separate process
(tests/_disk_conflict_driver.py) with scratch settings and a scratch workspace.
"""

import json
import os
import subprocess
import sys

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DRIVER = os.path.join(REPO_ROOT, "tests", "_disk_conflict_driver.py")

SCENARIOS = [
    "keep_mine_keeps_both",
    "use_the_other_version_keeps_both",
    "decide_later_never_overwrites",
    "missing_note_can_be_saved_again",
    "half_written_note_is_retried_without_a_dialog",
    "no_false_conflicts_after_status_rename_move_touch",
    "windows_line_endings_are_not_a_conflict",
    "two_windows_on_one_note_keep_both",
    "ctrl_s_without_changes_reloads_instead_of_asking",
    "rename_stops_when_the_save_is_declined",
    "change_while_opening_is_not_overwritten",
    "watcher_reloads_an_unedited_note",
    "watcher_ignores_our_own_saves",
    "watcher_asks_at_once_when_both_changed",
    "watcher_waits_while_another_window_is_in_front",
]


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    scratch = tmp_path_factory.mktemp("disk_conflicts")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    # Linux: keep Qt's own settings and data lookups inside the scratch folder too.
    env.update(XDG_CONFIG_HOME=str(scratch / "cfg"), XDG_DATA_HOME=str(scratch / "data"))
    run = subprocess.run(
        [sys.executable, DRIVER, str(scratch)], cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=300
    )
    found = {}
    for line in run.stdout.splitlines():
        if line.startswith("{"):
            entry = json.loads(line)
            found[entry["name"]] = entry
    if not found:
        pytest.fail(f"driver produced no results (exit {run.returncode}):\n{run.stderr[-3000:]}")
    return found


@pytest.mark.parametrize("name", SCENARIOS)
def test_scenario(results, name):
    assert name in results, f"scenario {name} did not run"
    assert results[name]["ok"], results[name]["detail"]
