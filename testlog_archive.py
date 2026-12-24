import logging
import os
import shutil
import tempfile
import zipfile
from urllib.parse import quote, unquote

import note_history

from testlog_utils import (
    IMAGE_REFERENCE_PATTERN,
    collect_referenced_image_filenames,
    set_testlog_status,
    set_testlog_tags,
    strip_testlog_front_matter,
)


NOTE_ENTRY = "note.md"

logger = logging.getLogger("testlog")


class TestlogArchiveError(Exception):
    def __init__(self, path, message):
        super().__init__(f"{path}: {message}")
        self.path = path


def _current_umask():
    # The umask can only be read by setting it; restore it immediately.
    umask = os.umask(0)
    os.umask(umask)
    return umask


def _atomic_replace(path, write_fn):
    # Write the new archive next to the target and swap it in, so a crash or a full
    # disk mid-write leaves the previous file intact instead of a truncated one.
    directory = os.path.dirname(os.path.abspath(path))
    fd, temp_path = tempfile.mkstemp(dir=directory, prefix="." + os.path.basename(path) + ".", suffix=".tmp")
    os.close(fd)
    try:
        write_fn(temp_path)
        # mkstemp creates owner-only files; keep the note's permissions, or give a new
        # note the same default a plain open() would.
        if os.path.exists(path):
            shutil.copymode(path, temp_path)
        else:
            os.chmod(temp_path, 0o666 & ~_current_umask())
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.remove(temp_path)
        except FileNotFoundError:
            pass
        raise


def export_note_images(note_text, images_dir, export_path):
    """Copy the note's images next to an exported Markdown file and point its links there.

    Images go to "<export name>_images/" beside the export, so exports into the workspace do
    not add a shared "images" folder and different exports never overwrite each other's images.
    """
    folder_name = os.path.splitext(os.path.basename(export_path))[0] + "_images"
    target_dir = os.path.join(os.path.dirname(os.path.abspath(export_path)), folder_name)
    replacements = {}
    for raw_name in IMAGE_REFERENCE_PATTERN.findall(note_text):
        if raw_name in replacements:
            continue
        source = os.path.join(images_dir, unquote(raw_name))
        if not os.path.isfile(source):
            continue
        os.makedirs(target_dir, exist_ok=True)
        shutil.copy2(source, os.path.join(target_dir, os.path.basename(source)))
        replacements[raw_name] = f"{quote(folder_name)}/{quote(os.path.basename(source))}"

    def relink(match):
        new_target = replacements.get(match.group(1))
        if new_target is None:
            return match.group(0)
        return match.group(0).replace(f"(images/{match.group(1)})", f"({new_target})")

    return IMAGE_REFERENCE_PATTERN.sub(relink, note_text)


def read_testlog_raw_note_text(path):
    """The exact stored text of note.md, front matter included; None when there is no note.md.

    Unlike read_testlog_note_text this tells a missing file (FileNotFoundError) from one that
    cannot be read (TestlogArchiveError), which the check for changes made elsewhere needs.
    """
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if NOTE_ENTRY not in zf.namelist():
                return None
            with zf.open(NOTE_ENTRY) as note_file:
                return note_file.read().decode("utf-8")
    except FileNotFoundError:
        raise
    except (zipfile.BadZipFile, OSError, UnicodeDecodeError, ValueError) as exc:
        raise TestlogArchiveError(path, str(exc)) from exc


def read_testlog_note_text(path):
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if NOTE_ENTRY not in zf.namelist():
                return None
            with zf.open(NOTE_ENTRY) as note_file:
                return strip_testlog_front_matter(note_file.read().decode("utf-8"))
    except Exception:
        logger.warning("Could not read note text from %s", path, exc_info=True)
        return None


def extract_testlog_archive(path):
    # Extract into a fresh session folder so a damaged file never touches the open note's session.
    session_dir = tempfile.mkdtemp(prefix="testlog_")
    try:
        with zipfile.ZipFile(path, "r") as zf:
            zf.extractall(session_dir)
        os.makedirs(os.path.join(session_dir, "images"), exist_ok=True)

        note_path = os.path.join(session_dir, NOTE_ENTRY)
        note_text = None
        if os.path.exists(note_path):
            with open(note_path, "r", encoding="utf-8") as f:
                note_text = f.read()
    except (zipfile.BadZipFile, OSError, UnicodeDecodeError) as exc:
        shutil.rmtree(session_dir, ignore_errors=True)
        raise TestlogArchiveError(path, str(exc)) from exc
    return session_dir, note_text


def write_testlog_archive(path, note_content, images_dir, *, history_dir=None):
    # Only images the note or a kept earlier version still references are packed, so
    # removing a link drops the image once no version needs it.
    referenced = collect_referenced_image_filenames(note_content)
    # The note's earlier versions (note_history.py); without history_dir none are written.
    history_names = note_history.history_file_names(history_dir)
    if history_names:
        referenced |= note_history.referenced_images(history_dir)

    def write(target):
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(NOTE_ENTRY, note_content)
            if os.path.exists(images_dir):
                for img in os.listdir(images_dir):
                    if img in referenced:
                        zf.write(os.path.join(images_dir, img), f"images/{img}")
            for name in history_names:
                zf.write(os.path.join(history_dir, name), f"{note_history.HISTORY_DIR}/{name}")

    _atomic_replace(path, write)


def rewrite_testlog_status(path, status):
    rewrite_testlog_note(path, lambda note_content: set_testlog_status(note_content, status))


def rewrite_testlog_tags(path, tags):
    rewrite_testlog_note(path, lambda note_content: set_testlog_tags(note_content, tags))


def rewrite_testlog_note(path, update_fn):
    # Rewrite note.md of a file that is not open in the editor, keeping every other entry.
    entries = []
    note_content = ""
    with zipfile.ZipFile(path, "r") as zf:
        for info in zf.infolist():
            if info.filename == NOTE_ENTRY:
                note_content = zf.read(info.filename).decode("utf-8")
                continue
            entries.append((info, zf.read(info.filename)))

    note_content = update_fn(note_content)

    def write(target):
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(NOTE_ENTRY, note_content)
            for info, content in entries:
                zf.writestr(info, content)

    _atomic_replace(path, write)
