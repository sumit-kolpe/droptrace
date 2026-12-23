"""One small client for any OpenAI-compatible endpoint, with token counting and retries."""
import json
import time
from dataclasses import dataclass

import httpx

from droptrace.config import settings


class BudgetExceeded(RuntimeError):
    pass


@dataclass
class Usage:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    seconds: float = 0.0

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


REASONING_ROOM = 1500  # hosted reasoning models count their thinking against max_tokens


class LLM:
    _last_call = 0.0  # shared by all clients, because free-tier limits are per account

    def __init__(self, base_url=None, api_key=None, model=None, budget: int | None = None):
        url = (base_url or settings.llm_base_url).rstrip("/")
        self.base_url = url.replace("//localhost", "//127.0.0.1").replace("//127.0.0.1", f"//{settings.local_host}")
        self.model = model or settings.llm_model
        self.budget = budget or settings.max_tokens_per_run
        self.usage = Usage()
        self._http = httpx.Client(timeout=settings.llm_timeout_s, headers={"Authorization": f"Bearer {api_key or settings.llm_api_key}"})

    def chat(self, messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None, max_tokens: int = 400) -> dict:
        """Send one request and return the assistant message."""
        if self.usage.total >= self.budget:
            raise BudgetExceeded(f"token budget of {self.budget} used up")
        body = {"model": self.model, "messages": messages, "temperature": 0, "max_tokens": max_tokens}
        if tools:
            body |= {"tools": tools, "tool_choice": "auto"}
        if schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}
        if settings.llm_reasoning_effort:
            body |= {"reasoning_effort": settings.llm_reasoning_effort, "max_tokens": max_tokens + REASONING_ROOM}
        start = time.time()
        for attempt in range(6):
            self._pace()
            try:
                r = self._http.post(f"{self.base_url}/chat/completions", json=body)
            except httpx.TransportError:
                if attempt == 5:
                    raise
                time.sleep(2 ** attempt)
                continue
            if r.status_code == 400 and "response_format" in body:
                # Some providers reject parts of a schema. Ask for the same JSON in words instead.
                body.pop("response_format")
                rule = f"Reply with one JSON object only, matching this schema:\n{json.dumps(schema)}"
                body["messages"] = [*messages[:-1], {**messages[-1], "content": f"{messages[-1]['content']}\n\n{rule}"}]
                continue
            if r.status_code not in (429, 500, 502, 503):
                break
            time.sleep(min(90.0, float(r.headers.get("retry-after") or 2 ** attempt)))
        if r.status_code >= 400:
            raise RuntimeError(f"model endpoint returned {r.status_code}: {r.text[:300]}")
        data = r.json()
        u = data.get("usage", {})
        self.usage.calls += 1
        self.usage.prompt_tokens += u.get("prompt_tokens", 0)
        self.usage.completion_tokens += u.get("completion_tokens", 0)
        self.usage.seconds += time.time() - start
        return data["choices"][0]["message"]

    @classmethod
    def _pace(cls) -> None:
        if settings.llm_requests_per_minute > 0:
            time.sleep(max(0.0, cls._last_call + 60 / settings.llm_requests_per_minute - time.time()))
            LLM._last_call = time.time()

    def json(self, messages: list[dict], schema: dict, max_tokens: int = 250) -> dict:
        text = self.chat(messages, schema=schema, max_tokens=max_tokens).get("content") or "{}"
        try:
            return json.loads(text[text.index("{"): text.rindex("}") + 1])
        except ValueError:
            return {}
