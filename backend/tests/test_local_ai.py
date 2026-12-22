"""Unit tests: local inference is private, bounded, and never displays raw model output."""

import json

import httpx
import pytest

from app.services import local_ai, support


async def test_local_demo_uses_only_private_model_without_provider_credentials(monkeypatch):
    monkeypatch.setenv("SUPPORT_AI_PROVIDER", "ollama_local")
    monkeypatch.setenv("SUPPORT_AI_API_KEY", "sk-test-private-credential")
    monkeypatch.setenv("SUPPORT_AI_BASE_URL", "https://paid-provider.example/v1")
    monkeypatch.setenv("SUPPORT_AI_MODEL", "paid-cloud-model")
    original = httpx.AsyncClient

    def handler(request):
        assert str(request.url) == local_ai.ENDPOINT
        assert "Authorization" not in request.headers
        body = json.loads(request.content)
        assert body["model"] == "qwen2.5:0.5b"
        assert body["stream"] is False and body["keep_alive"] == 0
        assert body["options"]["num_ctx"] == 1024
        assert "123456" not in body["messages"][1]["content"]
        return httpx.Response(200, json={
            "message": {"content": json.dumps({
                "category": "failed_or_pending",
                "untrusted": "Guarantee a refund in one minute.",
            })}
        })

    def client(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return original(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(local_ai.httpx, "AsyncClient", client)
    answer, mode, sources = await support.generate_answer("UPI payment pending. OTP 123456", [], False)
    assert mode == "ai_intake"
    assert "Local AI demo" in answer and "Failed or pending payment" in answer
    assert "Guarantee a refund in one minute" not in answer
    assert "123456" not in answer
    assert sources


@pytest.mark.parametrize("payload", [
    {"message": {"content": "not JSON"}},
    {"message": {"content": '{"category":"unrecognized"}'}},
    {"message": {"content": '{"category": []}'}},
])
async def test_local_invalid_classification_preserves_guided_intake(monkeypatch, caplog, payload):
    monkeypatch.setenv("SUPPORT_AI_PROVIDER", "ollama_local")
    original = httpx.AsyncClient
    monkeypatch.setattr(local_ai.httpx, "AsyncClient",
                        lambda **kwargs: original(
                            transport=httpx.MockTransport(lambda req: httpx.Response(
                                200, json=payload)), **kwargs))
    answer, mode, _ = await support.generate_answer("UPI pending", [], True)
    assert mode == "guided_intake"
    assert "no external complaint" in answer
    assert "invalid classification" in caplog.text


async def test_local_provider_failure_does_not_retry_a_paid_service(monkeypatch, caplog):
    monkeypatch.setenv("SUPPORT_AI_PROVIDER", "ollama_local")
    monkeypatch.setenv("SUPPORT_AI_API_KEY", "sk-test-private-credential")
    original = httpx.AsyncClient
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(503, json={"error": "service unavailable"})

    monkeypatch.setattr(local_ai.httpx, "AsyncClient",
                        lambda **kwargs: original(
                            transport=httpx.MockTransport(handler), **kwargs))
    _, mode, _ = await support.generate_answer("UPI pending", [], False)
    assert mode == "guided_intake"
    assert calls == [local_ai.ENDPOINT]
    assert "Ollama HTTP 503" in caplog.text


async def test_unknown_provider_mode_is_fail_closed(monkeypatch, caplog):
    monkeypatch.setenv("SUPPORT_AI_PROVIDER", "typo")
    monkeypatch.setattr(local_ai.httpx, "AsyncClient",
                        lambda **kwargs: pytest.fail("No provider should be called"))
    _, mode, _ = await support.generate_answer("UPI pending", [], False)
    assert mode == "guided_intake"
    assert "unsupported provider mode" in caplog.text
