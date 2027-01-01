"""Long-running ADB operations. Progress comes from adb, never from a simulated timer."""
from __future__ import annotations

from dataclasses import dataclass
import re
import subprocess
import threading
import time

from . import diagnostics as adb
from .work import Interrupted


class Uncertain(RuntimeError):
    """The host cannot establish how far the phone got. Do not retry automatically."""


class Transfer:
    """Arbitrate Stop vs. starting a write without racing the UI's queued progress events."""
    def __init__(self):
        self._lock = threading.Lock()
        self._stopped = False
        self._process = None
        self.writing = False

    def stop(self, force=False):
        with self._lock:
            if self.writing and not force:
                return False
            self._stopped = True
            if self._process is not None and self._process.poll() is None:
                self._process.terminate()  # Only the adb client started for this command.
            return True

    def check(self):
        if self._stopped:
            if self.writing:
                raise Uncertain("Клиент ADB остановлен. Изменения могли сохраниться. Проверьте экран и журнал рекавери.")
            raise Interrupted("Проверка остановлена до передачи ZIP.")

    def arm(self):
        with self._lock:
            self.check()
            self.writing = True

    def start(self, args):
        exe, options = adb.process_options("adb.exe")
        with self._lock:
            self.check()
            self._process = subprocess.Popen([exe, *args], stderr=subprocess.STDOUT, bufsize=0, **options)
            return self._process

    def detach(self):
        with self._lock:
            self._process = None


@dataclass(frozen=True)
class Output:
    code: int
    text: str
    error: str = ""


_PROGRESS = re.compile(r"^(?:(?:serving|sending):.*\(\s*~?(\d{1,5})%\s*\)|\[\s*(\d{1,3})%\])")
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_ERROR = re.compile(
    r"(?i)^(?:adb(?:\.exe)?: (?:error:|failed|cannot|sideload connection failed)|error[: !]|failure\b|"
    r"E:|E\d{3,5}:|failed to |cannot |permission denied|unable to |no space left|.*:\s+(?:not found|permission denied)$)"
    r"|error installing zip|updater? process ended with (?:error|signal)|install(?:ation)? (?:aborted|failed)"
    r"|script aborted|signature verification failed|assert failed|zip file is corrupt|invalid zip file"
)


def _lines(pipe):
    # adb writes carriage-return progress, fragmented UTF-8 and conventional lines.
    pending = b""
    while data := pipe.read(8192):
        pieces = re.split(br"[\r\n]", pending + data)
        pending = pieces.pop()
        for raw in pieces:
            if raw:
                yield raw
        if len(pending) > 8192:
            yield pending[:8192]
            pending = pending[8192:]
    if pending:
        yield pending


def _clean(raw):
    text = _ANSI.sub("", raw.decode("utf-8", "replace"))
    return "".join(c for c in text if c.isprintable() or c == "\t").strip()


def stream(args, transfer, tick, *, echo=True):
    """Drain both pipes without a short query timeout or a growing transcript in memory."""
    proc = transfer.start(args)
    error = tail = ""
    previous = None
    pending = []
    last = 0.0
    shown = 0
    try:
        for raw in _lines(proc.stdout):
            line = _clean(raw)
            if not line:
                continue
            percent = _PROGRESS.search(line)
            if percent:
                n = int(percent.group(1) or percent.group(2))
                if n != previous:
                    tick("percent", n)
                    previous = n
                # On disconnect stderr may follow the last progress record without a CR.
                line = line[percent.end():].strip()
                if not line or (percent.group(2) and "adb:" not in line and not _ERROR.search(line)):
                    continue
            if "push" in args or "sideload" in args:
                # Preserve diagnostic text without echoing the full path of a local ZIP.
                source = args[-2] if "push" in args else args[-1]
                line = line.replace(source, "[ZIP]")
            if not error and _ERROR.search(line):
                error = line[:512]
            tail = (tail + line[:2048] + "\n")[-8192:]
            if not echo or shown > 128 * 1024:
                continue
            pending.append(line[:2048])
            shown += len(pending[-1])+1
            if shown > 128 * 1024:
                pending.append("Вывод сокращён. Полный журнал запрашивайте в рекавери.")
            now = time.monotonic()
            if now - last >= .12 or len(pending) >= 48:
                tick("line", "\n".join(pending))
                pending.clear()
                last = now
        if pending:
            tick("line", "\n".join(pending))
        code = proc.wait()
        transfer.check()
        return Output(code, tail.strip(), error)
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait()
        proc.stdout.close()
        transfer.detach()
