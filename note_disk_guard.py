"""Tell whether the open note was changed on disk by someone else since we last read or wrote it.

No Qt here; MainWindow calls these before saving the open note (see docs/plans/data-loss-protection.md).
A file's "signature" (modification time and size) is the cheap first check; only when it differs
is the note text read and compared, so a touched but unchanged file is never a conflict.
"""

import os
from dataclasses import dataclass
from enum import Enum

from testlog_archive import TestlogArchiveError, read_testlog_raw_note_text


def file_signature(path):
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return None
    return (st.st_mtime_ns, st.st_size)


@dataclass(frozen=True)
class DiskBaseline:
    """What the open note looked like on disk when we last read or wrote it."""

    signature: tuple
    note_text: str


def baseline_after_write(path, note_text):
    return DiskBaseline(file_signature(path), note_text)


def read_baseline(path):
    # Signature first: if the file changes between the two calls, the stored signature is the
    # older one and the next check reads the text again instead of trusting a stale pair.
    signature = file_signature(path)
    return DiskBaseline(signature, read_testlog_raw_note_text(path))


def _same_text(a, b):
    # Only line endings differ when the editor's copy came through a text-mode read ("\r\n"
    # becomes "\n"); that is not a change worth asking about.
    if a is None or b is None:
        return a is b
    return a.replace("\r\n", "\n").replace("\r", "\n") == b.replace("\r\n", "\n").replace("\r", "\n")


class DiskState(Enum):
    UNCHANGED = "unchanged"
    CHANGED = "changed"
    MISSING = "missing"
    UNREADABLE = "unreadable"


def check_note_on_disk(path, baseline):
    """Return (state, baseline to remember from now on)."""
    if baseline is None:
        # Nothing read or written yet (a brand-new note): nothing to protect.
        return DiskState.UNCHANGED, None
    signature = file_signature(path)
    if signature is None:
        return DiskState.MISSING, baseline
    if signature == baseline.signature:
        return DiskState.UNCHANGED, baseline
    try:
        disk_text = read_testlog_raw_note_text(path)
    except FileNotFoundError:
        return DiskState.MISSING, baseline
    except TestlogArchiveError:
        # Often a sync tool in the middle of writing; the caller tries again later.
        return DiskState.UNREADABLE, baseline
    refreshed = DiskBaseline(signature, disk_text)
    if _same_text(disk_text, baseline.note_text):
        return DiskState.UNCHANGED, refreshed
    return DiskState.CHANGED, refreshed


def conflict_copy_path(path, label, when):
    """A free name next to path: "<name> (<label> 2026-12-24 09.15).testlog", then " 2", " 3", ..."""
    folder, filename = os.path.split(path)
    stem, extension = os.path.splitext(filename)
    # Periods, not colons, in the time: Windows does not allow ":" in file names.
    base = f"{stem} ({label} {when.strftime('%Y-%m-%d %H.%M')})"
    candidate = os.path.join(folder, base + extension)
    number = 2
    while os.path.exists(candidate):
        candidate = os.path.join(folder, f"{base} {number}{extension}")
        number += 1
    return candidate
