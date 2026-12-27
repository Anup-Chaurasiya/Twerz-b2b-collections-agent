"""Phase 14 release gate. Run explicitly on the disposable database."""

from concurrent.futures import ThreadPoolExecutor
from time import perf_counter

import pytest
import test_access
from fastapi.testclient import TestClient
from scale_worker import NOW, seed
from sqlalchemy import Engine
from test_access import client, first, join
from test_imports import CSV, commit, upload

from twerz.api import create_app


def test_mixed(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(lambda: NOW)
    monkeypatch.setattr(test_access, "create_app", lambda: app)
    owner = client()
    bid = join(owner, first(admin))
    seed(admin, owner, bid, 10000)
    readers = [client() for _ in range(20)]
    for r in readers:
        assert r.post("/api/v1/select", json={"business": bid}).status_code == 200
    data = (
        CSV.splitlines()[0]
        + "\n"
        + "".join(
            f"DEMO,B{i},INV{i},2040-11-02,2040-12-02,2400.00,2350.00,2040-12-15\n"
            for i in range(1000)
        )
    )

    def read(r: TestClient) -> float:
        start = perf_counter()
        for attempt in range(3):
            result = r.get("/api/v1/today")
            if result.status_code != 409:
                break
        duration = perf_counter() - start
        if attempt:
            print("refresh retries", attempt)
        assert result.status_code == 200 and result.content.count(b'"bills":') == 10000
        return duration

    times = []
    with ThreadPoolExecutor(21) as pool:
        for wave in ("cold", "warm", "post_commit"):
            if wave == "post_commit":
                commit(owner, upload(owner, data))
            job = pool.submit(upload, owner, data)
            sample = sorted(pool.map(read, readers))
            job.result()
            print(wave, "p95 ms", round(sample[18] * 1000), flush=True)
            times.extend(sample)
    p95 = sorted(times)[56]
    print("mixed p95 ms", round(p95 * 1000), flush=True)
    assert p95 <= 0.750
