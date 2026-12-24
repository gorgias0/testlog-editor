"""Qt's own translations (the editor's right-click menu, standard dialog buttons and the like).

The app's own texts come from translations.py; texts built into Qt need Qt's translation files,
which ship with PySide6 (and with the packaged build) in its translations folder.
"""

import logging

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QTranslator

logger = logging.getLogger("testlog")

# App language code -> locale of Qt's translation files.
QT_LOCALES = {"sv": "sv_SE"}

_installed = []


def install_qt_translation(language):
    """Use Qt's built-in texts in `language` ("en" or "sv"); replaces any earlier one.

    Returns True when a translation is active. English needs none: Qt's texts are English.
    """
    app = QCoreApplication.instance()
    while _installed:
        translator = _installed.pop()
        if app is not None:
            app.removeTranslator(translator)
    locale_name = QT_LOCALES.get(language)
    if app is None or locale_name is None:
        return False
    translator = QTranslator(app)
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if not translator.load(QLocale(locale_name), "qtbase", "_", folder):
        logger.warning("Qt's %s translation was not found in %s", language, folder)
        return False
    app.installTranslator(translator)
    _installed.append(translator)
    return True
