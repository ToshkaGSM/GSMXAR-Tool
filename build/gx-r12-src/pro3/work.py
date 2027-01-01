"""Cancellable I/O with queued dispatch. GUI methods are called on the GUI thread."""
import threading

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, Qt, pyqtSignal, pyqtSlot


class Interrupted(Exception):
    pass


class _Runner(QRunnable):
    def __init__(self, owner, func):
        super().__init__()
        self.owner, self.func = owner, func

    def run(self):
        try:
            result = self.func(self.owner.progress)
            response = (True, result)
        except Exception as exc:
            response = (False, exc)
        try:
            self.owner.finished.emit(*response)
        except RuntimeError:
            pass  # The receiving window has been destroyed.


class Task(QObject):
    finished = pyqtSignal(bool, object)
    update = pyqtSignal(object, object)

    def __init__(self, parent, func, success, failure, progress=None, cleanup=None, *, committed=False):
        super().__init__(parent)
        self.stop_event = threading.Event()
        self.running = True
        # A writer which has atomically committed its result must not report a late click
        # on Cancel as an aborted operation while its success event is still in the queue.
        self.committed = committed
        self.success, self.failure, self.notify, self.cleanup = success, failure, progress, cleanup
        self.finished.connect(self._finish, Qt.ConnectionType.QueuedConnection)
        self.update.connect(self._update, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(_Runner(self, func))

    def cancel(self):
        self.stop_event.set()

    def progress(self, n=0, total=0):
        if self.stop_event.is_set():
            raise Interrupted("Операция отменена.")
        if self.notify and (n or total):
            self.update.emit(n, total)

    @pyqtSlot(object, object)
    def _update(self, n, total):
        if self.running and not self.stop_event.is_set() and self.notify:
            self.notify(n, total)

    @pyqtSlot(bool, object)
    def _finish(self, ok, value):
        self.running = False
        try:
            if self.stop_event.is_set() and not (self.committed and ok):
                self.failure(Interrupted("Операция отменена."))
            elif ok:
                self.success(value)
            else:
                self.failure(value)
        finally:
            if self.cleanup:
                self.cleanup()
            self.deleteLater()
