import os
from datetime import datetime

import pytest

from note_disk_guard import (
    DiskBaseline,
    DiskState,
    baseline_after_write,
    check_note_on_disk,
    conflict_copy_path,
    file_signature,
    read_baseline,
)
# Imported under another name: pytest would try to collect a class named Test* as tests.
from testlog_archive import TestlogArchiveError as ArchiveError, read_testlog_raw_note_text, write_testlog_archive


NOTE = "---\nstatus: doing\n---\n# Login tests\n\nfirst line\n"


def _write(path, text):
    write_testlog_archive(str(path), text, "/nonexistent")


def _bump_mtime(path):
    # A different modification time without changing the content, like a sync or backup tool.
    st = os.stat(path)
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))


def test_raw_reader_keeps_front_matter(tmp_path):
    note = tmp_path / "a.testlog"
    _write(note, NOTE)
    assert read_testlog_raw_note_text(str(note)) == NOTE


def test_raw_reader_tells_missing_from_unreadable(tmp_path):
    with pytest.raises(FileNotFoundError):
        read_testlog_raw_note_text(str(tmp_path / "missing.testlog"))
    garbage = tmp_path / "garbage.testlog"
    garbage.write_bytes(b"not a zip")
    with pytest.raises(ArchiveError):
        read_testlog_raw_note_text(str(garbage))


def test_file_signature_is_none_for_missing_file(tmp_path):
    assert file_signature(str(tmp_path / "missing.testlog")) is None


def test_unchanged_file_is_unchanged(tmp_path):
    note = tmp_path / "a.testlog"
    _write(note, NOTE)
    baseline = baseline_after_write(str(note), NOTE)
    assert check_note_on_disk(str(note), baseline) == (DiskState.UNCHANGED, baseline)


def test_touched_file_with_same_text_is_unchanged_with_new_signature(tmp_path):
    note = tmp_path / "a.testlog"
    _write(note, NOTE)
    baseline = read_baseline(str(note))
    _bump_mtime(note)
    state, refreshed = check_note_on_disk(str(note), baseline)
    assert state == DiskState.UNCHANGED
    assert refreshed.note_text == NOTE
    assert refreshed.signature == file_signature(str(note)) != baseline.signature


def test_rewritten_text_is_changed(tmp_path):
    note = tmp_path / "a.testlog"
    _write(note, NOTE)
    baseline = read_baseline(str(note))
    _write(note, NOTE + "theirs\n")
    _bump_mtime(note)  # make sure the signature differs even on coarse file system clocks
    state, refreshed = check_note_on_disk(str(note), baseline)
    assert state == DiskState.CHANGED
    assert refreshed.note_text == NOTE + "theirs\n"


def test_deleted_file_is_missing(tmp_path):
    note = tmp_path / "a.testlog"
    _write(note, NOTE)
    baseline = read_baseline(str(note))
    note.unlink()
    assert check_note_on_disk(str(note), baseline) == (DiskState.MISSING, baseline)


def test_garbage_file_is_unreadable(tmp_path):
    note = tmp_path / "a.testlog"
    _write(note, NOTE)
    baseline = read_baseline(str(note))
    note.write_bytes(b"half-written by a sync tool")
    state, kept = check_note_on_disk(str(note), baseline)
    assert state == DiskState.UNREADABLE
    assert kept == baseline


def test_no_baseline_is_unchanged(tmp_path):
    assert check_note_on_disk(str(tmp_path / "new.testlog"), None) == (DiskState.UNCHANGED, None)


def test_baseline_is_a_value():
    assert DiskBaseline((1, 2), "x") == DiskBaseline((1, 2), "x")


def test_conflict_copy_path_free_and_taken_names(tmp_path):
    note = tmp_path / "Login tests.testlog"
    when = datetime(2026, 12, 24, 9, 15)
    first = conflict_copy_path(str(note), "changed elsewhere", when)
    assert first == str(tmp_path / "Login tests (changed elsewhere 2026-12-24 09.15).testlog")
    open(first, "w").close()
    second = conflict_copy_path(str(note), "changed elsewhere", when)
    assert second == str(tmp_path / "Login tests (changed elsewhere 2026-12-24 09.15) 2.testlog")
    open(second, "w").close()
    assert conflict_copy_path(str(note), "changed elsewhere", when).endswith(" 3.testlog")


def test_line_endings_alone_are_not_a_change(tmp_path):
    # open_testlog takes the baseline from a text-mode read, which turns "\r\n" into "\n".
    note = tmp_path / "a.testlog"
    _write(note, NOTE.replace("\n", "\r\n"))
    baseline = DiskBaseline((0, 0), NOTE)  # stale signature forces a text comparison
    state, refreshed = check_note_on_disk(str(note), baseline)
    assert state == DiskState.UNCHANGED
    assert refreshed.signature == file_signature(str(note))


def test_no_note_entry_on_both_sides_is_unchanged(tmp_path):
    import zipfile
    note = tmp_path / "empty.testlog"
    with zipfile.ZipFile(note, "w") as zf:
        zf.writestr("images/", "")
    state, _ = check_note_on_disk(str(note), DiskBaseline((0, 0), None))
    assert state == DiskState.UNCHANGED
