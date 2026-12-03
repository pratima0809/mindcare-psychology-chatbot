"""Provider-agnostic LLM interface.

All LLM calls in the application go through `get_llm_client()` so swapping
providers (e.g., Groq <-> Anthropic <-> OpenAI/Ollama) requires only
implementing `BaseLLMClient` in this single file.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from functools import lru_cache
import time

import httpx
from anthropic import (
    APIConnectionError,
    APIStatusError,
    Anthropic,
    AuthenticationError,
    BadRequestError,
    RateLimitError,
)

from app.config import settings


class LLMConfigurationError(RuntimeError):
    """Raised when the configured LLM provider is missing credentials or invalid."""


def friendly_llm_error(exc: Exception) -> str:
    """Convert raw provider SDK/HTTP exceptions into clean, user-friendly messages."""
    if isinstance(exc, LLMConfigurationError):
        return str(exc)
    if isinstance(exc, AuthenticationError):
        return "The configured API key was rejected (authentication failed). Please check `.env`."
    if isinstance(exc, BadRequestError):
        msg = str(exc)
        if "credit balance" in msg.lower():
            return (
                "Your Anthropic API account has insufficient credits. "
                "Add credits in Anthropic Console or switch `LLM_PROVIDER=groq` in `.env`."
            )
        return "The LLM provider rejected the request parameters. Check model configuration in `.env`."
    if isinstance(exc, RateLimitError):
        return "The LLM provider rate limit was reached. Please wait a moment and try again."
    if isinstance(exc, APIConnectionError):
        return "Could not reach the LLM provider over the network."
    if isinstance(exc, APIStatusError):
        return f"The LLM provider returned status {exc.status_code}."
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 401:
            return "The configured Groq API key was rejected (401). Please check `GROQ_API_KEY` in `.env`."
        if code == 429:
            return "Groq rate limit reached (429). Please wait a few seconds and try again."
        return f"Groq API returned HTTP {code}."
    if isinstance(exc, httpx.RequestError):
        return "Could not reach the Groq API over the network. Check internet access."
    return "The LLM service is temporarily unavailable."


class BaseLLMClient(ABC):
    """Minimal abstract interface for chat completion providers."""

    @abstractmethod
    def generate(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_tokens: int = 800,
        temperature: float = 0.3,
    ) -> str:
        """Generate an assistant response given a system prompt and message list."""


def _normalize_turns(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    """Ensure non-empty alternating user/assistant turns starting with user."""
    cleaned: list[dict[str, str]] = []
    for m in messages:
        role = m.get("role")
        content = m.get("content", "").strip()
        if not content or role not in {"user", "assistant"}:
            continue
        if cleaned and cleaned[-1]["role"] == role:
            cleaned[-1]["content"] += f"\n\n{content}"
        else:
            cleaned.append({"role": role, "content": content})

    if not cleaned:
        raise ValueError("At least one non-empty message is required.")
    if cleaned[0]["role"] != "user":
        cleaned = cleaned[1:]
    return cleaned


class AnthropicLLMClient(BaseLLMClient):
    """LLM client backed by Anthropic Claude."""

    def __init__(self, api_key: str, model: str) -> None:
        if not api_key or api_key == "your-anthropic-api-key-here":
            raise LLMConfigurationError(
                "ANTHROPIC_API_KEY is not configured. Set it in `.env`."
            )
        self.client = Anthropic(api_key=api_key)
        self.model = model

    def generate(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_tokens: int = 800,
        temperature: float = 0.3,
    ) -> str:
        cleaned_messages = _normalize_turns(messages)
        response = self.client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=system_prompt,
            messages=cleaned_messages,
        )
        text_parts = [
            block.text
            for block in response.content
            if getattr(block, "type", None) == "text"
        ]
        return "\n".join(text_parts).strip()


class GroqLLMClient(BaseLLMClient):
    """LLM client backed by Groq's OpenAI-compatible Chat Completions API."""

    BASE_URL = "https://api.groq.com/openai/v1/chat/completions"

    def __init__(self, api_key: str, model: str) -> None:
        if not api_key or api_key == "your-groq-api-key-here":
            raise LLMConfigurationError(
                "GROQ_API_KEY is not configured. Set it in `.env`."
            )
        self.api_key = api_key
        self.model = model
        self.http = httpx.Client(timeout=30.0)

    def generate(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        max_tokens: int = 1200,
        temperature: float = 0.3,
    ) -> str:
        cleaned_messages = _normalize_turns(messages)
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system_prompt}, *cleaned_messages],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        response = self.http.post(
            self.BASE_URL,
            headers={"Authorization": f"Bearer {self.api_key}"},
            json=payload,
        )
        if response.status_code == 429:
            retry_after = response.headers.get("retry-after", "2")
            try:
                delay = min(max(float(retry_after), 0.5), 4.0)
            except ValueError:
                delay = 2.0
            time.sleep(delay)
            response = self.http.post(
                self.BASE_URL,
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
            )
        response.raise_for_status()
        data = response.json()
        choices = data.get("choices") or []
        if not choices:
            return ""
        content = (choices[0].get("message") or {}).get("content") or ""
        return content.strip()


def is_llm_configured() -> bool:
    """Return True if the selected LLM provider has credentials configured."""
    provider = settings.llm_provider.strip().lower()
    if provider == "anthropic":
        key = settings.anthropic_api_key.strip()
        return bool(key and key != "your-anthropic-api-key-here")
    if provider == "groq":
        key = settings.groq_api_key.strip()
        return bool(key and key != "your-groq-api-key-here")
    return False


@lru_cache(maxsize=2)
def get_llm_client() -> BaseLLMClient:
    """Return the configured LLM client instance."""
    provider = settings.llm_provider.strip().lower()
    if provider == "groq":
        return GroqLLMClient(
            api_key=settings.groq_api_key,
            model=settings.groq_model,
        )
    if provider == "anthropic":
        return AnthropicLLMClient(
            api_key=settings.anthropic_api_key,
            model=settings.anthropic_model,
        )
    raise LLMConfigurationError(
        f"Unsupported LLM_PROVIDER='{settings.llm_provider}'. "
        "Supported providers: 'groq', 'anthropic'."
    )
