"""The main window's sidebar tree actions: context menus, rename, delete and Trash, move, archive and restore, status and tags, pins, new notes and folders, and their bulk versions.

A mixin of MainWindow (main.py): its methods use the window through self. Each action has a
dialog-free per-item core, a single-item wrapper and a bulk version (see AGENTS.md, Tree Actions)."""

from datetime import datetime
import logging
import os
from pathlib import Path
import shutil

from PySide6.QtCore import QItemSelectionModel, QPoint, Qt, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QLineEdit, QMenu, QMessageBox

from archive_folder import archive_dir, ARCHIVE_DIR_NAME, LEGACY_ARCHIVE_DIR_NAMES
from testlog_archive import rewrite_testlog_status, rewrite_testlog_tags
from testlog_utils import (
    DEFAULT_TESTLOG_STATUS,
    format_testlog_tags,
    get_testlog_status,
    get_testlog_tags,
    is_inside_folder,
    default_note_name,
    is_valid_item_name,
    merge_testlog_tags,
    normalize_testlog_status,
    normalize_testlog_tags,
    read_testlog_status_from_archive,
    set_testlog_status,
    set_testlog_tags,
    TESTLOG_STATUS_LABELS,
    TESTLOG_STATUS_OPTIONS,
)
from trash import (
    available_path,
    empty_trash,
    is_in_trash,
    move_to_trash,
    restore_from_trash,
    skip_trash_dirs,
    top_level_paths,
    trash_dir,
    TrashError,
)

logger = logging.getLogger("testlog")


class TreeActionsMixin:
    def refresh_pinned(self):
        valid_paths = [path for path in self.pinned_files if os.path.exists(path)]
        if valid_paths != self.pinned_files:
            self.pinned_files = valid_paths
            self._save_pinned_files()

        self.pinned_paths.clear()
        self.pinned_paths.update(self.pinned_files)
        self.fs_proxy_model.invalidate()
        self.set_sort(self.sort_mode)
        self.tree.viewport().update()

    def show_context_menu(self, pos):
        self._show_tree_context_menu(self.tree.indexAt(pos), self.tree.viewport().mapToGlobal(pos))

    def show_context_menu_for_current_item(self):
        # Keyboard (Menu key, Shift+F10): open the menu for the highlighted row, just below it.
        index = self.tree.currentIndex()
        if not index.isValid():
            return
        self.tree.scrollTo(index)
        rect = self.tree.visualRect(index)
        self._show_tree_context_menu(index, self.tree.viewport().mapToGlobal(rect.bottomLeft() + QPoint(16, 0)))

    def _show_tree_context_menu(self, index, global_pos):
        if not index.isValid():
            return

        source_index = self.fs_proxy_model.mapToSource(index)
        path = self.fs_model.filePath(source_index)
        is_file = path.endswith(".testlog") and os.path.isfile(path)
        is_dir = os.path.isdir(path)
        if not is_file and not is_dir:
            return

        selected = self._selected_tree_paths()
        if path not in selected:
            # Right-click outside the selection makes that row the only selection, as in file
            # managers, so the menu never acts on rows the user did not point at.
            self.tree.selectionModel().setCurrentIndex(
                index,
                QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
            )
            selected = [path]
        if len(selected) > 1:
            self._show_multi_item_menu(selected, global_pos)
            return

        menu = QMenu(self)

        if self._is_trash_root(path):
            empty_action = menu.addAction(self._tr("Empty Trash"))
            if menu.exec(global_pos) == empty_action:
                self.empty_workspace_trash()
            return

        if self._is_trashed_item(path):
            restore_action = menu.addAction(self._tr("Restore"))
            delete_action = menu.addAction(self._tr("Delete"))
            chosen = menu.exec(global_pos)
            if chosen == restore_action:
                self.restore_item(path)
            elif chosen == delete_action:
                self.delete_item(path)
            return

        rename_action = menu.addAction(self._tr("Rename"))
        delete_action = menu.addAction(self._tr("Delete"))
        move_action = menu.addAction(self._tr("Move To..."))
        if is_file:
            status_menu = menu.addMenu(self._tr("Status"))
            status_actions = {}
            current_status = get_testlog_status(self.editor.toPlainText()) if self.current_file and os.path.abspath(path) == os.path.abspath(self.current_file) else read_testlog_status_from_archive(path)
            for status in TESTLOG_STATUS_OPTIONS:
                action = status_menu.addAction(self._tr(TESTLOG_STATUS_LABELS[status]))
                action.setCheckable(True)
                action.setChecked(status == current_status)
                status_actions[action] = status
            tags_action = menu.addAction(self._tr("Tags..."))
            history_action = menu.addAction(self._tr("Version History..."))
            menu.addSeparator()
            pin_action = menu.addAction(self._tr("Unpin") if path in self.pinned_paths else self._tr("Pin to Top"))
            menu.addSeparator()
            archive_action = menu.addAction(self._tr("Archive"))
        else:
            status_actions = {}
            tags_action = None
            history_action = None
            pin_action = None
            archive_action = None

        chosen = menu.exec(global_pos)
        if chosen == rename_action:
            self.rename_item(path)
        elif chosen == delete_action:
            self.delete_item(path)
        elif chosen == move_action:
            self.move_item(path)
        elif chosen in status_actions:
            self.set_file_status(path, status_actions[chosen])
        elif chosen == tags_action:
            self.edit_file_tags(path)
        elif chosen == history_action:
            self.show_version_history(path)
        elif chosen == pin_action:
            self.toggle_pin(path)
        elif chosen == archive_action:
            self.archive_item(path)

    def _show_multi_item_menu(self, paths, global_pos):
        menu = QMenu(self)
        header = menu.addAction(self._tr("{count} items selected").format(count=len(paths)))
        header.setEnabled(False)
        menu.addSeparator()

        if all(self._is_trashed_item(path) for path in paths):
            restore_action = menu.addAction(self._tr("Restore"))
            delete_action = menu.addAction(self._tr("Delete"))
            chosen = menu.exec(global_pos)
            if chosen == restore_action:
                self.bulk_restore(paths)
            elif chosen == delete_action:
                self.bulk_delete(paths)
            return

        # Status, tags, pin and archive apply to notes outside Trash; Move To... and Delete to
        # everything selected (folders included).
        outside_trash = [path for path in paths if not (self.workspace_dir and is_in_trash(self.workspace_dir, path))]
        notes = self._notes_in(outside_trash)

        status_menu = menu.addMenu(self._tr("Status"))
        status_actions = {}
        statuses = {get_testlog_status(self.editor.toPlainText()) if self._is_open_file(path) else read_testlog_status_from_archive(path) for path in notes}
        for status in TESTLOG_STATUS_OPTIONS:
            action = status_menu.addAction(self._tr(TESTLOG_STATUS_LABELS[status]))
            action.setCheckable(True)
            action.setChecked(statuses == {status})
            status_actions[action] = status
        status_menu.setEnabled(bool(notes))
        add_tags_action = menu.addAction(self._tr("Add tags..."))
        remove_tags_action = menu.addAction(self._tr("Remove tags..."))
        menu.addSeparator()
        any_unpinned = not notes or any(path not in self.pinned_files for path in notes)
        pin_action = menu.addAction(self._tr("Pin to Top") if any_unpinned else self._tr("Unpin"))
        menu.addSeparator()
        move_action = menu.addAction(self._tr("Move To..."))
        archive_action = menu.addAction(self._tr("Archive"))
        delete_action = menu.addAction(self._tr("Delete"))
        for action in (add_tags_action, remove_tags_action, pin_action, archive_action):
            action.setEnabled(bool(notes))
        move_action.setEnabled(bool(outside_trash))

        chosen = menu.exec(global_pos)
        if chosen in status_actions:
            self.bulk_set_status(notes, status_actions[chosen])
        elif chosen == add_tags_action:
            self.bulk_add_tags(notes)
        elif chosen == remove_tags_action:
            self.bulk_remove_tags(notes)
        elif chosen == pin_action:
            self.bulk_toggle_pin(notes)
        elif chosen == move_action:
            self.bulk_move(outside_trash)
        elif chosen == archive_action:
            self.bulk_archive(notes)
        elif chosen == delete_action:
            self.bulk_delete(paths)

    def _selected_tree_paths(self):
        # Selected notes and folders in on-screen order. Rows hidden inside a collapsed folder
        # stay selected in Qt's model but must not be acted on, so they are left out.
        rows = [index for index in self.tree.selectionModel().selectedRows() if self._tree_row_visible(index)]
        if not rows and self.tree.currentIndex().isValid():
            rows = [self.tree.currentIndex()]
        rows.sort(key=lambda index: self.tree.visualRect(index).top())
        paths = []
        for index in rows:
            path = self.fs_model.filePath(self.fs_proxy_model.mapToSource(index))
            if self._is_tree_item(path) and path not in paths:
                paths.append(path)
        return paths

    def _tree_row_visible(self, index):
        parent = index.parent()
        while parent.isValid() and parent != self.tree.rootIndex():
            if not self.tree.isExpanded(parent):
                return False
            parent = parent.parent()
        return True

    def _is_tree_item(self, path):
        if not path or (self.workspace_dir and os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(self.workspace_dir))):
            return False
        return (path.endswith(".testlog") and os.path.isfile(path)) or os.path.isdir(path)

    def _selected_tree_item_path(self):
        index = self.tree.currentIndex()
        if not index.isValid():
            return None

        source_index = self.fs_proxy_model.mapToSource(index)
        path = self.fs_model.filePath(source_index)
        is_file = path.endswith(".testlog") and os.path.isfile(path)
        is_dir = os.path.isdir(path)
        return path if is_file or is_dir else None

    def delete_selected_tree_item(self):
        paths = self._selected_tree_paths()
        if len(paths) > 1:
            self.bulk_delete(paths)
            return
        path = self._selected_tree_item_path()
        if path:
            self.delete_item(path)

    def rename_selected_tree_item(self):
        # Renaming several items at once has no sensible meaning.
        if len(self._selected_tree_paths()) > 1:
            return
        path = self._selected_tree_item_path()
        if path:
            self.rename_item(path)

    def set_file_status(self, path, status):
        normalized_status = normalize_testlog_status(status)
        if not path.endswith(".testlog") or not os.path.isfile(path):
            return False

        if self.current_file and os.path.abspath(path) == os.path.abspath(self.current_file):
            self.current_status = normalized_status
            self._set_status_combo(normalized_status)
            updated_text = set_testlog_status(self.editor.toPlainText(), normalized_status)
            if updated_text != self.editor.toPlainText():
                self._replace_editor_text_preserving_cursor(updated_text)
            return self.save_file()

        try:
            self._write_status_to_testlog(path, normalized_status)
        except Exception:
            logger.exception("Could not change status of %s", path)
            self.statusBar().showMessage(self._tr("Could not save {name}").format(name=os.path.basename(path)))
            return False
        self._update_fulltext_index_for_file(path)
        self.fs_model.refresh_status(path)
        self._refresh_sidebar_sort()
        return True

    def _write_status_to_testlog(self, path, status):
        rewrite_testlog_status(path, status)

    def edit_file_tags(self, path):
        current = get_testlog_tags(self.editor.toPlainText()) if self._is_open_file(path) else self.fs_model.tags_for_path(path)
        text, accepted = QInputDialog.getText(
            self,
            self._tr("Tags"),
            self._tr("Tags (comma-separated):"),
            text=format_testlog_tags(current),
        )
        if accepted:
            self.set_file_tags(path, text)

    def set_file_tags(self, path, tags):
        normalized_tags = normalize_testlog_tags(tags)
        if not path.endswith(".testlog") or not os.path.isfile(path):
            return False

        if self._is_open_file(path):
            updated_text = set_testlog_tags(self.editor.toPlainText(), normalized_tags)
            if updated_text != self.editor.toPlainText():
                self._replace_editor_text_preserving_cursor(updated_text)
            return self.save_file()

        try:
            rewrite_testlog_tags(path, normalized_tags)
        except Exception:
            logger.exception("Could not change tags of %s", path)
            self.statusBar().showMessage(self._tr("Could not save {name}").format(name=os.path.basename(path)))
            return False
        self._update_fulltext_index_for_file(path)
        self.fs_model.refresh_status(path)
        self._refresh_sidebar_sort()
        return True

    def _check_item_name(self, name, title):
        # An invalid name used to leave a new note that could never be saved, and with it a
        # window that could not be closed.
        if is_valid_item_name(name):
            return True
        QMessageBox.warning(
            self,
            title,
            self._tr('"{name}" is not a valid name. Avoid < > : " / \\ | ? * and a trailing dot or space.').format(name=name),
        )
        return False

    def _is_trash_root(self, path):
        return bool(self.workspace_dir) and os.path.normcase(os.path.abspath(path)) == os.path.normcase(trash_dir(self.workspace_dir))

    def _is_trashed_item(self, path):
        return bool(self.workspace_dir) and is_in_trash(self.workspace_dir, path) and not self._is_trash_root(path)

    def _restore_one(self, path):
        # Returns (restored path, None) or (None, error message); no dialogs.
        try:
            new_path = restore_from_trash(self.workspace_dir, path)
        except (TrashError, OSError):
            logger.exception("Could not restore %s from Trash", path)
            return None, self._tr("Could not restore {name}.").format(name=os.path.basename(path))
        self._update_tracked_paths(path, new_path)
        return new_path, None

    def restore_item(self, path):
        new_path, error = self._restore_one(path)
        if error:
            QMessageBox.warning(self, self._tr("Restore"), error)
            return
        self.refresh_pinned()
        # Unlike delete and archive, reveal the item: the user went to Trash to get it back.
        self._select_file_in_tree(new_path, retry_attempts=6)
        self._start_fulltext_indexing()

    def empty_workspace_trash(self):
        answer = QMessageBox.question(
            self,
            self._tr("Empty Trash"),
            self._tr("Permanently delete everything in Trash? This cannot be undone."),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        trash = trash_dir(self.workspace_dir)
        was_open_in_trash = bool(self.current_file) and is_in_trash(self.workspace_dir, self.current_file)
        try:
            empty_trash(self.workspace_dir)
        except OSError:
            logger.exception("Could not empty Trash in %s", self.workspace_dir)
            QMessageBox.warning(self, self._tr("Empty Trash"), self._tr("Could not empty Trash."))
        self._remove_tracked_paths(trash)
        self.refresh_pinned()
        if was_open_in_trash and self.current_file is None:
            self.editor.clear()
            self.tree.clearSelection()
            self.setWindowTitle(self._window_title())

    def rename_item(self, path):
        if self._is_trash_root(path):
            return
        current_name = Path(path).name if os.path.isdir(path) else Path(path).stem
        dialog = QInputDialog(self)
        dialog.setInputMode(QInputDialog.InputMode.TextInput)
        dialog.setWindowTitle(self._tr("Rename"))
        dialog.setLabelText(self._tr("Filename (without .testlog):"))
        dialog.setTextValue(current_name)
        dialog.resize(460, dialog.sizeHint().height())
        QTimer.singleShot(0, lambda: self._position_rename_dialog_cursor(dialog, current_name))

        if dialog.exec() != QInputDialog.DialogCode.Accepted:
            return

        new_name = dialog.textValue()
        if not new_name.strip():
            return
        if not self._check_item_name(new_name.strip(), self._tr("Rename")):
            return

        new_path = os.path.join(
            os.path.dirname(path),
            new_name.strip() if os.path.isdir(path) else new_name.strip() + ".testlog",
        )
        if new_path == path:
            return
        if self._path_taken_by_other_item(path, new_path):
            self._warn_item_exists(self._tr("Rename"), new_path)
            return

        current_abs = os.path.abspath(self.current_file) if self.current_file else None
        path_abs = os.path.abspath(path)

        try:
            if not os.path.isdir(path) and current_abs == path_abs:
                # Save in place, then rename like any other file. Writing to the new name and
                # removing the old one deleted the note on a letter-case-only rename on Windows
                # (both names are the same file there) and left a copy when the removal failed.
                self.autosave_timer.stop()
                # A declined or failed save (a change made elsewhere, "Decide later") stops the
                # rename; the text stays in the editor.
                if self._editor_has_unsaved_changes() and not self._write_testlog(path):
                    return
            os.rename(path, new_path)
        except OSError:
            QMessageBox.warning(
                self,
                self._tr("Rename"),
                self._tr("Could not rename {name}.").format(name=os.path.basename(path)),
            )
            return

        self._update_tracked_paths(path, new_path)

        self.refresh_pinned()
        if current_abs == path_abs:
            self.current_file = new_path
            self.setWindowTitle(self._window_title(os.path.basename(new_path)))
            self._watch_open_note()
        self._select_file_in_tree(new_path, retry_attempts=6)
        self._start_fulltext_indexing()

    def _position_rename_dialog_cursor(self, dialog, current_name):
        line_edit = dialog.findChild(QLineEdit)
        if line_edit is None:
            return
        line_edit.setFocus(Qt.FocusReason.OtherFocusReason)
        line_edit.deselect()
        line_edit.setCursorPosition(len(current_name))

    def delete_item(self, path):
        # Outside Trash, Delete moves the item to Trash; inside it, Delete removes it for good.
        if self._is_trash_root(path):
            return
        permanent = not self.workspace_dir or is_in_trash(self.workspace_dir, path)
        # Look up the neighbour before the item disappears from the tree.
        next_path = self._next_file_in_same_folder(path)
        was_open = bool(self.current_file) and self._is_inside_folder(os.path.abspath(self.current_file), os.path.abspath(path))
        filename = os.path.basename(path)
        if permanent:
            question = (
                "Delete Folder {filename}? This cannot be undone."
                if os.path.isdir(path)
                else "Delete {filename}? This cannot be undone."
            )
        else:
            question = "Move folder {filename} to Trash?" if os.path.isdir(path) else "Move {filename} to Trash?"
        answer = QMessageBox.question(
            self,
            self._tr("Confirm Delete"),
            self._tr(question).format(filename=filename),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        # Save the open note first so Trash holds its latest text.
        if not permanent and was_open and not self._flush_pending_changes():
            return
        error = self._trash_or_delete_one(path, permanent)
        if error:
            QMessageBox.warning(self, self._tr("Confirm Delete"), error)
            return
        self.refresh_pinned()
        # Stay in the same folder, as archiving does.
        if was_open:
            if next_path and os.path.isfile(next_path):
                self.open_testlog(next_path)
            else:
                self.editor.clear()
                self.tree.clearSelection()
                self.setWindowTitle(self._window_title())
        elif next_path:
            self._select_file_in_tree(next_path)
        else:
            self.tree.clearSelection()
        self._start_fulltext_indexing()

    def _trash_or_delete_one(self, path, permanent):
        # Moves one item to Trash (or deletes it for good inside Trash) and forgets it in pins,
        # recent files and the search index. Returns None or an error message; no dialogs.
        # Callers save the open note first when it is being trashed.
        name = os.path.basename(path)
        try:
            if permanent:
                if os.path.isdir(path):
                    shutil.rmtree(path)
                else:
                    os.remove(path)
            else:
                move_to_trash(self.workspace_dir, path)
        except (TrashError, OSError):
            logger.exception("Could not %s %s", "delete" if permanent else "trash", path)
            if permanent:
                return self._tr("Could not delete {name}.").format(name=name)
            return self._tr("Could not move {name} to Trash.").format(name=name)
        self._remove_tracked_paths(path)
        self._remove_fulltext_index_entries_for_path(path)
        return None

    def _move_one(self, path, destination):
        # Moves one item into destination unless the name is taken. Returns None or an error
        # message; no dialogs.
        new_path = os.path.join(destination, os.path.basename(path))
        if os.path.abspath(new_path) == os.path.abspath(path):
            return None
        if self._path_taken_by_other_item(path, new_path):
            return self._tr("{name} already exists.").format(name=os.path.basename(new_path))
        try:
            os.rename(path, new_path)
        except OSError:
            logger.exception("Could not move %s", path)
            return self._tr("Could not move {name}.").format(name=os.path.basename(path))
        self._update_tracked_paths(path, new_path)
        return None

    def move_item(self, path):
        destination = QFileDialog.getExistingDirectory(
            self,
            self._tr("Move Item"),
            self._selected_directory_for_new_items(),
        )
        if not destination:
            return

        new_path = os.path.join(destination, os.path.basename(path))
        if os.path.abspath(new_path) == os.path.abspath(path):
            return
        error = self._move_one(path, destination)
        if error:
            QMessageBox.warning(self, self._tr("Move Item"), error)
            return
        self.refresh_pinned()
        self._select_file_in_tree(new_path)
        self._start_fulltext_indexing()

    def archive_item(self, path):
        if not self.workspace_dir or not path.endswith(".testlog") or not os.path.isfile(path):
            return

        was_open = bool(self.current_file) and os.path.abspath(path) == os.path.abspath(self.current_file)
        if was_open and not self._flush_pending_changes():
            return

        if self._is_inside_folder(os.path.abspath(path), archive_dir(self.workspace_dir)):
            return

        # Look up the neighbour before the move, while the archived file is still in the tree.
        next_path = self._next_file_in_same_folder(path)
        error = self._archive_one(path)
        if error:
            QMessageBox.warning(self, self._tr("Archive"), error)
            return
        self.refresh_pinned()

        # Stay in the current folder instead of revealing the file inside the archive folder.
        if was_open:
            if next_path:
                self.open_testlog(next_path)
            else:
                self.current_file = None
                self.editor.clear()
                self.tree.clearSelection()
                self.setWindowTitle(self._window_title())
        elif next_path:
            self._select_file_in_tree(next_path)
        else:
            self.tree.clearSelection()
        self._start_fulltext_indexing()

    @staticmethod
    def _notes_in(paths):
        return [path for path in paths if path.endswith(".testlog") and os.path.isfile(path)]

    def _affects_open_note(self, paths):
        if not self.current_file:
            return False
        current = os.path.abspath(self.current_file)
        return any(self._is_inside_folder(current, os.path.abspath(path)) for path in paths)

    def _report_bulk_result(self, title, total, failures):
        if not failures:
            return
        lines = [self._tr("{done} of {total} changed.").format(done=total - len(failures), total=total)]
        lines += failures[:5]
        if len(failures) > 5:
            lines.append(self._tr("and {count} more").format(count=len(failures) - 5))
        QMessageBox.warning(self, title, "\n".join(lines))

    def _after_items_left_folder(self, was_open, next_path):
        # Same follow-up as the single-item delete and archive: stay in the folder, and open
        # the next note there if the open note went away.
        self.refresh_pinned()
        if was_open:
            if next_path and os.path.isfile(next_path):
                self.open_testlog(next_path)
            else:
                self.current_file = None
                self.editor.clear()
                self.tree.clearSelection()
                self.setWindowTitle(self._window_title())
        elif next_path:
            self._select_file_in_tree(next_path)
        else:
            self.tree.clearSelection()
        self._start_fulltext_indexing()

    def bulk_set_status(self, paths, status):
        notes = self._notes_in(paths)
        failures = [
            self._tr("Could not save {name}").format(name=os.path.basename(path))
            for path in notes
            if not self.set_file_status(path, status)
        ]
        self._report_bulk_result(self._tr("Status"), len(notes), failures)

    def _current_tags(self, path):
        if self._is_open_file(path):
            return get_testlog_tags(self.editor.toPlainText())
        return self.fs_model.tags_for_path(path)

    def bulk_add_tags(self, paths):
        notes = self._notes_in(paths)
        if not notes:
            return
        text, accepted = QInputDialog.getText(self, self._tr("Add tags..."), self._tr("Tags to add (comma-separated):"))
        if accepted and normalize_testlog_tags(text):
            self._bulk_edit_tags(notes, add=[text])

    def bulk_remove_tags(self, paths):
        notes = self._notes_in(paths)
        present = []
        for path in notes:
            present += [tag for tag in self._current_tags(path) if tag not in present]
        if not present:
            return
        label = self._tr("Tags to remove (comma-separated):") + "\n" + format_testlog_tags(sorted(present))
        text, accepted = QInputDialog.getText(self, self._tr("Remove tags..."), label)
        if accepted and normalize_testlog_tags(text):
            self._bulk_edit_tags(notes, remove=[text])

    def _bulk_edit_tags(self, notes, add=(), remove=()):
        failures = []
        for path in notes:
            current = self._current_tags(path)
            merged = merge_testlog_tags(current, add=add, remove=remove)
            if merged != current and not self.set_file_tags(path, merged):
                failures.append(self._tr("Could not save {name}").format(name=os.path.basename(path)))
        self._report_bulk_result(self._tr("Tags"), len(notes), failures)

    def bulk_toggle_pin(self, paths):
        notes = self._notes_in(paths)
        if not notes:
            return
        if any(path not in self.pinned_files for path in notes):
            self.pinned_files += [path for path in notes if path not in self.pinned_files]
        else:
            self.pinned_files = [path for path in self.pinned_files if path not in notes]
        self._save_pinned_files()
        self.refresh_pinned()

    def bulk_archive(self, paths):
        if not self.workspace_dir:
            return
        archive = archive_dir(self.workspace_dir)
        notes = [path for path in self._notes_in(paths) if not self._is_inside_folder(os.path.abspath(path), archive)]
        if not notes:
            return
        was_open = self._affects_open_note(notes)
        if was_open and not self._flush_pending_changes():
            return
        next_path = self._next_file_in_same_folder(notes[0], exclude=notes)
        failures = [error for error in (self._archive_one(path) for path in notes) if error]
        self._after_items_left_folder(was_open, next_path)
        self._report_bulk_result(self._tr("Archive"), len(notes), failures)

    def bulk_move(self, paths):
        items = top_level_paths([path for path in paths if not self._is_trash_root(path)])
        if not items:
            return
        destination = QFileDialog.getExistingDirectory(self, self._tr("Move Item"), self._selected_directory_for_new_items())
        if not destination:
            return
        failures = []
        moved = []
        for path in items:
            if os.path.isdir(path) and self._is_inside_folder(os.path.abspath(destination), os.path.abspath(path)):
                # A folder cannot be moved into itself or one of its sub-folders.
                failures.append(self._tr("Could not move {name}.").format(name=os.path.basename(path)))
                continue
            error = self._move_one(path, destination)
            if error:
                failures.append(error)
            else:
                moved.append(os.path.join(destination, os.path.basename(path)))
        self.refresh_pinned()
        if moved:
            self._select_file_in_tree(moved[0], retry_attempts=6)
        self._start_fulltext_indexing()
        self._report_bulk_result(self._tr("Move Item"), len(items), failures)

    def bulk_delete(self, paths):
        items = top_level_paths([path for path in paths if self._is_tree_item(path) and not self._is_trash_root(path)])
        if not items:
            return
        if len(items) == 1:
            # One item left (for example a folder plus notes inside it): use the single-item
            # dialog, which names it.
            self.delete_item(items[0])
            return
        permanent = {path: not self.workspace_dir or is_in_trash(self.workspace_dir, path) for path in items}
        # One question for all; if anything would be deleted for good, say so.
        question = (
            "Delete {count} items? This cannot be undone."
            if any(permanent.values())
            else "Move {count} items to Trash?"
        )
        answer = QMessageBox.question(self, self._tr("Confirm Delete"), self._tr(question).format(count=len(items)))
        if answer != QMessageBox.StandardButton.Yes:
            return
        was_open = self._affects_open_note(items)
        # Save the open note first if it goes to Trash, so Trash holds its latest text.
        trashing_open_note = any(self._affects_open_note([path]) and not permanent[path] for path in items)
        if trashing_open_note and not self._flush_pending_changes():
            return
        next_path = self._next_file_in_same_folder(items[0], exclude=items)
        failures = [error for error in (self._trash_or_delete_one(path, permanent[path]) for path in items) if error]
        self._after_items_left_folder(was_open and self.current_file is None, next_path)
        self._report_bulk_result(self._tr("Confirm Delete"), len(items), failures)

    def bulk_restore(self, paths):
        items = top_level_paths([path for path in paths if self._is_trashed_item(path)])
        failures = []
        restored = []
        for path in items:
            new_path, error = self._restore_one(path)
            if error:
                failures.append(error)
            else:
                restored.append(new_path)
        self.refresh_pinned()
        if restored:
            self._select_file_in_tree(restored[0], retry_attempts=6)
        self._start_fulltext_indexing()
        self._report_bulk_result(self._tr("Restore"), len(items), failures)

    def _archive_one(self, path):
        # Marks one note done and moves it into Archive. Returns None or an error message; no
        # dialogs. Callers save the open note first.
        was_open = bool(self.current_file) and os.path.abspath(path) == os.path.abspath(self.current_file)
        target_dir = archive_dir(self.workspace_dir)
        name = os.path.basename(path)
        try:
            os.makedirs(target_dir, exist_ok=True)
        except OSError:
            logger.exception("Could not create the archive folder %s", target_dir)
            return self._tr("Could not move {name}.").format(name=name)

        # Archiving means finished. Mark it done before moving, and leave the file where
        # it is if that fails, so an archived note never keeps a stale status.
        current_status = self.current_status if was_open else read_testlog_status_from_archive(path)
        if current_status != "done" and not self.set_file_status(path, "done"):
            if was_open:
                # The editor already switched to "done"; put the old status back so a later
                # autosave does not mark a note that was never archived as done.
                self.current_status = current_status
                self._set_status_combo(current_status)
                self._replace_editor_text_preserving_cursor(
                    set_testlog_status(self.editor.toPlainText(), current_status)
                )
            return self._tr("Could not save {name}").format(name=name)

        new_path = self._available_path(os.path.join(target_dir, name))
        try:
            os.rename(path, new_path)
        except OSError:
            logger.exception("Could not move %s to the archive", path)
            if current_status != "done":
                self.set_file_status(path, current_status)
            return self._tr("Could not move {name}.").format(name=name)
        self._update_tracked_paths(path, new_path)
        return None

    def _next_file_in_same_folder(self, path, exclude=()):
        excluded = {os.path.normcase(os.path.abspath(p)) for p in exclude}
        index = self.fs_proxy_model.mapFromSource(self.fs_model.index(path))
        if not index.isValid():
            return None

        parent = index.parent()
        row = index.row()
        row_count = self.fs_proxy_model.rowCount(parent)
        # Prefer the file below in the tree's current sort order, then the one above.
        for candidate_row in [*range(row + 1, row_count), *range(row - 1, -1, -1)]:
            source_index = self.fs_proxy_model.mapToSource(self.fs_proxy_model.index(candidate_row, 0, parent))
            candidate_path = self.fs_model.filePath(source_index)
            if (
                candidate_path.endswith(".testlog")
                and os.path.isfile(candidate_path)
                and os.path.normcase(os.path.abspath(candidate_path)) not in excluded
            ):
                return candidate_path
        return None

    @staticmethod
    def _path_taken_by_other_item(path, new_path):
        # samefile lets a case-only rename ("Foo" -> "foo") through on case-insensitive filesystems.
        return os.path.exists(new_path) and not os.path.samefile(path, new_path)

    def _warn_item_exists(self, title, new_path):
        QMessageBox.warning(
            self,
            title,
            self._tr("{name} already exists.").format(name=os.path.basename(new_path)),
        )

    def _available_path(self, path):
        return available_path(path)

    def toggle_pin(self, path):
        if path in self.pinned_files:
            self.pinned_files = [p for p in self.pinned_files if p != path]
        else:
            self.pinned_files.append(path)
        self._save_pinned_files()
        self.refresh_pinned()

    def _selected_directory_for_new_items(self):
        if not hasattr(self, "tree"):
            return self.workspace_dir or ""

        index = self.tree.currentIndex()
        if not index.isValid():
            return self.workspace_dir or ""

        source_index = self.fs_proxy_model.mapToSource(index)
        path = self.fs_model.filePath(source_index)
        if os.path.isdir(path):
            return path
        return os.path.dirname(path) or self.workspace_dir or ""

    def _update_tracked_paths(self, old_path, new_path):
        old_abs = os.path.abspath(old_path)
        new_abs = os.path.abspath(new_path)

        updated_pins = []
        changed = False
        for pinned in self.pinned_files:
            pinned_abs = os.path.abspath(pinned)
            if pinned_abs == old_abs or pinned_abs.startswith(old_abs + os.sep):
                suffix = pinned_abs[len(old_abs):]
                updated_pins.append(new_abs + suffix)
                changed = True
            else:
                updated_pins.append(pinned)
        if changed:
            self.pinned_files = updated_pins
            self._save_pinned_files()

        self._rewrite_recent_paths(old_path, new_path)

        if self.current_file:
            current_abs = os.path.abspath(self.current_file)
            if current_abs == old_abs or current_abs.startswith(old_abs + os.sep):
                suffix = current_abs[len(old_abs):]
                self.current_file = new_abs + suffix
                self.setWindowTitle(self._window_title(os.path.basename(self.current_file)))
                # A move keeps the name (and so the window title), but the folder changes.
                self._refresh_note_header()
                self._watch_open_note()

    def _remove_tracked_paths(self, deleted_path):
        deleted_abs = os.path.abspath(deleted_path)
        new_pins = [
            p for p in self.pinned_files
            if not (os.path.abspath(p) == deleted_abs or os.path.abspath(p).startswith(deleted_abs + os.sep))
        ]
        if new_pins != self.pinned_files:
            self.pinned_files = new_pins
            self._save_pinned_files()

        if self.current_file:
            current_abs = os.path.abspath(self.current_file)
            if current_abs == deleted_abs or current_abs.startswith(deleted_abs + os.sep):
                self.current_file = None
                self._refresh_note_header()
                self._watch_open_note()

    def new_file_in_workspace(self):
        if not self.workspace_dir:
            QFileDialog.getExistingDirectory(self, self._tr("Select workspace first"))
            return
        if not self._flush_pending_changes():
            return
        target_dir = self._selected_directory_for_new_items()
        dialog = QInputDialog(self)
        dialog.setInputMode(QInputDialog.InputMode.TextInput)
        dialog.setWindowTitle(self._tr("New file"))
        dialog.setLabelText(self._tr("Filename (without .testlog):"))
        # A date and time name, selected: Enter accepts it, typing replaces it.
        dialog.setTextValue(default_note_name(target_dir, datetime.now()))
        name_field = dialog.findChild(QLineEdit)
        if name_field is not None:
            QTimer.singleShot(0, name_field.selectAll)
        dialog.resize(460, dialog.sizeHint().height())

        if dialog.exec() != QInputDialog.DialogCode.Accepted:
            return

        name = dialog.textValue()
        if not name.strip():
            return
        if not self._check_item_name(name.strip(), self._tr("New file")):
            return
        path = os.path.join(target_dir, name.strip() + ".testlog")
        if os.path.exists(path):
            # Saving would replace the existing note's content.
            self._warn_item_exists(self._tr("New file"), path)
            return
        self.current_file = path
        self._new_session()
        self._end_history_session()
        self.current_status = DEFAULT_TESTLOG_STATUS
        self._set_status_combo(self.current_status)
        self.editor.setPlainText(set_testlog_status(f"# {name.strip()}\n", self.current_status))
        self.save_file()
        self._select_file_in_tree(path)
        self.setWindowTitle(self._window_title(f"{name.strip()}.testlog"))
        # Ready to type or paste below the heading.
        cursor = self.editor.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.editor.setTextCursor(cursor)
        self.editor.setFocus(Qt.FocusReason.OtherFocusReason)

    def new_folder_in_workspace(self):
        if not self.workspace_dir:
            return
        dialog = QInputDialog(self)
        dialog.setInputMode(QInputDialog.InputMode.TextInput)
        dialog.setWindowTitle(self._tr("New folder"))
        dialog.setLabelText(self._tr("Folder name:"))
        dialog.resize(460, dialog.sizeHint().height())

        if dialog.exec() != QInputDialog.DialogCode.Accepted:
            return

        name = dialog.textValue()
        if not name.strip():
            return
        if not self._check_item_name(name.strip(), self._tr("New folder")):
            return
        target_dir = self._selected_directory_for_new_items()
        new_path = os.path.join(target_dir, name.strip())
        try:
            os.makedirs(new_path, exist_ok=True)
        except OSError:
            logger.exception("Could not create folder %s", new_path)
            QMessageBox.warning(self, self._tr("New folder"), self._tr("Could not create {name}.").format(name=name.strip()))
            return
        self._select_file_in_tree(new_path)
        self.tree.setFocus()

    def tree_item_clicked(self, index):
        # Shift+click and Ctrl+click only build a selection; opening (and saving) notes while
        # selecting would be surprising.
        if QApplication.keyboardModifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier):
            return
        source_index = self.fs_proxy_model.mapToSource(index)
        path = self.fs_model.filePath(source_index)
        if path.endswith(".testlog"):
            if self.current_file and os.path.abspath(path) == os.path.abspath(self.current_file):
                # Clicking (or Enter on) a note that is only being previewed keeps it.
                self._add_to_recent(path)
                return
            if not self._flush_pending_changes():
                return
            self.open_testlog(path)

    def tree_item_double_clicked(self, index):
        source_index = self.fs_proxy_model.mapToSource(index)
        path = self.fs_model.filePath(source_index)
        if path.endswith(".testlog") and os.path.isfile(path):
            self.rename_item(path)

    @staticmethod
    def _is_inside_folder(path, folder):
        return is_inside_folder(path, folder)

    def _open_most_recent_testlog(self):
        if not self.workspace_dir:
            return

        # Reopen the note that was open last; modification times also change on status
        # changes and archiving, so they are only a fallback for a workspace with no history.
        workspace_abs = os.path.abspath(self.workspace_dir)
        for recent_path in self._recent_files():
            recent_abs = os.path.abspath(recent_path)
            if (
                recent_abs.endswith(".testlog")
                and os.path.isfile(recent_abs)
                and self._is_inside_folder(recent_abs, workspace_abs)
                and not is_in_trash(workspace_abs, recent_abs)
                and self.open_testlog(recent_abs)
            ):
                return

        archive_dirs = {os.path.join(workspace_abs, name) for name in (ARCHIVE_DIR_NAME, *LEGACY_ARCHIVE_DIR_NAMES)}
        latest_path = None
        latest_mtime = -1.0

        for root, dirs, files in os.walk(self.workspace_dir):
            skip_trash_dirs(workspace_abs, root, dirs)
            if os.path.abspath(root) == workspace_abs:
                dirs[:] = [name for name in dirs if os.path.join(workspace_abs, name) not in archive_dirs]
            for name in files:
                if not name.endswith(".testlog"):
                    continue

                path = os.path.join(root, name)
                try:
                    mtime = os.path.getmtime(path)
                except OSError:
                    continue

                if mtime > latest_mtime:
                    latest_mtime = mtime
                    latest_path = path

        if latest_path:
            self.open_testlog(latest_path)
