import os
import zipfile
from datetime import datetime, timedelta, timezone

import note_history
from note_history import (
    MAX_VERSIONS,
    NoteVersion,
    add_version,
    is_big_removal,
    parse_stamp,
    prune_dir,
    read_versions_from_archive,
    read_versions_from_dir,
    same_body,
    should_record,
    stamp_for,
    versions_to_keep,
)
from testlog_archive import extract_testlog_archive, rewrite_testlog_status, write_testlog_archive
from testlog_utils import set_testlog_status, set_testlog_tags

T0 = datetime(2026, 12, 24, 9, 15, 0, tzinfo=timezone.utc)


def _note(body, status="todo"):
    return set_testlog_status(body, status)


def _version(minutes_ago, text="x", now=T0):
    when = now - timedelta(minutes=minutes_ago)
    return NoteVersion(stamp_for(when), when, text)


def _lines(count, prefix="line"):
    return "".join(f"{prefix} {n} with some words in it\n" for n in range(count))


# Names


def test_stamp_round_trips_and_sorts_as_text():
    assert stamp_for(T0) == "20261224T091500Z"
    assert parse_stamp("20261224T091500Z.md") == T0
    assert parse_stamp("20261224T091500Z-2.md") == T0
    later = stamp_for(T0 + timedelta(seconds=1))
    assert sorted([later, stamp_for(T0)]) == [stamp_for(T0), later]


def test_stamp_of_a_local_time_is_utc():
    local = T0.astimezone(timezone(timedelta(hours=1)))
    assert stamp_for(local) == "20261224T091500Z"


def test_odd_names_are_ignored(tmp_path):
    for name in ("notes.md", "20261224T091500Z.txt", "20261399T999999Z.md", ".20261224T091500Z.md"):
        assert parse_stamp(name) is None
        (tmp_path / name).write_text("junk", encoding="utf-8")
    assert read_versions_from_dir(str(tmp_path)) == []


def test_missing_folder_has_no_versions(tmp_path):
    assert read_versions_from_dir(str(tmp_path / "history")) == []
    assert read_versions_from_dir(None) == []


def test_add_version_numbers_a_clash_and_reads_back_newest_first(tmp_path):
    history = str(tmp_path / "history")
    first = add_version(history, "one", T0)
    second = add_version(history, "two", T0)
    third = add_version(history, "three\r\nwith crlf", T0 + timedelta(minutes=1))
    # Same second: the second version gets the next second, so it still sorts as the newest.
    assert (first, second) == ("20261224T091500Z", "20261224T091501Z")
    versions = read_versions_from_dir(history)
    assert [v.stamp for v in versions] == [third, second, first]
    assert versions[0].text == "three\r\nwith crlf"
    assert versions[0].saved_at == T0 + timedelta(minutes=1)


# Same text, big removals


def test_same_body_ignores_front_matter_and_line_endings():
    assert same_body(_note("# A\ntext\n", "todo"), _note("# A\r\ntext\r\n", "done"))
    assert same_body(_note("# A\n"), set_testlog_tags(_note("# A\n"), "meet, td"))
    assert not same_body(_note("# A\n"), _note("# B\n"))


def test_twenty_removed_lines_is_big():
    before = _note(_lines(100))
    after = _note(_lines(80))
    assert is_big_removal(before, after)


def test_a_third_of_the_text_is_big():
    # 10 of 30 lines: under 20 lines, but a third of the text and over 200 characters.
    before = _note(_lines(30))
    after = _note(_lines(20))
    assert is_big_removal(before, after)
    assert not is_big_removal(before, _note(_lines(25)))


def test_pasting_over_a_section_is_big():
    before = _note(_lines(40))
    old_lines = _lines(40).splitlines(keepends=True)
    after = _note("".join(old_lines[:5]) + "pasted line\n" + "".join(old_lines[30:]))
    assert is_big_removal(before, after)


def test_small_note_needs_two_hundred_characters():
    before = _note("# Short\nabc\ndef\n")
    after = _note("# Short\n")
    assert not is_big_removal(before, after)


def test_ordinary_rewrite_is_not_big():
    old_lines = _lines(40).splitlines(keepends=True)
    before = _note("".join(old_lines))
    old_lines[10] = "rewritten line ten\n"
    old_lines[20] = "rewritten line twenty\n"
    after = _note("".join(old_lines) + "an added line\n")
    assert not is_big_removal(before, after)


# The recording rule


def _record(versions, now=T0, *, previous="# A\nold\n", new="# A\nnew\n", started=True, forced=False):
    return should_record(versions, now, previous_text=_note(previous), new_text=_note(new), session_started=started, forced=forced)


def test_first_change_of_a_session_records():
    assert _record([_version(1)], started=False)
    assert _record([], started=False)


def test_within_ten_minutes_records_nothing_after_ten_it_does():
    assert not _record([_version(9, "# A\nolder\n")])
    assert _record([_version(10, "# A\nolder\n")])
    assert _record([])


def test_forced_records_within_ten_minutes():
    assert _record([_version(1, "# A\nolder\n")], forced=True)


def test_nothing_on_disk_records_nothing():
    assert not should_record([], T0, previous_text=None, new_text="x", session_started=False, forced=True)


def test_status_or_tags_only_records_nothing_even_as_first_or_forced():
    versions = [_version(30, "# A\nolder\n")]
    previous = _note("# A\nsame\n", "todo")
    for new in (_note("# A\nsame\n", "done"), set_testlog_tags(previous, "meet")):
        for started, forced in ((False, False), (True, True), (True, False)):
            assert not should_record(versions, T0, previous_text=previous, new_text=new, session_started=started, forced=forced)


def test_same_as_newest_version_records_nothing():
    versions = [_version(30, _note("# A\nold\n", "done"))]
    assert not _record(versions, started=False)
    assert not _record(versions, forced=True)


def test_big_removal_records_within_ten_minutes():
    versions = [_version(1, _note("# A\nolder\n"))]
    old_lines = _lines(40).splitlines(keepends=True)
    previous = "".join(old_lines)
    pasted = "".join(old_lines[:5]) + "pasted line\n" + "".join(old_lines[30:])
    assert _record(versions, previous=previous, new=pasted)
    assert not _record(versions, previous=previous, new=previous + "one more line\n")


# Keeping at most ten, with a pinned session start


def _fill(history, count, start=T0):
    stamps = []
    for n in range(count):
        stamps.append(add_version(history, f"version {n}", start + timedelta(minutes=11 * n)))
    return stamps


def test_keeps_the_ten_newest(tmp_path):
    history = str(tmp_path / "history")
    stamps = _fill(history, 12)
    prune_dir(history)
    assert [v.stamp for v in read_versions_from_dir(history)] == list(reversed(stamps[2:]))
    assert MAX_VERSIONS == 10


def test_fewer_than_ten_are_left_alone(tmp_path):
    history = str(tmp_path / "history")
    stamps = _fill(history, 4)
    prune_dir(history)
    assert len(read_versions_from_dir(history)) == len(stamps)


def test_pinned_start_is_kept_through_a_long_session(tmp_path):
    history = str(tmp_path / "history")
    start = add_version(history, "before this session", T0)
    others = []
    for n in range(15):
        others.append(add_version(history, f"in between {n}", T0 + timedelta(minutes=11 * (n + 1))))
        prune_dir(history, pinned={start})
    kept = [v.stamp for v in read_versions_from_dir(history)]
    assert len(kept) == MAX_VERSIONS
    assert start in kept
    assert kept[:9] == list(reversed(others))[:9]


def test_after_the_pin_ends_the_old_start_rotates_out(tmp_path):
    history = str(tmp_path / "history")
    start = add_version(history, "before", T0)
    _fill(history, 9, start=T0 + timedelta(minutes=11))
    prune_dir(history, pinned={start})
    assert start in [v.stamp for v in read_versions_from_dir(history)]
    add_version(history, "next session", T0 + timedelta(days=1))
    prune_dir(history)
    assert start not in [v.stamp for v in read_versions_from_dir(history)]


def test_versions_to_keep_with_unknown_pin():
    versions = [_version(n) for n in range(12)]
    kept = versions_to_keep(versions, pinned={"nope"})
    assert kept == versions[:MAX_VERSIONS]


# The archive


def test_history_and_its_images_are_packed_and_unpacked(tmp_path):
    session = tmp_path / "session"
    images = session / "images"
    images.mkdir(parents=True)
    (images / "old%20shot.png").write_bytes(b"old")
    (images / "old shot.png").write_bytes(b"old")
    (images / "unused.png").write_bytes(b"unused")
    history = str(session / "history")
    stamp = add_version(history, _note("# A\n![s](images/old%20shot.png)\n"), T0)
    (session / "history" / "stray.txt").write_text("not a version", encoding="utf-8")
    path = tmp_path / "note.testlog"

    write_testlog_archive(str(path), _note("# A\nno image now\n"), str(images), history_dir=history)

    with zipfile.ZipFile(path) as zf:
        # Linked only from the version, so kept; unused.png and the stray file are not.
        assert set(zf.namelist()) == {"note.md", f"history/{stamp}.md", "images/old shot.png", "images/old%20shot.png"}
    assert [v.stamp for v in read_versions_from_archive(str(path))] == [stamp]

    session_dir, _ = extract_testlog_archive(str(path))
    assert [v.stamp for v in read_versions_from_dir(os.path.join(session_dir, "history"))] == [stamp]


def test_image_is_dropped_once_its_version_is_pruned(tmp_path):
    session = tmp_path / "session"
    images = session / "images"
    images.mkdir(parents=True)
    (images / "shot.png").write_bytes(b"png")
    history = str(session / "history")
    add_version(history, _note("# A\n![s](images/shot.png)\n"), T0)
    path = tmp_path / "note.testlog"
    write_testlog_archive(str(path), _note("# A\n"), str(images), history_dir=history)
    assert "images/shot.png" in zipfile.ZipFile(path).namelist()

    _fill(history, MAX_VERSIONS, start=T0 + timedelta(minutes=11))
    prune_dir(history)
    write_testlog_archive(str(path), _note("# A\n"), str(images), history_dir=history)
    assert "images/shot.png" not in zipfile.ZipFile(path).namelist()


def test_without_history_dir_no_history_is_written(tmp_path):
    session = tmp_path / "session"
    (session / "images").mkdir(parents=True)
    add_version(str(session / "history"), "old", T0)
    path = tmp_path / "note.testlog"
    write_testlog_archive(str(path), "new", str(session / "images"))
    assert zipfile.ZipFile(path).namelist() == ["note.md"]


def test_status_rewrite_of_a_closed_note_keeps_history(tmp_path):
    session = tmp_path / "session"
    (session / "images").mkdir(parents=True)
    history = str(session / "history")
    stamp = add_version(history, _note("# A\nold\n"), T0)
    path = tmp_path / "note.testlog"
    write_testlog_archive(str(path), _note("# A\nnew\n"), str(session / "images"), history_dir=history)

    rewrite_testlog_status(str(path), "done")

    versions = read_versions_from_archive(str(path))
    assert [v.stamp for v in versions] == [stamp]
    assert versions[0].text == _note("# A\nold\n")


def test_big_removal_check_is_fast_on_long_repetitive_notes():
    # Review finding 3: a line diff took 1.5 s at 10,000 lines of logs, on every autosave.
    import time

    body = "".join(("\n" if i % 3 == 0 else ("---\n" if i % 3 == 1 else f"log line {i % 50}\n")) for i in range(30000))
    before = _note(body)
    after = _note(body.replace("log line 7\n", "log line seven\n", 5) + "more\n")
    started = time.perf_counter()
    assert not is_big_removal(before, after)
    assert time.perf_counter() - started < 0.5


def test_a_version_from_the_future_does_not_block_recording(tmp_path):
    # Review finding 5: a wrong clock (here or on a synced computer) stamped a version later.
    future = [_version(-60, _note("# A\nolder\n"))]
    assert _record(future)
    history = str(tmp_path / "history")
    ahead = add_version(history, "from the future", T0 + timedelta(hours=1))
    newer = add_version(history, "written now", T0)
    assert [v.stamp for v in read_versions_from_dir(history)] == [newer, ahead], "the new version must be the newest"


def test_prune_returns_what_it_deleted(tmp_path):
    history = str(tmp_path / "history")
    stamps = _fill(history, MAX_VERSIONS + 2)
    removed = prune_dir(history)
    assert [v.stamp for v in removed] == [stamps[1], stamps[0]]
    assert removed[1].text == "version 0"


def test_module_constants():
    assert note_history.HISTORY_DIR == "history"
    assert note_history.RECORD_INTERVAL == timedelta(minutes=10)
