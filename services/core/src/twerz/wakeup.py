"""Optional single-host wake hint. PostgreSQL remains the durable queue."""

import os
from pathlib import Path
from threading import Event
from time import monotonic


def marker() -> Path | None:
    directory = os.getenv("TWERZ_WAKE_DIR")
    return Path(directory) / "activity" if directory else None


def notify() -> None:
    path = marker()
    if path:
        try:
            path.touch()
        except OSError:
            # A failed hint must never change a committed HTTP response.
            print("Worker notification unavailable", flush=True)


class Idle:
    def __init__(self) -> None:
        self.path = marker()
        self.seen = self.stamp()
        self.active_until = monotonic() + 90

    def stamp(self) -> int:
        if self.path:
            try:
                return self.path.stat().st_mtime_ns
            except FileNotFoundError:
                pass
        return 0

    def wait(self, stopped: Event) -> None:
        if not self.path:
            stopped.wait(0.5)
            return
        # A missed hint, scheduled job or retry is recovered by the next sweep.
        deadline = monotonic() + 1800
        while not stopped.wait(1):
            now = monotonic()
            current = self.stamp()
            if current != self.seen:
                self.seen = current
                self.active_until = now + 90
            if now < self.active_until or now >= deadline:
                return
