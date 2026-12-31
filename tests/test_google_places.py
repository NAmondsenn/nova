"""Tests for Google's place search: what is sent, how its answer is read, and that a failure says nothing secret."""

import pytest
import requests

from voice_assistant import google_places
from voice_assistant.google_places import Found

# In the North Sea.
NEAR = (55.5, 3.25)


class FakeResponse:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("refused", response=self)

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


@pytest.fixture
def google(monkeypatch):
    """Google's answer, and what was posted to it."""
    posted = []

    def post(url, **kwargs):
        posted.append((url, kwargs))
        return post.answer

    monkeypatch.setattr(google_places.requests, "post", post)
    post.posted = posted
    return post


def _place(name="Kirkstall Abbey", address="Abbey Rd, Leeds, UK", latitude=55.6, longitude=3.3, **more):
    return {**more, "id": "x", "displayName": {"text": name, "languageCode": "en"}, "formattedAddress": address,
            "location": {"latitude": latitude, "longitude": longitude}}


def test_a_search_sends_the_words_the_place_round_which_and_asks_for_four_fields(google):
    google.answer = FakeResponse({"places": [_place(), _place("Another")]})
    assert google_places.search("made-up-key", "Kirkstall Abbey, Leeds", NEAR, 50000, 2, "GB") == [
        Found("Kirkstall Abbey", "Abbey Rd, Leeds, UK", 55.6, 3.3), Found("Another", "Abbey Rd, Leeds, UK", 55.6, 3.3)]
    ((url, sent),) = google.posted
    assert url == "https://places.googleapis.com/v1/places:searchText" and sent["timeout"] == google_places.TIMEOUT
    assert sent["headers"] == {"X-Goog-Api-Key": "made-up-key", "X-Goog-FieldMask": (
        "places.id,places.displayName,places.location,places.formattedAddress,places.types")}
    assert sent["json"] == {"textQuery": "Kirkstall Abbey, Leeds", "pageSize": 2, "languageCode": "en", "regionCode": "GB",
                            "locationBias": {"circle": {"center": {"latitude": 55.5, "longitude": 3.25}, "radius": 50000}}}


def test_the_closest_are_asked_for_by_how_far_they_are(google):
    google.answer = FakeResponse({})
    google_places.search("made-up-key", "Asda", NEAR, 5000, 20, "GB", closest=True)
    assert google.posted[0][1]["json"]["rankPreference"] == google_places.CLOSEST_RANK == "DISTANCE"
    # Which is from somewhere, so with nowhere to look round it is as ever.
    google_places.search("made-up-key", "Asda, York", None, 5000, 20, "GB", closest=True)
    assert "rankPreference" not in google.posted[1][1]["json"]


def test_a_place_says_whether_it_is_a_town(google):
    google.answer = FakeResponse({"places": [
        _place(types=["locality", "political"]), _place(types=["postal_town"]), _place(types=["park", 5]), _place(types="locality"), _place()]})
    found = google_places.search("made-up-key", "Leeds", NEAR, 5000, 5, "GB")
    assert [each.is_town for each in found] == [True, True, False, False, False]
    assert found[2].types == ("park",) and found[0].spot == (55.6, 3.3)


def test_with_nowhere_to_search_round_and_no_country_neither_is_sent(google):
    google.answer = FakeResponse({})
    assert google_places.search("made-up-key", "Leeds", None, 50000, 1, None) == []
    assert google.posted[0][1]["json"] == {"textQuery": "Leeds", "pageSize": 1, "languageCode": "en"}


def test_a_place_with_no_name_or_point_is_passed_over(google):
    google.answer = FakeResponse({"places": [{"id": "x"}, _place(latitude=None), _place(latitude=float("nan")), _place("  "),
                                             _place(address=None)]})
    assert google_places.search("made-up-key", "Leeds", NEAR, 5000, 20, "GB") == [Found("Kirkstall Abbey", "", 55.6, 3.3)]


@pytest.mark.parametrize("answer, error", [
    (FakeResponse({"error": {}}, 403), requests.HTTPError), (FakeResponse(ValueError("not JSON")), ValueError),
    (FakeResponse([]), ValueError), (FakeResponse({"places": "none"}), ValueError)])
def test_a_refusal_or_an_odd_answer_is_raised_without_the_key_or_the_place(google, answer, error):
    google.answer = answer
    with pytest.raises(error) as caught:
        google_places.search("made-up-key", "Leeds", NEAR, 5000, 20, "GB")
    assert "made-up-key" not in str(caught.value) and "55.5" not in str(caught.value) and "Leeds" not in str(caught.value)


# A place's phone number, which is only asked for to call it. The numbers are Ofcom's for drama.

def test_a_phone_number_is_asked_for_by_itself_and_never_in_a_search(monkeypatch):
    asked = []
    monkeypatch.setattr(google_places.requests, "get", lambda url, **sent: asked.append((url, sent)) or FakeResponse(
        {"internationalPhoneNumber": "+44 191 498 0123"}))
    assert google_places.phone_number("made-up-key", "ChIJ-example_centre") == "+44 191 498 0123"
    assert asked == [("https://places.googleapis.com/v1/places/ChIJ-example_centre", {
        "headers": {"X-Goog-Api-Key": "made-up-key", "X-Goog-FieldMask": "internationalPhoneNumber"},
        "timeout": google_places.TIMEOUT})]
    assert "hone" not in google_places.FIELDS


@pytest.mark.parametrize("body", [{}, {"internationalPhoneNumber": " "}, {"internationalPhoneNumber": 5}])
def test_a_place_may_have_no_number(monkeypatch, body):
    monkeypatch.setattr(google_places.requests, "get", lambda url, **sent: FakeResponse(body))
    assert google_places.phone_number("made-up-key", "ChIJ-example_centre") is None


@pytest.mark.parametrize("answer, error", [(FakeResponse({}, 403), requests.HTTPError), (FakeResponse([]), ValueError)])
def test_a_number_which_couldnt_be_asked_for_says_nothing_secret(monkeypatch, answer, error):
    monkeypatch.setattr(google_places.requests, "get", lambda url, **sent: answer)
    with pytest.raises(error) as raised:
        google_places.phone_number("made-up-key", "ChIJ-example_centre")
    assert "made-up-key" not in str(raised.value) and "ChIJ" not in str(raised.value)


def test_what_google_knows_a_place_by_goes_with_it_if_it_can_be_asked_by(google):
    ids = ["ChIJ-example_centre", "../places:searchText", "x", 5, None]
    google.answer = FakeResponse({"places": [{**_place(), "id": id} for id in ids]})
    assert [each.id for each in google_places.search("made-up-key", "Leeds", NEAR, 5000, 5, "GB")] == ["ChIJ-example_centre", "", "", "", ""]
