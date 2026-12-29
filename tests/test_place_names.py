"""Tests for asking Claude which place a misheard name was: the request's shape, its answer and its failures."""

import json
import logging
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from voice_assistant import place_names


def _response(text, stop_reason="end_turn"):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason=stop_reason)


class FakeClient:
    def __init__(self, response=None, error=None):
        self.calls, self.response, self.error = [], response, error
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


def _ask(client, heard=("lesster",), country="GB", record=lambda response, model: None):
    return place_names.meant(client, "model-x", list(heard), country, record)


def test_the_request_has_the_names_and_the_country_and_nothing_more():
    recorded = []
    client = FakeClient(_response(json.dumps({"places": ["Slough", " Leicester "]})))
    assert _ask(client, ("slow", "lesster"), record=lambda response, model: recorded.append((response, model))) == [
        "Slough", "Leicester"]
    assert recorded == [(client.response, "model-x")]
    (request,) = client.calls
    assert request["model"] == "model-x" and request["max_tokens"] == place_names.MAX_TOKENS
    assert request["output_config"] == {"effort": "low", "format": {"type": "json_schema", "schema": place_names.SCHEMA}}
    assert request["messages"] == [{"role": "user", "content": (
        'The home is in the country with the code GB.\nThe names as they were written down: ["slow", "lesster"]')}]


def test_with_no_country_none_is_spoken_of():
    client = FakeClient(_response(json.dumps({"places": [""]})))
    assert _ask(client, country=None) == [""]
    assert client.calls[0]["messages"][0]["content"] == 'The names as they were written down: ["lesster"]'


@pytest.mark.parametrize("client", [
    FakeClient(error=anthropic.APITimeoutError(request=httpx.Request("POST", "https://example.com"))),
    FakeClient(error=RuntimeError("lesster")),
    FakeClient(_response(json.dumps({"places": ["Leicester"]}), "max_tokens")),
    FakeClient(_response(json.dumps({"places": ["Leicester"]}), "refusal")),
    FakeClient(_response("Leicester")),
    FakeClient(_response(json.dumps({"places": []}))),
    FakeClient(_response(json.dumps({"places": ["Leicester", "Slough"]}))),
    FakeClient(_response(json.dumps({"places": [None]}))),
])
def test_a_failure_or_an_answer_of_the_wrong_shape_is_none_and_no_name_is_logged(client, caplog):
    with caplog.at_level(logging.DEBUG):
        assert _ask(client) is None
    assert caplog.records and "lesster" not in caplog.text and "Leicester" not in caplog.text


def test_a_cost_which_cant_be_recorded_doesnt_lose_the_answer():
    def record(response, model):
        raise OSError("full")
    assert _ask(FakeClient(_response(json.dumps({"places": ["Leicester"]}))), record=record) == ["Leicester"]
