import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QTextEdit

from qt_translations import install_qt_translation


def _menu_texts():
    edit = QTextEdit()
    edit.setPlainText("text")
    menu = edit.createStandardContextMenu()
    texts = [action.text().replace("&", "") for action in menu.actions() if action.text()]
    menu.deleteLater()
    return texts


def test_editor_menu_follows_the_language():
    QApplication.instance() or QApplication(sys.argv)
    try:
        assert install_qt_translation("sv")
        swedish = _menu_texts()
        assert "Klistra in" in " ".join(swedish), swedish  # Paste
        assert not install_qt_translation("en")
        english = _menu_texts()
        assert "Paste" in " ".join(english), english
        assert install_qt_translation("sv") and install_qt_translation("sv")  # replaces, never stacks
        assert "Klistra in" in " ".join(_menu_texts())
    finally:
        install_qt_translation("en")
