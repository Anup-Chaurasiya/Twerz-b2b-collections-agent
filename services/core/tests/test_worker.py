import signal
import subprocess
import sys


def test_shutdown(empty_worker_db: None) -> None:
    if sys.platform == "win32":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP
        shutdown = signal.CTRL_BREAK_EVENT
    else:
        flags = 0
        shutdown = signal.SIGTERM
    process = subprocess.Popen(
        [sys.executable, "-m", "twerz.worker"],
        stdout=subprocess.PIPE,
        text=True,
        creationflags=flags,
    )
    try:
        assert process.stdout
        assert process.stdout.readline().strip() == "Worker started"
        process.send_signal(shutdown)
        output, _ = process.communicate(timeout=5)
        assert process.returncode == 0
        assert output.strip() == "Worker stopped"
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
