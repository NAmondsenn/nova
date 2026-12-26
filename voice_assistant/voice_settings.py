"""
Voice Settings Module.

Changes what the settings page holds by saying so - "change the snooze to 5 minutes",
"turn the chime off" - and tells Claude what each setting is and may be, when asked about
one. See docs/decisions/0056.

Everything is saved by the page's own save, so a value it would refuse is refused here
too. Only a setting there is a word for is changed by voice: a switch, a number, one of
a few choices, a time or a day. An address, a name or a folder has to be typed, so is
only on the page. And what loosens what approval guards always waits for the user's OK,
as anyone in the room can speak - where the page lets it through until a way to approve
is set up.
"""

import logging
import re
from typing import Any, Callable, Dict, Optional, Tuple

from voice_assistant.config import CHOICES, LIMITS, WEEKDAYS, limit_problem
from voice_assistant.settings_page import EDITABLE, HELP, SettingsPage

logger = logging.getLogger(__name__)

# A setting as the page has it: its section, name and label, and when a change to it is used.
Setting = Tuple[str, str, str, str]

# The sections some of whose labels only make sense under their heading on the page - "Weather", "Timer",
# "Longest turn" - and what those are said after.
AREAS = {"article": "Daily article", "computer": "Computers", "conversation": "Conversations", "sounds": "Sounds",
         "wrapped": "Wrapped"}
# Numbers which are part of an address, so are typed as the rest of it is.
PORTS = {("mqtt", "port"), ("display", "port")}
# Bringing in work in progress, which the page only allows at its Tailscale address, so by voice needs the user's OK.
UNFINISHED_WORK = ("updates", "follow", "every_change")

ON, OFF = {"on", "yes", "true"}, {"off", "no", "false"}
# Said around a setting's name without being any of it.
NOT_ITS_NAME = {"a", "my", "setting", "settings", "the", "your"}
SECONDS_IN = {"second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400, "week": 604800}
# With no space before it too: "5mins".
UNIT = re.compile(rf"(?<![a-z])({'|'.join(SECONDS_IN)})s?\b")
# Words in settings' names which most requests may have too, so say nothing of which setting is meant.
SAYS_NOTHING = NOT_ITS_NAME | {"after", "and", "before", "doesn", "enabled", "for", "from", "how", "its", "many", "most",
                               "must", "needs", "nova", "once", "said", "says", "that", "time", "turn", "turns", "what",
                               "when", "which", "with", "you"}

NO_SUCH = "I couldn't find that setting."
CANT_READ = "I can't read my settings right now."
COULDNT_SAVE = "I couldn't save that."
AT_A_RESTART = "It's used once I restart."


class VoiceSettings:
    """The settings page's settings, read and changed by voice."""

    def __init__(self, page: SettingsPage):
        """
        Args:
            page: The settings page, whose settings these are and which saves them.
        """
        self._page = page

    def listed(self) -> str:
        """Every setting for Claude: its key, what it is, what it's set to and what it may be. One which is only on
        the page is named, but what it holds isn't said."""
        saved = self._page.saved_settings()
        if saved is None:
            return CANT_READ
        spoken, typed = [], []
        for section, name, label, _ in EDITABLE:
            if not self._can_be_said(section, name):
                typed.append(label)
                continue
            about = f" ({HELP[(section, name)]})" if (section, name) in HELP else ""
            may_be = self._may_be(section, name)
            spoken.append(f"{section}.{name}: {_called(section, label)}{about}. "
                          f"Now {_said(saved.section(section).get(name))}. {may_be[0].upper()}{may_be[1:]}.")
        return "\n".join(["Your settings, each by its key:", *spoken,
                          f"Only changed on the settings page, never by you: {'; '.join(typed)}."])

    def change(self, setting: Any, value: Any, who: str, approve: Callable[[str, Callable[[], Dict]], Dict]) -> Dict:
        """
        Changes one setting.

        Args:
            setting: Its key, e.g. "timers.snooze_minutes", or words only its name has.
            value: What to, as it was said: "5", "off", "22:00".
            who: Who changed it, for the log.
            approve: Given what a change does and the way to do it, does it once the user has approved it, and gives
                what to say now. Only for one which loosens what approval guards.

        Returns:
            Dict with 'success' and a spoken 'message' - and once changed, 'undo', which puts it back.
        """
        found, meant = self._understood(setting, value)
        if found is None:
            return {"success": False, "message": meant}
        return self._change(found, meant, who, approve)

    def question(self, setting: Any, value: Any) -> Dict:
        """
        What to ask before a change - "Change Minutes a snooze lasts from 10 to 5?" - as 'message', or with no
        'success', why it couldn't be made. Args as change's.
        """
        found, meant = self._understood(setting, value)
        if found is None:
            return {"success": False, "message": meant}
        section, name, label, _ = found
        saved = self._page.saved_settings()
        if saved is None:
            return {"success": False, "message": CANT_READ}
        old = saved.section(section).get(name)
        if meant == old:
            return {"success": False, "message": f"{_called(section, label)} is {_said(old)} already."}
        problem = limit_problem(section, name, meant)
        if problem:
            return {"success": False, "message": f"{_called(section, label)} {problem}."}
        return {"success": True, "message": f"Change {_called(section, label)} from {_said(old)} to {_said(meant)}?"}

    def names(self, setting: Any, said: str) -> bool:
        """Whether what the user said has a word of a setting's name in it - "snoozes" for the snooze - so the change
        is one they asked for."""
        found = self._find(setting)
        if found is None:
            return False
        section, name, label, _ = found
        its_own = _telling(f"{_called(section, label)} {name}")
        return any(_alike(word, own) for word in _telling(said) for own in its_own)

    def _understood(self, setting: Any, value: Any) -> Tuple[Optional[Setting], Any]:
        """The setting meant and the value for it - or None, and what to say of why not."""
        found = self._find(setting)
        if found is None:
            return None, NO_SUCH
        section, name, label, _ = found
        if not self._can_be_said(section, name):
            return None, f"{_called(section, label)} is only changed on the settings page."
        meant = self._meant(section, name, label, value)
        if meant is None:
            return None, f"{_called(section, label)} should be {self._may_be(section, name, to_the_user=True)}."
        return found, meant

    def _change(self, found: Setting, value: Any, who: str, approve: Callable[[str, Callable[[], Dict]], Dict]) -> Dict:
        section, name, label, _ = found
        key, called = f"{section}.{name}", _called(section, label)
        saved = self._page.saved_settings()
        if saved is None:
            return {"success": False, "message": CANT_READ}
        old = saved.section(section).get(name)
        if value == old:
            return {"success": True, "message": f"{called} is {_said(old)} already."}

        def save() -> Dict:
            try:
                result = self._page.save_settings({key: value}, who, approved=True)
            except (OSError, ValueError) as e:
                logger.error(f"Couldn't save {key}, changed by voice: {type(e).__name__}: {e}")
                return {"success": False, "message": COULDNT_SAVE}
            if not result["success"]:
                return {"success": False, "message": result["message"]}
            waits = f" {AT_A_RESTART}" if self._page.waits_for_restart(section, name) else ""
            return {"success": True, "message": f"{called}: {_said(value)} now, it was {_said(old)}.{waits}",
                    "undo": lambda: self._put_back(found, old, value, who, approve)}

        loosened = self._page.loosened({key: value})
        if (section, name, value) == UNFINISHED_WORK:
            loosened.append(f"Change '{label}' to {_said(value)}")
        return approve(loosened[0], save) if loosened else save()

    def _put_back(self, found: Setting, old: Any, new: Any, who: str,
                  approve: Callable[[str, Callable[[], Dict]], Dict]) -> Dict:
        """Undoes a change, unless the setting has been changed again since. What that loosens is approved too."""
        section, name, label, _ = found
        saved = self._page.saved_settings()
        if saved is not None and saved.section(section).get(name) != new:
            return {"success": False, "message": f"{_called(section, label)} has been changed since, so I've left it."}
        return self._change(found, old, who, approve)

    @staticmethod
    def _find(said: Any) -> Optional[Setting]:
        """The setting with this key or name - or else the only one whose key and name have all the words said."""
        said = str(said or "").strip().casefold()
        for setting in EDITABLE:
            section, name, label, _ = setting
            if said in (f"{section}.{name}", label.casefold(), _called(section, label).casefold()):
                return setting
        words = _words(said) - NOT_ITS_NAME
        having = [setting for setting in EDITABLE if words and words <= _words(" ".join(setting[:3]))]
        return having[0] if len(having) == 1 else None

    def _can_be_said(self, section: str, name: str) -> bool:
        """Whether there is a word for what a setting may be, so it's changed by voice."""
        if (section, name) in PORTS:
            return False
        limit = LIMITS.get((section, name))
        return ((section, name) in CHOICES or isinstance(self._page.defaults[section][name], (bool, int, float))
                or limit is not None and limit.form in ("time", "day"))

    def _may_be(self, section: str, name: str, to_the_user: bool = False) -> str:
        """What a setting may be, e.g. "a whole number from 1 to 60" - for the user, in words to say."""
        default, limit = self._page.defaults[section][name], LIMITS.get((section, name))
        if isinstance(default, bool):
            return "on or off"
        if (section, name) in CHOICES:
            choices = CHOICES[(section, name)]
            if not to_the_user:
                return f"one of {', '.join(choices)}"
            said = [_said(choice) for choice in choices]
            return f"{', '.join(said[:-1])} or {said[-1]}"
        if limit is None:
            return "a number"
        if limit.form == "time":
            return "a time of day, from 00:00 to 23:59" if to_the_user else "a time of day as HH:MM, 24-hour"
        if limit.form == "day":
            return "a day of the week, from Monday to Sunday"
        return f"a {'whole ' if limit.whole else ''}number from {limit.low:g} to {limit.high:g}"

    def _meant(self, section: str, name: str, label: str, given: Any) -> Any:
        """What was said for a setting as the page would save it, or None if it's nothing the setting may be. A
        number out of its range is left for the page to refuse."""
        said, default = str(given).strip().casefold(), self._page.defaults[section][name]
        if isinstance(default, bool):
            return True if said in ON else False if said in OFF else None
        if (section, name) in CHOICES:
            return next((choice for choice in CHOICES[(section, name)] if _plain(choice) == _plain(said)), None)
        if isinstance(default, (int, float)):
            numbers = re.findall(r"-?\d+(?:\.\d+)?", said)
            if len(numbers) != 1:
                return None
            number, unit, its_own = float(numbers[0]), UNIT.search(said), UNIT.search(label.casefold())
            if unit and its_own:
                number = number * SECONDS_IN[unit[1]] / SECONDS_IN[its_own[1]]
            return int(number) if isinstance(default, int) and number.is_integer() else number
        if LIMITS[(section, name)].form == "day":
            return said.capitalize() if said in WEEKDAYS else None
        time = re.fullmatch(r"(\d{1,2})[:.](\d{2})", said)
        return f"{int(time[1]):02}:{time[2]}" if time and int(time[1]) < 24 and int(time[2]) < 60 else None


def _called(section: str, label: str) -> str:
    """A setting's name as it's said: its label, after its heading for one which needs it - see AREAS."""
    return f"{AREAS[section]}, {label}" if section in AREAS else label


def _words(text: str) -> set:
    return set(re.findall(r"[a-z0-9]+", text.casefold()))


def _telling(text: str) -> set:
    """The words which may say which setting is meant."""
    return {word for word in _words(text) if len(word) > 2 and word not in SAYS_NOTHING and not UNIT.fullmatch(word)}


def _alike(one: str, other: str) -> bool:
    """Whether two words are the same but for their ends, as "spend" and "spending" are."""
    return one == other or min(len(one), len(other)) > 3 and (one.startswith(other) or other.startswith(one))


def _plain(choice: str) -> str:
    """A choice without the marks it's written with: "wake_word_or_press" is "wake word or press"."""
    return re.sub(r"[\s_-]+", " ", choice).strip().casefold()


def _said(value: Any) -> str:
    """What a setting holds, as it's said."""
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, (int, float)):
        return f"{value:g}"
    return re.sub(r"[_-]", " ", str(value)) if value else "not chosen"
