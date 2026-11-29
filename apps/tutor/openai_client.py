"""A minimal OpenAI Chat Completions client on the standard library (no SDK dependency).

Only `ai_service` uses it. It never retries: a slow or failed call falls back at once,
because a student is waiting. Errors never include the request body.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass

MAX_ERROR_BODY = 300


class AIError(Exception):
    """Any failed call. `kind` is a short tag for logs: timeout, http_429, network, bad_response, refusal."""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind


@dataclass(frozen=True)
class Completion:
    content: str  # the raw message text; the caller parses and validates the JSON
    input_tokens: int
    output_tokens: int


class OpenAIClient:
    def __init__(self, api_key: str, base_url: str = "https://api.openai.com/v1"):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    def chat_json(
        self, *, model: str, system: str, user: str, schema: dict, name: str, timeout: float, max_tokens: int
    ) -> Completion:
        body = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}},
            "max_completion_tokens": max_tokens,
        }
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:MAX_ERROR_BODY].decode(errors="replace") if exc.fp else ""
            raise AIError(f"http_{exc.code}", detail) from exc
        except TimeoutError as exc:  # socket.timeout is an alias of TimeoutError
            raise AIError("timeout") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise AIError("timeout") from exc
            raise AIError("network", str(exc.reason)) from exc
        except OSError as exc:
            raise AIError("network", str(exc)) from exc

        try:
            data = json.loads(raw)
            message = data["choices"][0]["message"]
            usage = data.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise AIError("bad_response") from exc
        if message.get("refusal"):
            raise AIError("refusal")
        content = message.get("content")
        if not isinstance(content, str):
            raise AIError("bad_response", "no content")
        return Completion(content, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0))
