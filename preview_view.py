"""Everything that needs Qt WebEngine (Chromium).

Loading Qt WebEngine is the slowest part of starting the app, so main.py imports this module
only inside functions: when the preview is first shown, or when a PDF is exported. Never
import it, or any PySide6.QtWebEngine* module, at the top of main.py.
"""

from PySide6.QtGui import QDesktopServices
from PySide6.QtWebChannel import QWebChannel  # noqa: F401  (re-exported for main.py)
from PySide6.QtWebEngineCore import QWebEngineContextMenuRequest, QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView


class PreviewPage(QWebEnginePage):
    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        if (
            nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked
            and url.scheme().lower() == "file"
        ):
            return False
        if url.scheme().lower() not in {"", "about", "data", "file"}:
            QDesktopServices.openUrl(url)
            return False
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)


def configure_web_view_security(web_view, *, allow_javascript=False):
    settings = web_view.settings()
    settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, allow_javascript)
    settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
    settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
    settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
    settings.setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, False)
    settings.setAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, False)
    if hasattr(QWebEngineSettings.WebAttribute, "HyperlinkAuditingEnabled"):
        settings.setAttribute(QWebEngineSettings.WebAttribute.HyperlinkAuditingEnabled, False)
    if hasattr(settings, "setUnknownUrlSchemePolicy") and hasattr(QWebEngineSettings, "UnknownUrlSchemePolicy"):
        settings.setUnknownUrlSchemePolicy(
            QWebEngineSettings.UnknownUrlSchemePolicy.DisallowUnknownUrlSchemes
        )


def create_web_view(*, allow_javascript=False, page_class=None):
    web_view = QWebEngineView()
    if page_class is not None:
        web_view.setPage(page_class(web_view))
    configure_web_view_security(web_view, allow_javascript=allow_javascript)
    return web_view


def copy_web_action():
    return QWebEnginePage.WebAction.Copy


def copy_image_web_action():
    return QWebEnginePage.WebAction.CopyImageToClipboard


def is_image_context_request(request):
    return (
        request is not None
        and request.mediaType() == QWebEngineContextMenuRequest.MediaType.MediaTypeImage
    )
