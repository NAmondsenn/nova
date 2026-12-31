"""Tests for asking Claude which place a misheard name was: the request's shape, its answer and its failures."""

import json
import logging
import threading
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
    return place_names.ask(client, "model-x", list(heard), town, country, record, careful=True)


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


def test_the_quick_request_is_the_same_without_thinking():
    client = FakeClient(_answer(_place("Whitby")))
    for careful in (True, False):
        place_names.ask(client, "model-x", ["whit bee"], "Leeds", "GB", lambda response, model: None, careful=careful)
    slow, quick = client.calls
    assert quick.pop("thinking") == {"type": "disabled"} and "thinking" not in slow
    assert slow["output_config"].pop("effort") == "low" and quick == slow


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


# Both at once.

CAREFUL, QUICK = Meant("Whitby", "", "North Yorkshire", "place"), Meant("Whit Street", "Leeds", "", "place", quick=True)


class Two:
    """Claude asked both ways, each answered once its event is set: with its place, or not at all if that is None."""

    def __init__(self, careful=CAREFUL, quick=QUICK):
        self.places = {"careful": careful, "quick": quick}
        self.may = {"careful": threading.Event(), "quick": threading.Event()}
        self.messages = SimpleNamespace(create=self._create)
        self.recorded, self.remembered, self.learnt = [], [], threading.Event()
        # What the key may not use, by the model, and the error for it.
        self.refused = {}

    def _create(self, **kwargs):
        which = "quick" if "thinking" in kwargs else "careful"
        if kwargs["model"] in self.refused:
            raise self.refused[kwargs["model"]]
        assert self.may[which].wait(5)
        if self.places[which] is None:
            raise RuntimeError("no")
        return _answer(_place(*self.places[which][:4]))

    def meant(self, *ready):
        """Asks, with those already there which are named."""
        for which in ready:
            self.may[which].set()
        return place_names.meant(self, "usual", "careful-one", ["whit bee"], "Leeds", "GB",
                                 lambda response, model: self.recorded.append(model), self._remember)

    def _remember(self, places):
        self.remembered.append(places)
        self.learnt.set()


@pytest.fixture
def clock(monkeypatch):
    """Sets how long the careful answer is waited for, and any at all, in seconds."""
    def waits(careful, most=5):
        monkeypatch.setattr(place_names, "CAREFUL_WAIT", careful)
        monkeypatch.setattr(place_names, "MOST_WAIT", most)
    return waits


def test_the_careful_answer_is_waited_for_with_the_quick_one_there(clock):
    clock(5)
    claude = Two()
    # The quick one is recorded first, and only then does the careful one come.
    waiting = threading.Thread(target=lambda: _until(lambda: claude.recorded) and claude.may["careful"].set())
    waiting.start()
    assert claude.meant("quick") == [CAREFUL]
    waiting.join()
    # Each is asked of its own model, and its cost put down to that.
    assert claude.remembered == [[CAREFUL]] and claude.recorded == ["usual", "careful-one"]


@pytest.mark.parametrize("error, status", [(anthropic.NotFoundError, 404), (anthropic.PermissionDeniedError, 403)])
def test_a_model_the_key_may_not_use_leaves_the_careful_question_to_the_usual_one(clock, error, status):
    clock(60, 60)
    response = httpx.Response(status, request=httpx.Request("POST", "https://example.com"))
    claude = Two(quick=None)
    claude.refused["careful-one"] = error("no", response=response, body=None)
    assert claude.meant("careful", "quick") == [CAREFUL] and claude.remembered == [[CAREFUL]]
    assert claude.recorded == ["usual"]
    # Where it is that one which is refused, there is no other.
    claude = Two()
    claude.refused = {model: error("no", response=response, body=None) for model in ("usual", "careful-one")}
    assert claude.meant("careful", "quick") is None


def test_a_late_careful_answer_leaves_it_to_the_quick_one_and_is_remembered_when_it_comes(clock):
    clock(0.05)
    claude = Two()
    assert claude.meant("quick") == [QUICK]
    # Nothing is learnt from the quick one.
    assert claude.remembered == []
    claude.may["careful"].set()
    assert claude.learnt.wait(5) and claude.remembered == [[CAREFUL]] and claude.recorded == ["usual", "careful-one"]


def test_the_quick_answer_says_what_kind_it_is_too(clock):
    clock(0.05)
    asda = Meant("Asda", "", "", "chain", quick=True)
    claude = Two(quick=asda)
    assert claude.meant("quick") == [asda]
    claude.may["careful"].set()


def test_a_careful_request_which_fails_leaves_it_to_the_quick_one_at_once(clock):
    clock(60, 60)
    claude = Two(careful=None)
    assert claude.meant("careful", "quick") == [QUICK] and claude.remembered == []


def test_with_the_quick_one_failed_the_careful_one_is_waited_for_past_its_time(clock):
    clock(0.05)
    claude = Two(quick=None)
    threading.Timer(0.2, claude.may["careful"].set).start()
    assert claude.meant("quick") == [CAREFUL]


def test_past_the_careful_ones_time_whichever_comes_first_is_used(clock):
    clock(0.05)
    for first, place in (("quick", QUICK), ("careful", CAREFUL)):
        claude = Two()
        threading.Timer(0.2, claude.may[first].set).start()
        assert claude.meant() == [place]
        for event in claude.may.values():
            event.set()


def test_with_both_failed_or_too_slow_there_is_no_answer(clock):
    clock(60, 60)
    assert Two(None, None).meant("careful", "quick") is None
    clock(0.05, 0.1)
    claude = Two()
    assert claude.meant() is None
    for event in claude.may.values():
        event.set()


def _until(done):
    """Waits until something is so, for 5 seconds at most."""
    pause = threading.Event()
    for _ in range(500):
        if done():
            return True
        pause.wait(0.01)
    return False


# What each shop of a chain's is. The names are made up as Google writes such names.

SHOP, PETROL, CORNER = ("supermarket", "store"), ("gas_station", "store"), ("convenience_store", "gas_station")


@pytest.mark.parametrize("chain, name, types, kind, called", [
    # Another business of its name, whatever its types.
    ("Asda", "ASDA Pharmacy", ("pharmacy",), "other", ""), ("Asda", "Asda Living Example", SHOP, "other", ""),
    ("Asda", "Asda Petrol Station", PETROL, "other", ""), ("Asda", "Asda Example Road Petrol Station", PETROL, "other", ""),
    ("Tesco", "Tesco Bank ATM", ("atm",), "other", ""), ("Tesco", "ATM (Tesco)", ("atm",), "other", ""),
    ("Tesco", "Tesco Cash Point", ("atm",), "other", ""), ("Tesco", "Tesco Extra EV Charging", (), "other", ""),
    ("Sainsbury's", "Example Road Sainsbury's (Argos Collection Point)", ("department_store",), "other", ""),
    ("Sainsbury's", "Sainsbury's Bank", ("bank",), "other", ""), ("Sainsbury's", "Sainsbury's Cafe", (), "other", ""),
    ("Tesco", "Tesco Click & Collect", (), "other", ""), ("Boots", "Boots Opticians", (), "other", ""),
    ("Co-op", "Co-op Funeralcare", (), "other", ""), ("Tesco", "Tesco Express ATM", SHOP, "other", ""),
    # A small one, by its name, or by a petrol station it is the shop of.
    ("Asda", "Asda Express Example Road Petrol Station", CORNER, "small", "Express"), ("Tesco", "Tesco Express", SHOP, "small", "Express"),
    ("Tesco", "Tesco Example Road Express", SHOP, "small", "Express"), ("Tesco", "Tesco Metro", SHOP, "small", "Metro"),
    ("Sainsbury's", "Sainsbury's Local", SHOP, "small", "Local"), ("Sainsbury's", "Sainsbury\u2019s Example Road Local", SHOP, "small", "Local"),
    ("Waitrose", "Little Waitrose & Partners", SHOP, "small", "Little"), ("Sainsbury's", "Sainsbury's Central", SHOP, "small", "Central"),
    ("Morrisons", "Morrisons Daily", SHOP, "small", "Daily"), ("Marks & Spencer", "M&S Simply Food", SHOP, "small", "Simply Food"),
    ("Asda", "Asda On the Go", CORNER, "small", "On the Go"), ("Costa", "Costa Express", (), "small", "Express"),
    ("Asda", "Asda Example Road Petrol Station", CORNER, "small", ""), ("Asda", "Asda Example Road", CORNER, "small", ""),
    # Everything else which is its own.
    ("Asda", "Asda Example Superstore", (*SHOP, "gas_station", "pharmacy"), "big", ""), ("Asda", "Asda Example Road Supermarket", SHOP, "big", ""),
    ("Tesco", "Tesco Extra", SHOP, "big", ""), ("Tesco", "Tesco", SHOP, "big", ""), ("Sainsbury's", "Sainsbury's", SHOP, "big", ""),
    ("Marks & Spencer", "M&S Foodhall", SHOP, "big", ""), ("Co-op", "Co-op Food", SHOP, "big", ""), ("Greggs", "Greggs", (), "big", ""),
    ("Boots", "Boots Pharmacy", ("pharmacy",), "big", ""), ("Barclays", "Barclays Bank", ("bank",), "big", ""),
    ("Premier Inn", "Premier Inn Leeds Central", (), "big", ""), ("Shell", "Shell", CORNER, "big", ""), ("Shell", "Shell Petrol Station", PETROL, "big", ""),
    ("Tesco Extra", "Tesco Extra", SHOP, "big", "")])
def test_what_a_shop_of_a_chains_is(chain, name, types, kind, called):
    assert place_names.shop(chain, name, types) == place_names.Shop(kind, called)


@pytest.mark.parametrize("chain, name", [("Aldi", "Geraldine's Cafe"), ("Asda", "Tesco Express"), ("M&S", "Mick & Sons Cafe")])
def test_a_shop_with_nothing_of_the_chains_is_none(chain, name):
    assert place_names.shop(chain, name, SHOP) is None


NAMES = {"express": ("Asda Express Example Road Petrol Station", CORNER), "superstore": ("Asda Example Superstore", (*SHOP, "gas_station")),
         "petrol": ("Asda Petrol Station", PETROL), "pharmacy": ("Asda Pharmacy", ("pharmacy",)), "extra": ("Asda Extra", SHOP),
         "atm": ("ATM (Asda)", ("atm",)), "far express": ("Asda Example Road Express", SHOP), "plain": ("Asda", SHOP)}


@pytest.mark.parametrize("wanted, those", [
    ("Asda Express", {"express", "far express"}), ("asda extra", {"extra"}), ("Asda superstore", {"superstore", "plain", "extra"}),
    ("Asda petrol station", {"petrol", "express"}), ("Asda cash machine", {"atm"}), ("Asda ATM", {"atm"}), ("Asda cash point", {"atm"}),
    ("Asda Pharmacy", {"pharmacy"}), ("big Asda", {"superstore", "plain", "extra"}), ("large Asda", {"superstore", "plain", "extra"}),
    ("small Asda", {"express", "far express"}), ("little Asda", {"express", "far express"})])
def test_a_kind_of_shop_which_is_asked_for_is_that_alone(wanted, those):
    asked = place_names.asked_for(wanted)
    assert asked.chain == "asda"
    assert {key for key, (name, types) in NAMES.items() if place_names.is_asked_for(asked, name, types)} == those


@pytest.mark.parametrize("chain", ["Asda", "Marks & Spencer", "Greggs", "Express", "petrol station", "cash machine", "Premier Inn", ""])
def test_a_chain_alone_asks_for_no_kind(chain):
    assert place_names.asked_for(chain) is None


@pytest.mark.parametrize("words, types", [
    ("petrol station", ("gas_station",)), ("Petrol stations", ("gas_station",)), ("the petrol station", ("gas_station",)),
    ("cash machine", ("atm", "bank")), ("cashpoint", ("atm", "bank")), ("supermarket", ("supermarket",)), ("chemist", ("pharmacy",)),
    ("pharmacy", ("pharmacy",)), ("hospital", ("hospital",)), ("train station", ("train_station",)), ("station", ("train_station",)),
    ("bus stop", ("bus_stop", "bus_station")), ("bus station", ("bus_station",)), ("post office", ("post_office",)),
    ("pub", ("pub", "bar")), ("public toilet", ("public_bathroom",)), ("toilets", ("public_bathroom",)), ("gym", ("gym", "fitness_center")),
    ("park", ("park",)), ("free car park", ("parking", "parking_lot", "parking_garage")), ("caf\u00e9", ("cafe", "coffee_shop")),
    ("electric car charger", ("electric_vehicle_charging_station",)),
    *((words, ("doctor", "medical_clinic", "medical_center")) for words in (
        "the doctors", "the doctor's", "GP", "doctor's surgery", "the surgery", "medical centre", "GP surgery")),
    # What only ends in one of them is something else, or a kind Google may have no type for.
    ("theme park", ()), ("police station", ()), ("launderette", ()), ("Asda petrol station", ()), ("", ())])
def test_the_types_google_has_for_a_kind(words, types):
    assert place_names.kind_types(words) == types


@pytest.mark.parametrize("name, town, type_", [
    ("the station", "", "train_station"), ("Leeds railway station", "Leeds", "train_station"), ("Leeds Station", "", ""),
    ("the bus station", "", "bus_station"), ("Leeds Bus Station", "Leeds", "bus_station"), ("Leeds Police Station", "Leeds", "")])
def test_which_station_a_name_says_and_nothing_else(name, town, type_):
    assert place_names.station_type(name, town) == type_
