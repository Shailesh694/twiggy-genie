import time

import httpx
import pytest

from backend.app.agent import providers
from backend.app.agent.providers import (
    AllProvidersUnavailable,
    ProviderRequestRejected,
    complete_chat,
)


class FakeResponse:
    def __init__(self, status_code, body, headers=None):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}

    def json(self):
        return self._body


class FakeAsyncClient:
    def __init__(self, responses, calls):
        self.responses = responses
        self.calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def post(self, url, headers, json):
        self.calls.append({
            "url": url,
            "model": json["model"],
            "messages": json["messages"],
            "payload": json,
        })

        response = self.responses(url)
        return response


@pytest.fixture(autouse=True)
def reset_provider_state():
    providers._cooldowns.clear()
    yield
    providers._cooldowns.clear()


def configure_all_providers(monkeypatch):
    monkeypatch.setattr(
        providers.settings, "gemini_api_key", "test-gemini-key"
    )
    monkeypatch.setattr(
        providers.settings, "groq_api_key", "test-groq-key"
    )
    monkeypatch.setattr(
        providers.settings, "cloudflare_api_token", "test-cf-token"
    )
    monkeypatch.setattr(
        providers.settings, "cloudflare_account_id", "test-account"
    )


def success_response(content="Genie response"):
    return FakeResponse(
        200,
        {
            "model": "test-model",
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": content,
                    }
                }
            ],
            "usage": {"total_tokens": 25},
        },
    )


@pytest.mark.anyio
async def test_gemini_failure_fails_over_to_groq(monkeypatch):
    configure_all_providers(monkeypatch)
    calls = []

    def responses(url):
        if "generativelanguage.googleapis.com" in url:
            return FakeResponse(
                503,
                {"error": {"message": "Service unavailable"}},
            )

        if "api.groq.com" in url:
            return success_response("Groq fallback response")

        raise AssertionError("Unexpected provider was called.")

    monkeypatch.setattr(
        providers.httpx,
        "AsyncClient",
        lambda **kwargs: FakeAsyncClient(responses, calls),
    )

    result = await complete_chat(
        [{"role": "user", "content": "Find vegetarian food"}]
    )

    assert result.provider == "groq"
    assert result.message["content"] == "Groq fallback response"
    assert len(calls) == 2
    assert "generativelanguage.googleapis.com" in calls[0]["url"]
    assert "api.groq.com" in calls[1]["url"]


@pytest.mark.anyio
async def test_daily_quota_cooldown_skips_gemini_on_next_request(monkeypatch):
    configure_all_providers(monkeypatch)
    calls = []

    def responses(url):
        if "generativelanguage.googleapis.com" in url:
            return FakeResponse(
                429,
                {"error": {"message": "Daily quota exceeded"}},
            )

        if "api.groq.com" in url:
            return success_response()

        raise AssertionError("Unexpected provider was called.")

    monkeypatch.setattr(
        providers.httpx,
        "AsyncClient",
        lambda **kwargs: FakeAsyncClient(responses, calls),
    )

    first = await complete_chat(
        [{"role": "user", "content": "Hello"}]
    )

    assert first.provider == "groq"
    assert providers._cooldowns["gemini"] > 0

    calls.clear()

    second = await complete_chat(
        [{"role": "user", "content": "Continue"}]
    )

    assert second.provider == "groq"
    assert len(calls) == 1
    assert "api.groq.com" in calls[0]["url"]


@pytest.mark.anyio
async def test_invalid_request_does_not_trigger_provider_failover(monkeypatch):
    configure_all_providers(monkeypatch)
    calls = []

    def responses(url):
        return FakeResponse(
            400,
            {"error": {"message": "Invalid request schema"}},
        )

    monkeypatch.setattr(
        providers.httpx,
        "AsyncClient",
        lambda **kwargs: FakeAsyncClient(responses, calls),
    )

    with pytest.raises(ProviderRequestRejected):
        await complete_chat(
            [{"role": "user", "content": "Hello"}]
        )

    assert len(calls) == 1


@pytest.mark.anyio
async def test_no_configured_provider_returns_unavailable(monkeypatch):
    monkeypatch.setattr(providers.settings, "gemini_api_key", None)
    monkeypatch.setattr(providers.settings, "groq_api_key", None)
    monkeypatch.setattr(providers.settings, "cloudflare_api_token", None)
    monkeypatch.setattr(providers.settings, "cloudflare_account_id", None)

    with pytest.raises(AllProvidersUnavailable):
        await complete_chat(
            [{"role": "user", "content": "Hello"}]
        )


@pytest.mark.anyio
async def test_provider_tool_calls_are_preserved(monkeypatch):
    monkeypatch.setattr(
        providers.settings, "gemini_api_key", "test-gemini-key"
    )
    monkeypatch.setattr(providers.settings, "groq_api_key", None)
    monkeypatch.setattr(providers.settings, "cloudflare_api_token", None)

    calls = []
    tool_schema = [{
        "type": "function",
        "function": {
            "name": "search_restaurants",
            "description": "Search restaurants",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string"}},
            },
        },
    }]

    def responses(url):
        return FakeResponse(
            200,
            {
                "model": "gemini-test",
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": "call_test",
                            "type": "function",
                            "function": {
                                "name": "search_restaurants",
                                "arguments": '{"city":"Pune"}',
                            },
                        }],
                    }
                }],
            },
        )

    monkeypatch.setattr(
        providers.httpx,
        "AsyncClient",
        lambda **kwargs: FakeAsyncClient(responses, calls),
    )

    result = await complete_chat(
        [{"role": "user", "content": "Find food in Pune"}],
        tool_schema,
    )

    sent = calls[0]["payload"]

    assert sent["tools"] == tool_schema
    assert sent["tool_choice"] == "auto"
    assert sent["parallel_tool_calls"] is False
    assert result.message["tool_calls"][0]["function"]["name"] == (
        "search_restaurants"
    )


@pytest.mark.anyio
async def test_rate_limit_with_retry_after_advances_and_cools_down(monkeypatch):
    configure_all_providers(monkeypatch)
    calls = []

    def responses(url):
        if "generativelanguage.googleapis.com" in url:
            return FakeResponse(
                429,
                {"error": {"message": "Too many requests"}},
                headers={"Retry-After": "10"},
            )

        if "api.groq.com" in url:
            return success_response("Groq wins")

        raise AssertionError("Unexpected provider was called.")

    monkeypatch.setattr(
        providers.httpx,
        "AsyncClient",
        lambda **kwargs: FakeAsyncClient(responses, calls),
    )

    result = await complete_chat([{"role": "user", "content": "Hello"}])

    assert result.provider == "groq"
    assert len(calls) == 2

    remaining = providers._cooldowns["gemini"] - time.monotonic()
    assert 9.0 <= remaining <= 11.0


@pytest.mark.anyio
async def test_invalid_retry_after_falls_back_to_default_cooldown(monkeypatch):
    configure_all_providers(monkeypatch)
    calls = []

    def responses(url):
        if "generativelanguage.googleapis.com" in url:
            return FakeResponse(
                429,
                {"error": {"message": "Too many requests"}},
                headers={"Retry-After": "not-a-number"},
            )

        if "api.groq.com" in url:
            return success_response()

        raise AssertionError("Unexpected provider was called.")

    monkeypatch.setattr(
        providers.httpx,
        "AsyncClient",
        lambda **kwargs: FakeAsyncClient(responses, calls),
    )

    result = await complete_chat([{"role": "user", "content": "Hello"}])

    assert result.provider == "groq"
    remaining = providers._cooldowns["gemini"] - time.monotonic()
    assert 55.0 <= remaining <= 65.0


@pytest.mark.anyio
async def test_repeated_rate_limits_across_all_providers_raise_once(monkeypatch):
    configure_all_providers(monkeypatch)
    calls = []

    def responses(url):
        return FakeResponse(
            429,
            {"error": {"message": "Rate limit exceeded"}},
            headers={"Retry-After": "20"},
        )

    monkeypatch.setattr(
        providers.httpx,
        "AsyncClient",
        lambda **kwargs: FakeAsyncClient(responses, calls),
    )

    with pytest.raises(AllProvidersUnavailable):
        await complete_chat([{"role": "user", "content": "Hello"}])

    # Every configured provider was attempted exactly once; the loop did not
    # abort early with a provider-unavailable error.
    assert len(calls) == 3
    assert set(providers._cooldowns) == {"gemini", "groq", "cloudflare"}


@pytest.mark.anyio
@pytest.mark.parametrize("error", [
    httpx.ConnectError("connection refused"),
    httpx.ConnectTimeout("timed out"),
    httpx.ReadTimeout("read timed out"),
])
async def test_transport_failures_advance_to_next_provider(monkeypatch, error):
    configure_all_providers(monkeypatch)
    calls = []

    def responses(url):
        if "generativelanguage.googleapis.com" in url:
            raise error

        if "api.groq.com" in url:
            return success_response("Groq after transport failure")

        raise AssertionError("Unexpected provider was called.")

    monkeypatch.setattr(
        providers.httpx,
        "AsyncClient",
        lambda **kwargs: FakeAsyncClient(responses, calls),
    )

    result = await complete_chat([{"role": "user", "content": "Hello"}])

    assert result.provider == "groq"
    assert result.message["content"] == "Groq after transport failure"


@pytest.mark.anyio
async def test_invalid_credentials_advance_without_repeating_provider(monkeypatch):
    configure_all_providers(monkeypatch)
    calls = []

    def responses(url):
        if "generativelanguage.googleapis.com" in url:
            return FakeResponse(
                401,
                {"error": {"message": "Invalid API key"}},
            )

        if "api.groq.com" in url:
            return success_response("Groq works")

        raise AssertionError("Unexpected provider was called.")

    monkeypatch.setattr(
        providers.httpx,
        "AsyncClient",
        lambda **kwargs: FakeAsyncClient(responses, calls),
    )

    result = await complete_chat([{"role": "user", "content": "Hello"}])

    assert result.provider == "groq"
    # Gemini was tried once (credentials invalid) and never retried blindly.
    assert len(calls) == 2
    assert "generativelanguage.googleapis.com" in calls[0]["url"]


@pytest.mark.anyio
async def test_cooldown_expires_and_provider_recovers(monkeypatch):
    configure_all_providers(monkeypatch)
    calls = []
    state = {"gemini_fails": True}

    def responses(url):
        if "generativelanguage.googleapis.com" in url:
            if state["gemini_fails"]:
                return FakeResponse(
                    429,
                    {"error": {"message": "rate limited"}},
                    headers={"Retry-After": "5"},
                )
            return success_response("Gemini recovered")

        if "api.groq.com" in url:
            return success_response("Groq")

        raise AssertionError("Unexpected provider was called.")

    monkeypatch.setattr(
        providers.httpx,
        "AsyncClient",
        lambda **kwargs: FakeAsyncClient(responses, calls),
    )

    first = await complete_chat([{"role": "user", "content": "Hello"}])
    assert first.provider == "groq"
    assert "gemini" in providers._cooldowns

    # Force the cooldown to have elapsed, then confirm recovery.
    providers._cooldowns["gemini"] = 0.0
    state["gemini_fails"] = False
    calls.clear()

    second = await complete_chat([{"role": "user", "content": "Hello again"}])

    assert second.provider == "gemini"
    assert "generativelanguage.googleapis.com" in calls[0]["url"]
    assert "gemini" not in providers._cooldowns


@pytest.mark.anyio
async def test_all_providers_failure_message_is_sanitized(monkeypatch):
    configure_all_providers(monkeypatch)

    def responses(url):
        return FakeResponse(
            503,
            {"error": {"message": "upstream secret exploded"}},
        )

    monkeypatch.setattr(
        providers.httpx,
        "AsyncClient",
        lambda **kwargs: FakeAsyncClient(responses, []),
    )

    with pytest.raises(AllProvidersUnavailable) as excinfo:
        await complete_chat([{"role": "user", "content": "Hello"}])

    text = str(excinfo.value)
    assert "test-gemini-key" not in text
    assert "test-groq-key" not in text
    assert "test-cf-token" not in text
    assert "exploded" not in text
