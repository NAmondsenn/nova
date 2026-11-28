"""Tests for the plan write-up request: its shape, its answer and its failures."""

import json
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from voice_assistant import plan_writing

EXCHANGES = [
    {"user": "I want shelves in the garage", "assistant": "How wide is the wall?"},
    {"user": "Three metres", "assistant": "Then three brackets will do."},
]


def _response(text, stop_reason="end_turn"):
    blocks = [SimpleNamespace(type="thinking", thinking="hmm"), SimpleNamespace(type="text", text=text)]
    return SimpleNamespace(content=blocks, stop_reason=stop_reason,
                           usage=SimpleNamespace(input_tokens=1, output_tokens=2))


class FakeClient:
    def __init__(self, response=None, error=None):
        self.calls = []
        self.response = response
        self.error = error
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


GOOD = json.dumps({"title": " Garage shelving ", "body": "\n## Goal\nShelves.\n"})


def test_request_shape():
    client = FakeClient(_response(GOOD))
    plan_writing.write_up(client, "sonnet-x", EXCHANGES, "Old note text", lambda r, m: None)
    kwargs = client.calls[0]
    assert kwargs["model"] == "sonnet-x"
    assert kwargs["output_config"] == {"effort": "medium",
                                       "format": {"type": "json_schema", "schema": plan_writing.SCHEMA}}
    assert "tool_choice" not in kwargs and "temperature" not in kwargs and "thinking" not in kwargs
    assert kwargs["system"] == [{"type": "text", "text": plan_writing.INSTRUCTIONS,
                                 "cache_control": {"type": "ephemeral"}}]
    blocks = kwargs["messages"][0]["content"]
    assert len(kwargs["messages"]) == 1 and kwargs["messages"][0]["role"] == "user"
    assert len(blocks) == 3
    assert blocks[0]["text"] == "He said: I want shelves in the garage\nNova said: How wide is the wall?"
    assert "cache_control" not in blocks[0]
    assert blocks[1]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in blocks[2]
    assert "Old note text" in blocks[2]["text"]
    assert "Write the whole note again." in blocks[2]["text"]


def test_no_previous_note():
    client = FakeClient(_response(GOOD))
    plan_writing.write_up(client, "m", EXCHANGES, None, lambda r, m: None)
    assert "There is no note yet." in client.calls[0]["messages"][0]["content"][-1]["text"]


def test_empty_reply_leaves_out_nova_line():
    client = FakeClient(_response(GOOD))
    plan_writing.write_up(client, "m", [{"user": "Hello", "assistant": ""}], None, lambda r, m: None)
    assert client.calls[0]["messages"][0]["content"][0]["text"] == "He said: Hello"


def test_returns_title_and_body():
    client = FakeClient(_response(GOOD))
    assert plan_writing.write_up(client, "m", EXCHANGES, None, lambda r, m: None) == (
        "Garage shelving", "## Goal\nShelves.")


@pytest.mark.parametrize("response", [
    _response(GOOD, "refusal"),
    _response(GOOD, "max_tokens"),
    _response("not json"),
    _response(json.dumps(["a"])),
    _response(json.dumps({"title": "T"})),
    _response(json.dumps({"title": "  ", "body": "x"})),
    _response(json.dumps({"title": "T", "body": " "})),
])
def test_none_on_refusal_max_tokens_bad_json_empty(response):
    client = FakeClient(response)
    assert plan_writing.write_up(client, "m", EXCHANGES, None, lambda r, m: None) is None


def test_none_on_api_error():
    error = anthropic.APIConnectionError(request=httpx.Request("POST", "https://example.invalid"))
    client = FakeClient(error=error)
    assert plan_writing.write_up(client, "m", EXCHANGES, None, lambda r, m: None) is None


def test_usage_recorded():
    response = _response(GOOD)
    seen = []
    plan_writing.write_up(FakeClient(response), "sonnet-x", EXCHANGES, None, lambda r, m: seen.append((r, m)))
    assert seen == [(response, "sonnet-x")]


def test_none_on_generic_error():
    client = FakeClient(error=RuntimeError("boom"))
    assert plan_writing.write_up(client, "m", EXCHANGES, None, lambda r, m: None) is None


def test_record_failure_still_returns_note():
    def record(response, model):
        raise RuntimeError("log broke")
    assert plan_writing.write_up(FakeClient(_response(GOOD)), "m", EXCHANGES, None, record) == (
        "Garage shelving", "## Goal\nShelves.")
