"""Config reports missing variables by name, and /health never leaks their values."""

import httpx
import pytest

from app.config import Settings, get_settings
from app.main import app


def _blank_settings(**overrides: str) -> Settings:
    # _env_file=None so a developer's real .env.local cannot change the result.
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def test_missing_lists_every_blank_variable() -> None:
    assert _blank_settings().missing_for_embeddings() == ("GEMINI_API_KEY",)
    assert _blank_settings(gemini_api_key="k").missing_for_embeddings() == ()
    settings = _blank_settings()
    assert settings.vectordb_mode == "embedded"  # no cluster needed
    assert _blank_settings(qdrant_url="http://localhost:6333").vectordb_mode == "server"


def test_whitespace_only_value_counts_as_missing() -> None:
    assert _blank_settings(groq_api_key="   ").missing_for_chat() == ("GROQ_API_KEY",)


def test_chat_is_available_with_any_one_provider_key() -> None:
    assert _blank_settings().missing_for_chat() == ("GROQ_API_KEY",)
    assert _blank_settings(gemini_api_key="k").missing_for_chat() == ()  # the backup can answer
    assert _blank_settings(groq_api_key="k").missing_for_chat() == ()


async def test_health_reports_presence_without_secret_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "super-secret-token-value"
    monkeypatch.setenv("GEMINI_API_KEY", secret)
    get_settings.cache_clear()
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health")
    finally:
        get_settings.cache_clear()
    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "degraded"  # no lifespan here, so no services were built
    assert "GEMINI_API_KEY" not in body["missing"]["embeddings"]
    assert secret not in str(body)
