"""Hosted providers differ in small ways. These tests replay the ones that would break a run."""
import json

import httpx
import pytest

from droptrace import llm as mod
from droptrace.agent.tagger import Tagger
from droptrace.config import settings
from droptrace.llm import LLM


def answer(content):
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": content}}], "usage": {"prompt_tokens": 5, "completion_tokens": 2}})


def client(handler, **kw):
    c = LLM(model="m", **kw)
    c._http = httpx.Client(transport=httpx.MockTransport(handler))
    return c


SCHEMA = {"type": "object", "properties": {"area": {"enum": ["price"]}}}
ASK = [{"role": "user", "content": "tag this"}]


def test_falls_back_when_a_provider_rejects_the_schema():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(400, text="schema not supported") if "response_format" in seen[-1] else answer('Sure: {"area": "price"}')

    assert client(handler).json(ASK, SCHEMA) == {"area": "price"}
    assert "JSON object only" in seen[1]["messages"][-1]["content"]


def test_waits_and_retries_when_rate_limited(monkeypatch):
    waits, replies = [], [httpx.Response(429, headers={"retry-after": "7"}), answer("ok")]
    monkeypatch.setattr(mod.time, "sleep", waits.append)
    assert client(lambda _: replies.pop(0)).chat(ASK)["content"] == "ok"
    assert waits == [7.0]


def test_reasoning_models_get_room_to_think(monkeypatch):
    monkeypatch.setattr(settings, "llm_reasoning_effort", "low")
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return answer("ok")

    client(handler).chat(ASK, max_tokens=100)
    assert seen[0]["reasoning_effort"] == "low" and seen[0]["max_tokens"] > 1000


def test_wrong_key_gives_a_clear_error():
    with pytest.raises(RuntimeError, match="401"):
        client(lambda _: httpx.Response(401, text="invalid key")).chat(ASK)


def test_local_address_points_at_the_host_inside_docker(monkeypatch):
    monkeypatch.setattr(settings, "local_host", "host.docker.internal")
    assert LLM(base_url="http://localhost:8080/v1").base_url == "http://host.docker.internal:8080/v1"
    assert LLM(base_url="https://api.example.com/v1").base_url == "https://api.example.com/v1"


def test_unknown_tag_is_treated_as_nothing():
    note = {"team": "a", "title": "b", "body": "c"}
    assert Tagger(client(lambda _: answer('{"area": "banana"}'))).tag(note)["area"] == "nothing"
