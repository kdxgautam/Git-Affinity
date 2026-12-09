"""OpenAI judge request shape and usage accounting (fake client, no network)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from git_affinity.eval import judging as J
from git_affinity.eval.judge_provider import OPENAI_RESPONSE_FORMAT, OpenAIJudge


class FakeCompletions:
    def __init__(self) -> None:
        self.kwargs: dict[str, Any] = {}

    async def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        usage = SimpleNamespace(
            prompt_tokens=1700,
            completion_tokens=300,
            completion_tokens_details=SimpleNamespace(reasoning_tokens=240),
        )
        msg = SimpleNamespace(content='{"grade": 2}')
        return SimpleNamespace(
            usage=usage, choices=[SimpleNamespace(message=msg)], model="gpt-6-luna"
        )


def test_request_has_no_temperature_and_counts_reasoning_tokens() -> None:
    fake = FakeCompletions()
    client = SimpleNamespace(chat=SimpleNamespace(completions=fake))
    judge = OpenAIJudge(J.JUDGE_MODELS["gpt-6-luna"], api_key="k\n", client=client)
    r = asyncio.run(judge.judge("sys", "user"))
    assert "temperature" not in fake.kwargs
    assert fake.kwargs["reasoning_effort"] == "medium"
    assert fake.kwargs["response_format"] == OPENAI_RESPONSE_FORMAT
    assert (r.input_tokens, r.output_tokens, r.thinking_tokens) == (1700, 300, 240)
    assert J.JUDGE_MODELS["gpt-6-luna"].cost(1700, 300) == (1700 * 0.10 + 300 * 0.50) / 1e6


def test_key_whitespace_is_stripped() -> None:
    judge = OpenAIJudge(J.JUDGE_MODELS["gpt-6-luna"], api_key="sk-test\n")
    assert judge._client.api_key == "sk-test"


def test_openai_config_is_separate_from_gemini() -> None:
    assert J.judge_config("gpt-6-luna")["provider"] == "openai"
    assert "provider" not in J.judge_config("gemini-3.8-flash")
    assert J.JUDGE_MODELS["gpt-6-luna"].judge_id == "llm:gpt-6-luna:medium:judge-prompt-v2"
