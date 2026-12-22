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


@pytest.mark.parametrize("prompt,expected_mode", [
    ("fghjkl;", "clarification"),
    ("Can you tell me a joke today?", "clarification"),
    ("I went to the gym twice today.", "clarification"),
    ("Hello!", "conversation"),
    ("Thank you", "conversation"),
    ("I have a payment problem.", "clarification"),
])
async def test_unrelated_or_ambiguous_input_never_calls_model(monkeypatch, prompt, expected_mode):
    from types import SimpleNamespace

    monkeypatch.setenv("SUPPORT_AI_PROVIDER", "ollama_local")

    async def no_model(*args):
        pytest.fail("Input must not be routed to the model")

    monkeypatch.setattr(local_ai, "classify", no_model)
    history = [SimpleNamespace(role="user", content="My UPI payment failed yesterday.")]
    answer, mode, sources = await support.generate_answer(prompt, history, False)
    assert mode == expected_mode and not sources
    assert "Failed or pending payment" not in answer


async def test_wrong_model_category_is_corrected_and_policy_is_relevant(monkeypatch):
    monkeypatch.setenv("SUPPORT_AI_PROVIDER", "ollama_local")

    async def wrong_category(*args):
        return "failed_or_pending"

    monkeypatch.setattr(local_ai, "classify", wrong_category)
    answer, mode, sources = await support.generate_answer(
        "My merchant promised a refund, but I have not received it.", [], False)
    assert mode == "ai_intake" and "Refund request" in answer
    assert [s["document"] for s in sources] == ["refund.md"]


async def test_failed_payment_does_not_assume_upi_or_repeat_known_details(monkeypatch):
    monkeypatch.setenv("SUPPORT_AI_PROVIDER", "ollama_local")

    async def classify(*args):
        return "failed_or_pending"

    monkeypatch.setattr(local_ai, "classify", classify)
    _, _, unknown_sources = await support.generate_answer("Money debited, but payment failed", [], False)
    assert unknown_sources == []
    answer, mode, sources = await support.generate_answer(
        "My UPI payment of INR 2500 failed yesterday. Money was deducted but the merchant did not receive it.",
        [], False)
    assert mode == "ai_intake" and "UPI payment of INR 2500" in answer
    assert "please provide" not in answer
    assert [s["document"] for s in sources] == ["upi-pending-payment.md"]


async def test_contextual_followup_uses_prior_report_but_not_unrelated_text(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setenv("SUPPORT_AI_PROVIDER", "ollama_local")
    calls = []

    async def classify(report):
        calls.append(report)
        return "failed_or_pending"

    monkeypatch.setattr(local_ai, "classify", classify)
    history = [SimpleNamespace(role="user", content="My UPI payment failed yesterday.")]
    answer, mode, sources = await support.generate_answer("INR 500", history, False)
    assert mode == "ai_followup" and "UPI payment of INR 500" in answer
    assert "UPI payment failed yesterday" in calls[0] and "INR 500" in calls[0]
    assert [s["document"] for s in sources] == ["upi-pending-payment.md"]


async def test_synthetic_evaluation_with_incorrect_mock_model(monkeypatch):
    from scripts.evaluate_local_ai import evaluate

    monkeypatch.setenv("SUPPORT_AI_PROVIDER", "ollama_local")

    async def classify(*args):
        return "failed_or_pending"

    monkeypatch.setattr(local_ai, "classify", classify)
    assert await evaluate() == 0
