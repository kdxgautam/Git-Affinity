"""Gemini (Vertex AI) relevance judge: one structured call per (query, repository).

Errors map onto the M2 provider error classes, so retries and billing follow the same
rules: 429 = rejected (not billed); 5xx/timeouts/connection errors = possibly billed
(`billable_unknown`); 4xx = permanent. Token usage, including thinking tokens, comes
from the response's usage metadata.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Final, Protocol

from git_affinity.errors import EmbeddingTransientError
from git_affinity.eval.judging import RESPONSE_SCHEMA, JudgeModel


@dataclass(frozen=True)
class JudgeResponse:
    text: str
    input_tokens: int
    output_tokens: int  # response + thinking
    thinking_tokens: int
    latency_ms: float
    model_version: str | None


class JudgeClient(Protocol):
    async def judge(self, system: str, user: str) -> JudgeResponse: ...

    async def count_tokens(self, system: str, user: str) -> int: ...


class GeminiJudge:
    def __init__(self, model: JudgeModel, *, project: str, location: str, client: Any = None):
        from google import genai

        self.model = model
        self._client = client or genai.Client(vertexai=True, project=project, location=location)

    def _config(self, system: str) -> Any:
        from google.genai import types

        return types.GenerateContentConfig(
            system_instruction=system,
            temperature=0.0,
            response_mime_type="application/json",
            response_schema=RESPONSE_SCHEMA,
            max_output_tokens=8192,
            thinking_config=types.ThinkingConfig(thinking_level=self.model.thinking_level),
        )

    async def judge(self, system: str, user: str) -> JudgeResponse:
        from git_affinity.embeddings.gemini import map_gemini_error

        start = time.perf_counter()
        try:
            resp = await self._client.aio.models.generate_content(
                model=self.model.model, contents=user, config=self._config(system)
            )
        except Exception as exc:
            mapped = map_gemini_error(exc)
            if mapped is not None:
                raise mapped from None
            raise
        latency = (time.perf_counter() - start) * 1000
        usage = resp.usage_metadata
        prompt = int(getattr(usage, "prompt_token_count", 0) or 0)
        out = int(getattr(usage, "candidates_token_count", 0) or 0)
        thoughts = int(getattr(usage, "thoughts_token_count", 0) or 0)
        return JudgeResponse(
            text=resp.text or "",
            input_tokens=prompt,
            output_tokens=out + thoughts,
            thinking_tokens=thoughts,
            latency_ms=latency,
            model_version=getattr(resp, "model_version", None),
        )

    async def count_tokens(self, system: str, user: str) -> int:
        """Vertex CountTokens (no charge) for the exact prompt, incl. system text."""
        from google.genai import types

        resp = await self._client.aio.models.count_tokens(
            model=self.model.model,
            contents=user,
            config=types.CountTokensConfig(system_instruction=system),
        )
        return int(resp.total_tokens or 0)


OPENAI_RESPONSE_FORMAT: Final = {
    "type": "json_schema",
    "json_schema": {
        "name": "relevance_judgment",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "grade": {"type": "integer", "enum": [0, 1, 2, 3]},
                "rationale": {"type": "string"},
                "uncertainty": {"type": "string", "enum": ["low", "medium", "high"]},
                "interpretation": {"type": ["string", "null"]},
            },
            # Strict mode requires every property; "interpretation" may be null.
            "required": ["grade", "rationale", "uncertainty", "interpretation"],
            "additionalProperties": False,
        },
    },
}


class OpenAIJudge:
    """OpenAI chat-completions judge. GPT-6 models accept only the default temperature,
    so none is sent; the reasoning effort comes from `JudgeModel.thinking_level` and
    reasoning tokens (billed as output) are read from `completion_tokens_details`."""

    def __init__(
        self, model: JudgeModel, *, api_key: str, client: Any = None, timeout_s: float = 120.0
    ):
        from openai import AsyncOpenAI

        self.model = model
        # A trailing newline in a secret makes every request fail client-side.
        self._client = client or AsyncOpenAI(
            api_key=api_key.strip(), timeout=timeout_s, max_retries=0
        )

    async def judge(self, system: str, user: str) -> JudgeResponse:
        from git_affinity.embeddings.openai_provider import map_openai_error

        start = time.perf_counter()
        try:
            request: dict[str, Any] = {
                "model": self.model.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "reasoning_effort": self.model.thinking_level.lower(),
                "response_format": OPENAI_RESPONSE_FORMAT,
                "max_completion_tokens": 8192,
            }
            resp = await self._client.chat.completions.create(**request)
        except Exception as exc:
            mapped = map_openai_error(exc)
            if mapped is not None:
                raise mapped from None
            raise
        latency = (time.perf_counter() - start) * 1000
        usage = resp.usage
        if usage is None:
            raise EmbeddingTransientError("openai response without usage metadata")
        details = getattr(usage, "completion_tokens_details", None)
        reasoning = int(getattr(details, "reasoning_tokens", 0) or 0)
        return JudgeResponse(
            text=resp.choices[0].message.content or "",
            input_tokens=int(usage.prompt_tokens or 0),
            output_tokens=int(usage.completion_tokens or 0),  # already includes reasoning
            thinking_tokens=reasoning,
            latency_ms=latency,
            model_version=resp.model,
        )

    async def count_tokens(self, system: str, user: str) -> int:
        """Local estimate with tiktoken (o200k_base); OpenAI has no free count endpoint.
        Chat formatting adds a few tokens per message, so this slightly undercounts."""
        import tiktoken

        enc = tiktoken.get_encoding("o200k_base")
        return len(enc.encode(system)) + len(enc.encode(user)) + 8
