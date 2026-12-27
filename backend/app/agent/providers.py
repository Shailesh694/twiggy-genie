"""Provider-neutral LLM client with ordered provider failover."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx

from backend.app.core.config import settings


logger = logging.getLogger("twiggy.agent.providers")


class AllProvidersUnavailable(RuntimeError):
    """Raised when no configured LLM provider can serve the request."""


class ProviderRequestRejected(RuntimeError):
    """Raised when a provider rejects a request for a non-transient reason."""


@dataclass(frozen=True, slots=True)
class Provider:
    name: str
    url: str
    model: str
    api_key: str


@dataclass(frozen=True, slots=True)
class ProviderResponse:
    provider: str
    model: str
    message: dict[str, Any]
    usage: dict[str, Any] | None


# In-process cooldowns prevent repeatedly hitting exhausted providers.
# A lock keeps the shared map consistent across concurrent asyncio tasks.
_cooldowns: dict[str, float] = {}
_cooldowns_lock = threading.Lock()


def _in_cooldown(name: str, now: float) -> bool:
    with _cooldowns_lock:
        return _cooldowns.get(name, 0.0) > now


def _set_cooldown(name: str, until: float) -> None:
    with _cooldowns_lock:
        _cooldowns[name] = until


def _clear_cooldown(name: str) -> None:
    with _cooldowns_lock:
        _cooldowns.pop(name, None)


def _configured_providers() -> list[Provider]:
    providers: list[Provider] = []

    if settings.gemini_api_key and settings.gemini_api_key.strip():
        providers.append(
            Provider(
                name="gemini",
                url=(
                    "https://generativelanguage.googleapis.com/"
                    "v1beta/openai/chat/completions"
                ),
                model=settings.gemini_model,
                api_key=settings.gemini_api_key.strip(),
            )
        )

    if settings.groq_api_key and settings.groq_api_key.strip():
        providers.append(
            Provider(
                name="groq",
                url="https://api.groq.com/openai/v1/chat/completions",
                model=settings.groq_model,
                api_key=settings.groq_api_key.strip(),
            )
        )

    if (
        settings.cloudflare_api_token
        and settings.cloudflare_api_token.strip()
        and settings.cloudflare_account_id
        and settings.cloudflare_account_id.strip()
    ):
        providers.append(
            Provider(
                name="cloudflare",
                url=(
                    "https://api.cloudflare.com/client/v4/accounts/"
                    f"{settings.cloudflare_account_id.strip()}/"
                    "ai/v1/chat/completions"
                ),
                model=settings.cloudflare_model,
                api_key=settings.cloudflare_api_token.strip(),
            )
        )

    return providers


def _error_message(response: httpx.Response) -> str:
    """Extract a short provider error without logging credentials or payloads."""
    try:
        body = response.json()
    except ValueError:
        return ""

    if not isinstance(body, dict):
        return ""

    error = body.get("error", body)
    if isinstance(error, dict):
        return str(error.get("message", ""))[:500]

    return str(error)[:500]


def _cooldown_seconds(
    response: httpx.Response,
    message: str,
) -> float:
    status_code = response.status_code
    lower_message = message.lower()

    if status_code == 429:
        if any(term in lower_message for term in ("daily", "per day", "day quota")):
            return 3600.0

        retry_after = response.headers.get("Retry-After")
        if retry_after:
            try:
                return min(max(float(retry_after), 5.0), 3600.0)
            except ValueError:
                pass

        return 60.0

    if status_code in {401, 402, 403, 404}:
        return 300.0

    return 30.0


def _is_provider_failure(status_code: int) -> bool:
    """Only provider availability/configuration failures trigger failover."""
    return (
        status_code in {401, 402, 403, 404, 408, 409, 425, 429}
        or status_code >= 500
    )


async def complete_chat(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    *,
    max_tokens: int = 1200,
    temperature: float = 0.2,
) -> ProviderResponse:
    """Call Gemini, then Groq, then Cloudflare using one request contract.

    Responses are buffered. We never mix partial output from different
    providers. Tool execution is deliberately handled by the agent layer,
    not by this provider adapter.
    """
    providers = _configured_providers()

    if not providers:
        raise AllProvidersUnavailable(
            "No AI provider is configured."
        )

    now = time.monotonic()
    available = [
        provider
        for provider in providers
        if not _in_cooldown(provider.name, now)
    ]

    if not available:
        raise AllProvidersUnavailable(
            "All configured AI providers are temporarily unavailable."
        )

    failures: list[str] = []

    payload: dict[str, Any] = {
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }

    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
        # Avoid concurrent tool calls that could mutate the same cart.
        payload["parallel_tool_calls"] = False

    timeout = httpx.Timeout(settings.provider_timeout_seconds)

    async with httpx.AsyncClient(timeout=timeout) as client:
        for provider in available:
            request_payload = {
                **payload,
                "model": provider.model,
            }

            try:
                response = await client.post(
                    provider.url,
                    headers={
                        "Authorization": f"Bearer {provider.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=request_payload,
                )

                if response.status_code >= 400:
                    message = _error_message(response)

                    if not _is_provider_failure(response.status_code):
                        raise ProviderRequestRejected(
                            "The AI provider rejected the request. "
                            "Check the request schema and model configuration."
                        )

                    _set_cooldown(
                        provider.name,
                        time.monotonic()
                        + _cooldown_seconds(response, message),
                    )
                    failures.append(provider.name)

                    logger.warning(
                        "LLM provider %s unavailable (HTTP %s); "
                        "trying the next provider.",
                        provider.name,
                        response.status_code,
                    )
                    continue

                body = response.json()

                if not isinstance(body, dict):
                    raise ValueError("Provider returned an invalid response.")

                choices = body.get("choices", [])

                if not choices or not isinstance(choices[0], dict):
                    raise ValueError("Provider returned no completion choices.")

                message = choices[0].get("message")

                if not isinstance(message, dict):
                    raise ValueError("Provider returned an invalid message.")

                _clear_cooldown(provider.name)

                return ProviderResponse(
                    provider=provider.name,
                    model=str(body.get("model", provider.model)),
                    message=message,
                    usage=body.get("usage"),
                )

            except ProviderRequestRejected:
                raise

            except (httpx.TimeoutException, httpx.TransportError, ValueError):
                _set_cooldown(provider.name, time.monotonic() + 30.0)
                failures.append(provider.name)

                logger.warning(
                    "LLM provider %s failed; trying the next provider.",
                    provider.name,
                )

    raise AllProvidersUnavailable(
        "All configured AI providers are temporarily unavailable."
    )