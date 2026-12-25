"""LLM adapters: OpenRouter (free-tier default + fallback) and deterministic ScriptedFakeModel."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.config import Settings


class LLMError(Exception):
    def __init__(self, code: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


@dataclass
class LLMToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    content: str = ""
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    model: str = "fake-model"
    provider: str = "fake-model"
    latency_ms: float = 0.0
    cost_usd: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LLMClient(Protocol):
    provider_label: str
    model_name: str

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse: ...


class OpenRouterClient:
    """OpenRouter Chat Completions client with tool-calling, fallback model, timeout & spend cap."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.provider_label = "openrouter-real"
        self.model_name = settings.openrouter_model
        self.total_cost_usd = 0.0

    def _clean_api_key(self) -> str:
        key = self.settings.openrouter_api_key.strip().strip('"').strip("'").strip()
        if key.lower().startswith("bearer "):
            key = key[7:].strip()
        return key

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._clean_api_key()}",
            "Content-Type": "application/json",
            "HTTP-Referer": self.settings.openrouter_http_referer,
            "X-Title": self.settings.openrouter_app_title,
        }

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        if not self._clean_api_key():
            raise LLMError(
                "LLM_NOT_CONFIGURED",
                "OPENROUTER_API_KEY is not configured. Add it to .env or switch LLM_PROVIDER=fake.",
            )
        if self.settings.openrouter_max_cost_usd >= 0 and self.total_cost_usd > self.settings.openrouter_max_cost_usd:
            raise LLMError(
                "SPEND_CAP_REACHED",
                f"Configured spend cap (${self.settings.openrouter_max_cost_usd:.4f}) reached.",
            )

        models_to_try = [self.settings.openrouter_model]
        fb = self.settings.openrouter_fallback_model.strip()
        if fb and fb not in models_to_try:
            models_to_try.append(fb)

        last_err: LLMError | None = None
        for model in models_to_try:
            for attempt in range(3):
                t0 = time.perf_counter()
                payload: dict[str, Any] = {
                    "model": model,
                    "messages": messages,
                    "temperature": 0.1,
                }
                if tools:
                    payload["tools"] = tools
                    payload["tool_choice"] = "auto"

                try:
                    async with httpx.AsyncClient(timeout=self.settings.openrouter_timeout_seconds) as client:
                        resp = await client.post(
                            f"{self.settings.openrouter_base_url}/chat/completions",
                            headers=self._headers(),
                            json=payload,
                        )
                except httpx.TimeoutException as exc:
                    last_err = LLMError(
                        "LLM_TIMEOUT",
                        "The AI model timed out before replying. No order was placed — please try again.",
                        retryable=True,
                    )
                    last_err.__cause__ = exc
                    if attempt < 2:
                        await asyncio.sleep(2.0 * (attempt + 1))
                        continue
                    break
                except httpx.HTTPError as exc:
                    last_err = LLMError(
                        "LLM_NETWORK_ERROR",
                        f"Could not reach the AI provider ({type(exc).__name__}). No order was placed.",
                        retryable=True,
                    )
                    if attempt < 2:
                        await asyncio.sleep(2.0 * (attempt + 1))
                        continue
                    break

                latency_ms = (time.perf_counter() - t0) * 1000
                if resp.status_code == 429:
                    last_err = LLMError(
                        "LLM_RATE_LIMIT",
                        "AI provider rate limit reached on the free tier. No order was placed — please wait a moment and retry.",
                        retryable=True,
                    )
                    if attempt < 2:
                        retry_after = resp.headers.get("Retry-After", "").strip()
                        try:
                            wait_s = min(15.0, max(2.0, float(retry_after)))
                        except ValueError:
                            wait_s = min(15.0, 3.0 * (2**attempt))
                        await asyncio.sleep(wait_s)
                        continue
                    break
                if resp.status_code in (401, 402, 403):
                    # Hard auth / quota / billing error — fail fast with exact code
                    body_snippet = resp.text[:240]
                    raise LLMError(
                        f"LLM_HTTP_{resp.status_code}",
                        f"AI provider returned HTTP {resp.status_code}. No order was placed. ({body_snippet})",
                        retryable=False,
                    )
                if resp.status_code >= 400:
                    body_snippet = resp.text[:240]
                    last_err = LLMError(
                        "LLM_HTTP_ERROR",
                        f"AI provider returned HTTP {resp.status_code}. No order was placed. ({body_snippet})",
                        retryable=resp.status_code >= 500,
                    )
                    if resp.status_code >= 500 and attempt < 2:
                        await asyncio.sleep(2.0 * (attempt + 1))
                        continue
                    break

                data = resp.json()
                choice = (data.get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                raw_calls = msg.get("tool_calls") or []
                parsed_calls: list[LLMToolCall] = []
                for idx, tc in enumerate(raw_calls):
                    fn = tc.get("function") or {}
                    raw_args = fn.get("arguments") or "{}"
                    try:
                        args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    except json.JSONDecodeError:
                        args = {}
                    parsed_calls.append(
                        LLMToolCall(
                            call_id=str(tc.get("id") or f"call_{idx}"),
                            name=str(fn.get("name") or ""),
                            arguments=args,
                        )
                    )

                usage = data.get("usage") or {}
                cost = float(usage.get("cost") or 0.0)
                self.total_cost_usd += cost
                return LLMResponse(
                    content=str(msg.get("content") or ""),
                    tool_calls=parsed_calls,
                    model=str(data.get("model") or model),
                    provider=self.provider_label,
                    latency_ms=latency_ms,
                    cost_usd=cost,
                    prompt_tokens=int(usage.get("prompt_tokens") or 0),
                    completion_tokens=int(usage.get("completion_tokens") or 0),
                )

        assert last_err is not None
        raise last_err


class ScriptedFakeModel:
    """Deterministic fake model for CI/offline tests.

    Never reported as real-model output (provider_label='fake-model').
    """

    def __init__(self, script: list[LLMResponse] | None = None, raise_error: LLMError | None = None) -> None:
        self.provider_label = "fake-model"
        self.model_name = "scripted-fake-v1"
        self._script = list(script or [])
        self._raise_error = raise_error

    async def complete(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        if self._raise_error is not None:
            raise self._raise_error
        if self._script:
            return self._script.pop(0)
        return LLMResponse(
            content="I'm ready to help with your Twiggy order.",
            provider=self.provider_label,
            model=self.model_name,
        )
