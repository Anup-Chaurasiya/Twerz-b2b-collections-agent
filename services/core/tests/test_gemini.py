import json
from datetime import UTC, datetime
from decimal import Decimal
from threading import Event
from uuid import UUID, uuid4

import httpx
import pytest
import test_access
from sqlalchemy import Engine
from test_access import client, first, join
from test_assistant import response
from test_imports import commit, upload

from twerz import assistant, gemini_eval
from twerz.api import create_app
from twerz.gemini_contract import InvalidProposal
from twerz.intelligence import COPY, GREETINGS, Fake, Reply, exact


def enable(patch: pytest.MonkeyPatch, bid: str) -> None:
    for name, value in {
        "TWERZ_AI_ENABLED": "true",
        "TWERZ_AI_TENANTS": bid,
        "TWERZ_REVIEW_TENANTS": bid,
        "TWERZ_AI_DAILY_CAP": "0.16384",
        "TWERZ_AI_MONTHLY_CAP": "0.32768",
        "TWERZ_AI_MAX_TOKEN_RATE": "0.00001",
        "TWERZ_AI_MODEL": "gemini-fixture",
        "GEMINI_API_KEY": "synthetic-private",
    }.items():
        patch.setenv(name, value)


def test_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TWERZ_AI_ENABLED", raising=False)
    assert assistant.configured("production") is None
    bid = uuid4()
    enable(monkeypatch, str(bid))
    p = assistant.configured("staging")
    assert p and p.permits(bid) and not p.permits(uuid4())
    assert "synthetic-private" not in repr(p)
    with pytest.raises(ValueError):
        create_app()
    for name, bad in [
        ("GEMINI_API_KEY", ""),
        ("TWERZ_AI_MODEL", "bad/key"),
        ("TWERZ_AI_TENANTS", "*"),
        ("TWERZ_REVIEW_TENANTS", str(uuid4())),
        ("TWERZ_AI_MAX_TOKEN_RATE", "NaN"),
        ("TWERZ_AI_DAILY_CAP", "0.01"),
        ("TWERZ_AI_MONTHLY_CAP", "Infinity"),
        ("TWERZ_AI_MONTHLY_CAP", "0.1"),
    ]:
        with monkeypatch.context() as patch, pytest.raises(ValueError):
            patch.setenv(name, bad)
            assistant.configured("production")


def test_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    wait = Event()
    monkeypatch.setattr(assistant, "DEADLINE", 0.01)
    try:
        assert assistant.bounded(lambda: wait.wait(2)) is None
    finally:
        wait.set()


def test_language_only_monthly(admin: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(lambda: datetime(2026, 12, 15, 9, tzinfo=UTC))
    monkeypatch.setattr(test_access, "create_app", lambda: app)
    cl = client()
    bid = join(cl, first(admin))
    invoice = commit(cl, upload(cl))["rows"][0]["invoice"]
    version = cl.get("/api/v1/invoices/" + invoice).json()["version"]
    enable(monkeypatch, str(bid))
    p = assistant.configured("production")
    assert p and p.permits(UUID(str(bid)))
    app.state.assistant = p
    sent = []

    def send(self: httpx.HTTPTransport, req: httpx.Request) -> httpx.Response:
        data = json.loads(req.content)
        sent.append(json.loads(data["input"]))
        if len(sent) == 1:
            raise httpx.ReadTimeout("synthetic-private")
        return response(Fake().draft_message("hi").model_dump_json())

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    with pytest.raises(ValueError):
        assistant.invoke(p, lambda m: m.interpret_reply("private reply"))
    assert not sent

    def draft(day: int, lang: str) -> str:
        app.state.case_clock = lambda: datetime(2026, 12, day, 19, tzinfo=UTC)
        result = cl.post(f"/api/v1/draft/{invoice}?language={lang}&version={version}")
        assert result.status_code == 200 and "synthetic-private" not in result.text
        assert "240000.00" in result.json()["body"]
        return str(result.json()["mode"])

    assert draft(14, "en") == "manual"
    assert draft(14, "hi") == "manual"
    assert draft(15, "hi-Latn") == "manual"  # wrong response language
    assert draft(16, "hi") == "manual"  # monthly cap
    assert draft(31, "hi") == "gemini"  # January in India
    assert sent == [{"evidence": code} for code in ("en", "hi-Latn", "hi")]


def test_compare(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def send(req: httpx.Request) -> httpx.Response:
        source = json.loads(json.loads(req.content)["input"])["evidence"]
        calls.append(source)
        answer = (
            Fake().draft_message(source)
            if source in gemini_eval.LANGUAGES
            else Fake().interpret_reply(source)
        )
        return response(
            quoted(answer) if isinstance(answer, Reply) else answer.model_dump_json()
        )

    def run(cap: int) -> None:
        result = gemini_eval.compare(
            "gemini-test",
            "fake",
            Decimal("0.00030"),
            Decimal(cap),
            httpx.MockTransport(send),
        )
        assert result["simulation"] and not result["incomplete"]
        assert Decimal(result["usage_at_max_rate_inr"]) == Decimal("5.40")
        assert Decimal(result["batch_ceiling_inr"]) == 50
        assert all(result["draft_checks"].values())
        assert result["candidate"]["actions"] == result["local"]["actions"]
        assert result["candidate"]["cases"] == 57
        for lang, total in {"hi": 13, "hi-Latn": 15, "en": 29}.items():
            assert result["local"]["by_language"][lang]["language_correct"] == total
            assert result["candidate"]["by_language"][lang]["language_correct"] == total

    with pytest.raises(ValueError):
        run(0)
    assert not calls
    run(50)
    assert len(calls) == 60
    rejected = []

    def invalid(req: httpx.Request) -> httpx.Response:
        rejected.append(1)
        if len(rejected) == 1:
            return response("{}")
        return httpx.Response(429)

    report = gemini_eval.compare(
        "gemini-test",
        "fake",
        Decimal("0.000001"),
        Decimal(1),
        httpx.MockTransport(invalid),
    )
    assert report["incomplete"] and report["rejected_outputs"] == 1
    assert len(rejected) == 2
    monkeypatch.setattr(gemini_eval, "DIGEST", "changed")
    with pytest.raises(ValueError):
        run(50)
    assert len(calls) == 60


def test_incremental_stop() -> None:
    calls = []

    def send(req: httpx.Request) -> httpx.Response:
        calls.append(1)
        return response("{}")

    report = gemini_eval.compare(
        "gemini-test",
        "fake",
        Decimal("0.00030"),
        Decimal("4.91520"),
        httpx.MockTransport(send),
    )
    assert len(calls) == 1 and report["incomplete"]
    assert report["stop_reason"] == "budget"
    assert Decimal(report["usage_at_max_rate_inr"]) == Decimal("0.09")
    assert report["rejected_outputs"] == 1


def quoted(reply: Reply) -> str:
    def strip(value: object) -> object:
        if isinstance(value, dict):
            if "quote" in value:
                return {"quote": value["quote"]}
            return {k: strip(v) for k, v in value.items()}
        if isinstance(value, list):
            return [strip(v) for v in value]
        return value

    return json.dumps(strip(reply.model_dump()), ensure_ascii=False)


@pytest.mark.parametrize("mode", ["good", "invalid", "withheld"])
def test_pilot(mode: str, capsys: pytest.CaptureFixture[str]) -> None:
    calls = []

    def send(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        schema = body["response_format"]["schema"]
        source = json.loads(body["input"])["evidence"]
        calls.append(source)
        assert body["store"] is False and "tools" not in body
        if source in gemini_eval.LANGUAGES:
            props = schema["properties"]
            assert props["wording"]["enum"] == [COPY[source]]
            assert props["greeting"]["enum"] == list(GREETINGS[source])
            assert set(schema["required"]) == set(props)
            draft = Fake().draft_message(source)
            if mode == "invalid" and source == "hi":
                draft.wording = "private-test-content"
            return response(draft.model_dump_json())
        assert set(schema["$defs"]["Span"]["properties"]) == {"quote"}
        assert "hi-Latn" in body["system_instruction"]
        reply = Fake().interpret_reply(source)
        if mode == "withheld" and reply.amount and "amount" not in reply.confirm:
            reply.confirm.append("amount")
        if mode == "invalid" and reply.language == "en":
            reply.findings[0].source.quote = "private-test-content"
        return response(quoted(reply))

    result = gemini_eval.compare(
        "gemini-test",
        "synthetic-private",
        Decimal(".00030"),
        Decimal(50),
        httpx.MockTransport(send),
        pilot=True,
    )
    assert len(calls) == result["attempts"] == 9
    assert result["batch"] == "pilot" and not result["incomplete"]
    assert result["candidate"]["languages"] == {"en": 2, "hi": 2, "hi-Latn": 2}
    assert result["workflow_rejections"] == 0
    assert Decimal(result["batch_ceiling_inr"]) == Decimal("44.2368")
    if mode == "withheld":
        assert not result["rejected_outputs"]
        assert "exact_paise" in result["below_local"]
    elif mode == "invalid":
        assert result["rejection_reasons"] == {
            "draft.hi.draft_wording": 1,
            "reply.en.citation_missing": 2,
        }
        assert result["rejected_outputs"] == 3
    else:
        assert not result["below_local"]
        assert not result["rejection_reasons"]
        assert result["candidate"]["counts"] == result["local"]["counts"]
        assert result["candidate"]["actions"]["correct"] == 6
        assert not result["candidate"]["critical_misses"]
    logs = capsys.readouterr()
    output = json.dumps(result, ensure_ascii=False) + logs.out + logs.err
    for secret in ["private-test-content", "synthetic-private", *calls[3:]]:
        assert secret not in output


def test_quote_contract() -> None:
    msg = "हम ₹२,३०० दे देंगे 2031-07-08"
    raw = quoted(Fake().interpret_reply(msg))
    with httpx.Client(
        base_url="https://example.invalid/",
        transport=httpx.MockTransport(lambda _: response(raw)),
    ) as client:
        model = gemini_eval.Evaluation(
            client, "gemini-test", "fake", Decimal(50), Decimal(".00001")
        )
        reply = model.interpret_reply(msg)
        assert exact(reply) == (230000, "2031-07-08")
        assert reply.findings[0].source.start == msg.index("दे देंगे")
        with pytest.raises(InvalidProposal, match="citation_ambiguous"):
            model.interpret_reply(msg + " दे देंगे")
        with pytest.raises(InvalidProposal, match="citation_missing"):
            model.interpret_reply(msg.replace("२", "३"))
        raw = (
            Fake()
            .interpret_reply(msg)
            .model_dump_json()
            .replace('"start":' + str(msg.index("दे देंगे")), '"start":0')
        )
        with pytest.raises(InvalidProposal, match="citation_invalid"):
            model.interpret_reply(msg)
        raw = '{"language":"hi","language":"en"}'
        with pytest.raises(InvalidProposal, match="duplicate_key"):
            model.interpret_reply(msg)
        raw = quoted(Fake().interpret_reply("I will pay INR 99"))
        with pytest.raises(InvalidProposal, match="grounding"):
            model.interpret_reply("I will pay INR 999")
        with pytest.raises(InvalidProposal, match="grounding"):
            model.interpret_reply("I will pay INR 99 but stop messaging")
        raw = quoted(Fake().interpret_reply("secret: private"))
        with pytest.raises(InvalidProposal, match="citation_missing"):
            model.interpret_reply("secret: private")
