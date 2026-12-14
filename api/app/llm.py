"""Chat models behind one OpenAI-compatible interface, tried in order until one answers.

"OpenAI-compatible" names a request format that Groq, OpenRouter, Gemini and Ollama all
accept; no OpenAI service is involved. The chain makes quota or an outage at one provider a
non-event: rate limits, server errors, empty replies and unparseable JSON all move on to the
next attempt. Only the provider and model names are ever reported, never keys or message text.
"""

import asyncio
import json
import random
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import Settings


class ChatError(RuntimeError):
    """No provider produced a usable reply. The message is safe to show."""


@dataclass(frozen=True)
class Provider:
    name: str
    base_url: str
    api_key: str
    model: str


@dataclass(frozen=True)
class Reply:
    data: dict[str, Any]
    provider: str
    model: str
    seconds: float
    usage: dict[str, Any]


GEMINI_OPENAI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"


def providers_from_settings(settings: Settings) -> list[Provider]:
    providers = []
    if settings.groq_api_key:
        providers.append(
            Provider(
                "groq", "https://api.groq.com/openai/v1", settings.groq_api_key, settings.groq_model
            )
        )
    if settings.gemini_api_key:  # the key that already embeds the documents also answers
        providers.append(
            Provider(
                "gemini",
                GEMINI_OPENAI_URL,
                settings.gemini_api_key,
                settings.gemini_model,
            )
        )
    if settings.openrouter_api_key:
        providers.append(
            Provider(
                "openrouter",
                "https://openrouter.ai/api/v1",
                settings.openrouter_api_key,
                settings.openrouter_model,
            )
        )
    return providers


def parse_json_object(text: str) -> dict[str, Any]:
    """Pull a JSON object out of a model reply, tolerating code fences and chatter around it."""
    cleaned = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    candidates = [cleaned]
    first, last = cleaned.find("{"), cleaned.rfind("}")
    if first != -1 and last > first:
        candidates.append(cleaned[first : last + 1])
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    raise ValueError("reply was not a JSON object")


MAX_RETRY_WAIT = 30.0  # a longer wait is a daily limit, which waiting will not fix
RETRY_MARGIN = 1.0  # the header is rounded down and the token bucket refills smoothly


class ChatChain:
    def __init__(
        self,
        providers: list[Provider],
        client: httpx.AsyncClient | None = None,
        *,
        concurrency: int = 4,
        attempts: int = 3,
        backoff: float = 0.5,
    ) -> None:
        self._providers = providers
        self._client = client or httpx.AsyncClient(timeout=60)
        self._semaphore = asyncio.Semaphore(concurrency)
        self._attempts = attempts
        self._backoff = backoff

    @property
    def configured(self) -> bool:
        return bool(self._providers)

    async def complete_json(
        self, messages: list[dict[str, str]], *, max_tokens: int = 2000
    ) -> Reply:
        problems: list[str] = []
        live = list(self._providers)  # the providers worth another try
        for attempt in range(self._attempts):
            retry: list[Provider] = []
            waits: list[float] = []
            for provider in live:  # one try each, in order: a limit here must not delay the backup
                outcome = await self._try(provider, messages, max_tokens)
                if isinstance(outcome, Reply):
                    return outcome
                problems.append(f"{provider.name}: {outcome.reason}")
                if outcome.retry:  # a bad key or request will not improve, so it is dropped
                    retry.append(provider)
                    waits.append(
                        outcome.wait if outcome.wait is not None else self._backoff_for(attempt)
                    )
            live = retry
            if not live or attempt + 1 == self._attempts:
                break  # nothing left to retry, or waiting would only delay the error
            await asyncio.sleep(
                min(waits)
            )  # only when every provider failed: the soonest to recover
        detail = "; ".join(problems) or "no chat provider is configured"
        raise ChatError(f"No chat model answered ({detail})")

    def _backoff_for(self, attempt: int) -> float:
        return float(self._backoff * 2**attempt + random.uniform(0, self._backoff))  # noqa: S311

    async def _try(
        self, provider: Provider, messages: list[dict[str, str]], max_tokens: int
    ) -> "Reply | _Failure":
        started = time.perf_counter()
        body = {
            "model": provider.model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": max_tokens,
        }
        headers = {"Authorization": f"Bearer {provider.api_key}"}
        try:
            async with self._semaphore:
                response = await self._client.post(
                    f"{provider.base_url}/chat/completions", headers=headers, json=body
                )
        except httpx.HTTPError as error:
            return _Failure(f"unreachable ({type(error).__name__})", retry=True)
        if response.status_code == 429 or response.status_code >= 500:
            return _Failure(f"HTTP {response.status_code}", retry=True, wait=retry_after(response))
        if response.status_code >= 400:
            return _Failure(f"HTTP {response.status_code}", retry=False)
        finish = ""
        try:
            payload = response.json()
            finish = str(payload["choices"][0].get("finish_reason") or "")
            content = payload["choices"][0]["message"].get("content") or ""
            if not content.strip():
                return _Failure(f"empty reply ({finish})" if finish else "empty reply", retry=True)
            data = parse_json_object(content)
        except (ValueError, KeyError, IndexError, TypeError):
            # "length" means the reply hit max_tokens: reasoning models spend them thinking
            return _Failure(
                f"unusable reply ({finish})" if finish else "unusable reply", retry=True
            )
        return Reply(
            data=data,
            provider=provider.name,
            model=provider.model,
            seconds=time.perf_counter() - started,
            usage=payload.get("usage") or {},
        )


def retry_after(response: httpx.Response) -> float | None:
    """How long the provider asks us to wait. Free tiers limit tokens per minute, so a second
    question right after a first one is answered a few seconds later instead of failing.
    Google sends no Retry-After header: its wait is a `retryDelay` in the body."""
    delays = [str(d.get("retryDelay", "")).removesuffix("s") for d in _google_details(response)]
    for text in [response.headers.get("retry-after", ""), *delays]:
        try:
            seconds = float(text)
        except ValueError:
            continue
        return min(max(seconds, 0.0) + RETRY_MARGIN, MAX_RETRY_WAIT)
    return None


def is_daily_limit(response: httpx.Response) -> bool:
    """A 429 for the day's quota: waiting seconds will not fix it. Each provider words it in
    its own way (a `...PerDay...` quota id, "per day", "free-models-per-day"), and a wait of
    more than a minute is no per-minute window either."""
    if re.search(r"per[ -]?day", response.text, re.IGNORECASE):
        return True
    try:
        return float(response.headers.get("retry-after", "")) > 60
    except ValueError:
        return False


def _google_details(response: httpx.Response) -> list[dict[str, Any]]:
    """`error.details` of a Google error, which the compatible endpoint may wrap in a list."""
    try:
        body = response.json()
        error = (body[0] if isinstance(body, list) else body)["error"]
        return [detail for detail in error["details"] if isinstance(detail, dict)]
    except (ValueError, KeyError, IndexError, TypeError):
        return []


@dataclass(frozen=True)
class _Failure:
    reason: str
    retry: bool
    wait: float | None = None  # seconds the provider asked for, if it said
