"""Tests for asking Claude which place a misheard name was: the request's shape, its answer and its failures."""

import json
import logging
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from voice_assistant import place_names
from voice_assistant.place_names import Meant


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


def _place(name, town="", county="", what="place"):
    return {"name": name, "town": town, "county": county, "what": what}


def _answer(*places):
    return _response(json.dumps({"places": list(places)}))


def _ask(client, heard=("whit bee",), town="Leeds", country="GB", record=lambda response, model: None):
    return place_names.meant(client, "model-x", list(heard), town, country, record)


def test_the_request_has_the_names_the_town_and_the_country_and_nothing_more():
    recorded = []
    client = FakeClient(_answer(_place(" Whitby ", "", "North Yorkshire"), _place("Asda", what="chain")))
    assert _ask(client, ("whit bee", "az dar"), record=lambda response, model: recorded.append((response, model))) == [
        Meant("Whitby", "", "North Yorkshire", "place"), Meant("Asda", "", "", "chain")]
    assert recorded == [(client.response, "model-x")]
    (request,) = client.calls
    assert request["model"] == "model-x" and request["max_tokens"] == place_names.MAX_TOKENS
    assert request["output_config"] == {"effort": "low", "format": {"type": "json_schema", "schema": place_names.SCHEMA}}
    assert request["messages"] == [{"role": "user", "content": (
        'They are in Leeds.\nTheir country\'s code is GB.\nThe names as they were written down: ["whit bee", "az dar"]')}]


def test_with_no_town_or_country_neither_is_spoken_of():
    client = FakeClient(_answer(_place("Whitby")))
    assert _ask(client, town="", country=None) == [Meant("Whitby", "", "", "place")]
    assert client.calls[0]["messages"][0]["content"] == 'The names as they were written down: ["whit bee"]'


@pytest.mark.parametrize("client", [
    FakeClient(error=anthropic.APITimeoutError(request=httpx.Request("POST", "https://example.com"))),
    FakeClient(error=RuntimeError("whit bee")),
    FakeClient(_response(json.dumps({"places": [_place("Whitby")]}), "max_tokens")),
    FakeClient(_response(json.dumps({"places": [_place("Whitby")]}), "refusal")),
    FakeClient(_response("Whitby")),
    FakeClient(_answer()),
    FakeClient(_answer(_place("Whitby"), _place("York"))),
    FakeClient(_answer({"name": "Whitby"})),
    FakeClient(_answer(None)),
])
def test_a_failure_or_an_answer_of_the_wrong_shape_is_none_and_no_name_is_logged(client, caplog):
    with caplog.at_level(logging.DEBUG):
        assert _ask(client) is None
    assert caplog.records and "whit bee" not in caplog.text and "Whitby" not in caplog.text and "Leeds" not in caplog.text


def test_a_cost_which_cant_be_recorded_doesnt_lose_the_answer():
    def record(response, model):
        raise OSError("full")
    assert _ask(FakeClient(_answer(_place("Whitby"))), record=record) == [Meant("Whitby", "", "", "place")]
