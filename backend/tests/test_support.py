import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.api.routes.support import router
from app.core.security import Principal, current_principal
from app.db.base import Base
from app.db.session import get_db
from app.services.support import extract_queries, redact_sensitive


@pytest.fixture
async def support_client(monkeypatch):
    monkeypatch.delenv("SUPPORT_AI_API_KEY", raising=False)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    app = FastAPI()
    app.include_router(router)
    async def db():
        async with sessions() as session:
            yield session
    app.dependency_overrides[get_db] = db
    app.dependency_overrides[current_principal] = lambda: Principal("alice", "customer")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, app
    await engine.dispose()


async def test_ownership_and_persistence(support_client):
    client, app = support_client
    response = await client.post("/support/conversations", json={"channel": "chat"})
    assert response.status_code == 201
    cid = response.json()["id"]
    result = await client.post(f"/support/conversations/{cid}/messages",
        json={"content": "My UPI payment of INR 500 failed. OTP 123456 and account 12345678901234"})
    assert result.status_code == 200
    assert result.json()["message"]["mode"] == "guided_intake"
    assert result.json()["queries"][0]["facts"]["verified"] is False
    stored = (await client.get(f"/support/conversations/{cid}")).json()
    assert len(stored["messages"]) == 2
    assert "123456" not in stored["messages"][0]["content"]
    app.dependency_overrides[current_principal] = lambda: Principal("bob", "customer")
    assert (await client.get("/support/conversations")).json() == []
    assert (await client.get(f"/support/conversations/{cid}")).status_code == 404
    assert (await client.post(f"/support/conversations/{cid}/messages", json={"content": "hello"})).status_code == 404


async def test_consent_and_validation(support_client):
    client, _ = support_client
    assert (await client.post("/support/conversations", json={"channel": "voice"})).status_code == 422
    created = await client.post("/support/conversations", json={"channel": "voice", "recording_consent": True})
    assert created.status_code == 201
    assert created.json()["consent_at"]
    cid = created.json()["id"]
    for content in (" ", "a" * 8001):
        assert (await client.post(f"/support/conversations/{cid}/messages", json={"content": content})).status_code == 422


async def test_fraud_triage_is_local(support_client):
    client, _ = support_client
    cid = (await client.post("/support/conversations", json={})).json()["id"]
    result = await client.post(f"/support/conversations/{cid}/messages", json={"content": "This was an unauthorized card payment"})
    assert result.json()["queries"][0]["status"] == "needs_human_review"
    assert "no external complaint" in result.json()["message"]["content"]
    assert (await client.get(f"/support/conversations/{cid}")).json()["status"] == "needs_human_review"


def test_redaction_and_intake_facts():
    assert "9876" not in redact_sensitive("PIN: 9876")
    assert "1234 5678" not in redact_sensitive("card 1234 5678 9012 3456")
    rows = extract_queries("UPI INR 1,250.50 failed? Did merchant receive it?")
    assert len(rows) == 2
    assert rows[0]["facts"]["amount"] == "1250.50"
    assert rows[0]["facts"]["provenance"] == "user_reported"
    many = extract_queries(" ".join(f"Concern {i}?" for i in range(20)))
    assert len(many) == 12
    assert "Concern 19?" in many[-1]["summary"]


async def test_voice_consent_ownership_and_private_recordings(support_client, tmp_path, monkeypatch):
    from app.api.routes.voice import router as voice_router
    from app.services import voice
    client, app = support_client
    app.include_router(voice_router)
    config = voice.VoiceSettings(storage_dir=tmp_path / "private", transcription_api_key="test")
    monkeypatch.setattr(voice, "configuration", lambda: config)
    async def transcription(*args):
        return "My UPI failed. PIN 9876"
    monkeypatch.setattr(voice, "transcribe", transcription)
    cid = (await client.post("/support/conversations", json={"channel": "voice", "recording_consent": True})).json()["id"]
    audio = b"\x1a\x45\xdf\xa3audio"
    url = f"/support/conversations/{cid}"
    assert (await client.post(url + "/audio", files={"file": ("clip.webm", audio, "audio/webm")})).status_code == 403
    result = await client.post(url + "/audio", data={"consent": "true"}, files={"file": ("clip.webm", audio, "audio/webm")})
    assert result.status_code == 200
    assert "9876" not in result.json()["transcript"]
    rid = result.json()["recording"]["id"]
    recording_url = url + f"/recordings/{rid}"
    download = await client.get(recording_url)
    assert download.content == audio
    assert download.headers["cache-control"] == "private, no-store"
    app.dependency_overrides[current_principal] = lambda: Principal("bob", "customer")
    for path in (url + "/recordings", recording_url):
        assert (await client.get(path)).status_code == 404
    assert (await client.delete(recording_url)).status_code == 404
    assert (await client.post(url + "/audio", data={"consent": "true"}, files={"file": ("clip.webm", audio, "audio/webm")})).status_code == 404
    app.dependency_overrides[current_principal] = lambda: Principal("alice", "customer")
    assert (await client.delete(recording_url)).status_code == 204
    assert (await client.get(recording_url)).status_code == 404


async def test_customer_cannot_review_and_staff_review_is_audited(support_client):
    client, app = support_client
    cid = (await client.post("/support/conversations", json={})).json()["id"]
    result = await client.post(f"/support/conversations/{cid}/messages", json={"content": "UPI failed"})
    qid = result.json()["queries"][0]["id"]
    body = {"status": "in_review", "reviewer_note": "Asked customer for masked reference"}
    assert (await client.get("/support/queue")).status_code == 403
    assert (await client.patch(f"/support/queries/{qid}", json=body)).status_code == 403
    app.dependency_overrides[current_principal] = lambda: Principal("agent", "analyst")
    assert (await client.get("/support/queue")).status_code == 200
    reviewed = await client.patch(f"/support/queries/{qid}", json=body)
    assert reviewed.status_code == 200
    assert reviewed.json()["status"] == "in_review"
    assert reviewed.json()["reviewed_at"]
    from sqlalchemy import select
    from app.models.domain import AuditEvent
    async for db in app.dependency_overrides[get_db]():
        event = await db.scalar(select(AuditEvent).where(AuditEvent.resource_id == qid))
        assert event.actor == "agent" and event.action == "support.query.reviewed"


async def test_ai_uses_curated_sources_and_fails_safely(monkeypatch):
    import httpx
    from app.services import support
    monkeypatch.setenv("SUPPORT_AI_API_KEY", "test-key")
    monkeypatch.setenv("SUPPORT_AI_BASE_URL", "https://provider.example/v1")
    original_client = httpx.AsyncClient
    def handler(request):
        import json
        body = json.loads(request.content)
        system = body["messages"][0]["content"]
        assert "RBI/2019-20/67" in system
        assert "NO access to bank systems" in system
        assert request.headers["authorization"] == "Bearer test-key"
        return httpx.Response(200, json={"choices": [{"message": {"content": "Contact your bank. PIN 9876"}}]})
    monkeypatch.setattr(support.httpx, "AsyncClient", lambda **kwargs: original_client(transport=httpx.MockTransport(handler), **kwargs))
    answer, mode, sources = await support.generate_answer("My UPI payment is pending", [], False)
    assert mode == "ai_intake" and "9876" not in answer
    assert any(source["url"] and "rbi.org.in" in source["url"] for source in sources)
    monkeypatch.setenv("SUPPORT_AI_BASE_URL", "http://unsafe.example/v1")
    answer, mode, _ = await support.generate_answer("My UPI payment is pending", [], False)
    assert mode == "guided_intake"


@pytest.mark.parametrize(("status", "code"), [
    (401, "invalid_api_key"),
    (429, "insufficient_quota"),
    (429, "credit_balance_exhausted"),
    (404, "model_not_found"),
    (500, "unclassified"),
])
async def test_ai_provider_failure_is_diagnostic_but_private(monkeypatch, caplog, status, code):
    import httpx
    from app.services import support

    secret = "sk-test-private-credential"
    customer = "private-customer-report"
    monkeypatch.setenv("SUPPORT_AI_API_KEY", secret)
    monkeypatch.setenv("SUPPORT_AI_BASE_URL", "https://api.openai.com/v1")
    original_client = httpx.AsyncClient

    def handler(request):
        assert request.headers["authorization"] == "Bearer " + secret
        # Neither untrusted provider messages nor arbitrary codes may be logged.
        provider_code = code if code != "unclassified" else secret
        return httpx.Response(status, json={"error": {"code": provider_code,
                                                     "message": secret + customer}})

    monkeypatch.setattr(support.httpx, "AsyncClient",
                        lambda **kwargs: original_client(
                            transport=httpx.MockTransport(handler), **kwargs))
    answer, mode, _ = await support.generate_answer(customer, [], False)
    assert mode == "guided_intake"
    assert f"provider HTTP {status}; code={code}" in caplog.text
    assert secret not in caplog.text and customer not in caplog.text
    assert secret not in answer and customer not in answer


async def test_ai_rejects_accidentally_pasted_command(monkeypatch, caplog):
    from app.services import support

    monkeypatch.setenv("SUPPORT_AI_API_KEY", "read -r -s -p Paste API_KEY")
    monkeypatch.setenv("SUPPORT_AI_BASE_URL", "https://api.openai.com/v1")

    def should_not_send(**kwargs):
        raise AssertionError("Invalid key must not be sent")

    monkeypatch.setattr(support.httpx, "AsyncClient", should_not_send)
    _, mode, _ = await support.generate_answer("UPI payment failed", [], False)
    assert mode == "guided_intake"
    assert "invalid provider key format" in caplog.text
    assert "read -r" not in caplog.text


async def test_ai_reports_invalid_provider_response(monkeypatch, caplog):
    import httpx
    from app.services import support

    monkeypatch.setenv("SUPPORT_AI_API_KEY", "sk-test-private-credential")
    monkeypatch.setenv("SUPPORT_AI_BASE_URL", "https://api.openai.com/v1")
    original_client = httpx.AsyncClient
    monkeypatch.setattr(support.httpx, "AsyncClient",
                        lambda **kwargs: original_client(
                            transport=httpx.MockTransport(lambda request: httpx.Response(
                                200, json={"choices": []})), **kwargs))
    _, mode, _ = await support.generate_answer("UPI payment failed", [], False)
    assert mode == "guided_intake"
    assert "provider response has missing or invalid content" in caplog.text


async def test_ai_reports_connection_failure_without_exception_text(monkeypatch, caplog):
    import httpx
    from app.services import support

    monkeypatch.setenv("SUPPORT_AI_API_KEY", "sk-test-private-credential")
    monkeypatch.setenv("SUPPORT_AI_BASE_URL", "https://api.openai.com/v1")
    original_client = httpx.AsyncClient

    def handler(request):
        raise httpx.ConnectTimeout("private connection details", request=request)

    monkeypatch.setattr(support.httpx, "AsyncClient",
                        lambda **kwargs: original_client(
                            transport=httpx.MockTransport(handler), **kwargs))
    _, mode, _ = await support.generate_answer("UPI payment failed", [], False)
    assert mode == "guided_intake"
    assert "provider request failed (ConnectTimeout)" in caplog.text
    assert "private connection details" not in caplog.text


async def test_local_chat_does_not_persist_bogus_or_duplicate_issues(support_client, monkeypatch):
    from app.services import local_ai

    monkeypatch.setenv("SUPPORT_AI_PROVIDER", "ollama_local")

    async def classify(*args):
        return "failed_or_pending"

    monkeypatch.setattr(local_ai, "classify", classify)
    client, _ = support_client
    cid = (await client.post("/support/conversations", json={})).json()["id"]
    url = f"/support/conversations/{cid}/messages"
    result = await client.post(url, json={"content": "My UPI payment failed yesterday."})
    assert result.status_code == 200 and len(result.json()["queries"]) == 1
    for prompt, expected_mode in (("fghjkl;", "clarification"), ("Hi!", "conversation"),
                                  ("INR 500", "ai_followup")):
        result = await client.post(url, json={"content": prompt})
        assert result.status_code == 200
        assert result.json()["message"]["mode"] == expected_mode
        assert result.json()["queries"] == []
    detail = (await client.get(f"/support/conversations/{cid}")).json()
    assert len(detail["queries"]) == 1
    assert len(detail["messages"]) == 8
