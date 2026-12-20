"""Single-instance guard using QLocalServer/QLocalSocket to prevent duplicate background processes."""

from collections.abc import Callable

from PySide6.QtCore import QObject
from PySide6.QtNetwork import QLocalServer, QLocalSocket


class SingleInstanceGuard(QObject):
    """Ensures only one Reistant instance runs per user session."""

    def __init__(self, key: str = "ReistantSingleInstance", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._key = key
        self._server: QLocalServer | None = None
        self._on_activate: Callable[[], None] | None = None

    def try_acquire(self, on_activate: Callable[[], None] | None = None) -> bool:
        """Return True if this process owns the lock; False if another instance was notified."""
        probe = QLocalSocket(self)
        probe.connectToServer(self._key)
        if probe.waitForConnected(250):
            probe.write(b"SHOW")
            probe.flush()
            probe.waitForBytesWritten(250)
            probe.disconnectFromServer()
            return False

        QLocalServer.removeServer(self._key)
        server = QLocalServer(self)
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not server.listen(self._key):
            return True

        self._on_activate = on_activate
        server.newConnection.connect(self._handle_connection)
        self._server = server
        return True

    def _handle_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            client = self._server.nextPendingConnection()
            if client is None:
                continue
            client.waitForReadyRead(200)
            data = bytes(client.readAll()).decode("utf-8", errors="ignore").strip()
            client.close()
            client.deleteLater()
            if data == "SHOW" and self._on_activate is not None:
                self._on_activate()

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
            self._server = None
        QLocalServer.removeServer(self._key)
