"""Only one copy of the app runs at a time. Two copies would overwrite each
other's saved places. Starting it again brings the open window forward."""
from __future__ import annotations

import hashlib
import sys
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QLockFile
from PySide6.QtNetwork import QLocalServer, QLocalSocket


class OneCopy:
    def __init__(self, folder: Path):
        self._lock = QLockFile(str(folder / "running.lock"))
        self._lock.setStaleLockTime(0)  # only a copy that is gone may be replaced
        self._name = "pdf-reader-" + hashlib.sha256(str(folder).lower().encode()).hexdigest()[:16]
        self._server: QLocalServer | None = None
        self.first = self._lock.tryLock(0)
        if self.first:
            self._server = QLocalServer()
            self._server.listen(self._name)

    def tell_the_other(self, path: str, seconds: float = 5) -> bool:
        """Ask the copy that is open to come forward, and to open this file."""
        if sys.platform == "win32":
            import ctypes

            ctypes.windll.user32.AllowSetForegroundWindow(-1)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            socket = QLocalSocket()
            socket.connectToServer(self._name)
            if socket.waitForConnected(300):
                socket.write(path.encode() + b"\n")
                socket.flush()
                # Stay until it has answered, or the message can get lost
                if socket.waitForReadyRead(int(max(end - time.monotonic(), 0.1) * 1000)):
                    return True
            time.sleep(0.1)  # it may still be starting
        return False

    def when_started_again(self, act: Callable[[str], None]) -> None:
        def called() -> None:
            while socket := self._server.nextPendingConnection():
                def read(socket=socket) -> None:
                    if socket.canReadLine():
                        path = bytes(socket.readLine().data()).decode().strip()
                        socket.write(b"ok\n")
                        socket.flush()
                        act(path)

                socket.disconnected.connect(socket.deleteLater)
                socket.readyRead.connect(read)
                read()

        if self._server:
            self._server.newConnection.connect(called)
            called()

    def close(self) -> None:
        if self._server:
            self._server.close()
        if self.first:
            self._lock.unlock()
