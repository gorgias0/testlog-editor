"""One running TestLog Editor per settings file.

A second launch finds the first, asks it to come to the front and exits, so two windows never
autosave the same notes over each other. A lock file decides who runs (QLockFile notices when its
owner died); a local socket (a named pipe on Windows) carries the "come to the front" message.
Launches with other settings (scratch XDG_CONFIG_HOME in scripted checks, a redirected .ini on
Windows) are separate apps. See docs/plans/data-loss-protection.md.
"""

import hashlib
import logging
import os
import time

from PySide6.QtCore import QDir, QLockFile, QObject, Signal
from PySide6.QtNetwork import QAbstractSocket, QLocalServer, QLocalSocket

logger = logging.getLogger("testlog")

ACTIVATE_MESSAGE = b"activate\n"
CONNECT_TIMEOUT_MS = 500
# How long a second launch keeps trying to reach a first one that holds the lock but is still
# starting up (building its window can take seconds on a cold start).
STARTUP_WAIT_MS = 8000


def instance_key(user, settings_file_name):
    digest = hashlib.sha256(f"{user}\n{settings_file_name}".encode("utf-8")).hexdigest()
    return f"testlog-editor-{digest[:16]}"


class SingleInstance(QObject):
    # The second launch's activation token (Wayland's XDG_ACTIVATION_TOKEN), or "".
    activation_requested = Signal(str)

    def __init__(self, key, parent=None, lock_dir=None):
        super().__init__(parent)
        self.key = key
        self._server = None
        self._lock = QLockFile(os.path.join(lock_dir or QDir.tempPath(), f"{key}.lock"))
        # Never stale by age: only a lock whose process is gone may be taken over.
        self._lock.setStaleLockTime(0)

    def acquire(self, token="", wait_ms=STARTUP_WAIT_MS):
        """True: this is the one running app and it now listens for later launches.
        False: another one runs; it was asked to come to the front (or could not be reached in
        time) and the caller should exit."""
        deadline = time.monotonic() + wait_ms / 1000
        while True:
            if self._lock.tryLock(0):
                self._listen()
                return True
            if self.notify_running_instance(token):
                return False
            if time.monotonic() >= deadline:
                logger.warning("Another TestLog Editor holds %s but did not answer; not starting a second one", self.key)
                return False
            time.sleep(0.1)

    def notify_running_instance(self, token=""):
        """True when another instance is listening and was asked to come to the front."""
        socket = QLocalSocket()
        socket.connectToServer(self.key)
        if not socket.waitForConnected(CONNECT_TIMEOUT_MS):
            return False
        socket.write(ACTIVATE_MESSAGE + token.encode("utf-8"))
        socket.flush()
        socket.waitForBytesWritten(CONNECT_TIMEOUT_MS)
        socket.disconnectFromServer()
        if socket.state() != QLocalSocket.LocalSocketState.UnconnectedState:
            socket.waitForDisconnected(CONNECT_TIMEOUT_MS)
        return True

    def _listen(self):
        self._server = QLocalServer(self)
        # Only this user may ask the window to come forward.
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._on_new_connection)
        if self._server.listen(self.key):
            return True
        if self._server.serverError() == QAbstractSocket.SocketError.AddressInUseError:
            # A socket file left by a crashed app (Linux). Safe to remove: we hold the lock, so
            # nobody else can be serving it.
            QLocalServer.removeServer(self.key)
            if self._server.listen(self.key):
                return True
        # Still the one running app (the lock says so); later launches just cannot reach us.
        logger.warning("Could not listen for other launches on %s: %s", self.key, self._server.errorString())
        return False

    def _on_new_connection(self):
        while self._server.hasPendingConnections():
            self._handle_connection(self._server.nextPendingConnection())

    def _handle_connection(self, connection):
        buffer = bytearray()
        state = {"done": False}

        def read():
            buffer.extend(bytes(connection.readAll()))

        def finished():
            if state["done"]:
                return
            state["done"] = True
            read()
            if bytes(buffer).startswith(ACTIVATE_MESSAGE):
                token = bytes(buffer[len(ACTIVATE_MESSAGE):]).decode("utf-8", "replace").strip()
                self.activation_requested.emit(token)
            connection.deleteLater()

        connection.readyRead.connect(read)
        connection.disconnected.connect(finished)
        # The client may have sent everything and gone before these were connected.
        read()
        if connection.state() == QLocalSocket.LocalSocketState.UnconnectedState:
            finished()
