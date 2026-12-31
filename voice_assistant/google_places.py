"""
Google Places Module.

Google's own search for a place by its name, which gives the point it is at: Google Maps' journeys, through Home
Assistant, take words too, but find some place for nearly any, and can't tell which of a shop's branches is the closest.
It only asks and reads the answer: when to, how often in a month, and what is done with a place are for journeys.py.

It needs a key of its own, GOOGLE_PLACES_KEY. Neither the key, the words, where the search is round nor what is found
is ever logged, nor put in an error's text. Nor is a phone number, which is asked for by itself, for one place at a time.
"""

import math
import re
from typing import Dict, List, NamedTuple, Optional, Tuple

import requests

URL = "https://places.googleapis.com/v1/places:searchText"
# What is asked for of each place. Google charges by what is asked, so nothing more is.
FIELDS = "places.id,places.displayName,places.location,places.formattedAddress,places.types"
# One place, by what Google knows it by, and the one thing asked of it: its phone number, with the country's code. That
# puts a request in a dearer price of Google's, so it is never in FIELDS. And what Google knows a place by, for the address.
PLACE_URL = "https://places.googleapis.com/v1/places/"
NUMBER_FIELD = "internationalPhoneNumber"
PLACE_ID = re.compile(r"[A-Za-z0-9_-]{10,300}")
# Seconds to connect and to answer in, as the user is waiting for how long the journey takes.
TIMEOUT = (2, 3)
# The widest circle Google searches round, in metres.
WIDEST = 50000
# How Google orders the closest of a chain or a kind, by how far off each is. Else it is by how well they fit the words.
CLOSEST_RANK = "DISTANCE"


class Found(NamedTuple):
    """
    A place which was found: its proper name, its address, or "" for none, where it is, Google's types of it, and what
    Google knows it by, or "".
    """
    name: str
    address: str
    latitude: float
    longitude: float
    types: Tuple[str, ...] = ()
    id: str = ""

    @property
    def spot(self) -> Tuple[float, float]:
        return self.latitude, self.longitude

    @property
    def is_town(self) -> bool:
        """Whether it is a town, a city or a village itself."""
        return "locality" in self.types or "postal_town" in self.types


def search(key: str, text: str, near: Optional[Tuple[float, float]], radius: int, count: int,
           country: Optional[str], closest: bool = False) -> List[Found]:
    """
    Searches for places by their name.

    Args:
        key: The Google Places key.
        text: What to look for, e.g. "Kirkstall Abbey, Leeds" or "Asda".
        near: The latitude and longitude to look round first, or None. Google goes by a town in the text instead.
        radius: How far round that, in metres, at most WIDEST. Places outside it may be found as well.
        count: The most places to give, up to 20.
        country: The code of the country the home is in, or None.
        closest: Whether it is the closest which are wanted, and not the likeliest.

    Returns:
        The places, the likeliest or the closest first. Any with no name or no point is left out.

    Raises:
        requests.RequestException: If Google couldn't be asked, or refused.
        ValueError: If its answer can't be read.
    """
    asked: Dict = {"textQuery": text, "pageSize": count, "languageCode": "en"}
    if country:
        asked["regionCode"] = country
    if near is not None:
        asked["locationBias"] = {"circle": {"center": {"latitude": near[0], "longitude": near[1]},
                                            "radius": min(radius, WIDEST)}}
        if closest:
            asked["rankPreference"] = CLOSEST_RANK
    response = requests.post(URL, json=asked, headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": FIELDS}, timeout=TIMEOUT)
    response.raise_for_status()
    answer = response.json()
    places = answer.get("places", []) if isinstance(answer, dict) else None
    if not isinstance(places, list):
        raise ValueError("Google's answer isn't a list of places")
    return [found for found in map(_found, places) if found is not None]


def phone_number(key: str, place: str) -> Optional[str]:
    """
    Asks for a place's phone number, for a call the user has asked for.

    Args:
        key: The Google Places key.
        place: What Google knows it by - a Found's id.

    Returns:
        It as Google writes it from abroad, "+44 191 498 0123", as a number in national writing could be any country's - or
        None if Google has none.

    Raises:
        requests.RequestException: If Google couldn't be asked, or refused.
        ValueError: If its answer can't be read.
    """
    response = requests.get(PLACE_URL + place, headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": NUMBER_FIELD}, timeout=TIMEOUT)
    response.raise_for_status()
    answer = response.json()
    if not isinstance(answer, dict):
        raise ValueError("Google's answer isn't a place")
    number = answer.get(NUMBER_FIELD)
    return number if isinstance(number, str) and number.strip() else None


def _found(place) -> Optional[Found]:
    """One place of Google's answer, or None if it has no name or no point."""
    try:
        name = " ".join(place["displayName"]["text"].split())
        spot = place["location"]["latitude"], place["location"]["longitude"]
    except (KeyError, TypeError, AttributeError):
        return None
    if not name or not all(type(each) in (int, float) and math.isfinite(each) for each in spot):
        return None
    address, types, id = place.get("formattedAddress"), place.get("types"), place.get("id")
    return Found(name, address if isinstance(address, str) else "", *spot,
                 tuple(each for each in types if isinstance(each, str)) if isinstance(types, list) else (),
                 id if isinstance(id, str) and PLACE_ID.fullmatch(id) else "")
