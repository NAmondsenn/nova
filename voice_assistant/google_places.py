"""
Google Places Module.

Google's own search for a place by its name, which gives the point it is at: Google Maps' journeys, through Home
Assistant, take words too, but find some place for nearly any, and can't tell which of a shop's branches is the closest.
It only asks and reads the answer: when to, how often in a month, and what is done with a place are for journeys.py.

It needs a key of its own, GOOGLE_PLACES_KEY. Neither the key, the words, where the search is round nor what is found
is ever logged, nor put in an error's text.
"""

import math
from typing import Dict, List, NamedTuple, Optional, Tuple

import requests

URL = "https://places.googleapis.com/v1/places:searchText"
# What is asked for of each place. Google charges by what is asked, so nothing more is.
FIELDS = "places.id,places.displayName,places.location,places.formattedAddress,places.types"
# Seconds to connect and to answer in, as the user is waiting for how long the journey takes.
TIMEOUT = (2, 3)
# The widest circle Google searches round, in metres.
WIDEST = 50000
# How Google is to order the closest of a chain or a kind: by how far off each is. By None it gives the 20 which fit the
# word best, and the closest may not be among them.
CLOSEST_RANK: Optional[str] = "DISTANCE"


class Found(NamedTuple):
    """A place which was found: its proper name, its address, or "" for none, where it is, and Google's types of it."""
    name: str
    address: str
    latitude: float
    longitude: float
    types: Tuple[str, ...] = ()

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
        if closest and CLOSEST_RANK:
            asked["rankPreference"] = CLOSEST_RANK
    response = requests.post(URL, json=asked, headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": FIELDS}, timeout=TIMEOUT)
    response.raise_for_status()
    answer = response.json()
    places = answer.get("places", []) if isinstance(answer, dict) else None
    if not isinstance(places, list):
        raise ValueError("Google's answer isn't a list of places")
    return [found for found in map(_found, places) if found is not None]


def _found(place) -> Optional[Found]:
    """One place of Google's answer, or None if it has no name or no point."""
    try:
        name = " ".join(place["displayName"]["text"].split())
        spot = place["location"]["latitude"], place["location"]["longitude"]
    except (KeyError, TypeError, AttributeError):
        return None
    if not name or not all(type(each) in (int, float) and math.isfinite(each) for each in spot):
        return None
    address, types = place.get("formattedAddress"), place.get("types")
    return Found(name, address if isinstance(address, str) else "", *spot,
                 tuple(each for each in types if isinstance(each, str)) if isinstance(types, list) else ())
