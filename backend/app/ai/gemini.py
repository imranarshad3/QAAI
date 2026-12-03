"""Google Gemini adapter (Generative Language API).

Uses the `:generateContent` endpoint, which is the stable, fully documented
request/response shape, with the key passed in the `x-goog-api-key` header so it
never lands in a URL or access log.

Structured output is deliberately best-effort. As of the current docs the
`generationConfig` property list names `responseJsonSchema` while the worked
examples still pass `responseSchema`, and schemas that exceed Gemini's nesting
limits are rejected with 400. So we request JSON via `responseMimeType`, attach
the schema when it is accepted, and retry without it on a 400. Either way the
output is validated against the Pydantic contract upstream, which is what
actually guarantees shape.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.ai.base import AIError, AIErrorCode, AIProvider, AIResponse, HealthResult, Usage
from app.ai.jsonx import extract_json
from app.redaction import redact_text

log = logging.getLogger("verity.ai")

# JSON Schema keywords Gemini does not enforce; it strips them, but trimming
# them keeps the request small and the schema within its complexity limits.
_UNSUPPORTED_KEYWORDS = {
    "minLength", "maxLength", "minProperties", "maxProperties", "uniqueItems",
    "contains", "minContains", "maxContains", "pattern", "default",
    "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "examples",
    "additionalProperties",
}


def simplify_schema(schema: Any) -> Any:
    """Drop keywords Gemini ignores so the payload stays inside its limits."""
    if isinstance(schema, dict):
        return {
            k: simplify_schema(v)
            for k, v in schema.items()
            if k not in _UNSUPPORTED_KEYWORDS
        }
    if isinstance(schema, list):
        return [simplify_schema(v) for v in schema]
    return schema


class GeminiProvider(AIProvider):
    name = "gemini"
    _base_url = "https://generativelanguage.googleapis.com/v1beta"

    @property
    def default_base_url(self) -> str:
        return self.settings.get("base_url") or self._base_url

    def _headers(self) -> dict[str, str]:
        return {
            "x-goog-api-key": self._require_key(),
            "Content-Type": "application/json",
        }

    def _map_error(self, resp: httpx.Response) -> AIError:
        status = resp.status_code
        try:
            body = resp.json()
            err = body.get("error", {}) if isinstance(body, dict) else {}
            message = err.get("message") or f"HTTP {status}"
            # Current docs use snake_case status strings, e.g. "quota_exceeded".
            provider_code = str(err.get("status") or err.get("code") or "").lower()
        except ValueError:
            message, provider_code = resp.text[:400], ""
        message = redact_text(str(message))

        retry_after = None
        if (ra := resp.headers.get("retry-after")):
            try:
                retry_after = float(ra)
            except ValueError:
                retry_after = None

        if status == 401 or "authentication" in provider_code:
            code = AIErrorCode.invalid_credentials
        elif status == 403:
            code = AIErrorCode.invalid_credentials
        elif status == 402:
            code = AIErrorCode.quota_exhausted
        elif status == 429:
            code = (
                AIErrorCode.quota_exhausted
                if "quota" in provider_code or "quota" in message.lower()
                else AIErrorCode.rate_limit
            )
        elif status == 404:
            code = AIErrorCode.model_unavailable
        elif status == 400:
            code = AIErrorCode.invalid_request
        elif status in (408, 504):
            code = AIErrorCode.timeout
        elif status >= 500:
            code = AIErrorCode.provider_error
        else:
            code = AIErrorCode.provider_error
        return AIError(code, f"gemini: {message}", provider=self.name,
                       status_code=status, retry_after_s=retry_after)

    async def _post(self, model: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        model_path = model if model.startswith("models/") else f"models/{model}"
        url = f"{self.base_url}/{model_path}:generateContent"
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(url, headers=self._headers(), json=payload)
        except httpx.TimeoutException as exc:
            raise AIError(AIErrorCode.timeout, f"Gemini timed out after {timeout:.0f}s.",
                          provider=self.name) from exc
        except httpx.HTTPError as exc:
            raise AIError(AIErrorCode.network_error,
                          f"Could not reach Gemini: {type(exc).__name__}.",
                          provider=self.name) from exc
        if resp.status_code >= 400:
            raise self._map_error(resp)
        try:
            return resp.json()
        except ValueError as exc:
            raise AIError(AIErrorCode.invalid_response, "Gemini returned a non-JSON body.",
                          provider=self.name) from exc

    def _build(self, system_prompt: str, user_prompt: str, *,
               max_output_tokens: int | None, temperature: float | None,
               json_mode: bool = False, schema: dict[str, Any] | None = None) -> dict[str, Any]:
        gen_config: dict[str, Any] = {}
        if max_output_tokens:
            gen_config["maxOutputTokens"] = max_output_tokens
        if temperature is not None:
            gen_config["temperature"] = temperature
        if json_mode:
            gen_config["responseMimeType"] = "application/json"
            if schema is not None:
                gen_config["responseJsonSchema"] = simplify_schema(schema)

        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        }
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
        if gen_config:
            payload["generationConfig"] = gen_config
        return payload

    def _parse(self, data: dict[str, Any], model: str) -> AIResponse:
        candidates = data.get("candidates") or []
        if not candidates:
            # A prompt blocked by safety filters returns no candidates.
            feedback = (data.get("promptFeedback") or {}).get("blockReason")
            if feedback:
                raise AIError(AIErrorCode.content_filtered,
                              f"Gemini blocked the prompt ({feedback}).", provider=self.name)
            raise AIError(AIErrorCode.invalid_response, "Gemini returned no candidates.",
                          provider=self.name)

        candidate = candidates[0]
        finish = str(candidate.get("finishReason") or "")
        if finish == "SAFETY":
            raise AIError(AIErrorCode.content_filtered, "Gemini filtered the response.",
                          provider=self.name)

        parts = (candidate.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
        if not text.strip():
            if finish == "MAX_TOKENS":
                raise AIError(AIErrorCode.invalid_response,
                              "Gemini hit the output token limit before returning any text.",
                              provider=self.name)
            raise AIError(AIErrorCode.invalid_response, "Gemini returned empty content.",
                          provider=self.name)

        usage_raw = data.get("usageMetadata") or {}
        return AIResponse(
            text=text,
            model=str(data.get("modelVersion") or model),
            provider=self.name,
            usage=Usage(
                input_tokens=usage_raw.get("promptTokenCount"),
                output_tokens=usage_raw.get("candidatesTokenCount"),
            ),
            raw_finish_reason=finish,
        )

    async def generate_text(self, *, system_prompt: str, user_prompt: str, model: str,
                            timeout: float, max_output_tokens: int | None = None,
                            temperature: float | None = None) -> AIResponse:
        payload = self._build(system_prompt, user_prompt,
                              max_output_tokens=max_output_tokens, temperature=temperature)
        return self._parse(await self._post(model, payload, timeout), model)

    async def generate_structured(self, *, system_prompt: str, user_prompt: str,
                                  schema: dict[str, Any], model: str, timeout: float,
                                  max_output_tokens: int | None = None,
                                  temperature: float | None = None) -> AIResponse:
        import json

        # The schema goes in the prompt as well: JSON mode guarantees syntax,
        # never shape, and the schema field itself may be ignored.
        sys_prompt = (
            f"{system_prompt}\n\n"
            "Reply with a single JSON object and nothing else. No prose, no code fences. "
            f"It must conform to this JSON Schema:\n{json.dumps(schema, separators=(',', ':'))}"
        )
        payload = self._build(
            sys_prompt, user_prompt,
            max_output_tokens=max_output_tokens,
            temperature=0.1 if temperature is None else temperature,
            json_mode=True, schema=schema,
        )
        try:
            data = await self._post(model, payload, timeout)
        except AIError as exc:
            # A schema Gemini will not accept (unsupported field or too deeply
            # nested) comes back as 400. JSON mime type alone still works.
            if exc.code is AIErrorCode.invalid_request:
                log.warning("gemini rejected responseJsonSchema; retrying with mime type only")
                payload = self._build(
                    sys_prompt, user_prompt,
                    max_output_tokens=max_output_tokens,
                    temperature=0.1 if temperature is None else temperature,
                    json_mode=True, schema=None,
                )
                data = await self._post(model, payload, timeout)
            else:
                raise

        response = self._parse(data, model)
        try:
            _parsed, recovered = extract_json(response.text)
        except ValueError as exc:
            raise AIError(AIErrorCode.invalid_response,
                          "Gemini did not return parseable JSON.", provider=self.name) from exc
        response.recovered_json = recovered
        return response

    async def list_models(self, *, timeout: float = 20.0) -> list[str]:
        url = f"{self.base_url}/models"
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.get(url, headers=self._headers())
        except httpx.HTTPError as exc:
            raise AIError(AIErrorCode.network_error,
                          f"Could not reach Gemini: {type(exc).__name__}.",
                          provider=self.name) from exc
        if resp.status_code >= 400:
            raise self._map_error(resp)
        try:
            models = resp.json().get("models") or []
        except ValueError as exc:
            raise AIError(AIErrorCode.invalid_response, "Gemini returned a bad model list.",
                          provider=self.name) from exc

        names: list[str] = []
        for m in models:
            if not isinstance(m, dict):
                continue
            name = str(m.get("name") or "").removeprefix("models/")
            methods = m.get("supportedGenerationMethods")
            # Only offer models that can actually answer a generateContent call.
            if name and (not methods or "generateContent" in methods):
                names.append(name)
        return sorted(names)

    async def health_check(self, *, timeout: float = 15.0) -> HealthResult:
        if not self.configured:
            return HealthResult(False, "No API key is configured.", self.name)
        try:
            models = await self.list_models(timeout=timeout)
        except AIError as exc:
            return HealthResult(False, exc.message, self.name)
        return HealthResult(True, f"Reachable. {len(models)} models available.", self.name,
                            models_available=len(models))
