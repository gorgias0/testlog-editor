"""Earlier versions of a note, kept inside its .testlog file as history/<stamp>.md.

Qt-free. A version is the full note.md text (front matter included) that a save replaced. The
window keeps versions in the note's session folder (<session>/history/, which
extract_testlog_archive unpacks) and write_testlog_archive packs them back. See
docs/plans/version-history.md for the rules and why they are what they are.
"""

import os
import re
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from testlog_utils import collect_referenced_image_filenames, strip_testlog_front_matter


HISTORY_DIR = "history"
RECORD_INTERVAL = timedelta(minutes=10)
MAX_VERSIONS = 10
BIG_REMOVAL_LINES = 20
BIG_REMOVAL_MIN_CHARS = 200

_STAMP_FORMAT = "%Y%m%dT%H%M%SZ"
_NAME_PATTERN = re.compile(r"^(\d{8}T\d{6}Z)(?:-(\d+))?\.md$")


@dataclass(frozen=True)
class NoteVersion:
    stamp: str  # the file name without ".md", e.g. "20261224T091500Z" or "20261224T091500Z-2"
    saved_at: datetime  # aware, UTC
    text: str


def stamp_for(when):
    return when.astimezone(timezone.utc).strftime(_STAMP_FORMAT)


def _parse_name(name):
    """(saved_at, counter) for a version file name, or None for any other name."""
    match = _NAME_PATTERN.match(name)
    if not match:
        return None
    try:
        saved_at = datetime.strptime(match.group(1), _STAMP_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return saved_at, int(match.group(2) or 1)


def parse_stamp(name):
    parsed = _parse_name(name)
    return parsed[0] if parsed else None


def _sorted_newest_first(entries):
    # entries: (name, text) pairs with valid names.
    versions = []
    for name, text in entries:
        saved_at, counter = _parse_name(name)
        versions.append((saved_at, counter, NoteVersion(name[: -len(".md")], saved_at, text)))
    versions.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [version for _, _, version in versions]


def read_versions_from_dir(history_dir):
    if not history_dir or not os.path.isdir(history_dir):
        return []
    entries = []
    for name in os.listdir(history_dir):
        if _parse_name(name) is None:
            continue
        try:
            with open(os.path.join(history_dir, name), "r", encoding="utf-8", newline="") as f:
                entries.append((name, f.read()))
        except (OSError, UnicodeDecodeError):
            continue
    return _sorted_newest_first(entries)


def read_versions_from_archive(path):
    entries = []
    with zipfile.ZipFile(path, "r") as zf:
        for name in zf.namelist():
            folder, _, base = name.partition("/")
            if folder != HISTORY_DIR or _parse_name(base) is None:
                continue
            try:
                entries.append((base, zf.read(name).decode("utf-8")))
            except UnicodeDecodeError:
                continue
    return _sorted_newest_first(entries)


def history_file_names(history_dir):
    """Valid version file names in a folder (for packing into the archive)."""
    if not history_dir or not os.path.isdir(history_dir):
        return []
    return sorted(name for name in os.listdir(history_dir) if _parse_name(name) is not None)


def _body(text):
    return strip_testlog_front_matter(text or "").replace("\r\n", "\n").replace("\r", "\n")


def same_body(a, b):
    """True when the two note texts are the same below the front matter (status, tags)."""
    return _body(a) == _body(b)


def is_big_removal(previous_text, new_text):
    """True when going from previous_text to new_text removes or replaces a lot at once.

    Counts the lines of previous_text that new_text no longer has (as a multiset, so it runs in
    linear time on every autosave, even for long pasted logs; a line diff was quadratic there).
    A replaced line counts as removed; a line only moved elsewhere does not.
    """
    old_lines = _body(previous_text).splitlines(keepends=True)
    new_lines = _body(new_text).splitlines(keepends=True)
    removed = Counter(old_lines) - Counter(new_lines)
    removed_lines = sum(removed.values())
    if removed_lines >= BIG_REMOVAL_LINES:
        return True
    removed_chars = sum(len(line) * count for line, count in removed.items())
    total_chars = sum(len(line) for line in old_lines)
    return removed_chars >= BIG_REMOVAL_MIN_CHARS and removed_chars * 3 >= total_chars


def should_record(versions, now, *, previous_text, new_text, session_started, forced):
    """Whether a save should keep previous_text (the text it replaces) as a version.

    versions: the kept versions, newest first. All recording rules live here.
    """
    if previous_text is None or same_body(previous_text, new_text):
        # Nothing on disk, or only status/tags changed: not worth one of the few slots.
        return False
    if versions and same_body(previous_text, versions[0].text):
        return False
    if forced or not session_started:
        return True
    if is_big_removal(previous_text, new_text):
        return True
    if not versions:
        return True
    gap = now - versions[0].saved_at
    # A version from "the future" (a wrong clock here or on a synced computer) must not stop
    # versions from being kept until the clock catches up.
    return gap >= RECORD_INTERVAL or gap < timedelta(0)


def write_version_file(history_dir, stamp, text):
    os.makedirs(history_dir, exist_ok=True)
    with open(os.path.join(history_dir, stamp + ".md"), "w", encoding="utf-8", newline="") as f:
        f.write(text)


def add_version(history_dir, previous_text, now):
    """Write previous_text as a new version; returns its stamp (the file name without .md).

    The new version is always the newest: if the newest kept one is stamped later than now (a
    wrong clock), the new one gets a stamp just after it, so order and pruning stay right.
    """
    existing = read_versions_from_dir(history_dir)
    if existing and existing[0].saved_at >= now:
        now = existing[0].saved_at + timedelta(seconds=1)
    base = stamp_for(now)
    stamp = base
    counter = 1
    while os.path.exists(os.path.join(history_dir, stamp + ".md")):
        counter += 1
        stamp = f"{base}-{counter}"
    write_version_file(history_dir, stamp, previous_text)
    return stamp


def versions_to_keep(versions, pinned=frozenset()):
    """The pinned versions plus the newest others, at most MAX_VERSIONS in all (newest first)."""
    pinned = set(pinned or ())
    kept_pinned = [version for version in versions if version.stamp in pinned]
    room = max(0, MAX_VERSIONS - len(kept_pinned))
    others = [version for version in versions if version.stamp not in pinned][:room]
    keep = {version.stamp for version in kept_pinned + others}
    return [version for version in versions if version.stamp in keep]


def prune_dir(history_dir, pinned=frozenset()):
    """Delete the versions beyond MAX_VERSIONS; returns the deleted NoteVersions (so a caller
    whose save then fails can put them back)."""
    versions = read_versions_from_dir(history_dir)
    keep = {version.stamp for version in versions_to_keep(versions, pinned)}
    removed = []
    for version in versions:
        if version.stamp not in keep:
            try:
                os.remove(os.path.join(history_dir, version.stamp + ".md"))
            except FileNotFoundError:
                continue
            removed.append(version)
    return removed


def referenced_images(history_dir):
    """Image file names linked from any kept version."""
    names = set()
    for version in read_versions_from_dir(history_dir):
        names |= collect_referenced_image_filenames(version.text)
    return names
