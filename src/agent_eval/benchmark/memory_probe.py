"""Best-effort, sampled Linux process-tree resident memory measurement.

The peak is the largest *simultaneous* sum of resident set sizes observed, not
an exact high-water mark. Short-lived processes and peaks between polls can be
missed, and shared pages can be counted once per process. No privileges are
required; inaccessible or already-exited processes cannot be measured.
"""
import os
import sys
import threading


_PROC = "/proc"


def _stat(pid: int) -> tuple[int, int, int] | None:
    """Return (parent PID, start time, RSS pages), or None if unreadable."""
    try:
        with open(f"{_PROC}/{pid}/stat", encoding="utf-8", errors="replace") as stream:
            stat = stream.read()
        # comm is parenthesized and can itself contain spaces or parentheses.
        fields = stat[stat.rindex(")") + 2:].split()
        return int(fields[1]), int(fields[19]), int(fields[21])
    except (OSError, ValueError, IndexError):
        return None


class PeakMemorySampler:
    """Poll a PID and its descendants; ``peak_bytes`` is None without a sample.

    Use as a context manager around the lifetime of a subprocess, or call
    start() and stop() explicitly. A sampler is single-use. The root PID's
    start time guards against accidentally tracking a later process with the
    same PID. Polling cannot retain descendants after they are reparented.
    """

    def __init__(self, pid: int, interval: float = 0.05):
        if pid <= 0 or interval <= 0:
            raise ValueError("pid and interval must be positive")
        self.pid = pid
        self.interval = interval
        self.peak_bytes: int | None = None
        self._identity: int | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._started = False

    def _sample(self) -> bool:
        root = _stat(self.pid)
        if root is None or (self._identity is not None and root[1] != self._identity):
            return False
        self._identity = root[1]
        processes = {self.pid: root}
        try:
            with os.scandir(_PROC) as entries:
                for entry in entries:
                    if entry.name.isdecimal():
                        pid = int(entry.name)
                        if pid != self.pid:
                            stat = _stat(pid)
                            if stat is not None:
                                processes[pid] = stat
        except OSError:
            return False
        # A root that exited during the scan cannot anchor a reliable tree.
        current = _stat(self.pid)
        if current is None or current[1] != self._identity:
            return False
        children: dict[int, list[int]] = {}
        for pid, (parent, _, _) in processes.items():
            if pid != self.pid:
                children.setdefault(parent, []).append(pid)
        pages = 0
        pending = [self.pid]
        seen = set()
        while pending:
            pid = pending.pop()
            if pid in seen:
                continue
            seen.add(pid)
            pages += max(0, processes[pid][2])
            pending.extend(children.get(pid, ()))
        size = pages * os.sysconf("SC_PAGE_SIZE")
        self.peak_bytes = max(self.peak_bytes or 0, size)
        return True

    def start(self):
        if self._started:
            raise RuntimeError("sampler is single-use")
        self._started = True
        if sys.platform.startswith("linux") and self._sample():
            self._thread = threading.Thread(target=self._poll, daemon=True)
            self._thread.start()
        return self

    def _poll(self):
        while not self._stop.wait(self.interval):
            if not self._sample():
                break

    def stop(self):
        if self._thread is not None and not self._stop.is_set():
            self._stop.set()
            self._thread.join()
            self._sample()
        return self.peak_bytes

    def __enter__(self):
        return self.start()

    def __exit__(self, exc_type, exc_value, traceback):
        self.stop()
