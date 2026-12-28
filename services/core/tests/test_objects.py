from uuid import uuid4

import pytest
from sqlalchemy import Engine
from test_access import client, first, join

from twerz import objects


def test_flag(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    o = client()
    bid = join(o, first(admin))
    monkeypatch.setenv("TWERZ_RESULTS_TENANTS", str(uuid4()))
    monkeypatch.setenv("TWERZ_REVIEW_TENANTS", "")
    assert o.post(f"/api/v1/review/{uuid4()}/{uuid4()}?version=0").status_code == 404
    assert o.get("/api/v1/results").status_code == 404
    assert not o.get("/api/v1/session").json()["choices"][0]["results_enabled"]
    monkeypatch.setenv("TWERZ_RESULTS_TENANTS", str(bid))
    assert o.get("/api/v1/results").status_code == 200


def test_binding(bucket: None) -> None:
    bid = uuid4()
    item = uuid4()
    ref = objects.put(bid, "proofs", item, b"fixture")
    assert ref == objects.put(bid, "proofs", item, b"fixture")
    assert objects.get(bid, "proofs", ref) == b"fixture"
    with pytest.raises(objects.Unavailable):
        objects.get(uuid4(), "proofs", ref)
    objects.client().put_object(
        Bucket="fictional-source", Key=objects.key(bid, "proofs", ref), Body=b"changed"
    )
    with pytest.raises(objects.Unavailable):
        objects.get(bid, "proofs", ref)


def test_private_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TWERZ_BUCKET", "fictional-production")
    with pytest.raises(ValueError):
        objects.validate("staging")
