"""Minimal LLM clients (standard library HTTP only) behind a provider registry.

Providers:

- ``openai-compatible``: any ``/chat/completions`` endpoint (DeepSeek, Qwen, vLLM, Ollama,
  OpenAI, ...). Set ``llm.base_url`` (e.g. ``https://api.deepseek.com``).
- ``anthropic``: the Messages API (``llm.base_url`` defaults to ``https://api.anthropic.com``).
- ``scripted``: replays canned responses (tests, dry runs, replaying a design log).

The API key is read from the environment variable named by ``llm.api_key_env`` and is never
written to configs or logs. Community providers register under the ``mirrorcraft.llm_providers``
entry point group.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from mirrorcraft.core.config import LLMConfig
from mirrorcraft.core.errors import ConfigError, MirrorCraftError
from mirrorcraft.core.registry import Registry


class LLMError(MirrorCraftError):
    """The model could not be reached or returned an unusable response."""


@dataclass
class Completion:
    text: str
    model: str = ""
    usage: dict[str, Any] = field(default_factory=dict)


class LLMClient:
    """``complete(system, messages)`` -> :class:`Completion`; messages are ``{role, content}``."""

    def __init__(self, cfg: LLMConfig) -> None:
        self.cfg = cfg

    def complete(self, system: str, messages: list[dict[str, str]]) -> Completion:
        raise NotImplementedError

    # -------------------------------------------------------------- http helper

    def _post(self, url: str, body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        data = json.dumps(body).encode("utf-8")
        last: Exception | None = None
        for attempt in range(self.cfg.retries + 1):
            req = urllib.request.Request(url, data=data, method="POST", headers={"content-type": "application/json", **headers})
            try:
                with urllib.request.urlopen(req, timeout=self.cfg.timeout_s) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:500]
                last = LLMError(f"HTTP {exc.code} from {url}: {detail}")
                if exc.code not in (408, 409, 429) and exc.code < 500:
                    raise last from None
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                last = LLMError(f"request to {url} failed: {exc}")
            time.sleep(min(30.0, 2.0 * 2**attempt))
        raise last or LLMError("request failed")

    def _key(self) -> str:
        key = self.cfg.api_key()
        if not key:
            raise ConfigError(f"set the environment variable {self.cfg.api_key_env} (or put it in .env) for provider {self.cfg.provider}")
        return key


PROVIDERS: Registry[Any] = Registry("llm_providers")


@PROVIDERS.register("openai-compatible")
class OpenAICompatible(LLMClient):
    def complete(self, system: str, messages: list[dict[str, str]]) -> Completion:
        if not self.cfg.base_url:
            raise ConfigError("llm.base_url is required for the openai-compatible provider (e.g. https://api.deepseek.com)")
        url = self.cfg.base_url.rstrip("/") + "/chat/completions"
        body = {
            "model": self.cfg.model,
            "messages": [{"role": "system", "content": system}, *messages],
            "temperature": self.cfg.temperature,
            "max_tokens": self.cfg.max_tokens,
        }
        data = self._post(url, body, {"authorization": f"Bearer {self._key()}"})
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"unexpected response shape: {str(data)[:300]}") from exc
        return Completion(text=text, model=str(data.get("model", self.cfg.model)), usage=data.get("usage") or {})


@PROVIDERS.register("anthropic")
class Anthropic(LLMClient):
    def complete(self, system: str, messages: list[dict[str, str]]) -> Completion:
        url = (self.cfg.base_url or "https://api.anthropic.com").rstrip("/") + "/v1/messages"
        body = {
            "model": self.cfg.model,
            "system": system,
            "messages": messages,
            "temperature": self.cfg.temperature,
            "max_tokens": self.cfg.max_tokens,
        }
        data = self._post(url, body, {"x-api-key": self._key(), "anthropic-version": "2023-06-01"})
        try:
            text = "".join(part.get("text", "") for part in data["content"] if part.get("type") == "text")
        except (KeyError, TypeError) as exc:
            raise LLMError(f"unexpected response shape: {str(data)[:300]}") from exc
        return Completion(text=text, model=str(data.get("model", self.cfg.model)), usage=data.get("usage") or {})


@PROVIDERS.register("scripted")
class Scripted(LLMClient):
    """Returns queued responses in order (strings or JSON-able objects)."""

    def __init__(self, cfg: LLMConfig | None = None, responses: Iterable[Any] = ()) -> None:
        super().__init__(cfg or LLMConfig(provider="scripted", model="scripted"))
        self.responses = [r if isinstance(r, str) else json.dumps(r) for r in responses]
        self.calls: list[tuple[str, list[dict[str, str]]]] = []

    def complete(self, system: str, messages: list[dict[str, str]]) -> Completion:
        self.calls.append((system, messages))
        if not self.responses:
            raise LLMError("scripted provider has no responses left")
        return Completion(text=self.responses.pop(0), model="scripted")


def make_client(cfg: LLMConfig) -> LLMClient:
    return PROVIDERS.get(cfg.provider)(cfg)


_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def extract_json(text: str) -> dict[str, Any]:
    """The first JSON object in a model response (fenced or bare)."""
    candidates = [m.group(1) for m in _FENCE.finditer(text)]
    start = text.find("{")
    if start != -1:
        depth, in_str, esc = 0, False, False
        for i, ch in enumerate(text[start:], start):
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    candidates.append(text[start : i + 1])
                    break
    for cand in candidates:
        try:
            obj = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    raise LLMError("the response does not contain a JSON object")
