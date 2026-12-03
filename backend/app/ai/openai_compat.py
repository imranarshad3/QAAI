"""One adapter for every OpenAI-chat-compatible provider.

NVIDIA NIM, Groq and OpenRouter all expose `/chat/completions` with Bearer auth,
so they differ only in base URL, default headers and JSON-mode support. Keeping
them in one class means retry, error mapping and JSON recovery are written once.
Base URLs are defaults, overridable per provider config, so no endpoint is
pinned in code (AI_PROVIDERS.md: do not hardcode provider assumptions).
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from app.ai.base import AIError, AIErrorCode, AIProvider, AIResponse, HealthResult, Usage
from app.ai.jsonx import extract_json
from app.redaction import redact_text

log = logging.getLogger("verity.ai")


class OpenAICompatProvider(AIProvider):
    name = "openai-compat"
    _base_url = ""
    # Whether the provider accepts response_format={"type":"json_object"}.
    supports_json_mode = True
    # Whether it accepts a full response_format={"type":"json_schema", ...}.
    supports_json_schema = False

    @property
    def default_base_url(self) -> str:
        return self.settings.get("base_url") or self._base_url

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._require_key()}",
            "Content-Type": "application/json",
        }

    async def _post_chat(self, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        url = f"{self.base_url}/chat/completions"
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(url, headers=self._headers(), json=payload)
        except httpx.TimeoutException as exc:
            raise AIError(AIErrorCode.timeout, f"{self.name} timed out after {timeout:.0f}s.",
                          provider=self.name) from exc
        except httpx.HTTPError as exc:
            raise AIError(AIErrorCode.network_error,
                          f"Could not reach {self.name}: {type(exc).__name__}.",
                          provider=self.name) from exc

        if resp.status_code >= 400:
            raise self._map_error(resp)
        try:
            return resp.json()
        except ValueError as exc:
            raise AIError(AIErrorCode.invalid_response,
                          f"{self.name} returned a non-JSON body.",
                          provider=self.name) from exc

    def _map_error(self, resp: httpx.Response) -> AIError:
        status = resp.status_code
        # The body may echo the request, which can include prompt text; redact.
        try:
            body = resp.json()
            detail = body.get("error", {})
            message = detail.get("message") if isinstance(detail, dict) else str(detail)
            provider_code = detail.get("code") if isinstance(detail, dict) else None
        except ValueError:
            message, provider_code = resp.text[:400], None
        message = redact_text(str(message or f"HTTP {status}"))

        retry_after = None
        if (ra := resp.headers.get("retry-after")):
            try:
                retry_after = float(ra)
            except ValueError:
                retry_after = None

        if status in (401, 403):
            code = AIErrorCode.invalid_credentials
        elif status == 429:
            # Providers use 429 for both throttling and a spent quota.
            blob = f"{message} {provider_code or ''}".lower()
            code = (
                AIErrorCode.quota_exhausted
                if any(t in blob for t in ("quota", "credit", "billing",
                                           "insufficient", "exceeded your"))
                else AIErrorCode.rate_limit
            )
        elif status == 402:
            code = AIErrorCode.quota_exhausted
        elif status == 404:
            code = AIErrorCode.model_unavailable
        elif status == 400:
            code = (
                AIErrorCode.model_unavailable
                if "model" in message.lower()
                else AIErrorCode.invalid_request
            )
        elif status == 408 or status == 504:
            code = AIErrorCode.timeout
        elif status >= 500:
            code = AIErrorCode.provider_error
        else:
            code = AIErrorCode.provider_error
        return AIError(code, f"{self.name}: {message}", provider=self.name,
                       status_code=status, retry_after_s=retry_after)

    @staticmethod
    def _messages(system_prompt: str, user_prompt: str) -> list[dict[str, str]]:
        msgs = []
        if system_prompt:
            msgs.append({"role": "system", "content": system_prompt})
        msgs.append({"role": "user", "content": user_prompt})
        return msgs

    def _parse_choice(self, data: dict[str, Any], model: str) -> AIResponse:
        choices = data.get("choices") or []
        if not choices:
            raise AIError(AIErrorCode.invalid_response,
                          f"{self.name} returned no choices.", provider=self.name)
        choice = choices[0]
        finish = str(choice.get("finish_reason") or "")
        text = (choice.get("message") or {}).get("content") or ""
        if isinstance(text, list):
            # Some gateways return content as parts.
            text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
        if finish == "content_filter":
            raise AIError(AIErrorCode.content_filtered,
                          f"{self.name} filtered the response.", provider=self.name)
        if not text.strip():
            raise AIError(AIErrorCode.invalid_response,
                          f"{self.name} returned empty content.", provider=self.name)
        usage_raw = data.get("usage") or {}
        return AIResponse(
            text=text,
            model=str(data.get("model") or model),
            provider=self.name,
            usage=Usage(
                input_tokens=usage_raw.get("prompt_tokens"),
                output_tokens=usage_raw.get("completion_tokens"),
            ),
            raw_finish_reason=finish,
        )

    async def generate_text(self, *, system_prompt: str, user_prompt: str, model: str,
                            timeout: float, max_output_tokens: int | None = None,
                            temperature: float | None = None) -> AIResponse:
        payload: dict[str, Any] = {
            "model": model,
            "messages": self._messages(system_prompt, user_prompt),
        }
        if max_output_tokens:
            payload["max_tokens"] = max_output_tokens
        if temperature is not None:
            payload["temperature"] = temperature
        return self._parse_choice(await self._post_chat(payload, timeout), model)

    async def generate_structured(self, *, system_prompt: str, user_prompt: str,
                                  schema: dict[str, Any], model: str, timeout: float,
                                  max_output_tokens: int | None = None,
                                  temperature: float | None = None) -> AIResponse:
        # The schema is also described in the prompt: JSON mode guarantees valid
        # JSON, not the right shape, and some models ignore the mode entirely.
        sys_prompt = (
            f"{system_prompt}\n\n"
            "Reply with a single JSON object and nothing else. No prose, no code fences. "
            f"It must conform to this JSON Schema:\n{json.dumps(schema, separators=(',', ':'))}"
        )
        payload: dict[str, Any] = {
            "model": model,
            "messages": self._messages(sys_prompt, user_prompt),
        }
        if max_output_tokens:
            payload["max_tokens"] = max_output_tokens
        payload["temperature"] = 0.1 if temperature is None else temperature

        if self.supports_json_schema:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "output", "strict": False, "schema": schema},
            }
        elif self.supports_json_mode:
            payload["response_format"] = {"type": "json_object"}

        try:
            data = await self._post_chat(payload, timeout)
        except AIError as exc:
            # A model that rejects response_format still works without it.
            if exc.code in (AIErrorCode.invalid_request, AIErrorCode.provider_error) \
                    and "response_format" in payload:
                log.warning("%s rejected response_format; retrying without it", self.name)
                payload.pop("response_format", None)
                data = await self._post_chat(payload, timeout)
            else:
                raise

        response = self._parse_choice(data, model)
        try:
            _parsed, recovered = extract_json(response.text)
        except ValueError as exc:
            raise AIError(AIErrorCode.invalid_response,
                          f"{self.name} did not return parseable JSON.",
                          provider=self.name) from exc
        response.recovered_json = recovered
        return response

    async def list_models(self, *, timeout: float = 20.0) -> list[str]:
        url = f"{self.base_url}/models"
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(url, headers=self._headers())
        except httpx.HTTPError as exc:
            raise AIError(AIErrorCode.network_error,
                          f"Could not reach {self.name}: {type(exc).__name__}.",
                          provider=self.name) from exc
        if resp.status_code >= 400:
            raise self._map_error(resp)
        try:
            data = resp.json().get("data") or []
        except ValueError as exc:
            raise AIError(AIErrorCode.invalid_response, f"{self.name} returned a bad model list.",
                          provider=self.name) from exc
        return sorted(str(m.get("id")) for m in data if isinstance(m, dict) and m.get("id"))

    async def health_check(self, *, timeout: float = 15.0) -> HealthResult:
        if not self.configured:
            return HealthResult(False, "No API key is configured.", self.name)
        try:
            models = await self.list_models(timeout=timeout)
        except AIError as exc:
            return HealthResult(False, exc.message, self.name)
        return HealthResult(True, f"Reachable. {len(models)} models available.", self.name,
                            models_available=len(models))


class NvidiaProvider(OpenAICompatProvider):
    name = "nvidia"
    _base_url = "https://integrate.api.nvidia.com/v1"
    # JSON mode support varies by hosted model, so the prompt carries the schema
    # and extract_json salvages anything wrapped in prose.
    supports_json_mode = False


class GroqProvider(OpenAICompatProvider):
    name = "groq"
    _base_url = "https://api.groq.com/openai/v1"
    supports_json_mode = True


class OpenRouterProvider(OpenAICompatProvider):
    name = "openrouter"
    _base_url = "https://openrouter.ai/api/v1"
    supports_json_mode = True

    def _headers(self) -> dict[str, str]:
        headers = super()._headers()
        # Optional leaderboard attribution only. Deliberately generic: no user,
        # project or hostname identity is sent to a third party.
        # X-OpenRouter-Title is the current name; X-Title is still accepted.
        headers["X-OpenRouter-Title"] = "Verity QA"
        return headers
