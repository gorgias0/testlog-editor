"""Each note keeps earlier versions while it is edited (docs/plans/version-history.md).

The scenarios drive a real MainWindow, so they run in a separate process
(tests/_history_driver.py) with scratch settings and a scratch workspace.
"""

import json
import os
import subprocess
import sys

import pytest


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DRIVER = os.path.join(REPO_ROOT, "tests", "_history_driver.py")

SCENARIOS = [
    "first_save_keeps_the_text_from_before",
    "autosaves_within_ten_minutes_add_nothing",
    "ten_minutes_later_adds_one",
    "reopening_counts_as_a_new_start",
    "session_start_is_kept_through_a_long_session",
    "pin_ends_with_the_session",
    "status_change_records_nothing",
    "pin_survives_a_reload",
    "reload_without_the_pin_starts_again",
    "big_paste_keeps_a_version_at_once",
    "history_survives_status_change_rename_and_move",
    "status_change_of_a_closed_note_keeps_history",
    "conflict_copy_keeps_history",
    "failed_save_leaves_no_phantom_version",
    "old_file_without_history_works",
    "failed_save_with_a_full_history_keeps_all_ten",
    "history_error_does_not_block_saving",
    "restore_keeps_text_typed_just_before",
    "window_lists_current_and_versions",
    "restore_puts_text_back_and_keeps_the_replaced_text",
    "ctrl_z_undoes_a_restore",
    "restore_brings_back_images",
    "history_from_the_sidebar_opens_the_note",
    "compare_fills_the_diff_window",
    "window_follows_the_open_note",
]


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    scratch = tmp_path_factory.mktemp("note_history")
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
