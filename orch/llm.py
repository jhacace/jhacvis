"""Model-independent LLM access. Agents call `provider.complete()`; which model sits behind it is configuration.

  JHACVIS_LLM=auto|ollama|claude|none   (default auto: local Ollama if running, else Claude, else none)
  OLLAMA_HOST=http://localhost:11434    JHACVIS_OLLAMA_MODEL=llama3.1:8b
Everything that needs a model must degrade gracefully when `get_provider()` returns None.
"""
from __future__ import annotations

import json
import os
from typing import Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(RuntimeError):
    pass


class Provider(Protocol):
    name: str
    def complete(self, system: str, prompt: str, schema: dict | None = None) -> str: ...


class OllamaProvider:
    def __init__(self, host: str | None = None, model: str | None = None):
        self.host = (host or os.environ.get("OLLAMA_HOST") or "http://localhost:11434").rstrip("/")
        self.model = model or os.environ.get("JHACVIS_OLLAMA_MODEL", "llama3.1:8b")
        self.name = f"ollama:{self.model}"

    def available(self) -> bool:
        try:
            return httpx.get(self.host + "/api/tags", timeout=1.5).status_code == 200
        except httpx.HTTPError:
            return False

    def complete(self, system: str, prompt: str, schema: dict | None = None) -> str:
        body = {"model": self.model, "stream": False, "options": {"temperature": 0},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
        if schema:
            body["format"] = schema      # Ollama structured output
        try:
            r = httpx.post(self.host + "/api/chat", json=body, timeout=300)
            r.raise_for_status()
            return r.json()["message"]["content"]
        except (httpx.HTTPError, KeyError, ValueError) as e:
            raise LLMUnavailable(f"ollama: {type(e).__name__}") from None


class ClaudeProvider:
    """One-shot, tool-less Claude call through the Agent SDK (uses the user's existing Claude login)."""
    name = "claude"

    def complete(self, system: str, prompt: str, schema: dict | None = None) -> str:
        import asyncio
        try:
            from claude_agent_sdk import AssistantMessage, ClaudeAgentOptions, TextBlock, query
        except ImportError as e:
            raise LLMUnavailable("claude_agent_sdk missing") from e
        sys_p = system + ("\nReply with ONLY a JSON object matching this schema:\n" + json.dumps(schema) if schema else "")

        async def go() -> str:
            out = []
            async for m in query(prompt=prompt, options=ClaudeAgentOptions(system_prompt=sys_p, allowed_tools=[], max_turns=1, settings=__import__('plugin_guard').settings())):
                if isinstance(m, AssistantMessage):
                    out += [b.text for b in m.content if isinstance(b, TextBlock)]
            return "".join(out)
        try:
            return asyncio.run(go())
        except Exception as e:
            raise LLMUnavailable(f"claude: {type(e).__name__}") from None


def get_provider() -> Provider | None:
    pick = os.environ.get("JHACVIS_LLM", "auto").lower()
    if pick == "none":
        return None
    if pick in ("auto", "ollama"):
        o = OllamaProvider()
        if o.available():
            return o
        if pick == "ollama":
            return None
    if pick in ("auto", "claude"):
        return ClaudeProvider()
    return None


def complete_json(p: Provider, model: type[T], system: str, prompt: str, retries: int = 2) -> T:
    """Ask for JSON matching `model`; on invalid output feed the validation error back and retry."""
    schema, last, note = model.model_json_schema(), "", ""
    for _ in range(retries + 1):
        raw = p.complete(system, prompt + note, schema)
        s = raw.strip()
        if s.startswith("```"):
            s = s.strip("`").removeprefix("json").strip()
        if "{" in s:
            s = s[s.index("{"): s.rindex("}") + 1]
        try:
            return model.model_validate_json(s)
        except (ValidationError, ValueError) as e:
            last = str(e)[:600]
            note = f"\n\nYour previous reply was invalid: {last}\nReturn corrected JSON only."
    raise LLMUnavailable(f"model never produced valid output: {last[:200]}")
