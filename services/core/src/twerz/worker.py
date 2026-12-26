import signal
from threading import Event
from types import FrameType

from twerz.config import Settings


def main() -> None:
    Settings()
    stopped = Event()

    def stop(signum: int, frame: FrameType | None) -> None:
        stopped.set()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, stop)
    print("Worker started (idle)", flush=True)
    while not stopped.wait(0.5):
        pass
    print("Worker stopped", flush=True)


if __name__ == "__main__":
    main()
