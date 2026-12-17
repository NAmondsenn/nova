"""
Music Device Module.

What the user has listened to, as a device of its own in Home Assistant: the brain's, like
the usage device, since the brain is the one machine which reads SoulSync's stats. It is
announced the same way - MQTT discovery, through the broker the Mosquitto add-on runs - and
is a NovaDevice in all but what it shows, so it connects, reconnects, says it's offline when
Nova stops and sends only what's changed in just the same way.

It has five sensors, all read from the listening snapshot (see listening.py): the plays
in each of SoulSync's four windows, with the top lists, the clock and the rest of that window
as attributes, and the library, with its health and size. And twenty images, the pictures
of each window's five top artists, which the Music view shows. Home Assistant can only read
them - there's nothing to press or set on those, so without a search it listens for nothing
but its own restart, after which the announcement is sent again.

Only the snapshot is read, never SoulSync: the state is looked at every second, and the
snapshot is the stats as they were at the last refresh, which is what Nova says too, so
what's shown and what's said can't disagree.

Given a Board (see music_search.py), it also has Home Assistant's one shared music search: a
box to type into, a status, eight results each with a title, a cover and a Get button, and
More and Clear. Those can be pressed, so it listens for them too - but only for them, and
only for ones sent just now, as a kept command would act again on every reconnect.
"""

import json
import logging
import threading
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from voice_assistant.ha_device import ASK_PLACEHOLDER, HA_STATUS, OFFLINE, ONLINE, QOS, UNKNOWN, NovaDevice
from voice_assistant.listening import Listening
from voice_assistant.logging_setup import TRANSCRIPT
from voice_assistant.music_search import Board, Row
from voice_assistant.soulsync import as_shown

# Logger setup
logger = logging.getLogger(__name__)

# The device's name, and so the start of each entity id in Home Assistant.
NAME = "Nova music"

# SoulSync's windows, each with its key in the snapshot, what it's called in a sensor's name and
# the word in its entity id. The entity ids are set here rather than left for Home Assistant to
# work out from the names: renaming one later would otherwise change it and leave its history
# behind, and the Music view is built on these.
WINDOWS = (("7d", "7 days", "7_days"), ("30d", "30 days", "30_days"),
           ("12m", "12 months", "12_months"), ("all", "all time", "all_time"))

# How many artists have a picture in each window, and how long the top lists and the genres are.
PICTURES_OF = 5
TOP_OF = 10
GENRES_OF = 5

# How many results the search shows at a time - the board's own page, so a slot is a row.
SLOTS = 8

# The longest search the box takes, as Home Assistant's own limit on it is.
QUERY_MOST = 100

# What the box shows for its placeholder: empty. An empty retained payload would make the broker forget the
# box's state, leaving it "unknown" after a Home Assistant restart (decision 0027), so the empty box is sent as
# ASK_PLACEHOLDER and turned back into nothing here.
BOX_VALUE_TEMPLATE = "{{ '' if value == '" + ASK_PLACEHOLDER + "' else value }}"

# The longest a sensor's state can be in Home Assistant.
STATE_MOST = 255

# What an image's content type is until its picture says otherwise - what SoulSync's covers are.
DEFAULT_TYPE = "image/jpeg"

# Home Assistant's recorder drops a sensor's attributes over 16 KB, so they're kept under that,
# with some to spare. Only the timeline is long enough to need it.
ATTRIBUTES_LIMIT = 15 * 1024

# The five figures of a window's overview, by their name here and the key SoulSync gives each.
# The minutes are worked out from the time, not given.
FIGURES = (("plays", "total_plays"), ("minutes", "total_time_ms"), ("artists", "unique_artists"),
           ("albums", "unique_albums"), ("tracks", "unique_tracks"))


def _figures(overview) -> Dict[str, Optional[int]]:
    """The five figures of an overview, None for one it hasn't got."""
    overview = overview if isinstance(overview, dict) else {}
    figures = {name: overview.get(key) for name, key in FIGURES}
    if figures["minutes"] is not None:
        figures["minutes"] = round(figures["minutes"] / 60000)
    return figures


def _change(now: Dict, before: Dict) -> Dict[str, Optional[float]]:
    """Each figure's change since the window before, in percent - None where there's nothing to compare."""
    change = {}
    for name in now:
        current, previous = now[name], before.get(name)
        change[name] = None if current is None or not previous else round((current - previous) / previous * 100, 1)
    return change


def _top(entries) -> List[Dict]:
    """The first TOP_OF of a list of SoulSync's, with only what's shown: name, artist if it has one, plays."""
    top = []
    for entry in (entries or [])[:TOP_OF]:
        item = {"name": entry.get("name")}
        if entry.get("artist"):
            item["artist"] = entry["artist"]
        item["plays"] = entry.get("play_count")
        top.append(item)
    return top


def _fit(attributes: Dict) -> Tuple[Dict, int]:
    """
    The attributes, with the timeline cut from its oldest end until they're small enough to keep.

    Returns:
        The attributes, and their size in bytes - still over ATTRIBUTES_LIMIT if they're too big
        with no timeline at all, which is left as it is.
    """
    timeline = attributes.get("timeline") or []
    size = len(json.dumps(attributes).encode())
    while timeline and size > ATTRIBUTES_LIMIT:
        # Rounded up, so a timeline of one is emptied rather than left as it was.
        timeline = timeline[(len(timeline) + 1) // 2:]
        attributes = {**attributes, "timeline": timeline}
        size = len(json.dumps(attributes).encode())
    return attributes, size


class MusicDevice(NovaDevice):
    """The brain's device in Home Assistant, showing what the user has listened to."""

    def __init__(self, host: str, port: int, username: str, password: str, listening: Listening,
                 client_factory=None, hostname: Optional[str] = None, board: Optional[Board] = None):
        """
        Args:
            host: Home Assistant's broker - its own address on the home network.
            port: The broker's port, MQTT's usual 1883.
            username: Nova's Home Assistant user, or nothing for a broker which lets
                anyone in.
            password: MQTT_PASSWORD.
            listening: The listening stats, whose snapshot the sensors and images show.
            client_factory: Makes the MQTT client from its client id - only replaced by
                the tests.
            hostname: The machine whose name goes in the id, if it isn't this one.
            board: The search Home Assistant shows and presses, or None for a device of the stats alone.
                Its on_change is the brain's to wire to publish_state.
        """
        # No controls: nothing about how Nova is, and nothing Home Assistant can do.
        super().__init__(host, port, username, password, None, name=NAME, client_factory=client_factory,
                         hostname=hostname)
        self.listening = listening
        base = f"nova/{self.node_id}"
        self._sensors = {f"plays_{window}": (f"Plays {words}", f"sensor.nova_music_plays_{slug}", "mdi:music-note")
                         for window, words, slug in WINDOWS}
        self._sensors["library"] = ("Library", "sensor.nova_music_library", "mdi:music-box-multiple")
        self._images = {f"artist_{window}_{n}": (f"Top artist {n}, {words}", f"image.nova_music_artist_{slug}_{n}")
                        for window, words, slug in WINDOWS for n in range(1, PICTURES_OF + 1)}
        self._topics = {control: f"{base}/{control}" for control in [*self._sensors, *self._images]}
        # Each image's content type as the latest picture of it says, which is what's announced.
        self._types = {control: DEFAULT_TYPE for control in self._images}
        self._announced_types = dict(self._types)
        # The windows whose attributes are too big even without a timeline, so each is logged once.
        self._oversize = set()
        self.board = board
        if board is not None:
            self._search_topics()

    @classmethod
    def from_config(cls, config, password: Optional[str], listening: Listening,
                    board: Optional[Board] = None) -> Optional["MusicDevice"]:
        """
        The device mqtt.host in config.yaml sets up, or None if it doesn't name a broker.

        Args:
            config: Configs loaded from config.yaml.
            password: MQTT_PASSWORD.
            listening: The listening stats, whose snapshot the sensors and images show.
            board: The search to show, if there is one.
        """
        settings = config.section("mqtt")
        host = (settings.get("host") or "").strip()
        if not host:
            return None
        if not password:
            logger.warning("mqtt.host is set but MQTT_PASSWORD isn't, in ~/.config/nova/.env, "
                           "so Home Assistant's broker will most likely turn Nova's music away")
        return cls(host, int(settings.get("port") or 1883), (settings.get("username") or "").strip(),
                   password or "", listening, board=board)

    def _search_topics(self):
        """Makes the search's topics, and what each slot's cover is - only for a device which has a board."""
        base = f"nova/{self.node_id}"
        self._search = f"{base}/search"
        self._search_set = f"{base}/search/set"
        self._search_status = f"{base}/search_status"
        self._more, self._clear = f"{base}/search/more", f"{base}/search/clear"
        self._slot = {n: f"{base}/result_{n}" for n in range(1, SLOTS + 1)}
        self._slot_available = {n: f"{base}/result_{n}/available" for n in range(1, SLOTS + 1)}
        self._slot_image = {n: f"{base}/result_{n}/image" for n in range(1, SLOTS + 1)}
        self._slot_get = {n: f"{base}/result_{n}/get" for n in range(1, SLOTS + 1)}
        for n in range(1, SLOTS + 1):
            self._types[f"result_{n}_image"] = DEFAULT_TYPE
        self._announced_types = dict(self._types)
        # Each slot's cover, the track id it's for and whether it's been asked for: a row's cover is
        # fetched once, when the row first shows in the slot, and never from the state call.
        self._cover_lock = threading.Lock()
        self._cover_for: Dict[int, Optional[str]] = {}
        self._slot_covers: Dict[int, bytes] = {}

    def discovery(self) -> Dict:
        """
        The announcement which makes the music device in Home Assistant, with its sensors and images.

        Returns:
            Home Assistant's device-based discovery message, with each by its id.
        """
        controls = {}
        for control, (name, entity_id, icon) in self._sensors.items():
            controls[control] = {"p": "sensor", "name": name, "state_topic": self._topics[control],
                                 "json_attributes_topic": f"{self._topics[control]}/attributes",
                                 "default_entity_id": entity_id, "icon": icon,
                                 "unique_id": f"{self.node_id}_{control}", "qos": QOS}
        for control, (name, entity_id) in self._images.items():
            controls[control] = {"p": "image", "name": name, "image_topic": self._topics[control],
                                 "content_type": self._types[control], "default_entity_id": entity_id,
                                 "unique_id": f"{self.node_id}_{control}", "qos": QOS}
        if self.board is not None:
            controls.update(self._search_discovery())
        self._announced_types = dict(self._types)
        message = {"dev": {"ids": [self.node_id], "name": self.name, "mf": "Nova", "mdl": "Nova brain"},
                   "o": {"name": "Nova"},
                   "cmps": controls}
        if self.board is None:
            message["availability_topic"] = self._availability
        else:
            # A list, as the slots' own are: Home Assistant doesn't take a topic and a list in one entity.
            message["availability"] = [{"topic": self._availability}]
        return message

    def _search_discovery(self) -> Dict[str, Dict]:
        """
        The search's controls: the box, its status, a result's sensor, cover and Get for each slot, More and Clear.
        Entity ids are set here as the stats' are, since the dashboards are built on them.
        """
        controls = {
            "search": {"p": "text", "name": "Find music", "mode": "text", "max": QUERY_MOST,
                       "command_topic": self._search_set, "state_topic": self._search,
                       "value_template": BOX_VALUE_TEMPLATE,
                       "icon": "mdi:text-search", "default_entity_id": "text.nova_music_search",
                       "unique_id": f"{self.node_id}_search", "qos": QOS},
            "search_status": {"p": "sensor", "name": "Search", "state_topic": self._search_status,
                              "icon": "mdi:magnify", "default_entity_id": "sensor.nova_music_search_status",
                              "unique_id": f"{self.node_id}_search_status", "qos": QOS},
            "search_more": {"p": "button", "name": "More", "command_topic": self._more, "icon": "mdi:dots-horizontal",
                            "default_entity_id": "button.nova_music_search_more",
                            "unique_id": f"{self.node_id}_search_more", "qos": QOS},
            "search_clear": {"p": "button", "name": "Clear", "command_topic": self._clear, "icon": "mdi:close",
                             "default_entity_id": "button.nova_music_search_clear",
                             "unique_id": f"{self.node_id}_search_clear", "qos": QOS},
        }
        for n in range(1, SLOTS + 1):
            # A slot is there only while it has a row: its own topic says so, beside the device's, and
            # both must be online - so an empty slot shows as unavailable and its Get can't be pressed.
            own = {"availability": [{"topic": self._availability}, {"topic": self._slot_available[n]}],
                   "availability_mode": "all", "qos": QOS}
            controls[f"result_{n}"] = {"p": "sensor", "name": f"Result {n}", "state_topic": self._slot[n],
                                       "json_attributes_topic": f"{self._slot[n]}/attributes",
                                       "icon": "mdi:music-note", "default_entity_id": f"sensor.nova_music_result_{n}",
                                       "unique_id": f"{self.node_id}_result_{n}", **own}
            controls[f"result_{n}_image"] = {"p": "image", "name": f"Result {n} cover",
                                             "image_topic": self._slot_image[n],
                                             "content_type": self._types[f"result_{n}_image"],
                                             "default_entity_id": f"image.nova_music_result_{n}",
                                             "unique_id": f"{self.node_id}_result_{n}_image", **own}
            controls[f"result_{n}_get"] = {"p": "button", "name": "Get", "command_topic": self._slot_get[n],
                                           "icon": "mdi:download", "default_entity_id": f"button.nova_music_result_{n}_get",
                                           "unique_id": f"{self.node_id}_result_{n}_get", **own}
        return controls

    def _subscriptions(self) -> List[Tuple[str, int]]:
        """Home Assistant saying it's back, so the announcement is sent again - and, with a search, its commands."""
        topics = [HA_STATUS]
        if self.board is not None:
            topics += [self._search_set, self._more, self._clear, *self._slot_get.values()]
        return [(topic, QOS) for topic in topics]

    def _command(self, topic: str, payload: str, retained: bool):
        """
        Checks one of Home Assistant's commands, and queues it to be carried out - the search's, or it being back.

        Args:
            topic: Where it came in.
            payload: What it said, without any zero-width space a box may hold from its flipped state.
            retained: Whether the broker had kept it, rather than it being sent just now.
        """
        if topic == HA_STATUS:
            super()._command(topic, payload, retained)
            return
        # Home Assistant never has the broker keep a command, so one that's kept is left over from
        # something else - and would search, or Get, every time the brain connected.
        if self.board is None or retained:
            return
        if topic == self._search_set:
            # Cut as the box cuts it, whoever sent it.
            query = payload[:QUERY_MOST].strip()
            if query:
                logger.info(f"Home Assistant searched for music: '{query}'", extra=TRANSCRIPT)
                self._queue("Find music", self.board.search, query)
        elif topic == self._more:
            logger.info("More music results, from Home Assistant")
            self._queue("More", self.board.more)
        elif topic == self._clear:
            logger.info("Music search cleared, from Home Assistant")
            self._queue("Clear", self.board.clear)
        else:
            # A button's payload is only Home Assistant's "PRESS", so it isn't looked at: the topic names the slot.
            for n, where in self._slot_get.items():
                if topic == where:
                    logger.info(f"Get on result {n}, from Home Assistant")
                    self._queue("Get", self.board.get_slot, n)
                    break

    def publish_state(self):
        """Sends what's changed, and announces the images again if a picture's type isn't what they were announced with."""
        super().publish_state()
        # A picture's type is only known from the snapshot, which may have come after the announcement.
        if self._connected and self._types != self._announced_types:
            self._announce()

    def _window_state(self, key: str, window: Dict, pictures: List[bytes]) -> Tuple[str, Dict]:
        """
        A plays sensor's state, and its attributes, from one window ("7d", ...) of the snapshot.

        Args:
            key: The window's key, "7d" and so on.
            window: SoulSync's answer for it.
            pictures: Each of its first PICTURES_OF top artists' picture as its image sends it, b"" for none.
        """
        figures = _figures(window.get("overview"))
        previous = window.get("previous")
        change = _change(figures, _figures(previous) if isinstance(previous, dict) else {})
        clock = window.get("clock") or {}
        attributes = {
            "minutes": figures["minutes"], "artists": figures["artists"], "albums": figures["albums"],
            "tracks": figures["tracks"], "change": change,
            "top_artists": _top(window.get("top_artists")), "top_albums": _top(window.get("top_albums")),
            "top_tracks": _top(window.get("top_tracks")), "timeline": window.get("timeline"),
            "clock": {"grid": clock.get("grid"), "peak": clock.get("peak")}, "rhythm": window.get("rhythm"),
            "genres": (window.get("genres") or [])[:GENRES_OF],
        }
        # Home Assistant gives an image an address whether it has a picture or not, so the Music view is
        # told which have one, and shows a plain disc for the rest rather than a broken picture.
        for artist, picture in zip(attributes["top_artists"], pictures):
            artist["picture"] = bool(picture)
        attributes, size = _fit(attributes)
        # Sent as they are even then - the recorder, which would drop them, is told to leave them out -
        # but said once, with only the window and the size: never anything of what he listens to.
        if size <= ATTRIBUTES_LIMIT:
            self._oversize.discard(key)
        elif key not in self._oversize:
            self._oversize.add(key)
            logger.warning(f"The {key} listening stats are {size} bytes in Home Assistant even without "
                           "the timeline, over its 16 KB for attributes")
        plays = figures["plays"]
        return (UNKNOWN if plays is None else str(plays)), attributes

    def _state(self) -> Dict[str, object]:
        """What each state topic, each one's attributes and each image's picture should say now."""
        state = self._search_state() if self.board is not None else {}
        state.update(self._listening_state())
        return state

    def _search_state(self) -> Dict[str, object]:
        """What the search says now: the box, the status and each slot. Sent before the snapshot is read."""
        view = self.board.view()
        state: Dict[str, object] = {
            # The words he typed: Home Assistant has them already, so it only confirms. Never an empty
            # payload, which the broker would take as forgetting it: the placeholder, once cleared.
            self._search: view.query or ASK_PLACEHOLDER,
            self._search_status: view.status[:STATE_MOST] or UNKNOWN,
        }
        for n in range(1, SLOTS + 1):
            row = view.slots[n - 1] if n <= len(view.slots) else None
            picture = self._cover_in(n, row)
            if row is None:
                state[self._slot[n]] = UNKNOWN
                state[f"{self._slot[n]}/attributes"] = "{}"
            else:
                state[self._slot[n]] = row.title[:STATE_MOST]
                # "row_state", not "state": Home Assistant drops a reserved name like "state" from MQTT attributes.
                state[f"{self._slot[n]}/attributes"] = json.dumps({
                    "artists": ", ".join(row.artists), "album": row.album, "label": row.label, "best": row.best,
                    "row_state": row.state, "reason": row.reason, "has_cover": bool(picture)})
            state[self._slot_available[n]] = ONLINE if row is not None else OFFLINE
            # Nothing is an empty payload, so Home Assistant shows none rather than the last row's.
            state[self._slot_image[n]] = picture
        return state

    def _cover_in(self, n: int, row: Optional[Row]) -> bytes:
        """
        The cover held for a slot's row, b"" until it's fetched. A row new to the slot starts its fetch
        on a thread, as this runs every second and a fetch can take seconds.

        Args:
            n: The slot, from 1.
            row: What the slot shows, or None.
        """
        wanted = row.id if row is not None else None
        with self._cover_lock:
            if self._cover_for.get(n) != wanted:
                self._cover_for[n] = wanted
                self._slot_covers.pop(n, None)
                if row is not None and row.cover:
                    threading.Thread(target=self._read_slot_cover, args=(n, row.id), daemon=True,
                                     name="music-cover").start()
            return self._slot_covers.get(n, b"")

    def _read_slot_cover(self, n: int, track_id: str):
        """Fetches a slot's cover, and shows it - unless the slot has another row by then."""
        try:
            picture = self.board.cover_of(track_id)
        except Exception as e:
            logger.warning(f"Couldn't read a song's cover for Home Assistant: {e}")
            return
        if not picture:
            return
        with self._cover_lock:
            if self._cover_for.get(n) != track_id:
                return
            self._slot_covers[n] = picture[0]
            self._types[f"result_{n}_image"] = picture[1] or DEFAULT_TYPE
        # Sent now, and the image announced again if its type isn't what it was announced with.
        self.publish_state()

    def _listening_state(self) -> Dict[str, object]:
        """What the stats' topics say now."""
        # Only read: snapshot() gives the latest one at once, and never asks SoulSync, which this
        # runs too often to do.
        snapshot = self.listening.snapshot()
        if snapshot.at is None:
            # Not read yet, as after every restart: nothing is sent, so the stats and pictures the broker kept
            # stay on the Music view, rather than being blanked until SoulSync answers.
            return {}
        state = {}
        for window, _, _ in WINDOWS:
            data = snapshot.windows.get(window)
            artists = (data or {}).get("top_artists") or []
            sent = []
            for n in range(1, PICTURES_OF + 1):
                control = f"artist_{window}_{n}"
                url = artists[n - 1].get("image_url") if n <= len(artists) else None
                picture = snapshot.pictures.get(url) if url else None
                # Nothing is sent as an empty payload, so Home Assistant shows none rather than a stale one.
                sent.append(picture[0] if picture else b"")
                state[self._topics[control]] = sent[-1]
                if picture:
                    self._types[control] = picture[1] or DEFAULT_TYPE
            value, attributes = self._window_state(window, data, sent) if isinstance(data, dict) else (UNKNOWN, {})
            control = f"plays_{window}"
            state[self._topics[control]] = value
            state[f"{self._topics[control]}/attributes"] = json.dumps(attributes)

        health, disk = snapshot.health or {}, snapshot.disk or {}
        duration = health.get("total_duration_ms")
        has_disk = bool(disk.get("has_data"))
        library = {
            "unplayed_count": health.get("unplayed_count"), "unplayed_percentage": health.get("unplayed_percentage"),
            "hours": None if duration is None else round(duration / 3600000, 1),
            "formats": health.get("format_breakdown"),
            "disk_bytes": disk.get("total_bytes") if has_disk else None,
            "disk_formats": disk.get("by_format") if has_disk else None,
            "refreshed": None if snapshot.at is None else datetime.fromtimestamp(snapshot.at).astimezone().isoformat(),
            # Kept as it's said aloud, for an answer; here it is read.
            "problem": as_shown(snapshot.problem),
        }
        total = health.get("total_tracks")
        state[self._topics["library"]] = UNKNOWN if total is None else str(total)
        state[f"{self._topics['library']}/attributes"] = json.dumps(library)
        return state
