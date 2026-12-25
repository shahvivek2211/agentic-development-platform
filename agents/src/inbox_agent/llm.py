"""Pluggable LLM providers. Select with LLM_PROVIDER=anthropic | azure_openai."""

from __future__ import annotations

import base64
from typing import Protocol

from inbox_agent.config import Settings

# (mime type, bytes) of an image the model should look at, see `describe()`.
Image = tuple[str, bytes]


class LLMTruncated(RuntimeError):
    """The model hit the token limit before finishing. Raised (not parsed as 'skip') so the
    email is NOT marked processed and is retried after LLM_MAX_TOKENS is raised."""


class LLM(Protocol):
    def complete(self, system: str, user: str) -> str: ...


def can_see(llm) -> bool:
    """True when this client can look at images (`describe`). Test fakes and older clients cannot."""
    return callable(getattr(llm, "describe", None))


def usage_of(llm) -> dict:
    """Running token totals of an LLM client ({calls, input, output}); {} for clients that do not count (test fakes)."""
    u = getattr(llm, "usage", None)
    return dict(u) if isinstance(u, dict) else {}


def usage_delta(before: dict, after: dict) -> dict:
    """What was used between two usage_of() snapshots; {} when nothing was counted."""
    d = {k: int(after.get(k, 0)) - int(before.get(k, 0)) for k in ("calls", "input", "output")}
    return d if d["calls"] > 0 else {}


def _tally(llm, calls: int = 1, input_tokens: int = 0, output_tokens: int = 0) -> None:
    """Add to the running totals (created on first use, so a client built without __init__ still works)."""
    u = getattr(llm, "usage", None)
    if not isinstance(u, dict):
        u = llm.usage = {"calls": 0, "input": 0, "output": 0}
    u["calls"] += calls
    u["input"] += input_tokens
    u["output"] += output_tokens


class AnthropicLLM:
    def __init__(self, s: Settings):
        import anthropic

        self.client = anthropic.Anthropic(api_key=s.anthropic_api_key)
        self.model = s.anthropic_model
        self.max_tokens = s.llm_max_tokens
        self.usage = {"calls": 0, "input": 0, "output": 0}  # running totals, read with usage_of()

    def _send(self, system: str, content) -> str:
        msg = self.client.messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=[{"role": "user", "content": content}],
        )
        u = getattr(msg, "usage", None)
        _tally(self, 1, int(getattr(u, "input_tokens", 0) or 0), int(getattr(u, "output_tokens", 0) or 0))
        if msg.stop_reason == "max_tokens":
            raise LLMTruncated(f"Claude reply cut off at LLM_MAX_TOKENS={self.max_tokens}; raise LLM_MAX_TOKENS")
        return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")

    def complete(self, system: str, user: str) -> str:
        return self._send(system, user)

    def describe(self, system: str, user: str, images: list[Image]) -> str:
        """Like complete(), with images the model looks at (analyst-agent reads screenshots a requester attached)."""
        blocks = [{"type": "image", "source": {"type": "base64", "media_type": mime, "data": base64.b64encode(data).decode()}}
                  for mime, data in images]
        return self._send(system, [*blocks, {"type": "text", "text": user}])


class AzureOpenAILLM:
    def __init__(self, s: Settings):
        from openai import AzureOpenAI

        self.client = AzureOpenAI(
            azure_endpoint=s.azure_openai_endpoint,
            api_key=s.azure_openai_api_key,
            api_version=s.azure_openai_api_version,
        )
        self.deployment = s.azure_openai_deployment
        self.max_tokens = s.llm_max_tokens
        self.usage = {"calls": 0, "input": 0, "output": 0}

    def _send(self, system: str, content) -> str:
        from openai import BadRequestError

        messages = [{"role": "system", "content": system}, {"role": "user", "content": content}]
        # Newer (reasoning) models only accept max_completion_tokens; some older models / API
        # versions only accept max_tokens. Try the newer name first, fall back on rejection.
        try:
            r = self.client.chat.completions.create(
                model=self.deployment, max_completion_tokens=self.max_tokens, messages=messages
            )
        except BadRequestError as e:
            if "max_completion_tokens" not in str(e):
                raise
            r = self.client.chat.completions.create(model=self.deployment, max_tokens=self.max_tokens, messages=messages)
        u = getattr(r, "usage", None)
        _tally(self, 1, int(getattr(u, "prompt_tokens", 0) or 0), int(getattr(u, "completion_tokens", 0) or 0))
        choice = r.choices[0]
        if choice.finish_reason == "length":
            raise LLMTruncated(f"Azure OpenAI reply cut off at LLM_MAX_TOKENS={self.max_tokens}; raise LLM_MAX_TOKENS")
        return choice.message.content or ""

    def complete(self, system: str, user: str) -> str:
        return self._send(system, user)

    def describe(self, system: str, user: str, images: list[Image]) -> str:
        """Like complete(), with images. The Azure deployment must be a vision-capable model (for example gpt-4o)."""
        blocks = [{"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"}}
                  for mime, data in images]
        return self._send(system, [*blocks, {"type": "text", "text": user}])


def get_llm(s: Settings) -> LLM:
    if s.llm_provider == "azure_openai":
        return AzureOpenAILLM(s)
    return AnthropicLLM(s)
