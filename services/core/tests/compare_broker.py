"""Opt-in, local-only Redis, Celery and Beat comparison. No tenant data in Redis."""

import subprocess
from datetime import datetime
from importlib import import_module
from threading import Event
from time import perf_counter, sleep
from uuid import uuid4

from sqlalchemy import Engine, text

from twerz import worker
from twerz.config import Settings

IMAGE = "redis@sha256:7c001f908c1ff6b7cb87fabf75dce17abea4de0f4a4a1e26d94a43a7c2a4ddb2"


def compare(admin: Engine, jobs: Engine, bid: str, now: datetime) -> None:
    settings = Settings()
    assert settings.env == "test" and settings.db_name.startswith("twerz_test_")
    assert admin.url.database == jobs.url.database == settings.db_name
    celery = import_module("celery")
    beat = import_module("celery.beat")
    testing = import_module("celery.contrib.testing.worker")
    name = "twerz-benchmark-" + uuid4().hex
    container = subprocess.check_output(
        [
            "docker",
            "run",
            "--rm",
            "-d",
            "--name",
            name,
            "-p",
            "127.0.0.1::6379",
            "--memory",
            "128m",
            IMAGE,
            "redis-server",
            "--save",
            "",
            "--appendonly",
            "no",
        ],
        text=True,
    ).strip()
    try:
        port = int(
            subprocess.check_output(
                ["docker", "port", container, "6379/tcp"], text=True
            )
            .strip()
            .split(":")[-1]
        )
        app = celery.Celery("synthetic", broker=f"redis://127.0.0.1:{port}/0")
        queue = uuid4().hex
        app.conf.update(
            task_default_queue=queue,
            task_ignore_result=True,
            accept_content=["json"],
            task_serializer="json",
            worker_prefetch_multiplier=1,
            worker_enable_remote_control=False,
            broker_connection_max_retries=2,
            beat_schedule={
                "tick": {
                    "task": "synthetic.tick",
                    "schedule": 0.5,
                    "options": {"expires": 5},
                }
            },
        )
        started = Event()
        done = Event()
        results = []

        def tick() -> None:
            started.set()
            token = worker.claim(jobs)
            results.append(bool(token and worker.process(jobs, token, lambda: now)))
            done.set()

        app.task(name="synthetic.tick")(tick)

        def reset() -> None:
            with admin.begin() as c:
                c.execute(
                    text("update work_queue set due_at=now() where bid=:b"), {"b": bid}
                )

        reset()
        start = perf_counter()
        tick()
        direct = perf_counter() - start
        assert results == [True]
        started.clear()
        done.clear()
        reset()
        with testing.start_worker(
            app, pool="solo", perform_ping_check=False, shutdown_timeout=15
        ):
            scheduler = beat.Scheduler(app=app)
            try:
                start = perf_counter()
                while perf_counter() - start < 5:
                    scheduler.tick()
                    if scheduler.schedule["tick"].total_run_count:
                        break
                    sleep(0.02)
                assert scheduler.schedule["tick"].total_run_count == 1
                assert started.wait(8)
                assert done.wait(40)
                via = perf_counter() - start
                assert results == [True, True]
                print(
                    f"repeat direct={direct:.3f}s via Redis+Celery+Beat={via:.3f}s",
                    flush=True,
                )
            finally:
                scheduler.close()
        app.close()
    finally:
        subprocess.run(
            ["docker", "stop", "--time", "3", container],
            check=True,
            stdout=subprocess.DEVNULL,
        )
