"""
Actions Module
Everything the assistant can do for the user, each declared once.

Each tool is a method of ActionExecutor, with what the model is told about it - its
description and parameters - written in a @tool line just above the code which
carries it out. The model is offered these (see tool_schemas), bar any kept for the
local commands and the offline keyword fallback alone, and whatever it calls, or they
ask for, comes back here as an Action naming one of them.

Adding a tool used to mean editing three places in two files - the description in
llm.py, a mapping from the model's call to an action dict, and the dispatch here -
which could drift apart. Now there's one place, and a test checks every tool has
both a description and the code to run it.
"""

import inspect
import logging
import os
import queue
import re
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

import requests

from voice_assistant import network, paths, phone_numbers
from voice_assistant.approvals import NO_WAY
from voice_assistant.batteries import HOME_FAILURES, find, said, said_all
from voice_assistant.clock_ringing import heard_in
from voice_assistant.computers import ONLY_AT_THE_MAC, safe_url, url_host
from voice_assistant.devices import AppDevice, FindMyDevice, RangLately, find_my_for, ring_call, said_as, where
from voice_assistant.football import NO_TEAM
from voice_assistant.football_words import describe as describe_football
from voice_assistant.listening_words import describe as describe_listening
from voice_assistant.wrapped import describe as describe_wrapped
from voice_assistant.google_calendar import named_by_address
from voice_assistant.helper import MOST_ABOUT, MOST_JOB, one_line
from voice_assistant.helper_changes import CODE
from voice_assistant.home_assistant import CANT_REACH, SET_UP as SET_UP_HOME, HomeAssistant, NotAllowed
from voice_assistant.lists import NO_ANSWER, names_list
from voice_assistant.logging_setup import last_minutes
from voice_assistant.music import NOT_CHOSEN, SET_UP_NAVIDROME
from voice_assistant.navidrome import NavidromeChooser, NavidromeError, NavidromeLibrary
from voice_assistant.satellite_names import listed, matching, means_here
from voice_assistant.soulsync import SET_UP as SET_UP_SOULSYNC
from voice_assistant.notes import NO_NOTES
from voice_assistant.open_conversation import OpenConversation
from voice_assistant.undo import LastChange

# Logger setup
logger = logging.getLogger(__name__)

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

# The level music muted while its level wasn't known (Feishin's, until it says one) comes back at, as a
# percentage: half way, as there's nothing better to go on.
UNMUTE_UNKNOWN = 50

# What's said when a tool is asked for but the part of the assistant it needs
# isn't set up, keyed by the ActionExecutor attribute it needs: what needs what, and
# where on the settings page it's set up. The clock, the volume, the memory and the updater
# are made as Nova starts and need no setting up, so one missing is a start which went wrong:
# never "right now", as it won't mend until Nova starts again.
RESTART = "Restart Nova on the settings page, under Status."
UNAVAILABLE = {
    "music": NOT_CHOSEN,
    "clock": f"I started without timers and alarms. {RESTART}",
    "volume": f"I started without volume control. {RESTART}",
    "weather": f"The weather needs Home Assistant, which isn't set up. {SET_UP_HOME}",
    "home": f"That needs Home Assistant, which isn't set up. {SET_UP_HOME}",
    "memory": f"I started without my memory. {RESTART}",
    "ntfy": ("Notifications need ntfy, which isn't set up. "
             "Add your ntfy server on the settings page, under Notifications."),
    "batteries": f"Battery levels need Home Assistant, which isn't set up. {SET_UP_HOME}",
    "lists": f"Lists need Home Assistant, which isn't set up. {SET_UP_HOME}",
    "pc": f"Your PC's power needs Home Assistant, which isn't set up. {SET_UP_HOME}",
    "calendar": ("The calendar needs Google, which isn't set up. "
                 "Add its client ID and secret on the settings page, under Keys."),
    "downloads": f"Downloading music needs SoulSync, which isn't set up. {SET_UP_SOULSYNC}",
    "football": f"Football needs Home Assistant, which isn't set up. {SET_UP_HOME}",
    "news": f"I started without the news. {RESTART}",
    "journeys": f"Journeys need Home Assistant, which isn't set up. {SET_UP_HOME}",
    "listening": f"Listening stats need SoulSync, which isn't set up. {SET_UP_SOULSYNC}",
    "wrapped": f"Wrapped needs SoulSync, which isn't set up. {SET_UP_SOULSYNC}",
    "notes": NO_NOTES,
    "computer": "There's no computer here to open things on.",
    "microphone": "The microphone can't be muted from here.",
    "computer_mic": "I can't mute a computer's microphone from here.",
    "mac": ONLY_AT_THE_MAC,
    # Switched off on the settings page - or, for the end, none on here - which only a race can
    # reach, as neither tool is offered then.
    "conversation": "Conversations are switched off.",
    "conversation_open": "We're not in a conversation.",
    "plans": "Plans need your notes vault, which isn't set up. Add its git address and my key for it on the "
             "settings page, under Plans.",
    # Which only a race can reach too: the tool is offered only while it can move up.
    "think_harder": "I can't move up to the bigger model right now.",
    # Nothing to start an update with, as in a test or a brain without one.
    "updater": f"I started without a way to update. {RESTART}",
    "helper": "I haven't got a helper set up. Add its address on the settings page, under Helper.",
    "article": f"I started without the daily article. {RESTART}",
    "settings": "My settings can't be changed by voice while the settings page is switched off.",
    "drive": "Hands-free isn't on here.",
    "phone_place": "I can only tell where you are when you ask me on your phone.",
}

# What's said of something Nova asked about first, once it's left at that.
LEFT_IT = "Okay, I'll leave it."
# And said to a move of the music which is on its way.
WONT_MOVE = "Okay, I won't move the music."

# What Claude is told of journey besides, at a phone which can open the way there and anywhere else.
JOURNEY_OPENS = (" On this phone the way there can be opened in a map app too: set open_in for 'take me to work', "
                 "'navigate to the station' or 'open Maps to my gran's', and only then. Asked just how long it takes, "
                 "leave it out, as the user is asked for you whether to open it.")
# And of call_place at a phone which can call, as it goes by where he is.
CALLS_NEAR_HIM = (" On this phone a sort of place with no town named is for this too, whether they want it called or only its "
                  "number, whatever words they ask in: 'call the pharmacy', 'who does MOTs round here?', 'find me somewhere to "
                  "play five a side near me and get me their number'. Give it the sort of place alone, in a word or two, 'MOT garage': it finds the closest one to where they "
                  "are, which neither you nor the web know. So never call look_up or where_am_i for that, nor say that you don't "
                  "know where they are. 'Cool' with a place after it, 'Cool Nando's', is 'call' heard wrong.")
JOURNEY_ONLY_SAID = (" For 'take me to ...' and 'navigate to ...' it's how long it takes as well: nothing can be opened "
                     "here, so say nothing of it.")

# What's said of "where am I?" on a phone which can't tell, by why - see protocol.WHERE_PROBLEMS - and of a place
# with no street or town to its name. And what Claude's history has in its place.
WHERE_TROUBLE = {"off": "Location is switched off on your phone.",
                 "refused": "Allow location in the Nova app and I can tell you where you are.",
                 "none": "I can't tell where you are right now."}
WHERE_NO_NAME = "I couldn't find a name for where you are."
WHERE_ROUGH = "I only know roughly where you are."
# And of a job for websites which goes without the town he is in, as the phone can't tell it.
NO_TOWN = {"off": "Location is switched off on your phone, so I can't look near you.",
           "refused": "Allow location in the Nova app and I can look near you."}
# How far out a phone's place may be, in metres, for its street to be said.
ROUGH_PLACE = 300
NOT_FOUND_HERE = "I couldn't tell where you are."

# How long "call them" may still mean the number she said last, in seconds, and how long a yes to "Shall I call them?" is
# taken, whatever is still listened for: a minute, as with something big which is read back.
NUMBER_LASTS = 120
CALL_ASKED_FOR = 60
SHALL_I_CALL = "Shall I call them?"
# The tools which only ask whether to call, and what Claude is given with whatever they say.
CALL_ASKERS = ("call_place", "call_there")
NOBODY_CALLED = "Nobody has been called, and you never call anybody: only the user's yes to Nova's own question does."
CALL_FROM_THE_PHONE = "I can only call when you ask me on your phone."
CALL_NEEDS_THE_APP = "I can't call until you've updated Nova on your phone."
# What's said of a number which is never called, and what came of one which was to be, by protocol.CALL_DID. Of a call which
# begins nothing is said, and nor is it of one let go of as the user said something else.
DIAL_IT = "so you'd have to dial it yourself."
# Of 999, as short as it can be.
DIAL_NOW = "I can't call {number}. Dial it yourself."
CANT_CALL = "The call didn't start."
NO_ANSWER_TO_CALL = "Your phone didn't answer, so look whether it's calling."
CALL_CAME_TO = {
    "calling": "", "dropped": "", "none": CANT_CALL,
    "dialler": "I can't call by myself yet. The number's in your phone app, ready to call.",
    "notification": "I can't call by myself yet. The number's in your notifications, to tap and call.",
    "late": "That took too long to reach your phone, so I haven't called.",
    "refused": f"Your phone won't let me call that number, {DIAL_IT}"}
# What Claude is told where it gave a number and not whose it is.
WHOSE_NUMBER = ("You gave call_place a number for this just now without saying whose number it is, which the user has to hear before "
                "they are asked. They haven't heard anything yet. Call it again with that as the name, and what else they asked "
                "as the answer.")
ONLY_PLACES_CALLED = "I only have the numbers of places, not of people. Say what a place is called and I'll look it up."
WHICH_TO_CALL = "Which place shall I call?"
# People, whose name for him is no place's. Claude says so of any other.
FAMILY = re.compile(r"(?:my )?(?:mum|mom|mam|mother|dad|father|gran|grandma|nan|nana|grandad|grandpa|granddad|brother|sister|wife|"
                    r"husband|girlfriend|boyfriend|partner|auntie|aunt|uncle|cousin)", re.IGNORECASE)
# How each of the numbers she has just said is chosen: "the first one".
WHICH_NUMBER = (("first", "first|former|1st"), ("second", "second|2nd"), ("third", "third|3rd"), ("fourth", "fourth|4th"))

# Said as a drive ends because the user ended it, or a walk ran out.
DRIVE_OVER = "Hands-free is off."

# What a job handed to the helper may be: the kinds it is told of, in this order.
JOB_KINDS = ("look", "change", "other")

# What's told differently of hand_over while the helper makes changes and doesn't only look, and what it's only then
# offered to be given: what was understood before the helper has said what it does as well, see _hand_over_told.
CHANGING_ONLY = ("understood", "about_nova")
CHANGING_HAND_OVER = {
    "description": (
        "Hand a job to your helper: anything the user wants looked into, fixed, made or changed, whatever it is. A "
        "look takes it a minute or more and a change up to some hours, and a change goes live only once the user has "
        "said yes to it on the Jobs page. How it went is said to them for you. Use it whenever none of your other "
        "tools can find something out or do it, or finding it out takes several steps, and for what you yourself got "
        "wrong or can't do and they say you should. What it can do now: {can} Before you tell the user you can't find "
        "something out, do it or change it, call this, unless another tool's answer says what to tell them: if the "
        "helper can't, the helper "
        "says so itself. For a change you have to know what's wrong or what they want. If they only say 'fix that', "
        "and nothing said before tells you, ask them 'What's wrong with it?' and don't call this yet. Call it once, "
        "with everything they want in one job. Not for what another tool does, for facts or news on the web, which are "
        "look_up's, or for chat - nor to answer the helper's questions, say yes to a change or drop one, which only "
        "the user does, on the Jobs page. What happens next is said for you, so just reply 'Okay.'"),
    "parameters": {
        "job": {"type": "string", "description": "What they want, in the user's own words, 2,000 characters at most. "
                                                 "Never your guess at the cause, or at how to do it."},
        "kind": {"type": "string", "enum": ["look", "change"],
                 "description": "look if it only needs finding out, change if anything would be fixed, made, changed, "
                                "restarted, installed, deleted or sent."},
        "understood": {"type": "string",
                       "description": "What you understood they want, said back to them in one short sentence, in plain "
                                      "words. Always give it for a change: it's said for you, before 'I'll work on "
                                      "it.' Empty for a look."}},
    "required": ["job", "kind", "understood"]}
# What's asked of a change which says nothing of what to change, and the jobs which don't, though Claude was told
# to ask.
WHATS_WRONG = "What's wrong with it?"
_NAMES_NOTHING = re.compile(r"(?:(?:please|can you|could you)\s+)*(?:fix|change|repair|sort|mend)\s+(?:that|this|it)"
                            r"(?:\s+(?:out|please|for me|now))*[\s.!?]*", re.IGNORECASE)

# What's said of plans while the vault is set up but they're switched off - see _plans_unready.
PLANS_OFF = "Writing up plans is switched off on the settings page, under Plans."

# What's said on starting a conversation, and on ending one he asked to end. Said through the
# ordinary reply, so the session adds only the sounds.
CONVERSATION_STARTED = "Go ahead."
CONVERSATION_ENDED = "Okay."
# What's said when one is asked for where the microphone is muted - by typing in Home Assistant at a
# wake-word satellite, as nothing else can ask it then - and none is started, as nothing would hear him.
MICROPHONE_MUTED = "The microphone's muted."
# What's said when a routine's step asks for one: run by itself, at its time or from the settings page, a
# routine would leave one on with nobody there and no turns to end it - and the room's other satellite quiet.
NOT_IN_A_ROUTINE = "A routine can't start a conversation."
# What may be done to the PC's power once the user has said yes to Nova's question - see press_pc_button.
OFFERED_POWER = ("on", "off", "restart", "sleep", "screen_off", "lock")
# What's said when one is asked for at a satellite which doesn't know a conversation's messages - one not
# updated since the brain was - where its turns would be ordinary listens, and it would mute Windows'
# microphone again at the end of each.
NEEDS_UPDATING = "This satellite needs updating for conversations."
# What's said in place of "Playing ..." for music asked for during a conversation on a player which would play
# it at once at its own volume - Spotify - which is kept paused until the conversation ends.
PLAY_WHEN_DONE = "I'll play it when we're done."
# What's said on going back to the usual model, and at once on moving up to the bigger one when that is
# asked again of a slower model, so the wait isn't silence.
QUICK_ANSWERS = "Okay, quick answers."
LET_ME_THINK = "Let me think about that."
# Said before a search, which takes several seconds, and in the middle of working out a journey, or of a phone saying
# where it is for the helper, which has taken this many already.
LET_ME_CHECK = "Let me check."
SLOW_JOURNEY = 2.5
# The most seconds a journey is worked out for, as he has long given up by then.
LONGEST_JOURNEY = 20
# The same for music which is to begin elsewhere, in seconds: longer than any player may take, each of which gives up by
# itself, as music given up on here would begin all the same.
LONGEST_MUSIC = 600
TOO_LONG = "That's taking too long. Try again in a moment."

# What's said when the new-music playlist isn't there - before Nova's first morning making it,
# see new_music.py - or isn't set, and when Spotify, which has none of it, is the player.
NEW_MUSIC_MISSING = "Your new-music playlist isn't made yet. I make it each morning from what's arrived."
NO_NEW_MUSIC_PLAYLIST = "New music needs a playlist, which isn't set up. Name one on the settings page, under Music."
NEW_MUSIC_NOT_ON_SPOTIFY = "New music plays from Navidrome, and your music player is Spotify."

# What's said for a song Feishin plays which Nova's library hasn't got - Feishin signed in to
# another server - rather than changing another song (0046).
NOT_IN_LIBRARY = "I couldn't find that song in your library."

# Which computer the computer tools act on, when the user says.
ON_A_COMPUTER = {
    "type": "string",
    "description": (
        "Only when the user names the computer - 'on my PC', 'on the Mac' - as they said it, e.g. 'my PC'. Leave "
        "this out when they don't: the computer they're at, or the only one there is, is used."
    ),
}


def _where(where: Any) -> Optional[str]:
    """The words for which computer the model gave, or None for none - as it may give "" or something else."""
    return where.strip() if isinstance(where, str) and where.strip() else None


# What play_music and play_playlist are told of their "on": only for somewhere other than the
# satellite the user is talking to, where music plays unless they say otherwise.
ON_ANOTHER_SATELLITE = {
    "type": "string",
    "description": (
        "Only when the user names somewhere other than here to play it - 'on the PC', 'on my Pi' - as they said "
        "it, e.g. 'the PC'. Leave this out when they don't, which plays here. With no query, it moves the music "
        "that's playing now to there, as move_music does - or, when none is playing anywhere, starts some there."
    ),
}

# What control_playback is told of its "on": the satellite whose music is meant, if one is named.
ON_A_NAMED_SATELLITE = {
    "type": "string",
    "description": (
        "Only when the user names the device whose music they mean - 'skip this on my PC', 'pause the Pi' - as they "
        "said it, e.g. 'my PC'. Give it again when they go on about the music on a device they named just before. "
        "Leave this out when they name none: the music playing in their room is used."
    ),
}

# How many days back "what's new" may look, and looks without being told: a month at most, as
# a longer look reads ever more of Navidrome's newest albums - and how many artists it names.
MOST_NEW_DAYS = 31
DEFAULT_NEW_DAYS = 7
MOST_NEW_ARTISTS = 5

# The most days of calendar read at once - a fortnight is already a lot to listen to -
# and the most "next" times said at once.
MOST_CALENDAR_DAYS = 14
MOST_NEXT = 10

# The messages the Home Assistant app acts on instead of showing, when a notification's whole
# message is one - Android's, then the iPhone's, iPad's and Mac's - and any "command_..." or
# "kiosk_..." too, such as command_screen_on. Its title makes no difference, so a text which
# was just "TTS" would be taken for the command and never read.
APP_COMMANDS = ("TTS", "request_location_update", "clear_notification", "remove_channel", "clear_badge",
                "update_complications", "update_widgets")
APP_COMMAND_STARTS = ("command_", "kiosk_")
# Put in front of a text which is one, so it's shown. A zero-width space, as a plain space
# could be lost: Home Assistant's templates strip the text they render.
NOT_A_COMMAND = "\u200b"


# The (tool, parameter) pairs whose value is never logged, only how long it is - see Action.for_log.
# A note's text is the user's own writing, or notes Claude made for them, and the lines which say
# what was asked for are kept with the transcripts: without this every note would be in backend.log.
# What's searched for on a computer is his own, too.
NOT_LOGGED = {("save_note", "text"), ("search_on_computer", "words"), ("hand_over", "job"), ("hand_over", "about"),
              ("hand_over", "background"), ("hand_over", "understood"), ("stop_job", "about"), ("helper_jobs", "about"),
              # How far the user is from somewhere.
              ("journey_there", "known"), ("open_journey", "metres"), ("open_journey", "latitude"), ("open_journey", "longitude"),
              # Whom he calls, and by which number.
              ("call_number", "number"), ("call_number", "name"), ("call_number", "question"), ("call_place", "place"),
              ("call_place", "name"), ("call_place", "answer"), ("call_there", "place"), ("call_there", "known")}
# Those logged by their host alone: the rest of a web address can hold what's his.
HOST_ONLY = {("open_web_page", "url")}


@dataclass
class Action:
    """
    One thing to do, e.g. Action("set_timer", {"duration_seconds": 600}).

    Attributes:
        tool: The name of an ActionExecutor tool.
        params: What it was given, by parameter name.
        from_model: Whether the model asked for it, which can only run what it's
            offered - as opposed to a local command or the offline keyword fallback.
    """
    tool: str
    params: Dict[str, Any] = field(default_factory=dict)
    from_model: bool = False

    def for_log(self) -> "Action":
        """
        Returns:
            This action, or a copy with the value of each parameter in NOT_LOGGED said as its
            length - "<17 characters>", or "<not logged>" when it isn't text - and each in
            HOST_ONLY as its host, "<www.bbc.co.uk>" (or its length, if it isn't a web address),
            to put in a log line in place of it. Never what's run, which is this one whole.
        """
        hidden = {name for tool, name in NOT_LOGGED | HOST_ONLY if tool == self.tool} & set(self.params)
        if not hidden:
            return self
        hosts = {name for tool, name in HOST_ONLY if tool == self.tool}
        return replace(self, params={name: _shown(value, name in hosts) if name in hidden else value
                                     for name, value in self.params.items()})


@dataclass(frozen=True)
class Choice:
    """
    A question with set answers, each doing its own thing - "The microphone or the sound?" - asked
    first as a yes or no question is, and answered the same way: only by the very next thing
    said, with anything else a fresh request (see ActionResult.ask_first, Conversation.handle).

    Attributes:
        answers: (pattern, Action) pairs, in order. The first pattern which matches the whole
            answer, tidied as a yes is ("Nova, the mic please." is "the mic"), runs its Action.
    """
    answers: Tuple[Tuple[str, Action], ...]

    def chosen(self, said: str) -> Optional[Action]:
        """
        Args:
            said: The answer, tidied.

        Returns:
            The Action it chooses, or None if it chooses none.
        """
        return next((action for pattern, action in self.answers if re.fullmatch(pattern, said)), None)

    def along_with(self, other: Union[Action, "Choice", None]) -> Optional["Choice"]:
        """Returns the one question to ask for this and another of the same turn's, or None if they're two."""
        return self if self == other else None


@dataclass(frozen=True)
class WhichOne(Choice):
    """
    The answers to "Which one?" of two shops, each going on to that one. A yes says neither, so it is asked again, and
    "neither" leaves it (see Conversation.handle).

    Attributes:
        again: How it is asked again: "Which one, the big one or the Express?"
    """
    again: str = ""


@dataclass(frozen=True)
class WhereItGoesOff(Choice):
    """
    The answers to "Should it go off on the Pi or your phone?": the words for one of the places
    asked about, and no other - matched as a satellite's name is anywhere else.

    Attributes:
        places: Each place, by the satellite's name, as satellite_names matches words against them.
        here: The one the user is talking to, which "here" means.
        items: What's asked about, as (kind, id) pairs for Clock.ring_on - and all an answer moves.
    """
    answers: Tuple[Tuple[str, Action], ...] = ()
    places: Dict[str, Tuple[Optional[str], List[str]]] = field(default_factory=dict)
    here: str = ""
    items: Tuple[Tuple[str, int], ...] = ()

    def chosen(self, said: str) -> Optional[Action]:
        """As Choice's: the Action which has it go off on the place said, or None."""
        said = re.sub(r"^(?:on|at) ", "", said)
        found = matching(said, self.places)
        if not found and means_here(said):
            found = [self.here]
        return Action("ring_where_asked", {"where": found[0], "items": self.items}) if len(found) == 1 else None

    def along_with(self, other: Union[Action, Choice, None]) -> Optional[Choice]:
        """As Choice's: asked of the same places, one question about what both are about."""
        if not isinstance(other, WhereItGoesOff) or (other.places, other.here) != (self.places, self.here):
            return None
        return replace(self, items=self.items + other.items)


@dataclass(frozen=True)
class RingPlace:
    """
    Where a timer or alarm being set goes off.

    Attributes:
        satellite: The satellite's name, or None if the user isn't at one in particular.
        said: True if the user said to have it go off there.
        because: Why it isn't where they said, e.g. "Nova isn't running on your phone" - or "" if it is.
        choices: The places to ask about once it's set, as WhereItGoesOff has them - none for no question.
    """
    satellite: Optional[str]
    said: bool = False
    because: str = ""
    choices: Dict[str, Tuple[Optional[str], List[str]]] = field(default_factory=dict)


# The answers to "The microphone or the sound?" - "the mic", "microphone", "mute the sound" - each with the
# question's own verb, if one is said: "mute the audio" isn't an answer to "Unmute.", so it's a
# fresh request.
MIC_ANSWER = r"(?:{verb} )?(?:the |my )?(?:mic|microphone)"
SOUND_ANSWER = r"(?:{verb} )?(?:the |my )?(?:audio|sound)"
# Both at once, for an unmute only (his ruling, 20 Nov): "everything", "both", "all of it".
EVERYTHING_ANSWER = r"(?:unmute )?(?:everything|both|all)(?: of (?:it|them))?"
# The parameter of a timer, reminder or alarm which says where it goes off.
WHERE_TO_RING = {
    "type": "string",
    "description": (
        "Only when the user says which device it should go off on: their words for it, e.g. "
        "'the Pi', 'my phone', 'here'. Leave out otherwise - they're asked if it matters."
    ),
}
# How long after something is set "put that on the Pi" may still mean it, in seconds: about as long as
# Claude remembers setting it.
JUST_SET_FOR = 300

# Asked at the PC of a plain "mute" or "unmute", which could be either (his ruling, 20 Nov).
MIC_OR_AUDIO = "The microphone or the sound?"


def _shown(value: Any, host: bool) -> str:
    """What's logged of a value which isn't - its host, for a web address which is one, else its length."""
    if not isinstance(value, str):
        return "<not logged>"
    checked = safe_url(value.strip()) if host else None
    return f"<{url_host(checked)}>" if checked else f"<{len(value)} characters>"


@dataclass
class ActionResult:
    """
    What came of an action, and how the user should find out.

    Attributes:
        ok: Whether it worked.
        say: What to tell the user - said out loud unless it confirms itself
            another way, when it's only logged.
        confirm: How a success is confirmed: "speak" says it; "chime" plays the
            success chime; "music" leaves it to the music changing, e.g. the next
            song starting; "sound" plays its own sound; "note" says it after
            whatever else is said, rather than instead of it - "I'll remember that",
            after the answer to the question it came up in; "later" leaves it to an
            announcement which comes later - "Gooba requested.", once SoulSync has
            the download asked for.
        sound: The sound, for "sound" - e.g. "volume_beep.wav".
        sound_category: Which volume the sound plays at.
        understood: False when Home Assistant's Assist matched nothing in what was
            said - which the model may be able to do something with - rather than
            understanding it and failing.
        private: Whether what it says is the user's alone - where their phone is - and
            so kept from Claude when it was asked for locally (see Conversation.handle).
        told_claude: What Claude is given in place of what a private answer says, when the
            answer has its own - a list of timers without a private reminder's time - or None.
        ask_first: What to do if the user says yes to the question it asks - downloading,
            after "Want me to download it?" - or a Choice, for a question with set
            answers ("The microphone or the sound?"), or None (see Conversation.handle).
        question: What it asks after saying what it did, said last in the reply and once however
            many of a turn's actions ask it - "Should it go off on the Pi or your phone?" - with
            ask_first the answers. Empty when nothing is, or when say is itself the question.
        after_said: Something to do once the reply has been said, not before - putting the PC
            to sleep, so "Putting your PC to sleep." is heard - or None. Gives {"success",
            "message"} (see Reply.after).
        look_further: Whether what was asked for wasn't found, and Claude may find it on the web, so that it is asked
            once more before this is said (see Conversation._looked_further) - or what else Claude is to be told then.
        if_heard: Whether that is let go of if the user talks over the reply, as opening a map app is: "stop" said
            over it means that too.
    """
    ok: bool
    say: str = ""
    confirm: str = "speak"
    sound: Optional[str] = None
    sound_category: str = "general"
    understood: bool = True
    private: bool = False
    told_claude: Optional[str] = None
    ask_first: Union[Action, Choice, None] = None
    question: str = ""
    after_said: Optional[Callable[[], Dict]] = None
    if_heard: bool = False
    look_further: Union[bool, str] = False

    @classmethod
    def from_reply(cls, reply: Dict) -> "ActionResult":
        """
        Reads what the clock, music or weather returned - a dict with "success"
        and "message", and maybe a flag saying how it confirms itself - into one
        result. The flags are only read here, so it's decided in one place which
        wins if more than one is set.

        Args:
            reply: e.g. {"success": True, "message": "Paused", "chime": True}.

        Returns:
            The ActionResult.
        """
        ok = bool(reply.get("success"))
        say = reply.get("message") or ""
        kept = {"private": bool(reply.get("private")), "told_claude": reply.get("told_claude"),
                "ask_first": reply.get("ask_first"), "question": reply.get("question") or "",
                "after_said": reply.get("after_said"), "if_heard": bool(reply.get("if_heard")),
                "look_further": reply.get("look_further") or False}
        if ok and reply.get("later"):
            return cls(ok, say, confirm="later", **kept)
        if ok and reply.get("silent"):
            return cls(ok, say, confirm="music", **kept)
        # A note may be a failure: "My memory's full." is said after the answer, not instead of it.
        if reply.get("note"):
            return cls(ok, say, confirm="note", **kept)
        if ok and reply.get("sound"):
            return cls(ok, say, confirm="sound", sound=reply["sound"],
                       sound_category=reply.get("sound_category", "general"), **kept)
        if ok and reply.get("chime"):
            return cls(ok, say, confirm="chime", **kept)
        # Only a failure can be not understood, and a failure always gets this far.
        return cls(ok, say, understood=not reply.get("not_understood"), **kept)


def confirm(results: List[ActionResult], chime_enabled: bool = True, fallback: Optional[str] = None,
            answer: Optional[str] = None) -> Tuple[List[Tuple[str, str]], List[str]]:
    """
    Works out how the actions a request ran should be confirmed to the user, and in what order: what
    was done, then what the user asked to know, then anything asked of them, as a yes is to the last
    thing said - with only notes after it.

    A self-confirming action's message is only ever logged, never spoken, even when
    there's something else to say as well: a reminder offer tacked onto a skipped
    song used to have the skip's own message read out in front of it. One said later
    isn't said or chimed now either: "Asked SoulSync for Gooba." is followed by "Gooba
    requested." once SoulSync has it, and a chime now would only say it twice.

    Args:
        results: What each action returned, in the order they ran.
        chime_enabled: Whether the success chime is switched on. When it isn't, an
            action which would have chimed says its message instead.
        fallback: Said for an action which needs words but didn't give any - the
            model's own reply.
        answer: That reply again when it's what the user asked to know - who holds a seat,
            looked up as the music was paused - and so is said whatever the actions say or
            don't. After them, as the model was told that the user has heard what was done.
            None when it's only about what the actions do.

    Returns:
        Tuple of (sounds, messages). sounds are (file name, volume category) pairs
        to play, each at most once. messages are what still needs saying, in order -
        empty when every action confirmed itself.
    """
    sounds, messages, asked = [], [], []
    questions = list(dict.fromkeys(result.question for result in results if result.question))
    notes = [result.say for result in results if result.confirm == "note" and result.say]
    others = [result for result in results if result.confirm != "note"]
    # Only notes - something remembered while answering a question - so the model's
    # reply is an answer too.
    if not others:
        answer = answer or fallback
    # Unless it's only the "Okay." which goes with a tool call.
    if answer and bare_acknowledgement(answer):
        answer = None
    for result in others:
        sound = None
        if result.ok and result.confirm in ("music", "later"):
            continue
        if result.ok and result.confirm == "sound" and result.sound:
            sound = (result.sound, result.sound_category)
        elif result.ok and result.confirm == "chime" and chime_enabled:
            sound = ("success_chime.wav", "general")

        if sound:
            if sound not in sounds:
                sounds.append(sound)
            continue

        message = result.say or fallback
        # The model may have put what an action says in its answer, which then says it.
        if not message or message in messages + asked or answer and said_in(message, answer):
            continue
        whole = result.ask_first and not result.question or message.rstrip().endswith("?")
        (asked if whole else messages).append(message)
    messages += ([answer] if answer else []) + asked
    # Not said twice when the model has already said it - "Congratulations on the new
    # job! I'll remember that." was followed by another "I'll remember that."
    said = " ".join(messages).lower()
    # What's asked after something was done comes after even those, as only a reply which ends with its
    # question is listened to for the answer.
    return sounds, messages + [note for note in dict.fromkeys(notes) if note.lower() not in said] + questions


# What the model says alongside a tool call when it has nothing else to say.
BARE_ACKNOWLEDGEMENTS = {"okay", "ok", "sure", "done", "got it", "will do", "noted", "alright", "all right"}


def _words(text: str) -> str:
    return re.sub(r"[^a-z ]", "", text.lower()).strip()


def bare_acknowledgement(text: str) -> bool:
    """Whether the model's text is only an acknowledgement, e.g. "Okay." - nothing to say on its own."""
    return _words(text) in BARE_ACKNOWLEDGEMENTS


def said_in(words: str, text: str) -> bool:
    """
    Whether text says words already, as whole sentences of its own, whatever mark ends them: "Paused" is in "It's
    Labour's. Paused." but not in "Play was paused for rain.", nor "No." in "There's no light on." A sentence may
    end inside a quote, as in: He said "no." Paused.
    """
    quotes = "[\"'\u201d\u2019]*"
    whole = re.escape(words.strip().rstrip(".!?\"'\u201d\u2019"))
    return re.search(rf"(?:^|[.!?]{quotes}\s+){whole}{quotes}(?:[.!?]+{quotes}(?=\s|$)|$)", text.strip(),
                     re.IGNORECASE) is not None


def tool(description: str, needs: Union[str, Tuple[str, ...], None] = None, required: Sequence[str] = (),
         for_model: bool = True, reads: bool = False, private: bool = False, changes: bool = True,
         not_in_routines: Optional[str] = None, last_answer: Optional[str] = None,
         **parameters: Dict[str, Any]) -> Callable:
    """
    Declares an ActionExecutor method as a tool the model can call.

    Args:
        description: What the model is told the tool is for, and when to use it.
        needs: The ActionExecutor attribute it can't work without, e.g. "music", or a
            tuple of them if any one will do, e.g. ("ntfy", "home"). The tool isn't
            offered while that isn't set up (or none of them is), and what's said then
            is the first's.
        required: The parameters it must always be given.
        for_model: Whether the model is offered it at all. False for one which only
            a local command or the offline keyword fallback may run - the model has a
            better tool, and execute refuses the model's own call to it.
        reads: Whether it only reads something for the model to answer from, so its
            answer goes back to the model rather than being said - see read_tools.
        private: Whether what it says is the user's alone, never to be in the model's
            history - see private_tools.
        changes: Whether running it changes anything, so that once it has worked it's the
            last thing Nova did, and "undo that" leaves the playlist or calendar change
            before it alone - see ActionExecutor._keep_or_note. False for one which only
            says something, e.g. what's on the calendar. A tool which reads never counts,
            whatever this says. True when in doubt: one which isn't declared false only
            ever stops an undo, never undoes the wrong thing.
        not_in_routines: What's said in its place when a routine's step asks for it - for one which
            needs the user there, as a routine may run by itself - see routine_refusals. None for one
            a routine runs as any request does.
        last_answer: The parameter which stands for what Nova last said when it's left out, for a tool which
            then uses that - see last_answer_tools. None for one which doesn't.
        parameters: Each parameter's JSON schema, by name - the method's own
            keyword arguments, which it's called with.

    Returns:
        A decorator which marks the method, leaving it otherwise unchanged.
    """
    def declare(method: Callable) -> Callable:
        method.tool = {"description": description, "needs": needs, "required": list(required),
                       "for_model": for_model, "reads": reads, "private": private, "changes": changes,
                       "not_in_routines": not_in_routines, "last_answer": last_answer, "parameters": parameters}
        return method
    return declare


# Which song a playlist tool is about, the same for each of them.
SONG_PARAMETER = {
    "type": "string",
    "enum": ["this", "last"],
    "description": (
        "'this' (the default) for the song playing, 'last' for the one before it - the song which "
        "played just before, or has just ended. Only 'last' if the user says last, previous or before."
    ),
}


def _things(items: Any) -> List[str]:
    """The things the model gave, if it gave a list of them, e.g. ["eggs", "milk"] - else none."""
    if not isinstance(items, list):
        return []
    return [item.strip() for item in items if isinstance(item, str) and item.strip()]


def _playlist_names(playlists: Any) -> List[str]:
    """The playlists the model gave - a list of names, or a single name on its own: ["gym", "car"] or "gym"."""
    return _things([playlists] if isinstance(playlists, str) else playlists)


def _plays_navidrome(player: Any) -> bool:
    """
    Whether a music player plays Navidrome's library, which has the playlists, likes and new music
    Nova changes - Nova's own player or Feishin's (0046), told by what it can do rather than its
    name, and never Spotify's.
    """
    return getattr(player, "name", None) == "Navidrome" or isinstance(player, NavidromeChooser)


def _today() -> date:
    """The brain's local date."""
    return date.today()


def _ordinal(number: int) -> str:
    """A day of the month as said: 1st, 2nd, 3rd, 11th, 21st."""
    suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


def _plan_day(day: date, today: date) -> str:
    """A plan's day as said, by the brain's local date: today, yesterday, the 24th, 24 October."""
    if day == today:
        return "today"
    if (today - day).days == 1:
        return "yesterday"
    if (day.year, day.month) == (today.year, today.month):
        return f"the {_ordinal(day.day)}"
    said = f"{_ordinal(day.day)} {day.strftime('%B')}"
    return said if day.year == today.year else f"{said} {day.year}"


class ActionExecutor:
    """Runs an Action against the part of the assistant it's for."""

    def __init__(self, music=None, clock=None, volume=None, weather=None, home=None, memory=None, ntfy=None,
                 satellite: Optional[str] = None, batteries=None, lists=None, pc=None, calendar=None,
                 downloads=None, football=None, news=None, listening=None, wrapped=None, config=None, new_music=None,
                 journeys=None, playlist_changes=None, ring_on: Callable[[str], str] = lambda name: name,
                 ring_choices: Callable[[str], Optional[Dict]] = lambda name: None,
                 ring_place: Callable[[str, Optional[str]], Tuple[Optional[str], Optional[str]]] =
                 lambda said, here: (here, None),
                 room_of: Callable[[str], List[str]] = lambda name: [name],
                 room_players: Optional[Callable[[], List]] = None, last_change: Optional[LastChange] = None,
                 mover: Optional[Callable[..., Dict]] = None, music_asked: Callable[[bool], None] = lambda pause: None,
                 move_left: Callable[[], bool] = lambda: False,
                 elsewhere: Optional[Callable[[str], Tuple[Optional["ActionExecutor"], Optional[str]]]] = None,
                 spoken_name: Callable[[str], str] = lambda name: name,
                 settled: Optional[Callable[[], None]] = None,
                 notes: Optional[Callable[[str, str, Optional[str]], Dict]] = None,
                 notes_offered: Callable[[], bool] = lambda: True, computer=None,
                 device: Optional[Callable[[Optional[str]], Tuple[Optional[Any], Optional[str]]]] = None,
                 at_pc: Callable[[], bool] = lambda: False,
                 pc_name: Callable[[], Optional[str]] = lambda: None,
                 microphone: Optional[Callable[[bool, Optional[str]], Dict]] = None, approvals=None,
                 rang: Optional[RangLately] = None, conversation: Optional[OpenConversation] = None,
                 muted: Callable[[], bool] = lambda: False, converses: Callable[[], bool] = lambda: True,
                 noted: Optional[Callable[[str], None]] = None,
                 updater: Optional[Callable[[], Dict]] = None, plans=None,
                 no_music: Optional[Callable[[], str]] = None, helper=None, article=None, settings=None,
                 driving=None, tell_phone: Callable[..., None] = lambda kind, **fields: None, phone=None,
                 at_phone: Callable[[], bool] = lambda: False,
                 at_home: Callable[[], Optional[bool]] = lambda: None,
                 say_after: Callable[[str], None] = lambda message: None,
                 usual_way: Callable[[], str] = lambda: "driving"):
        """
        Args:
            music: The music player - SpotifyController - or None if there isn't one.
            clock: Clock instance, for timers, reminders and alarms.
            volume: VolumeControl instance, for the assistant's own volumes.
            weather: Weather instance, for the forecast.
            home: HomeAssistant instance, for the lights, or None if it isn't set up.
            memory: Memory instance, for what the assistant knows about the user.
            ntfy: Ntfy instance, for the user's notifications, or None if it isn't
                set up.
            satellite: The satellite the user is talking to, whose timers and alarms
                ring where they were set - or None for none in particular.
            batteries: BatteryWatcher, for asking how full the batteries are, or None
                if Home Assistant isn't set up.
            lists: Lists, for Home Assistant's to-do lists, or None if Home Assistant
                isn't set up.
            pc: PCPower, for turning the PC on and off, or None if Home Assistant isn't
                set up.
            calendar: GoogleCalendar, for the user's calendars, or None if Google isn't
                set up.
            downloads: Downloads, for music fetched through SoulSync, or None if there's
                none. It says itself when SoulSync isn't set up.
            football: Football, for the followed teams and any football question, or None if
                Home Assistant isn't set up.
            news: News, for the day's headlines, or None if there isn't one. It needs neither
                Home Assistant nor a key.
            listening: Listening, for what the user has listened to, from SoulSync's stats, or
                None if there isn't one. It says itself when SoulSync isn't set up or can't be
                read.
            wrapped: WrappedStore, the saved Wrappeds, or None if there isn't one.
            config: Configs loaded from config.yaml, for the settings a tool reads as they are
                at each call - new_music.playlist.
            new_music: NewMusicPlaylist, which knows the id of the playlist Nova made, or None
                if there isn't one - find_new_music plays that one by its id when it has it.
            journeys: Journeys, for how long a journey takes and when to leave for it, or None if
                Home Assistant isn't set up.
            playlist_changes: PlaylistChanges, which adds the song playing to playlists, takes it off,
                makes playlists and likes songs by its rules, or None if there isn't one - the brain
                always has one, so each playlist tool says it isn't set up only without it.
            ring_on: Given the satellite the user is talking to, the one a timer or alarm set
                there rings on - itself, unless it's a push-to-talk satellite, which hands
                them to an always-on one.
            ring_choices: Given that satellite, the places to ask about for what's set there, or none,
                in which case it goes off there - or None if where is ring_on's to say (see
                Brain.ring_choices).
            ring_place: Given the user's words for where something should go off, and the satellite
                they're talking to, the satellite's name and None, or why not (see Brain.ring_place).
            room_of: Given a satellite, every one in its room, itself first - so a timer
                handed to another room is said to be, and what rings anywhere in the
                room is dismissed.
            room_players: Gives the music players of the satellites in the user's room
                which are connected, this one's first - or None for this one's alone.
                Pausing and resuming act on the room's music; its volume is this one's own.
            last_change: The LastChange "undo that" takes from, which the brain gives every satellite's
                executor so there's one for the whole house, or None for one of its own.
            mover: Moves the music to the satellite the words name, e.g. "the PC" - given them, and the
                words for where from if he said that,
                gives what the brain says of it - or None if the music can't be moved from here.
            elsewhere: Given the words for a satellite, gives the executor of that satellite -
                this one's own, if it's the one named - and None; or None and what to say, when
                they name none, or one which isn't connected. None if there's no other satellite
                to play on.
            spoken_name: Given a satellite's name, what it's called in a reply - "the PC" - for
                saying where music has started when it's on another satellite.
            music_asked: Told as the user asks for music here, or for it to be paused (True), before that is done:
                what is still on its way to a phone isn't wanted then - see Brain.music_asked_for.
            move_left: Calls off a move to a phone which has to do with this satellite, and says whether there was one -
                see Brain.leave_move.
            settled: Waits for any pause or resume still on its way to this satellite's music, so
                something asked for on it from another satellite's conversation can't be undone by
                one landing late - see MusicHold.wait. None if there's nothing to wait for.
            notes: Saves a note on a computer - given its title, what it says and the words for
                which computer, as the user said them, or None - gives what the brain says of it.
                None if there's no way to.
            notes_offered: Whether any satellite saves notes, so the tool is offered - at the Pi
                too, which has no Downloads folder, as its notes go to the PC's.
            computer: ComputerControl, which opens, searches and closes things on a computer
                satellite, or None if there's none. Its tools are offered only while a computer
                which opens things has been seen.
            device: Given the words for a satellite, or None for this one, gives its Session and
                None - or None and what to say, when they name none, or one which isn't connected -
                for its volume. None to act on this one's own volumes alone.
            at_pc: Whether the satellite spoken at is a PC, where the PC's power words wait to
                be pressed until the reply has been said. Never, by default.
            pc_name: The name Home Assistant has for the PC spoken at, as chosen for it on the
                settings page, or None - so a power word said at one of several PCs is that one's.
            microphone: Turns a satellite's listening off or on - given True to mute, and the words
                for which satellite as the user said them, or None - and gives what to say: see
                Session._mute_microphone. None if there's no satellite to mute.
            approvals: The brain's Approvals, which a big action asks before it's done - see
                approvals.py. None if there's no way to ask, so a big action is never done.
            rang: What was rung through Find My lately, for stop_finding - the brain's, so a phone
                rung at one satellite is stopped at another - or None for one of its own.
            conversation: The brain's one OpenConversation, which these tools start and end, or None
                for no conversations - then neither tool is offered, as when it's switched off.
            plans: The brain's Plans, which write_up_plan marks the conversation for and list_plans reads, or
                None for none - then neither tool is offered.
            muted: Whether the microphone a conversation here would listen through is muted, so none
                can start. Never, by default.
            converses: Whether the satellite spoken at knows a conversation's messages, without which
                none starts there - see RemoteSatellite.can_converse. Always, by default.
            noted: Notes something for Claude with the user's next message here - see
                LLMHandler.note - or None for nothing noted.
            updater: Starts the update of Nova on every machine, giving the sentence to say as its
                message - see BrainUpdate.start - or None if there is no way to update.
            no_music: Why there's no music player, to say when music is asked for without one - see
                music.why_no_music - or None for UNAVAILABLE's sentence.
            helper: The brain's Helper, which jobs are handed to and its findings read from, or None for none.
                Its tools are only offered while it has an address and a key - see Helper.set_up.
            article: The brain's daily Article, asked for and said from here, or None for none.
            settings: The brain's VoiceSettings, which reads and changes the settings page's settings, or None
                with no page.
            driving: The brain's Driving, which says whether a drive is on here and holds what was read back
                on one until a yes, or None for no drives.
            tell_phone: Sends this satellite one message, given its kind and fields, for what the phone app does
                about a drive.
            phone: The RemoteSatellite the user is at, if it's a phone whose app can say where it is and open a
                journey in a map app (see RemoteSatellite.knows_journeys), or None.
            at_phone: Whether the satellite spoken at is a phone, whatever its app can say. Never, by default.
            at_home: Whether the satellite spoken at says that it's at home, or None for one which doesn't say.
            say_after: Says something here outside a reply, and returns once it is said: what came of opening a
                journey, and "Let me check." while one is worked out.
            usual_way: Gives how a journey is made of which nobody says how - see Session.usual_way. By car, by
                default.
        """
        self.music = music
        self.clock = clock
        self.volume = volume
        self.weather = weather
        self.home = home
        self.memory = memory
        self.ntfy = ntfy
        self.satellite = satellite
        self.batteries = batteries
        self.lists = lists
        self.pc = pc
        self.calendar = calendar
        self.downloads = downloads
        self.football = football
        self.news = news
        self.listening = listening
        self.wrapped = wrapped
        self.config = config
        self.new_music = new_music
        self.journeys = journeys
        self.playlist_changes = playlist_changes
        self.ring_on = ring_on
        self.ring_choices = ring_choices
        self.ring_place = ring_place
        # What the last turn to set any timer or alarm set, as (kind, id) pairs for Clock.ring_on, for "put
        # that on the Pi" - those of them asked about, which "that" then is - when, as it isn't one
        # set long ago either - and whether the next one set is a new turn's.
        self.just_set: List[Tuple[str, int]] = []
        self._just_asked: List[Tuple[str, int]] = []
        self._just_set_at = 0.0
        self._set_in_new_turn = False
        # Where the reminder waiting to be named goes off - see name_reminder.
        self._unnamed_place: Optional[RingPlace] = None
        self.room_of = room_of
        self.room_players = room_players or (lambda: [self.music])
        self.mover = mover
        self.music_asked = music_asked
        self.move_left = move_left
        self.elsewhere = elsewhere
        self.spoken_name = spoken_name
        self.settled = settled
        self.notes = notes
        self.notes_offered = notes_offered
        self.computer = computer
        self.device = device
        self.at_pc = at_pc
        self.pc_name = pc_name
        self.microphone = microphone
        self.approvals = approvals
        self.conversation = conversation
        self.muted = muted
        self.converses = converses
        self.noted = noted
        self.updater = updater
        self.plans = plans
        self.helper = helper
        self.article = article
        self.settings = settings
        self.no_music = no_music
        # Which open conversation the turn being answered was heard in, as OpenConversation numbers them,
        # while the session answers one of a conversation's (see Session._reply_to): what the turn asks
        # of its conversation - its end, the bigger model, the write-up - is asked of that one, never of
        # another begun at the satellite since. None the rest of the time - an ordinary request, a routine
        # run by itself, Home Assistant - for whichever is on here.
        self.turn_conversation: Optional[int] = None
        # The music's level before "mute", for "unmute" to put it back to - see _mute_music.
        self._level_before_mute: Optional[int] = None
        # What was last asked, and what the assistant said - or the last alert, and
        # all of it - for "send that to my phone". Kept up to date by the Conversation.
        self.last_answer: Optional[Tuple[str, str]] = None
        # The last playlist, calendar or settings change, for "undo that" - see _keep_or_note. Shared by every
        # satellite when the brain gives it: with the PC and the Pi in one room, "cancel the dentist" at
        # one and "add milk" at the other would otherwise leave "undo that" at the first putting it back.
        self.last_change = last_change if last_change is not None else LastChange()
        self.rang = rang if rang is not None else RangLately()
        self.driving = driving
        self.tell_phone = tell_phone
        self.phone = phone
        self.at_phone = at_phone
        self.at_home = at_home
        self.usual_way = usual_way
        self.say_after = say_after
        # The phone numbers she said last here, in their one form, whose they are if that is known, and when, for "call them"
        # - see number_said.
        self._numbers: List[str] = []
        self._numbers_of = ""
        self._numbers_at = 0.0
        # What he said this turn, set by the Conversation.
        self.his_words = ""
        # Whether "Let me check." has been said in this turn.
        self._checked = False
        # The thread answering something the user said aloud here, while it is: not a routine's step, nor
        # what was typed. Set by the Conversation - see asked_aloud.
        self.asked_aloud_on: Optional[int] = None

    def asked_aloud(self) -> bool:
        """
        Whether what this thread is doing was asked by the user aloud here, just now - so the one asked for
        a yes is the one who hears the question. By thread, as another satellite's request, or the settings
        page's, may come while one here is answered.
        """
        return self.asked_aloud_on == threading.get_ident()

    def _phone_asked_at(self):
        """
        The phone the user asked this at, aloud and just now, which may then be asked where it is and have a map
        app opened on it - or None. What a routine does or somebody types does neither, as nobody may be there.
        """
        return self.phone if self.asked_aloud() else None

    # Calling a number from the user's phone - see docs/decisions/0060

    def number_said(self, words: str, offers: bool = True) -> Optional[Action]:
        """
        Told what is about to be said here in answer to the user, to know the phone numbers in it for "call them".

        Args:
            words: All of it.
            offers: Whether he may be asked now whether to call.

        Returns:
            What a yes to SHALL_I_CALL does, if that is to be asked: he said this aloud at a phone which can call, and
            there is one number in the words and no other, and it may be called. Else None.
        """
        numbers = phone_numbers.found(words)
        if not numbers:
            return None
        self._note_numbers(numbers, self._numbers_of if numbers == self._numbers else "")
        phone = self._phone_asked_at()
        if not offers or phone is None or not phone.knows_calls or len(numbers) > 1 or not phone_numbers.may_call(numbers[0]):
            return None
        return self._to_call(numbers[0], self._numbers_of)

    def _note_numbers(self, numbers: List[str], of: str) -> None:
        """Notes the numbers she says, and whose they are, or ""."""
        self._numbers, self._numbers_of, self._numbers_at = numbers, of, time.monotonic()

    def number_waits(self) -> bool:
        """Whether "call them" may mean a number: this is a phone which can call, and she said one here a moment ago."""
        return (self.phone is not None and self.phone.knows_calls and bool(self._numbers)
                and time.monotonic() - self._numbers_at <= NUMBER_LASTS)

    @staticmethod
    def _to_call(number: str, name: str) -> Action:
        """What a yes to "Shall I call them?" does, for as long as it is one."""
        return Action("call_number", {"number": number, "name": name, "until": time.monotonic() + CALL_ASKED_FOR})

    def _ring_on_satellite(self) -> Optional[str]:
        """Returns the satellite a timer or alarm set now rings on - None if the user isn't at one in particular."""
        return self.ring_on(self.satellite) if self.satellite else None

    def new_turn(self) -> None:
        """Told as each turn's actions are about to run, so what one turn set is told from what the last did."""
        self._set_in_new_turn = True
        self._checked = False

    def _place_for(self, where: Optional[str]) -> Tuple[Optional[RingPlace], Optional[Dict]]:
        """
        Where a timer or alarm about to be set goes off.

        Args:
            where: The user's words for it, or None if they didn't say.

        Returns:
            The RingPlace and None - or None and the question to ask first, when the words name more than one.
        """
        problem = None
        if where:
            name, problem = self.ring_place(where, self.satellite)
            if not problem:
                return RingPlace(name, said=True), None
            if problem.endswith("?"):
                return None, {"success": False, "message": problem}
        choices = self.ring_choices(self.satellite) if self.satellite else None
        usual = self._ring_on_satellite() if choices is None else self.satellite
        if not problem:
            return RingPlace(usual, choices=choices or {}), None
        # Set all the same, and they're told where: refused, a reminder would be lost. Where it would have
        # been with no place said, unless that isn't running either, when it's kept in front of them.
        if usual != self.satellite and self.ring_place(usual, self.satellite)[1]:
            usual = self.satellite
        return RingPlace(usual, because=problem), None

    def _placed(self, kind: str, result: Dict, place: RingPlace) -> Dict:
        """
        Notes what was just set, and adds to what's said of it where it goes off: the question, if the
        user is asked, or that it isn't where they are.

        Args:
            kind: "alarm", or "timer" for a timer or reminder.
            result: What the clock returned.
            place: Where it was set to go off.

        Returns:
            result, with whatever is said of the place added - as it is if nothing was set.
        """
        if not result.get("success"):
            return result
        item = (kind, result.get("id"))
        if self._set_in_new_turn:
            self.just_set, self._just_asked, self._set_in_new_turn = [], [], False
        self.just_set.append(item)
        if place.choices:
            self._just_asked.append(item)
        self._just_set_at = time.monotonic()
        if place.choices:
            places = listed([self.spoken_name(name) for name in place.choices], "or")
            return {**result, "question": f"Should it go off on {places}?",
                    "ask_first": WhereItGoesOff(places=place.choices, here=self.satellite, items=(item,))}
        if place.because:
            there = "here" if place.satellite == self.satellite else f"on {self.spoken_name(place.satellite)}"
            return {**result, "message": f"{result['message']} {place.because}, so it'll go off {there}."}
        if place.said and place.satellite != self.satellite:
            # Said back even of one in the room, as they chose it.
            return {**result, "message": f"{result['message']} It'll ring on {self.spoken_name(place.satellite)}."}
        return self._say_where_it_rings(result, place.satellite)

    def stop_reaches(self) -> List[Optional[str]]:
        """
        Every satellite whose ringing a "stop" said here reaches, this one first: those in its room,
        which is all the user can hear, and the one what's set here rings on. A computer hands its
        timers to a Pi, which may well be beside it with nothing to say so - a room is only known
        from Home Assistant - and "stop" at the computer then found nothing going off while the Pi rang.

        Returns:
            Their names - or [None], for anywhere, if the user isn't at one in particular.
        """
        if not self.satellite:
            return [None]
        room = self.room_of(self.satellite)
        try:
            ring = self._ring_on_satellite()
        except (OSError, ValueError) as e:
            # As Brain.room_of does: a stop mustn't fail for it, and its room is still reached.
            logger.warning(f"Couldn't read the satellites for where the {self.satellite} satellite's timers ring, "
                           f"so a stop there reaches its room: {e}")
            return room
        # And wherever else the user may have had it go off, from a phone at home.
        return list(dict.fromkeys([*room, ring, *(self.ring_choices(self.satellite) or ())]))

    def _say_where_it_rings(self, result: Dict, ring: Optional[str]) -> Dict:
        """
        Adds where it will ring to what was said of a timer or alarm just set, if that's
        another room than the user is in - they can't hear it there, so they're told.

        Args:
            result: What the clock returned.
            ring: The satellite it was set to ring on.

        Returns:
            result, with " It'll ring on the Pi." on its message if it was set and rings on a
            satellite which isn't in the room of the one asked - by what Nova calls it
            elsewhere, not its machine name.
        """
        if not result.get("success") or ring is None or ring in self.room_of(self.satellite):
            return result
        return {**result, "message": f"{result['message']} It'll ring on {self.spoken_name(ring)}."}

    @classmethod
    def tools(cls) -> Dict[str, Callable]:
        """Every tool, by name, in the order they're declared."""
        return {name: member for name, member in vars(cls).items() if hasattr(member, "tool")}

    def tool_schemas(self) -> List[Dict]:
        """
        The tools to offer the model, in the API's format - only those which can
        actually work, so it isn't invited to call one that can only fail, and not
        those which are only for the local commands and the offline fallback - nor one
        which would only say it's done already (see _done_already).
        """
        done = self._done_already()
        # A full memory would only refuse it - Claude is told so instead (see LLMHandler._system_prompt).
        if self.memory is not None and self.memory.full():
            done = done + ["remember"]
        told = {name: method.tool for name, method in self.tools().items()}
        told["hand_over"] = self._hand_over_told()
        told["journey"] = self._journey_told()
        if getattr(self.phone, "knows_calls", False):
            told["call_place"] = {**told["call_place"], "description": told["call_place"]["description"] + CALLS_NEAR_HIM}
        return [{"name": name,
                 "description": (self._described(told[name]["description"])
                                 + (self._activities_told() if name == "get_activity" else "")
                                 + (self._teams_told() if name == "get_football" else "")
                                 + (self._find_my_told() if name == "find_device" else "")),
                 "input_schema": {"type": "object", "properties": told[name]["parameters"],
                                  "required": told[name]["required"]}}
                for name, method in self.tools().items()
                if method.tool["for_model"] and self._available(method) and name not in done]

    def _done_already(self) -> List[str]:
        """
        The tools which work but would only say it's done already, in a conversation on here: its
        start, and its write-up while it's being written. Run by his words they still say so.
        """
        number = self.conversation.number_at(self.satellite) if self.conversation is not None else None
        if number is None:
            return []
        # Called again for his first turn in one, the start swallowed the turn with "Okay." (30 Nov).
        done = ["start_conversation"]
        # Else Claude offers to write up what's being written, and a yes only gets "I'm already writing it up."
        if self.plans is not None and self.plans.writing(number):
            done.append("write_up_plan")
        return done

    def _activities_told(self) -> str:
        """
        The user's activities, named as Google has them, to end get_activity's description -
        " The user's activities: Uni and Work." - or nothing while there are none. In order,
        so a list Google gives in another order doesn't change the tools, and the API's cache.
        One named by an email address, switched on as an activity, is never told - a person's
        calendar shared with the user is named by their address.
        """
        names = sorted((calendar["name"].strip() for calendar in self.calendar.activity_calendars().values()
                        if not named_by_address(calendar)), key=str.lower)
        if not names:
            return ""
        return f" The user's activities: {names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]}."

    def _teams_told(self) -> str:
        """
        The teams the user follows, named as Home Assistant has them, to end get_football's
        description - " The user follows: England, Liverpool and Stevenage." - or nothing while
        there are none. In order, so a change in the order Home Assistant lists them in doesn't
        change the tools, and the API's cache. Only what the last good read found, so a request
        isn't held up for a call to Home Assistant, and none are told while it can't be read.
        """
        names = sorted((name.strip() for name in self.football.names() if name.strip()), key=str.lower)
        if not names:
            return ""
        return f" The user follows: {names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]}."

    def _helper_changes(self) -> bool:
        """Whether there's a helper which makes changes now, and not only looks. Never raises, as _helper_can_told."""
        try:
            return getattr(self.helper, "may_change", False) is True
        except Exception:
            logger.exception("Whether the helper makes changes couldn't be read for Claude")
            return False

    def _helper_uses_websites(self, handing_over: bool = False) -> bool:
        """
        Whether there's a helper which is given jobs for websites: as Claude is told now or, with handing_over, for a
        job Claude has already said is one - see Helper.sends_websites. Never raises, as _helper_can_told.
        """
        try:
            return getattr(self.helper, "sends_websites" if handing_over else "uses_websites", False) is True
        except Exception:
            logger.exception("Whether the helper uses websites couldn't be read for Claude")
            return False

    def _hand_over_told(self) -> Dict:
        """
        What Claude is told of hand_over, which goes by whether the helper only looks or makes changes as well, and
        by whether it uses websites.
        """
        told, left_out = type(self).hand_over.tool, () if self._helper_uses_websites() else ("websites",)
        if self._helper_changes():
            told = {**told, "description": CHANGING_HAND_OVER["description"],
                    "parameters": {**told["parameters"], **CHANGING_HAND_OVER["parameters"]},
                    "required": CHANGING_HAND_OVER["required"]}
        else:
            # Just after a start it isn't known yet, and a change handed over then is to be said back as well.
            left_out += CHANGING_ONLY if self._helper_known() else ("about_nova",)
        return {**told, "parameters": {name: schema for name, schema in told["parameters"].items()
                                       if name not in left_out}}

    def _journey_told(self) -> Dict:
        """What Claude is told of journey: that it can open the way there only at a phone, where it can."""
        declared = type(self).journey.tool
        if self.phone is not None:
            return {**declared, "description": declared["description"] + JOURNEY_OPENS}
        return {**declared, "description": declared["description"] + JOURNEY_ONLY_SAID,
                "parameters": {name: schema for name, schema in declared["parameters"].items() if name != "open_in"}}

    def _helper_known(self) -> bool:
        """Whether the helper has said what it does. Never raises, as _helper_can_told: True if it can't be read."""
        try:
            return bool(self.helper.takes())
        except Exception as e:
            logger.warning(f"Whether the helper has said what it does couldn't be read for Claude: {type(e).__name__}")
            return True

    def _described(self, description: str) -> str:
        """A tool's description, with what the helper can do put where hand_over has room for it."""
        return description.replace("{can}", self._helper_can_told()) if "{can}" in description else description

    def _helper_can_told(self) -> str:
        """
        What the helper can do now, for hand_over's description, as it last said - or, before it has answered,
        that it looks into things and nothing else, unless it's known to make changes. What it can do on websites
        comes after that, and only while it's given jobs for them, or Claude would hand one over as any other look.
        The helper's text is kept as it is while it doesn't change, so the tools, and the API's cache of them, don't
        change from one request to the next. Never raises, as it's read with every request to Claude.
        """
        can, web = self._said_by_helper("can"), self._said_by_helper("can_web") if self._helper_uses_websites() else ""
        if not can:
            can = "look into things" + (" and change them." if self._helper_changes() else
                                        "." if web else ", and nothing else.")
        return f"{can} {web}" if web else can

    def _said_by_helper(self, name: str) -> str:
        """A sentence of the helper's on what it can do, with its full stop, or "" for none. Never raises."""
        try:
            said = getattr(self.helper, name, "")
        except Exception:
            logger.exception("What the helper can do couldn't be read for Claude")
            said = ""
        said = said.strip() if isinstance(said, str) else ""
        return said if not said or said[-1] in ".!?" else said + "."

    def _find_my_told(self) -> str:
        """
        The devices Google's Find My has, to end find_device's description - " Home Assistant's Find
        My has: Galaxy S24 and Wallet." - or nothing while it has none. Their names as said
        aloud, without an owner's (see devices.FindMyDevice), in order, so the tools, and the API's
        cache, don't change with the order Home Assistant gives them in. From the registry's snapshot
        alone, so a request isn't held up - and read with every request to Claude, so nothing here
        may lose the turn.
        """
        try:
            names = self.home.find_my_names()
        except Exception as e:
            logger.warning(f"Couldn't read Find My's devices for Claude ({type(e).__name__}): {e}")
            return ""
        said = sorted({FindMyDevice.from_home({"device": "", "name": name}).said for name in names}, key=str.lower)
        if not said:
            return ""
        return f" Home Assistant's Find My has: {listed(said, 'and')}."

    @classmethod
    def private_tools(cls) -> List[str]:
        """
        The tools whose answers are the user's alone - where their phone is - which Claude's
        history never has, and whose local rules are matched even when Nova is listening for
        an answer (see Conversation.handle).
        """
        return [name for name, method in cls.tools().items() if method.tool["private"]]

    @classmethod
    def routine_refusals(cls) -> Dict[str, str]:
        """
        The tools a routine's step never runs, each with what's said in its place - see Conversation._run.
        A routine may run by itself, at its time or from the settings page, with nobody there.
        """
        return {name: method.tool["not_in_routines"] for name, method in cls.tools().items()
                if method.tool["not_in_routines"]}

    @classmethod
    def last_answer_tools(cls) -> Dict[str, str]:
        """
        The tools which use what Nova last said unless they're given the words, each with the parameter those go
        in. Called before Claude has its answer, one would use the answer before it - so it's asked to call it again
        with the words, once it has them (see LLMHandler._answered).
        """
        return {name: method.tool["last_answer"] for name, method in cls.tools().items() if method.tool["last_answer"]}

    def read_tools(self) -> List[str]:
        """
        The tools which only read something for the model to answer from - see
        LLMHandler.process_query, which sends their answers back to it.
        """
        return [name for name, method in self.tools().items() if method.tool["reads"]]

    def _available(self, method: Callable) -> bool:
        needs = method.tool["needs"]
        if needs is None:
            return True
        return any(self._set_up(name) for name in ((needs,) if isinstance(needs, str) else needs))

    def _set_up(self, name: str) -> bool:
        """
        Whether the part of the assistant a tool needs is there - for the computer, one which opens things,
        and for notes, a satellite which saves them, whichever one the user is talking to - and for the
        computer's own microphone, being at one which can mute it - and for the Mac's power, being at a Mac -
        and for conversations, their being switched on and the user being at a satellite which knows them,
        and for ending one, its being on at this satellite, and for thinking harder, its being allowed to
        move up by itself and not already being up - and for a drive, this being a phone which is on one, and
        for where the user is, a phone which can say.
        """
        if name == "conversation_open":
            return self.conversation is not None and self.conversation.on_at(self.satellite)
        if name == "plans":
            # Written up from a conversation, so only in one here, and only while plans are ready.
            return (self.plans is not None and self.plans.ready and self.conversation is not None
                    and self.conversation.on_at(self.satellite))
        if name == "plans_list":
            # Offered while there are plans to be set up, so that "not ready" can be said.
            return self.plans is not None
        if name == "think_harder":
            # Claude's own way up, so only to one which is on here, may be moved by it and isn't up already.
            # His words move it whatever the setting says, by use_bigger_model.
            return (self.conversation is not None and self.conversation.on_at(self.satellite)
                    and self.conversation.switch_itself and not self.conversation.bigger)
        if name == "mac":
            # At a Mac, whether or not he lets it open things.
            return self.computer is not None and self.computer.is_mac()
        if name == "computer_mic":
            # Only at a computer which said it can reach Windows' volume, whatever it opens.
            return self.computer is not None and self.computer.has_microphone()
        if name == "helper":
            # With an address and a key, whatever else it has: without them nothing could be handed over.
            return self.helper is not None and bool(self.helper.set_up)
        if name == "drive":
            return self.driving is not None and self.driving.on(self.satellite)
        if name == "phone_place":
            return self.phone is not None
        part = getattr(self, name)
        if name == "conversation":
            return part is not None and self.satellite is not None and part.enabled and self.converses()
        if name == "computer":
            return part is not None and part.offered()
        if name == "notes":
            return part is not None and self.notes_offered()
        return part is not None

    def _unavailable(self, name: str) -> str:
        """
        What's said for a tool whose part isn't there, by the part - see UNAVAILABLE. For conversations
        switched on, at a satellite which doesn't know them, that it needs updating rather than that
        they're switched off.
        """
        if (name == "conversation" and self.conversation is not None and self.satellite is not None
                and self.conversation.enabled and not self.converses()):
            return NEEDS_UPDATING
        if name == "music":
            return self._no_music()
        if name in ("plans", "plans_list"):
            return self._plans_unready()
        return UNAVAILABLE[name]

    def _plans_unready(self) -> str:
        """
        Why a plan can't be written up or listed: the vault not set up - or, with it set up, plans switched
        off, or no conversation on here to write one up from.
        """
        if self.plans is None or not self.plans.set_up:
            return UNAVAILABLE["plans"]
        if not self.plans.ready:
            return PLANS_OFF
        return UNAVAILABLE["conversation_open"]

    def _no_music(self) -> str:
        """What's said when music is asked for and there's no player: why, where that's known."""
        return self.no_music() if self.no_music is not None else UNAVAILABLE["music"]

    def execute(self, action: Optional[Action]) -> ActionResult:
        """
        Runs an action.

        Args:
            action: What to do, or None if nothing was asked for.

        Returns:
            What came of it.
        """
        if action is None:
            return ActionResult(False)

        method = self.tools().get(action.tool)
        if method is None:
            # The model can ask for any tool by name, offered or not, so one it made up
            # is refused here.
            logger.warning(f"Unknown tool: {action.tool}")
            return ActionResult(False, "I don't know how to do that yet.")
        if action.from_model and not method.tool["for_model"]:
            # Nor can it run one it wasn't offered: control_home passes free text on to
            # Assist, and only the local commands and the offline fallback may use it.
            logger.warning(f"Refused {action.tool}, which the model isn't offered")
            return ActionResult(False, "I can't do that.")
        if not self._available(method):
            needs = method.tool["needs"]
            return ActionResult(False, self._unavailable(needs if isinstance(needs, str) else needs[0]))

        # Only the parameters the tool takes are passed on, so a stray one the model
        # made up can't stop it running. A tool which takes from_model is told whether the
        # model asked for it, which is never the model's to say.
        accepted = list(inspect.signature(method).parameters)[1:]
        params = {name: value for name, value in action.params.items() if name in accepted and name != "from_model"}
        if "from_model" in accepted:
            params["from_model"] = action.from_model
        reply = method(self, **params)
        self._keep_or_note(method, reply)
        return reply if isinstance(reply, ActionResult) else ActionResult.from_reply(reply)

    def _keep_or_note(self, method: Callable, reply: Union[Dict, ActionResult]) -> None:
        """
        Keeps a change which has just been made for "undo that", or notes that something
        else was done since the last one - "undo that" only reaches a change which was
        the last thing done, so it never takes back the dentist when "that" was the milk.

        A change says how to take it back with an "undo" in its reply, which only a success
        has. A failure changed nothing, so it leaves the slot as it was - "add this to Gym"
        refused leaves the add before it undoable - and so does a tool which doesn't change
        anything, however it says what it found: "what's on Thursday?" after "cancel the
        dentist" leaves that undoable. A tool may answer with an ActionResult of its own,
        whose ok counts as success but which can't carry an undo.

        Args:
            method: The tool.
            reply: What it answered.
        """
        # Undoing touches nothing more: taking the change emptied the slot if it worked, and a
        # refusal - "I've left it" - leaves it as it was, to be said the same again. Whatever an
        # undo's reply holds, it is never kept: an undo can't itself be undone.
        if method is ActionExecutor.undo_last_change:
            return
        if isinstance(reply, ActionResult):
            succeeded, undo = reply.ok, None
        else:
            succeeded, undo = bool(reply.get("success")), reply.get("undo")
        if not succeeded:
            return
        if callable(undo):
            self.last_change.keep(undo)
        elif method.tool["changes"] and not method.tool["reads"]:
            self.last_change.note_other()

    def _approved(self, description: str, do: Callable[[], Dict], tool: Callable, undone: str,
                  fresh: bool = False) -> Dict:
        """
        Does a big action once he's approved it, the tool having found what it will do - see
        approvals.py. Every way to the tool comes here, local commands, Claude, routines alike,
        as it's the tool that asks; "undo that" of Nova's own change never does.

        Args:
            description: What it will do, as he's shown it - "Remove 'Dentist', Tue 25 Nov 10:00".
            do: Does it, giving the tool's reply.
            tool: The tool, for keeping what it did once approved for "undo that" - see _keep_or_note.
            undone: What it wasn't, said if he never answers - "removed Dentist".
            fresh: Whether it needs an answer of its own, which the trust window never gives.

        Returns:
            do's reply when the trust window is open; else the words saying where to look, its
            outcome said later where he asked, and noted for Claude there - or, with no Approvals
            or no way to approve, that it needs a way first, and nothing is done.
        """
        if self.approvals is None:
            return {"success": False, "message": NO_WAY}
        return self.approvals.gate(description, do, self.satellite,
                                   done=lambda reply: self._keep_or_note(tool, reply), ended=self.noted,
                                   undone=undone, fresh=fresh)

    # Settings - see voice_settings.py

    # Only ever read, by Claude, to answer from, or for the key of the one to change.
    @tool(
        "Read your own settings: what each is set to and what it may be. For 'what's the snooze set to?', and "
        "always before change_setting, for the setting's key. Also whenever the user wants you to behave "
        "differently from now on, such as 'stop asking me follow-up questions': a setting may do it, and saying "
        "you will changes nothing. Volumes, lights, alarms and music have tools of their own.",
        needs="settings",
        reads=True,
    )
    def read_settings(self):
        return {"success": True, "message": self.settings.listed()}

    @tool(
        "Change one of your own settings from now on, for 'change the snooze to 5 minutes', 'turn off your chime' "
        "or 'start quiet hours at 10'. Call read_settings first. Only when the user asks for the setting itself "
        "to change, never for something just this once, nor for a volume, a light, a timer or music. If no setting "
        "is plainly the one they mean, say so or ask which, and change nothing. What changed is said for you, so "
        "just reply 'Okay.'",
        needs="settings",
        required=["setting", "value"],
        setting={"type": "string", "description": "Its key from read_settings, e.g. 'timers.snooze_minutes'."},
        value={"type": "string", "description": (
            "What to set it to, as read_settings says it may be: 'on' or 'off', a number in the setting's own unit, "
            "one of its choices, or a time as HH:MM.")},
    )
    def change_setting(self, setting: Optional[str] = None, value: Any = None):
        # What loosens a guard needs an OK of its own, as on the page: one given a minute ago was for something else.
        return self.settings.change(
            setting, value, who=f"voice at {self.satellite or 'no satellite'}",
            approve=lambda description, do: self._approved(description, do, ActionExecutor.change_setting,
                                                           "changed that setting", fresh=True))

    # Run in place of Claude's change_setting when it had read something from outside first - see
    # LLMHandler._only_as_asked - as a download is offered.
    @tool(
        "Ask before changing one of Nova's settings, for a plain yes.",
        needs="settings",
        required=["setting", "value"],
        for_model=False,
        changes=False,
        setting={"type": "string", "description": "Its key, as Claude gave it."},
        value={"type": "string", "description": "What to set it to, as Claude gave it."},
    )
    def offer_setting(self, setting: Optional[str] = None, value: Any = None):
        asked = self.settings.question(setting, value)
        if asked["success"]:
            asked["ask_first"] = Action("change_setting", {"setting": setting, "value": value})
        return asked

    # Updating

    @tool(
        "Update Nova on every machine, the brain from GitHub and then each satellite, for 'update yourself' or "
        "'update Nova'. It asks the user's OK first. What is said is said for you, so just reply 'Okay.'",
        needs="updater",
        not_in_routines="A routine can't update Nova: ask me yourself.",
    )
    def update_nova(self):
        return self._approved("Update Nova on every machine", self.updater, ActionExecutor.update_nova, "updated")

    # A drive - see driving.py

    # Never the model's to call, whatever it says it heard: only Conversation runs it, for a plain yes said
    # in the very next turn.
    @tool(
        "Do the big action which was just read back on a drive, on the user's yes.",
        for_model=False,
        required=["id"],
        not_in_routines="A routine can't say yes for you.",
        id={"type": "string", "description": "What was read back."},
    )
    def do_it_aloud(self, id: Optional[str] = None):
        do = self.driving.take(self.satellite, id) if self.driving is not None else None
        if do is None:
            # Said too late, or he stopped or ended the drive in between.
            return {"success": False, "message": "I haven't done that. Ask me again."}
        return do()

    @tool(
        "End hands-free on the user's phone (the user may still say driving mode), for when they say they're done "
        "driving or walking, or don't want you listening any more, in any words. What happened is said for you, so just reply 'Okay.'",
        needs="drive",
        not_in_routines="A routine can't end hands-free. Tell me yourself.",
        changes=False,
    )
    def end_driving_mode(self):
        self.driving.end(self.satellite)

        def tell():
            self.tell_phone("drive", on=False, big=False, why="said")
            return {"success": True, "message": ""}

        # The phone lets go of the link once told, so only when this has been heard.
        return {"success": True, "message": DRIVE_OVER, "after_said": tell}

    @tool(
        "Give the user's walk as long again, on their yes to being asked.",
        needs="drive",
        for_model=False,
        not_in_routines="A routine can't say yes for you.",
        changes=False,
    )
    def walk_longer(self):
        self.tell_phone("drive_longer")
        return {"success": True, "message": "Okay."}

    # Music

    def _music_offline(self) -> Optional[Dict]:
        """
        Says so straight away, rather than after its timeouts, when the music needs
        the internet and there's no network - see network.py. Never with no player, which
        is what's said then.
        """
        if self.music and getattr(self.music, "needs_internet", True) and not network.online():
            name = getattr(self.music, "name", "The music")
            return {"success": False, "message": f"{name} needs the internet, and I can't reach it right now."}
        return None

    def _others_in_room(self) -> List:
        """The music players of the rest of the user's room - none, for a satellite in a room of its own."""
        return [player for player in self.room_players() if player and player is not self.music]

    def _playing_in_room(self) -> List:
        """
        The music players to pause: every one in the user's room playing now, this
        one's first - or, with none playing, this one alone, as before there were rooms.
        The room's music is held while the user is heard, so what's playing is what was
        playing as they spoke - see Session._converse. Not their volume, which is only
        this one's (0034).
        """
        others = self._others_in_room()
        if not others:
            return [self.music]
        playing = [player for player in [self.music] + others if player and player.was_playing()]
        return playing or [self.music]

    def music_waits(self) -> bool:
        """Whether this satellite's own music is paused and could be carried on, and wasn't playing as the user spoke."""
        return (self.music is not None and hasattr(self.music, "has_music") and self.music.has_music()
                and not self.music.was_playing())

    def music_playing(self) -> bool:
        """Whether any of Nova's music in the user's room was playing as they spoke - see _playing_in_room."""
        return any(player and player.was_playing() for player in [self.music] + self._others_in_room())

    def _resumes(self):
        """
        The music player a bare "play" or "resume" carries on: this one, if it has music
        paused - else the first in the user's room which has - else this one, as before
        there were rooms.
        """
        others = self._others_in_room()
        if not others or self._has_paused_music(self.music):
            return self.music
        return next((player for player in others if self._has_paused_music(player, elsewhere=True)), self.music)

    def _song_player(self):
        """
        The music player whose song a playlist change is about: the first in the user's room which is
        playing, as pausing acts on it - else the one a bare "play" would carry on, which has music paused,
        whoever paused it - else this one.
        """
        playing = next((player for player in [self.music] + self._others_in_room() if player and player.was_playing()),
                       None)
        return playing or self._resumes()

    @staticmethod
    def _has_paused_music(player, elsewhere: bool = False) -> bool:
        """
        Whether a music player has music paused to carry on with - not music only held
        while the user is heard, which carries on by itself.

        Args:
            player: The music player.
            elsewhere: True for another satellite's than the one spoken to. A player which
                plays on its own, as Feishin does, keeps a queue paused however old, so for
                another satellite it counts only if its has_music says it's fresh (0046 point 4).
        """
        if player.was_playing():
            return False
        now = player.now_playing()
        # Spotify says what the account plays anywhere, so only its own speaker's counts.
        if not (bool(now) and not now.get("playing") and now.get("here", True)):
            return False
        return not (elsewhere and getattr(player, "plays_on_its_own", False)) or player.has_music()

    @tool(
        "Play music. Correct any obvious mis-transcriptions of artist or song names "
        "before calling, since the user's speech may have been misheard. Use this for "
        "requests to play a song, artist, album or genre, and to resume music that was "
        "paused.",
        needs="music",
        query={
            "type": "string",
            "description": (
                "What to play, spelled correctly, e.g. 'Gooba by 6ix9ine' or 'Drake'. "
                "Always include the artist as 'title by artist' when you know it, for "
                "albums as well as songs, e.g. 'The Chronic by Dr. Dre' - the search "
                "is far more accurate with it, and a title alone often finds the "
                "wrong record. Leave this out entirely for a bare 'play', 'resume' or "
                "'unpause', which means carry on with whatever was playing - don't "
                "ask the user what they want in that case."
            ),
        },
        search_type={
            "type": "string",
            "enum": ["track", "artist", "album", "playlist"],
            "description": (
                "What the query names: a specific song, an artist, an album, or "
                "a genre or mood to find a playlist for. Only use 'album' if the "
                "user actually says the word album - otherwise a title is taken "
                "as a song, even when you know it's also an album."
            ),
        },
        on=ON_ANOTHER_SATELLITE,
    )
    def play_music(self, query: Optional[str] = None, search_type: Optional[str] = None, on: Optional[str] = None):
        other, failure = self._named(on)
        if not query and (other is not None or failure is not None):
            # Nothing new to play, so it's the music playing now which is wanted there - and it's the
            # brain's to say if it can't go: "The PC isn't connected, so the music's staying on the Pi.",
            # rather than the lookup's "The PC isn't connected.".
            moved = self.move_music(on)
            if not moved.get("nothing_to_move"):
                return moved
            # With none anywhere to move, "play something on the PC" means the PC's own bare "play": it
            # carries on or plays the liked songs, which is said where he is as any play elsewhere is. It's
            # the lookup which says why if there's no PC to play on, not "There's no music to move.".
            if other is None:
                return failure
            return self._play_on(other, "play_music", {"query": None, "search_type": search_type}, on)
        if failure:
            return failure
        if other is not None:
            return self._play_on(other, "play_music", {"query": query, "search_type": search_type}, on)
        if not query:
            # Carries on whatever is paused in the user's room - see _resumes.
            self.music_asked(False)
            player = self._resumes()
            return self._music_offline() or self._until_the_conversation_ends(
                player, player.play(None, search_type=search_type))
        # With a download to offer, Nova's Navidrome player counts a song by another artist, or one
        # sharing only a word of the title, as missing, so the song asked for is offered.
        offering = (isinstance(self.music, NavidromeChooser) and self.downloads is not None
                    and self.downloads.offers())
        reply = self.play_without_offer(query, search_type, offering)
        # Navidrome hasn't got it - not merely couldn't be asked - so it's offered for
        # download instead, if it can be.
        if reply.get("missing") and self.downloads is not None:
            return self.downloads.offer(query, search_type) or reply
        return self._until_the_conversation_ends(self.music, reply)

    def play_without_offer(self, query: Optional[str] = None, search_type: Optional[str] = None,
                           offering: bool = False) -> Dict:
        """
        Plays something as play_music does, but never offers to download what Navidrome
        hasn't got - for the settings page, where nobody is listening for a yes.

        Args:
            query: What to play, or None to carry on.
            search_type: What the query names, as play_music takes it.
            offering: Whether play_music will offer a download of what Navidrome hasn't got - only
                for a Navidrome player, which then plays only the song asked for (see NavidromeChooser.songs_for).

        Returns:
            What the music player says - or that there's no music, with no player (one a change of
            "Play music in" couldn't make, say).
        """
        if not self.music:
            return {"success": False, "message": self._no_music()}
        self.music_asked(False)
        if offering:
            return self._music_offline() or self.music.play(query or None, search_type=search_type, offering=True)
        return self._music_offline() or self.music.play(query or None, search_type=search_type)

    @tool(
        "Play one of the user's own saved playlists, for requests like 'play my workout "
        "playlist'. The name is matched loosely, so pass it roughly as the user said it. "
        "Use play_music instead for songs, artists, or general genres the user doesn't "
        "have a playlist for.",
        needs="music",
        required=["name"],
        name={"type": "string", "description": "The playlist name as the user said it."},
        on=ON_ANOTHER_SATELLITE,
    )
    def play_playlist(self, name: str = "", on: Optional[str] = None):
        other, failure = self._named(on)
        if failure:
            return failure
        if other is not None:
            return self._play_on(other, "play_playlist", {"name": name}, on)
        self.music_asked(False)
        return self._music_offline() or self._until_the_conversation_ends(self.music,
                                                                          self.music.play_playlist(name or ""))

    def _until_the_conversation_ends(self, player, reply: Dict) -> Dict:
        """
        Keeps music just started during an open conversation here paused until it ends, on a player which
        plays what's asked for at once, whatever holds it, at a volume of its own - Spotify - where it would
        play through every reply and into the open microphone. The conversation's hold on it starts it as it
        ends (see Session._converse). Navidrome's waits for that hold by itself, and is let play quietly
        before the end instead (see Session._let_music_play); so would any player which takes a share.

        Args:
            player: The player which was asked.
            reply: What it said.

        Returns:
            The reply - or, once the music is kept, PLAY_WHEN_DONE in place of its "Playing ...", which it
            isn't. If it couldn't be paused, the reply as it was, as it's playing.
        """
        if (not reply.get("success") or hasattr(player, "set_share") or self.conversation is None
                or not self.conversation.on_at(self.satellite) or not player.hold_for_speech()):
            return reply
        return {"success": True, "message": PLAY_WHEN_DONE}

    @tool(
        "Download a song or an album the user hasn't got yet, for 'download X', 'get me X' or "
        "'download the album X by Y'. It only asks for it: nothing has downloaded when it answers, "
        "and Nova tells the user itself, usually a few minutes later, once it's in the library or "
        "couldn't be got - so never say it's downloaded or done. Correct obvious mis-transcriptions, "
        "and give it as 'title by artist' when you know the artist. Pass the title as the user said "
        "it: never add 'live', 'remix' or any other version unless they named it. For everything by "
        "an artist, call it with search_type 'artist' - it explains it can't.",
        needs="downloads",
        query={"type": "string", "description": "What to download, spelled correctly, e.g. 'Gooba by 6ix9ine'."},
        search_type={
            "type": "string",
            "enum": ["track", "album", "artist"],
            "description": (
                "Only 'album' if the user says the word album, and 'artist' for everything by "
                "an artist rather than one song or album."
            ),
        },
    )
    def download_music(self, query: Optional[str] = None, search_type: Optional[str] = None):
        return self.downloads.download(query, search_type, self.satellite, ended=self.noted)

    # Only ever run by the conversation, on the user's yes to an offer to download - so
    # Claude, which isn't offered it, can't skip looking in Navidrome first, nor download
    # what play_music only offered.
    @tool(
        "Download a song or album, once the user has said yes to having it downloaded.",
        needs="downloads",
        for_model=False,
        query={"type": "string", "description": "What to download, as the offer was made for it."},
        search_type={"type": "string", "enum": ["track", "album"], "description": "What it names, if anything."},
    )
    def request_download(self, query: Optional[str] = None, search_type: Optional[str] = None):
        return self.downloads.request(query, search_type, self.satellite, ended=self.noted)

    # Run in place of Claude's download_music when the user's own words never asked for a
    # download (see LLMHandler.process_query) - "okay" to "Want me to download it?"
    # isn't a plain yes, so it's asked again rather than taken for one.
    @tool(
        "Offer to download a song or album, for a plain yes.",
        needs="downloads",
        for_model=False,
        query={"type": "string", "description": "What to download, as Claude gave it."},
        search_type={"type": "string", "enum": ["track", "album", "artist"], "description": "What it names."},
    )
    def offer_download(self, query: Optional[str] = None, search_type: Optional[str] = None):
        return self.downloads.download(query, search_type, self.satellite, asked=False)

    # Only ever read, by Claude, to answer from - see Downloads.describe_waiting.
    @tool(
        "Read which downloads the user asked for are still on their way, for 'what's downloading?', "
        "'are you downloading anything?' or 'has my song downloaded yet?'. You get each one Nova is "
        "still waiting for, with how long ago it was asked for, to reply from. One isn't there once it "
        "has landed, couldn't be got, or Nova stopped watching for it.",
        needs="downloads",
        reads=True,
    )
    def downloads_waiting(self):
        return {"success": True, "message": self.downloads.describe_waiting()}

    @tool(
        "Play the user's new music, a playlist Nova makes each morning of the songs which came into their library "
        "lately, for 'find me something new', 'play me something new' or 'new music'. Use play_music for a song or artist "
        "they name, and whats_new to say what has come into the library lately rather than play it.",
        needs="music",
    )
    def find_new_music(self):
        playlist = ((self.config.section("new_music") if self.config else {}).get("playlist") or "").strip()
        if not playlist:
            return {"success": False, "message": NO_NEW_MUSIC_PLAYLIST}
        # Only Navidrome has it: Nova makes the playlist there, and Spotify's own aren't asked for. The one
        # Nova made plays, by the id it recorded, and none of his own of the same name; only before it has
        # made one under this name is it asked for by exact name, never a near miss.
        if not _plays_navidrome(self.music):
            return {"success": False, "message": NEW_MUSIC_NOT_ON_SPOTIFY}
        self.music_asked(False)
        playlist_id = self.new_music.playlist_id(playlist) if self.new_music else None
        if playlist_id:
            reply = self._music_offline() or self.music.play_playlist(playlist, exact=True, playlist_id=playlist_id)
        else:
            reply = self._music_offline() or self.music.play_playlist(playlist, exact=True)
        # Not there yet, which isn't the same as Navidrome not answering - that says so itself.
        if reply.get("missing"):
            return {"success": False, "message": NEW_MUSIC_MISSING}
        return reply

    # Only ever read, by Claude, to answer from. It looks in Navidrome as a download does.
    @tool(
        "Read what has come into the user's music library lately, for 'what's new this week?', 'what new music "
        "have I got?' or 'what came in this month?': how many albums and songs, and the artists with the most. "
        "You get the facts to reply from; answer only from them, in a sentence or two. To play new music "
        "instead, use find_new_music.",
        needs="downloads",
        reads=True,
        days={"type": "integer", "minimum": 1, "maximum": MOST_NEW_DAYS,
              "description": f"How many days back to look, from 1 to {MOST_NEW_DAYS}: 7 (the default) for this week, "
                             "30 for this month."},
    )
    def whats_new(self, days=None):
        try:
            days = max(1, min(MOST_NEW_DAYS, int(days)))
        except (TypeError, ValueError):
            days = DEFAULT_NEW_DAYS
        return self._new_in_library(days)

    def _new_in_library(self, days: int) -> Dict:
        """What came into Navidrome in the last days, as whats_new says it."""
        library = self.downloads.library()
        if library is None:
            return {"success": False, "message": f"That needs Navidrome, which isn't set up. {SET_UP_NAVIDROME}"}
        try:
            albums, whole = library.newest_albums(time.time() - days * 86400)
        except (requests.RequestException, NavidromeError, ValueError) as e:
            return {"success": False, "message": NavidromeLibrary._failure_message(e)}
        span = "day" if days == 1 else f"{days} days"
        if not albums:
            return {"success": True, "message": f"Nothing new has come into your library in the last {span}."}
        songs: Dict[str, int] = {}
        for found in albums:
            songs[found["artist"]] = songs.get(found["artist"], 0) + found["songCount"]
        total = sum(songs.values())
        top = sorted((artist for artist in songs if artist), key=lambda artist: (-songs[artist], artist.lower()))
        named = top[:MOST_NEW_ARTISTS]
        who = f" Most songs: {', '.join(named[:-1])} and {named[-1]}." if len(named) > 1 else (
            f" Most songs: {named[0]}." if named else "")
        # More than Navidrome was read for is only a lower bound.
        return {"success": True,
                "message": (f"{'' if whole else 'At least '}{len(albums)} album{'' if len(albums) == 1 else 's'} and "
                            f"{total} song{'' if total == 1 else 's'} have come "
                            f"into your library in the last {span}.{who}")}

    @tool(
        "Pause, skip, go back a track, start the current track again, or report what is "
        "currently playing. This tool never starts music: a bare 'play', 'resume' or "
        "'unpause' is play_music with no query.",
        # At a satellite with no player, as a phone with an older app, another's can still be named.
        needs=("music", "elsewhere"),
        required=["action"],
        action={
            "type": "string",
            "enum": ["pause", "skip", "previous", "restart", "current"],
            "description": (
                "'current' only answers a question about what is playing, like "
                "'what's this song' or 'who sings this' - never use it for an "
                "instruction to play something. 'pause' is for 'pause', 'stop' "
                "or 'be quiet'. 'skip' moves on to the next song, for requests like 'skip', "
                "'skip song', 'skip this one', 'next' or 'next song' - always "
                "call this rather than replying, since the user is asking for "
                "something to happen, not for an answer. 'previous' goes back to "
                "the song before this one, for requests like 'go back', 'last "
                "song' or 'previous track'. 'restart' plays the current song "
                "again from the beginning, for requests like 'play that again', "
                "'start it over' or 'rewind'."
            ),
        },
        on=ON_A_NAMED_SATELLITE,
    )
    def control_playback(self, action: Optional[str] = None, on: Optional[str] = None):
        other, failure = self._named(on)
        if failure:
            return failure
        if action == "pause" and _where(on):
            # As with none named: a move to the phone which is still on its way isn't wanted then.
            (other or self).music_asked(True)
        if other is not None:
            return self._control_on(other, action, on)
        if self.elsewhere is not None and _where(on):
            # This satellite, by name: its own music, whatever else plays in the room.
            return self._music_offline() or self._control(self.music, action)
        if action == "pause":
            return self.playback_here(action)
        # What the user hears, as pausing goes by - see _playing_in_room.
        return self._music_offline() or self._control(self._playing_in_room()[0], action)

    def playback_here(self, action: Optional[str] = None) -> Dict:
        """
        Does what control_playback does for a button - the settings page's, Home Assistant's - which
        is one satellite's: skipping, going back and the rest are of this satellite's own music and
        never of another's in the room. A pause is as a spoken one with no satellite named.

        Args:
            action: As control_playback takes it.

        Returns:
            Dict with 'success' and a 'message'.
        """
        offline = self._music_offline()
        if offline:
            return offline
        if action == "pause":
            self.music_asked(True)
            # Whatever is playing in the user's room - see _playing_in_room.
            results = []
            for player in self._playing_in_room():
                results.append(self._control(player, action))
            return results[0]
        return self._control(self.music, action)

    def _control(self, player, action: Optional[str]) -> Dict:
        """
        Pauses, skips, goes back, starts again or names the song on one music player.

        Args:
            player: The music player, or None if its satellite has none.
            action: As control_playback takes it.

        Returns:
            Dict with 'success' and a 'message'.
        """
        # Home Assistant's buttons come here directly, not as a tool needing music, so they find none
        # once a change of "Play music in" couldn't make a player. Nor may a satellite named have one.
        if not player:
            return {"success": False, "message": self._no_music()}
        if action == "pause":
            result = player.pause()
            # Asked for outright, so the music isn't brought back once the
            # assistant has finished talking - see MusicHold.
            if result.get("success"):
                player.cancel_resume()
            return result
        if action == "skip":
            return player.skip()
        if action == "previous":
            return player.previous()
        if action == "restart":
            return player.restart()
        if action == "current":
            result = player.current_track()
            if result.get("success"):
                return {"success": True, "message": f"This is {result['track']} by {result['artist']}"}
            return result
        logger.warning(f"Unknown playback action: {action}")
        return {"success": False, "message": "I'm not sure what to do with the music."}

    def _control_on(self, other: "ActionExecutor", action: Optional[str], on: str) -> Dict:
        """
        Does what control_playback does to the music of another satellite, and to no other's in its room.

        Args:
            other: That satellite's executor.
            action: As control_playback takes it.
            on: The satellite as the user said it, for saying it couldn't.

        Returns:
            Dict with 'success' and a 'message'.
        """
        try:
            # As a play there does: a pause or resume on its way to it lands first.
            if other.settled is not None:
                other.settled()
            return other._music_offline() or other._control(other.music, action)
        except Exception as e:
            logger.warning(f"Couldn't control the music on the satellite asked for: {e}")
            return {"success": False, "message": f"I couldn't do that on {on.strip()}."}

    @tool(
        "Turn repeat off, repeat the current track, or repeat the whole playlist or album.",
        needs="music",
        required=["mode"],
        mode={"type": "string", "enum": ["off", "track", "all"]},
    )
    def repeat(self, mode: str = "off"):
        return self._music_offline() or self.music.repeat(mode or "off")

    @tool(
        "Turn shuffle on or off.",
        needs="music",
        required=["enabled"],
        enabled={"type": "boolean", "description": "True to shuffle, False to play in order."},
    )
    def shuffle(self, enabled: bool = True):
        return self._music_offline() or self.music.shuffle(bool(enabled))

    @tool(
        "Move the music to another satellite, such as the Pi, the PC, the Mac or the user's phone, so it carries on "
        "from the same place and stops where it was. Use it for 'play it on my Pi', "
        "'move this to the PC', 'switch the music to the Mac', 'bring it to my phone', 'move it here' or 'carry on "
        "on the PC'. On the phone it plays in the user's own player, and what's asked of the music at the phone, or "
        "with 'on', is that one's. In a car 'phone' and 'PC' may be written as other words which sound like them. "
        "For something new to play there, use play_music "
        "or play_playlist with 'on' instead. It only works with Navidrome.",
        needs=("music", "mover"),
        required=["to"],
        to={"type": "string", "description": (
            "Where to, as the user said it, e.g. 'the PC' or 'my Pi' - 'here' for where they are talking, or 'back' for "
            "where the music last came from.")},
        source={"type": "string", "description": (
            "Where from, only if the user said it, e.g. 'my phone' in 'move the music on my phone to the PC'.")},
    )
    def move_music(self, to: str = "", source: Optional[str] = None):
        if self.mover is None:
            return {"success": False, "message": self._no_music()}
        try:
            moved = self._said_if_slow(
                lambda: self.mover(to or "", source) if source else self.mover(to or ""), LONGEST_MUSIC)
            # A routine's step is heard by nobody who could stop it by a word over the reply, so it isn't left for that.
            return moved if self.asked_aloud() or "if_heard" not in moved else {**moved, "if_heard": False}
        except Exception as e:
            # The other end is the brain's, and another satellite's: never the end of this request.
            logger.warning(f"Couldn't move the music: {e}")
            return {"success": False, "message": "I couldn't move the music."}

    # Only ever run for "never mind" and the like, said while there is a move to call off - see intents.py. The reply names
    # it, as he may have meant the timer he has just set.
    @tool(
        "Call off a move of the music to the user's phone.",
        needs="mover",
        for_model=False,
        not_in_routines="There's no move to call off in a routine.",
    )
    def leave_move(self):
        return {"success": True, "message": WONT_MOVE if self.move_left() else LEFT_IT}

    def _named(self, on: Optional[str]) -> Tuple[Optional["ActionExecutor"], Optional[Dict]]:
        """
        Finds the satellite whose music is asked for - to play on, or to control - when that isn't here.

        Args:
            on: The satellite as the user said it, e.g. "the PC" - or None for here.

        Returns:
            Tuple of (the executor of another satellite, None) to hand the request on to;
            (None, None) to carry on here, as nothing was named, or this is the one named, or
            there's no telling of any other; or (None, a failure to say) when the words name no
            satellite, or one which isn't connected, or can't be looked up.
        """
        if not isinstance(on, str) or not on.strip() or self.elsewhere is None:
            return None, None
        try:
            other, sentence = self.elsewhere(on.strip())
        except Exception as e:
            logger.warning(f"Couldn't look up the satellite to play on: {e}")
            return None, {"success": False, "message": "I couldn't tell which satellite you meant."}
        if other is None:
            return None, {"success": False, "message": sentence or "I couldn't tell which satellite you meant."}
        return (None if other is self else other), None

    def _play_on(self, other: "ActionExecutor", tool_name: str, params: Dict[str, Any], on: str):
        """
        Has another satellite's executor play something, as it would for the user talking to it, and
        says where it's playing since he mayn't hear it start there.

        Args:
            other: That satellite's executor.
            tool_name: "play_music" or "play_playlist".
            params: What it's asked to play.
            on: The satellite as the user said it, for saying it couldn't.

        Returns:
            What it came to - an ActionResult - or a failure to say, if it couldn't be asked.
            "Playing Gooba by 6ix9ine on the PC." once it's started, which is the player's own
            "Playing Gooba by 6ix9ine" and where. Anything else - it couldn't, or an offer to
            download it, or that it's on its way - is said as it came.
        """
        try:
            # As a move does: a pause or resume on its way there mustn't land after what's asked for.
            if other.settled is not None:
                other.settled()
            # A phone takes some seconds to begin, and Feishin longer if it has to be opened.
            result = self._said_if_slow(lambda: other.execute(Action(tool_name, params)), LONGEST_MUSIC)
        except Exception as e:
            logger.warning(f"Couldn't play on the satellite asked for: {e}")
            return {"success": False, "message": f"I couldn't play that on {on.strip()}."}
        # What a player says when it starts something. The offers to download, which also succeed,
        # don't start anything - "I'm already getting Gooba." isn't playing on the PC.
        if not (result.ok and result.ask_first is None and result.say.startswith("Playing")):
            return result
        self._pause_the_rooms_other_music(other)
        try:
            there = other.spoken_name(other.satellite) if other.satellite else on.strip()
        except Exception as e:
            logger.warning(f"Couldn't say what the satellite played on is called: {e}")
            there = on.strip()
        return ActionResult(True, f"{result.say.rstrip('.')} on {there}.")

    def _pause_the_rooms_other_music(self, target: "ActionExecutor"):
        """
        Pauses what else plays in the user's room once something has started on another satellite
        in it, as saying "pause" would - kept paused when the reply is over, so the room has the one
        music and not two. Nothing when that satellite is in another room, and never Spotify's: it has
        one stream for the whole account, so starting it on the target took it from the others already,
        and pausing "theirs" would pause the target's, with nothing to bring it back.

        Args:
            target: The executor of the satellite it started on.
        """
        try:
            room = [player for player in self.room_players() if player]
            if target.music not in room:
                return
            for player in room:
                if player is not target.music and hasattr(player, "hand_over") and player.was_playing():
                    if player.pause().get("success"):
                        player.cancel_resume()
        except Exception as e:
            # It's playing where he asked, so this isn't a failure to say.
            logger.warning(f"Couldn't pause the music in the room: {e}")

    # Playlists and liked songs - see playlist_changes.py

    def _song_to_change(self, which: Optional[str],
                        needs_song: bool = True) -> Tuple[Any, Optional[Dict], Optional[Dict]]:
        """
        The music player a playlist change is about, and the song on it - or why there isn't one to change.

        The player is the first of the room's playing, as pausing is - else the room's paused one, as a bare
        "play" carries on, for a song paused is the one playing, whoever paused it - so what's changed is the
        song which is heard, and Navidrome is checked on it, not on this satellite's own player, which in a
        room may be another. Only Navidrome has playlists Nova can change.

        With no song wanted, nothing is heard to follow, so the player is this satellite's own if it is
        Navidrome, else the first in the room which is - never one of another service's which happens to be
        paused, which would refuse "make a playlist called Chill" for a Navidrome right beside it.

        Args:
            which: "this" for the song playing, "last" for the one before it; anything else is "this".
            needs_song: False when no song is wanted, as for making an empty playlist.

        Returns:
            The player, the song (None unless one is wanted) and None - or None, None and what to say instead.
        """
        if self.playlist_changes is None:
            return None, None, {"success": False, "message": "Changing playlists isn't set up."}
        offline = self._music_offline()
        if offline:
            return None, None, offline
        if needs_song:
            player = self._song_player()
        else:
            player = next((each for each in [self.music] + self._others_in_room() if _plays_navidrome(each)), None)
        if not _plays_navidrome(player):
            return None, None, {"success": False, "message": "Changing playlists only works with Navidrome."}
        if not needs_song:
            return player, None, None
        last = which == "last"
        song = player.song_at("last" if last else "this")
        if song is None:
            # Feishin can play a song Nova's library hasn't got (signed in somewhere else), which
            # isn't nothing playing.
            has_song_at = getattr(player, "has_song_at", None)
            if has_song_at is not None and has_song_at("last" if last else "this"):
                return None, None, {"success": False, "message": NOT_IN_LIBRARY}
            nothing = "There isn't a last song." if last else "Nothing's playing."
            return None, None, {"success": False, "message": nothing}
        return player, song, None

    @tool(
        "Put the song playing on one or more of the user's playlists, for 'add this to Gym', 'put this on my car "
        "playlist and chill' or 'add the last song to Gym'. Pass each playlist name roughly as the user said it: it's "
        "matched loosely. 'liked songs' may be passed as a name, for 'add this to my liked songs'. Never make a "
        "playlist unless the user says new or make: if they haven't got the one they named, this offers to make it "
        "itself, so never call make_playlist for 'add this to X'. What was done is said for you, so just reply "
        "'Okay.'",
        needs="music",
        playlists={
            "type": "array",
            "items": {"type": "string"},
            "description": "The playlists, each as the user said it, e.g. ['gym', 'car'] - or 'liked songs'.",
        },
        song=SONG_PARAMETER,
    )
    def add_to_playlists(self, playlists: Optional[List[str]] = None, song: Optional[str] = None):
        player, found, refusal = self._song_to_change(song)
        return refusal or self.playlist_changes.add(player, found, _playlist_names(playlists))

    @tool(
        "Take the song playing off one or more of the user's playlists, for 'take this off Gym', 'remove this from "
        "my car playlist' or 'take the last song off chill'. Pass each playlist name roughly as the user said it: it's "
        "matched loosely. 'liked songs' may be passed as a name, which unlikes the song. What was done is said for "
        "you, so just reply 'Okay.'",
        needs="music",
        playlists={
            "type": "array",
            "items": {"type": "string"},
            "description": "The playlists, each as the user said it, e.g. ['gym', 'car'] - or 'liked songs'.",
        },
        song=SONG_PARAMETER,
    )
    def take_off_playlists(self, playlists: Optional[List[str]] = None, song: Optional[str] = None):
        player, found, refusal = self._song_to_change(song)
        return refusal or self.playlist_changes.remove(player, found, _playlist_names(playlists))

    @tool(
        "Make a new playlist, only for 'make a playlist called X' or 'add this to a new playlist called X' - for "
        "that, with_song is true. For 'add this to X' with no 'new' or 'make', use add_to_playlists, which offers to "
        "make X if there isn't one. What was done is said for you, so just reply 'Okay.'",
        needs="music",
        name={"type": "string", "description": "The playlist's name, as the user said it."},
        with_song={
            "type": "boolean",
            "description": "True to put the song playing on it, for 'add this to a new playlist'. Leave out for an "
                           "empty one.",
        },
        song=SONG_PARAMETER,
    )
    def make_playlist(self, name: Optional[str] = None, with_song: Optional[bool] = None,
                      song: Optional[str] = None):
        player, found, refusal = self._song_to_change(song, needs_song=bool(with_song))
        return refusal or self.playlist_changes.make(player, name or "", found)

    @tool(
        "Like the song playing, or unlike it, for 'like this', 'like the last song' or 'unlike this'. What was done "
        "is said for you, so just reply 'Okay.'",
        needs="music",
        like={"type": "boolean", "description": "True (the default) to like it, False to unlike it."},
        song=SONG_PARAMETER,
    )
    def like_song(self, like: Optional[bool] = None, song: Optional[str] = None):
        player, found, refusal = self._song_to_change(song)
        return refusal or self.playlist_changes.like(player, found, True if like is None else bool(like))

    # Only ever run by the conversation, on the user's yes to add_to_playlists' "Want me to make it?" - so Claude,
    # which isn't offered it, can't make a playlist the user didn't say new or make for. It makes it with the song
    # which was asked about, carried in the offer, and never the one playing by the time of the yes.
    @tool(
        "Make the playlist which was offered, once the user has said yes.",
        needs="music",
        for_model=False,
        name={"type": "string", "description": "The playlist to make, as the user said it."},
        song={"type": "object", "description": "The song to put on it - its id, title and artist."},
    )
    def make_offered_playlist(self, name: Optional[str] = None, song: Optional[Dict] = None):
        player, _, refusal = self._song_to_change(None, needs_song=False)
        if refusal:
            return refusal
        # A song carried without its id is no song to put on it: said, rather than an empty playlist made
        # which the user didn't ask for.
        if song is not None and not (isinstance(song, dict) and song.get("id")):
            return {"success": False, "message": "I've lost which song that was."}
        return self.playlist_changes.make(player, name or "", song)

    # Timers, reminders and alarms

    @tool(
        "Set a countdown timer or reminder. For a length of time, give duration_seconds "
        "('ten minutes' is 600). For a clock time or date to count down to, give 'at' "
        "instead and leave the arithmetic to the clock - 'remind me at 4pm' is '16:00', "
        "'set a reminder for the 4th at 9' is the date and time, e.g. '2026-11-04 09:00'. "
        "Include a label only when the user says what it's for - with a label it becomes "
        "a reminder and the label is spoken when it goes off, so word it as the reminder "
        "itself, e.g. 'Take the pizza out'. If the user explicitly said 'reminder' or "
        "'remind me' but didn't say what it's for, still call this with is_reminder true "
        "and no label - the user will be asked to name it. When they answer, call "
        "name_reminder with that name rather than calling this again, so the original "
        "time is kept exact.",
        needs="clock",
        duration_seconds={
            "type": "integer",
            "description": "How long the timer runs for, in seconds. Leave out when giving 'at'.",
        },
        at={
            "type": "string",
            "description": (
                "The local time to go off at, on the 24-hour clock: 'HH:MM' for "
                "the next time it's that time, or 'YYYY-MM-DD HH:MM' for a "
                "particular day. Leave out when giving duration_seconds."
            ),
        },
        label={
            "type": "string",
            "description": "What to say when it goes off. Leave out entirely for a plain timer with no message.",
        },
        is_reminder={
            "type": "boolean",
            "description": (
                "True if the user explicitly said 'reminder' or 'remind me', "
                "even if they gave no label. False for a plain 'timer'. This "
                "only matters when there's no label: an unlabelled reminder "
                "can't actually be created, so the user is asked to name it "
                "instead."
            ),
        },
        where=WHERE_TO_RING,
    )
    def set_timer(self, duration_seconds: Optional[int] = None, at: Optional[str] = None,
                  label: Optional[str] = None, is_reminder: bool = False, where: Optional[str] = None):
        place, refusal = self._place_for(where)
        if refusal:
            return refusal
        # Only one with no name yet waits for it, with the place kept until then.
        self._unnamed_place = place if is_reminder and not label else None
        return self._placed("timer", self.clock.set_timer(duration_seconds, label or None, bool(is_reminder), at=at,
                                                          satellite=place.satellite), place)

    @tool(
        "Give a name to the reminder which was just asked about, right after Nova "
        "said 'What would you like to name this reminder?'. Use this instead "
        "of set_timer for that reply - it keeps the reminder's original time exact "
        "rather than reworking it from how long ago it was asked.",
        needs="clock",
        required=["label"],
        label={
            "type": "string",
            "description": "What to say when the reminder goes off, worded as the reminder itself.",
        },
    )
    def name_reminder(self, label: Optional[str] = None):
        result = self.clock.name_pending_reminder(label)
        place = self._unnamed_place
        # The one waiting may be another satellite's, asked for since: then its place is that one's business.
        if place is None or result.get("satellite") != place.satellite:
            return self._say_where_it_rings(result, result.get("satellite"))
        return self._placed("timer", result, place)

    @tool(
        "Have the timer, reminder or alarm which was just set go off on another device, at the "
        "same time: for the answer to 'Should it go off on the Pi or your phone?', or for "
        "'actually, put that on the Pi' right after one is set. Never set it again for that.",
        needs="clock",
        required=["where"],
        where={"type": "string", "description": "The user's words for the device, e.g. 'the Pi', 'my phone', 'here'."},
    )
    def ring_elsewhere(self, where: Optional[str] = None):
        if not self.just_set or time.monotonic() - self._just_set_at > JUST_SET_FOR:
            return {"success": False, "message": "I can't change where that goes off now."}
        name, problem = self.ring_place(where or "", self.satellite)
        if problem:
            return {"success": False,
                    "message": problem if problem.endswith("?") else f"{problem}, so it can't go off there."}
        moved = self._move(self._just_asked or self.just_set, name)
        if not moved:
            return {"success": False, "message": "That isn't set any more."}
        return {"success": True, "message": f"Okay, your {listed(moved, 'and')} will ring on {self.spoken_name(name)}."}

    # Only ever run by the conversation, on the answer to the question - which says what it was about, so
    # nothing set before or since is moved with it.
    @tool(
        "Have what was asked about go off where the user answered.",
        needs="clock",
        required=["where", "items"],
        for_model=False,
        where={"type": "string", "description": "The satellite's name."},
        items={"type": "array", "description": "What was asked about, as (kind, id) pairs."},
    )
    def ring_where_asked(self, where: str, items: Sequence[Tuple[str, int]]):
        name, problem = self.ring_place(where, self.satellite)
        if problem:
            return {"success": False, "message": f"{problem}, so it'll go off on {self.spoken_name(self.satellite)}."}
        if not self._move(items, name):
            return {"success": False, "message": "That isn't set any more."}
        return {"success": True, "message": f"Okay, on {self.spoken_name(name)}."}

    def _move(self, items: Sequence[Tuple[str, int]], satellite: str) -> List[str]:
        """Has each of items, as (kind, id) pairs, ring on satellite, and returns what each still set is called."""
        return [called for called in [self.clock.ring_on(kind, item_id, satellite) for kind, item_id in items] if called]

    @tool("Report which timers are running and how long is left on each.", needs="clock", changes=False)
    def list_timers(self):
        return self.clock.list_timers()

    @tool(
        "Acknowledge a timer or reminder which has just gone off, for 'okay', 'stop', "
        "'got it', 'thanks' or similar right after one sounds. This stops it announcing "
        "itself again. Not for cancelling a timer which hasn't gone off yet - use "
        "cancel_timer for that.",
        needs="clock",
    )
    def dismiss_timer(self):
        # Only what rings in the room the user is talking in, which is all they can hear, and what was
        # handed from here to ring elsewhere - see stop_reaches.
        return self.clock.dismiss(satellite=heard_in(self.stop_reaches()))

    @tool(
        "Snooze an alarm, timer or reminder which is ringing, or was stopped a moment ago: "
        "it stops now and rings again later. For 'snooze', 'snooze for 5', 'ten more "
        "minutes' or 'wake me again in a bit' as one sounds. It works out for itself "
        "what is ringing. To change how long a snooze lasts from now on, change the "
        "setting instead.",
        needs="clock",
        minutes={
            "type": "integer",
            "description": "For how long, in minutes. Leave out unless the user said, for their usual length.",
        },
    )
    def snooze(self, minutes: Optional[int] = None):
        # What a "stop" said here would reach - see dismiss_timer.
        return self.clock.snooze(minutes, satellite=heard_in(self.stop_reaches()))

    @tool("Cancel a snooze, so what was snoozed doesn't ring again.", needs="clock")
    def cancel_snooze(self):
        return self.clock.cancel_snooze()

    def can_snooze(self) -> bool:
        """Whether a "snooze" said here has anything to be about - see Clock.can_snooze."""
        return self.clock is not None and self.clock.can_snooze(satellite=heard_in(self.stop_reaches()))

    @tool(
        "Report timers and reminders which went off without being acknowledged, for "
        "'did I miss anything?' or 'what did I miss?'.",
        needs="clock",
    )
    def check_missed(self):
        return self.clock.missed()

    @tool(
        "Cancel a running timer or reminder. Identify it by label, by its length for "
        "timers set without one, or by the clock time it's due to go off ('the 5:40 "
        "one', 'cancel the timer for 4pm'). Use cancel_all only when the user clearly "
        "means every timer. If they just say 'cancel the timer' and it's ambiguous, "
        "call this with neither argument - the user will be asked which one they "
        "meant. If several timers match equally (e.g. two both set for 10 minutes), "
        "the user is asked which one automatically - just pass through what they said.",
        needs="clock",
        label={
            "type": "string",
            "description": (
                "Which timer to cancel: its label, the length it was set for "
                "('10 minutes'), the clock time it's due ('5:40', '5:40 pm'), or "
                "how the user referred to it ('the next one', 'the upcoming "
                "reminder'). If a running reminder's real label is a close match "
                "for a mangled transcription ('walk the frogs' for a 'walk the "
                "dogs' reminder that's actually set), pass the real label, not the "
                "mangled one. Never invent a label from how long is left, and "
                "leave this out entirely when they just mean 'that one' or 'the "
                "timer'."
            ),
        },
        cancel_all={"type": "boolean", "description": "True only if the user asked to cancel every timer."},
    )
    def cancel_timer(self, label: Optional[str] = None, cancel_all: bool = False):
        return self.clock.cancel_timer(label or None, bool(cancel_all))

    @tool(
        "Set an alarm for a time of day, e.g. 'set an alarm for 7am', 'wake me up at "
        "quarter past six', 'set an alarm for weekdays at 6:30'. Never give this a "
        "label - alarms don't take one, that's what a reminder is for. An alarm rings "
        "insistently until dismissed, so only use this when the user actually means a "
        "wake-up-style alarm, not a reminder or timer worded loosely as one.",
        needs="clock",
        required=["hour", "minute"],
        hour={"type": "integer", "description": "0-23, 24-hour clock."},
        minute={"type": "integer", "description": "0-59."},
        repeat={
            "type": "string",
            "enum": ["daily", "weekdays", "weekends", "custom"],
            "description": (
                "Leave out entirely for a one-off alarm. Otherwise: 'daily' for "
                "every day, 'weekdays' for Monday-Friday, 'weekends' for Saturday "
                "and Sunday, or 'custom' for specific days, listed in days."
            ),
        },
        days={
            "type": "array",
            "items": {"type": "string", "enum": DAYS},
            "description": "Only with repeat 'custom': the days it repeats on.",
        },
        where=WHERE_TO_RING,
    )
    def set_alarm(self, hour: Optional[int] = None, minute: Optional[int] = None,
                  repeat: Optional[str] = None, days: Optional[List[str]] = None, where: Optional[str] = None):
        if repeat == "custom":
            # The days themselves. Left as "custom" if none were given, which the
            # clock can't read, so it asks which days rather than guessing.
            repeat = days or "custom"
        place, refusal = self._place_for(where)
        if refusal:
            return refusal
        return self._placed("alarm", self.clock.set_alarm(hour, minute, repeat or None, satellite=place.satellite), place)

    @tool("Report which alarms are set, for 'what alarms do I have' or 'list my alarms'.", needs="clock",
          changes=False)
    def list_alarms(self):
        return self.clock.list_alarms()

    @tool(
        "Report how long until the next alarm, for 'how long until my alarm' or "
        "'when's my next alarm'.",
        needs="clock",
        changes=False,
    )
    def next_alarm(self):
        return self.clock.next_alarm()

    @tool(
        "Cancel an alarm, identified by its time of day ('cancel my 7am alarm'). If "
        "the user says 'cancel it'/'turn off my alarm' with only one alarm set or it's "
        "otherwise unambiguous, leave label out. If the matched alarm repeats and the "
        "user didn't already say whether they mean just the next one or the whole schedule "
        "('just for today', 'just tomorrow's', 'stop it repeating', 'cancel it completely'), "
        "leave scope out too - the user gets asked which they meant rather than it being guessed.",
        needs="clock",
        label={
            "type": "string",
            "description": "The alarm's time of day ('7am', '6:30'), or left out when unambiguous.",
        },
        cancel_all={"type": "boolean", "description": "True only if the user asked to cancel every alarm."},
        scope={
            "type": "string",
            "enum": ["today", "all"],
            "description": (
                "'today' if the user only wants to skip the next occurrence of a "
                "repeating alarm; 'all' if they want the whole repeat cancelled. "
                "Leave out if they didn't say - only set this from what the user "
                "explicitly said, never guessed."
            ),
        },
    )
    def cancel_alarm(self, label: Optional[str] = None, cancel_all: bool = False, scope: Optional[str] = None):
        return self.clock.cancel_alarm(label or None, bool(cancel_all), scope or None)

    # Volume

    @tool(
        "Change how loud something is, or mute or unmute it. For a bare 'turn it up', "
        "'volume up', 'too loud' or 'set the volume to 40' that doesn't say what, leave "
        "category out - Nova works out from what's playing whether that means "
        "the music or its own voice. It acts on the satellite the user is talking to unless "
        "they name another. At a computer with its own volume, such as the PC, the music "
        "and the voice are its system volume. Give one of level (to set a specific value), "
        "direction (to move it up or down) or mute.",
        needs="volume",
        category={
            "type": "string",
            "enum": ["general", "music", "alarm"],
            "description": (
                "Only when the user says which. 'general' for Nova's own "
                "voice ('talk quieter', 'your voice is too loud'). 'music' when they "
                "mean what's playing ('turn the music down'). 'alarm' for anything "
                "which goes off by itself - timers, reminders and alarms all share "
                "this one, so 'turn the timer volume down' and 'reminders are too "
                "loud' are both 'alarm'. Each is separate, so changing one leaves "
                "the others alone."
            ),
        },
        level={
            "type": "integer",
            "description": (
                "Set the volume to this exact percentage, 0 to 100. Only for "
                "requests naming a number, like 'set the volume to 40'."
            ),
        },
        direction={
            "type": "string",
            "enum": ["up", "down"],
            "description": (
                "Use this for 'volume up', 'louder', 'turn it down' and so on. "
                "Nova decides how much by, so don't give an amount "
                "unless the user asked for a specific one."
            ),
        },
        amount={
            "type": "integer",
            "description": (
                "Only when the user asks for a specific change, e.g. 'turn it "
                "down by 30'. Leave out otherwise so the standard step is used."
            ),
        },
        where={
            "type": "string",
            "description": (
                "The satellite whose volume it is, as the user said it - 'the PC', 'my Pi' - "
                "for 'volume up on the PC' or 'turn the Pi down'. Leave out when they "
                "don't name one: it's then the satellite they're talking to. Never for a "
                "Home Assistant device such as the TV, which is control_home's."
            ),
        },
        mute={
            "type": "boolean",
            "description": (
                "True to mute the sound, false to unmute it - only when the user says sound "
                "or audio ('mute the sound', 'turn the audio off on the PC', 'unmute the "
                "sound'). At a computer it's the system volume's mute; anywhere else it's "
                "that satellite's music only, never alarms, timers or Nova's voice. "
                "A plain 'mute' or 'unmute' is the microphone: use mute_microphone - at a "
                "computer, mute_computer_mic."
            ),
        },
    )
    def set_volume(self, category: Optional[str] = None, level: Optional[int] = None,
                   direction: Optional[str] = None, amount: Optional[int] = None,
                   where: Optional[str] = None, mute: Optional[bool] = None):
        if self.device is not None:
            target, problem = self.device(where or None)
            if target is None:
                return {"success": False, "message": problem}
            if target.actions is not self:
                return self._volume_there(target, category, level, direction, amount, mute)
            # The alarms are always Nova's own, which Windows' volume doesn't stand in for. Nor is
            # the music named, or its mute, where a player with a volume of its own plays it -
            # Feishin's is Nova's music volume there (0046 point 8), so it goes on below.
            own_music = category == "music" and getattr(self.music, "plays_on_its_own", False)
            if category != "alarm" and not own_music and getattr(target.satellite, "system_volume", False):
                return self._system_volume(level, direction, amount, mute)

        if mute is not None:
            return self._mute_music(bool(mute))

        category = category or self._unnamed_volume_category()

        if category == "music":
            return self._change_music_volume(level, direction, amount)

        if level is not None:
            return self._with_beep(category, self.volume.set(category, level))

        if direction in ("up", "down"):
            amount = self.volume.step if amount is None else abs(float(amount))
            return self._with_beep(category, self.volume.adjust(category, amount if direction == "up" else -amount))

        # Nothing to change, so the current level is reported instead.
        return {"success": True, "message": f"The {category} volume is at {self.volume.percent(category)} percent."}

    # The microphone

    @tool(
        "Turn Nova's listening off or on: its microphone, so it stops or starts hearing "
        "its wake word. For 'mute', 'unmute', 'mute the mic', 'stop listening' and 'start "
        "listening', here or on a satellite named ('unmute the Pi'). Never for sound: muting the "
        "sound or audio is set_volume's. 'Stop listening to' a song or the music is never "
        "this: it's the music's.",
        needs="microphone",
        required=["muted"],
        muted={"type": "boolean", "description": "True to stop listening, false to listen again."},
        where={
            "type": "string",
            "description": (
                "The satellite whose microphone it is, as the user said it - 'the Pi' - only when they "
                "name one. Leave out otherwise: the satellite they're talking to, or, at one which only "
                "listens while a key is held, the always-listening one in its room."
            ),
        },
    )
    def mute_microphone(self, muted: bool, where: Optional[str] = None):
        return self.microphone(bool(muted), where or None)

    @tool(
        "Mute or unmute the microphone of the computer the user is talking at, in the computer's own settings, so "
        "nothing on it hears them - for 'mute the mic', 'mute my microphone', 'turn the mic back on' said "
        "at a computer. It comes back on by itself after a while. Not 'stop listening', which is "
        "mute_microphone's, nor a satellite named.",
        needs="computer_mic",
        required=["muted"],
        muted={"type": "boolean", "description": "True to mute it, false to unmute it."},
    )
    def mute_computer_mic(self, muted: bool):
        return self.computer.microphone(bool(muted))

    # Only run by the local rules, for a plain "mute" or "unmute" at a computer, which could be
    # its microphone or its sound: whichever is said back is done (Conversation.handle).
    @tool(
        "Ask whether a plain 'mute' at a computer is its microphone or its sound.",
        needs="computer_mic",
        required=["muted"],
        for_model=False,
        muted={"type": "boolean", "description": "True for mute, false for unmute."},
    )
    def mute_which(self, muted: bool):
        muted = bool(muted)
        verb = "mute" if muted else "unmute"
        return {"success": True, "message": MIC_OR_AUDIO, "ask_first": Choice((
            (MIC_ANSWER.format(verb=verb), Action("mute_computer_mic", {"muted": muted})),
            (SOUND_ANSWER.format(verb=verb), Action("set_volume", {"mute": muted})),
            *(() if muted else ((EVERYTHING_ANSWER, Action("unmute_everything")),)),
        ))}

    # Only run by the local rules ("unmute everything", "unmute both") and the answer "everything" to
    # "The microphone or the sound?" - never "mute everything".
    @tool(
        "Unmute both the microphone and the sound of the computer the user is talking at.",
        needs="computer_mic",
        for_model=False,
    )
    def unmute_everything(self):
        mic = self.computer.microphone(False)
        sound = self._system_volume(None, None, None, False)
        if mic.get("success") and sound.get("success"):
            # One mic_on.wav for both, and no words.
            return {"success": True, "message": "Microphone and sound on.", "sound": "mic_on.wav",
                    "sound_category": "general"}
        if not mic.get("success") and not sound.get("success"):
            return {"success": False, "message": "I couldn't unmute the microphone or the sound."}
        failed, worked = ("microphone", "sound") if sound.get("success") else ("sound", "microphone")
        return {"success": False, "message": f"The {worked} is on, but I couldn't unmute the {failed}."}

    @staticmethod
    def _with_beep(category: str, result: Dict) -> Dict:
        """
        Confirms change of volume level with a beep at that volume.

        Args:
            category: Which volume changed, so the beep plays at that level.
            result: What the volume control returned.

        Returns:
            The result, with the beep attached if the change worked.
        """
        if result.get("success"):
            result["sound"] = "volume_beep.wav"
            result["sound_category"] = category
        return result

    def _volume_there(self, target, category: Optional[str], level: Optional[int], direction: Optional[str],
                      amount: Optional[int], mute: Optional[bool]) -> Dict:
        """
        Changes the volume of another satellite, named by the user, as if it were asked
        there - and beeps there, at the new level, while what's said is said here.

        Args:
            target: The satellite's Session.
            category, level, direction, amount, mute: As set_volume has them.

        Returns:
            What its own set_volume gave, without the beep, which has played there.
        """
        if category is None and mute is None:
            # Its music if it's playing there now: whether it was when he spoke is only known of
            # the satellite he spoke to, which paused it for him.
            category = "music" if self._playing_now(target.actions.music) else "general"
        result = target.actions.set_volume(category, level, direction, amount, mute=mute)
        if mute is not None:
            # A mute or unmute is confirmed where he spoke, as the microphone's is.
            return result
        sound = result.pop("sound", None)
        sound_category = result.pop("sound_category", "general")
        if sound:
            target.boop(target.volume.get(sound_category))
        return result

    @staticmethod
    def _playing_now(player) -> bool:
        """
        Whether a music player is playing now - by its own is_playing, else what it says is
        playing - False for none, or one which can't say.
        """
        if player is None:
            return False
        asked = getattr(player, "is_playing", None)
        if asked is not None:
            return bool(asked())
        now = getattr(player, "now_playing", None)
        try:
            playing = now() if now is not None else None
        except Exception as e:
            logger.warning(f"Couldn't tell whether the music is playing, so it's taken not to be: {e}")
            return False
        return bool(playing and playing.get("playing"))

    def _system_volume(self, level: Optional[int], direction: Optional[str], amount: Optional[int],
                       mute: Optional[bool]) -> Dict:
        """
        Changes the computer's own volume, at a computer which has one - Windows' at the PC
        - for the music and the assistant's voice alike, which it scales.

        Args:
            level, direction, amount, mute: As set_volume has them.

        Returns:
            What ComputerControl.volume gave - "Volume 40 percent.", "Muted." - with the
            volume beep. A mute is confirmed by the satellite's own mic_off.wav (played before
            Windows muted, so it's heard), an unmute by mic_on.wav: neither is spoken (his
            ruling, 20 Nov).
        """
        if self.computer is None:
            return {"success": False, "message": UNAVAILABLE["volume"]}
        if mute is not None:
            change = {"mute": bool(mute)}
        elif level is not None:
            change = {"level": int(level)}
        elif direction in ("up", "down"):
            # A step the computer can take: at least 1, at most all of it.
            step = round(self.volume.step if amount is None else abs(float(amount)))
            change = {"direction": direction, "step": min(100, max(1, step))}
        else:
            # Nothing to change, so the current level is reported instead.
            return {"success": True, "message": f"The general volume is at {self.volume.percent('general')} percent."}
        result = self.computer.volume(**change)
        if result.get("success") and mute is not None:
            if mute:
                # The satellite has played mic_off.wav itself, before Windows muted: nothing more.
                result["silent"] = True
            else:
                result["sound"], result["sound_category"] = "mic_on.wav", "general"
            return result
        return result if result.get("muted") else self._with_beep("general", result)

    def _mute_music(self, mute: bool) -> Dict:
        """
        Mutes this satellite's music, or puts it back where it was - its music alone, so
        the assistant's voice, alarms and timers still sound, and the microphone's own
        mute is left to its switch.

        Args:
            mute: True to mute, False to unmute.

        Returns:
            Dict with 'success' and a relevant message, with the volume beep if it changed.
        """
        if not self.music:
            return {"success": False, "message": self._no_music()}
        offline = self._music_offline()
        if offline:
            return offline
        if hasattr(self.music, "no_volume"):
            return {"success": False, "message": self.music.no_volume}
        if mute:
            current = self.music.get_volume()
            # Muted twice, it's still the level before the first which comes back. One not known (Feishin's,
            # until it says one) comes back as UNMUTE_UNKNOWN, rather than unmuting being refused.
            if current is None and self._level_before_mute is None:
                self._level_before_mute = UNMUTE_UNKNOWN
            elif current:
                self._level_before_mute = current
            return self._with_mute_sound(True, self.music.set_volume(0))
        if self._level_before_mute is None:
            return {"success": True, "message": "The music isn't muted."}
        level, self._level_before_mute = self._level_before_mute, None
        return self._with_mute_sound(False, self.music.set_volume(level))

    @staticmethod
    def _with_mute_sound(muted: bool, result: Dict) -> Dict:
        """
        Confirms a mute or unmute of the sound as the microphone's is - mic_off.wav or mic_on.wav,
        not words (his ruling, 20 Nov). A failure is left to be said.

        Args:
            muted: True for a mute, False for an unmute.
            result: What the music player returned.

        Returns:
            The result, with the sound attached if the change worked.
        """
        if result.get("success"):
            result["sound"] = "mic_off.wav" if muted else "mic_on.wav"
            result["sound_category"] = "general"
        return result

    def _unnamed_volume_category(self) -> str:
        """
        Which volume a request like "turn it down" means when it doesn't say.

        The music, if this satellite's was playing when they spoke - that's what they'll
        have been listening to - and the assistant's own voice otherwise. Before this the
        model always chose the assistant's voice, so "turn it down" with music on changed
        nothing the user could actually hear. Music on another satellite in the room
        isn't this one's to change (0034).
        """
        if self.music and self.music.was_playing():
            return "music"
        return "general"

    def _change_music_volume(self, level: Optional[int], direction: Optional[str], amount: Optional[int]) -> Dict:
        """
        Changes the music's own volume.

        Kept apart from the assistant's volumes because the music player holds this
        level itself - Spotify's applies to every device playing - rather than it
        being something only this assistant's audio uses. Only this satellite's player
        is changed, not the rest of the room's (0034, which replaced 0026's room-wide
        volume).

        Args:
            level: An exact percentage, or None.
            direction: "up" or "down" to step it, or None.
            amount: How far to step it, or None for the standard step.

        Returns:
            Dict with 'success' and a relevant message.
        """
        if not self.music:
            return {"success": False, "message": self._no_music()}
        offline = self._music_offline()
        if offline:
            return offline
        if hasattr(self.music, "no_volume"):
            return {"success": False, "message": self.music.no_volume}
        current = self.music.get_volume()

        if level is not None:
            target = level
        else:
            if current is None:
                return {"success": False, "message": "I can't tell how loud the music is."}
            if direction not in ("up", "down"):
                return {"success": True, "message": f"The music is at {current} percent."}
            amount = self.volume.step if amount is None else abs(float(amount))
            target = current + (amount if direction == "up" else -amount)

        # Confirmed with the same beep as the other volumes. It plays at the
        # assistant's own level rather than the music's, since it comes out of the
        # assistant and not through the music player - the music itself demonstrates
        # the new level well enough.
        return self._with_beep("general", self.music.set_volume(target))

    # Weather

    @tool(
        "Get the weather forecast for home - how it is now, and the rest of today, or "
        "tomorrow. Use it for any question about the weather, including ones like 'do I "
        "need a coat?' or 'will it rain later?'. The forecast it returns is what gets "
        "spoken, so just reply 'Okay.'",
        needs="weather",
        changes=False,
        day={
            "type": "string",
            "enum": ["today", "tomorrow"],
            "description": "Which day the user asked about. 'today' includes right now.",
        },
    )
    def get_weather(self, day: Optional[str] = None):
        return self.weather.forecast(day or "today")

    # Home Assistant

    # Not offered to the model, which works the lights itself with set_lights, but the
    # local commands ("lamp off") and the offline keyword fallback still pass their words
    # on to Home Assistant's Assist this way.
    @tool(
        "Control the lights through Home Assistant - on, off, brighter, dimmer, a "
        "percentage or a colour - or ask whether one is on. Pass the request on as a "
        "short, clear command in plain English, naming the room or light the way the "
        "user did, e.g. 'turn off the kitchen lights', 'set the living room lights to "
        "30%', 'turn on the lights'. Home Assistant's own answer, or a chime, is what the "
        "user hears, so just reply 'Okay.'",
        needs="home",
        required=["command"],
        for_model=False,
        command={"type": "string", "description": "The request, in plain English."},
        wider={"type": "boolean", "description": "Whether it's any of Assist's sentences, not a light sentence."},
        on={"type": "boolean", "description": "For a light sentence: on or off."},
        words={"type": "string", "description": "For a light sentence: the lights, as the user said them."},
        brightness={"type": "integer", "description": "For a light sentence: how bright, in percent."},
        question={"type": "boolean", "description": "Whether it only asks how something is."},
    )
    def control_home(self, command: Optional[str] = None, wider: bool = False, on: Optional[bool] = None,
                     words: Optional[str] = None, brightness: Optional[int] = None, question: bool = False):
        if not command:
            return {"success": False, "message": "I didn't catch what to do with the lights."}
        # Any sentence of Assist's, rather than a light sentence, is only sent on the
        # wider rule - see HomeAssistant.command.
        reply = self.home.command(command, wider=wider)
        # A question the guard won't give Assist - "is the garage door open?" - is
        # Claude's, which can read it with home_status and has nothing that opens.
        if reply.get("refused") and question:
            return {"success": False, "message": reply.get("message"), "not_understood": True}
        # A light sentence the guard won't give Assist - "turn on the front door light",
        # with a lock called "front door" - is done by Nova's own lights instead, which
        # only ever work lights. The offline fallback gives no on or off, so what it
        # passes on stays refused.
        if reply.get("refused") and on is not None:
            return self.home.switch_lights(on, words, brightness)
        return reply

    # Only the local "dim the lights" produces this: Nova steps each light's brightness
    # itself (see HomeAssistant.dim), as Assist has no sentence for it. Claude is only
    # asked when Nova doesn't know the lights by that name.
    @tool(
        "Make lights dimmer or brighter by a step.",
        needs="home",
        for_model=False,
        required=["direction", "words"],
        direction={"type": "string", "description": "down or up."},
        words={"type": "string", "description": "The lights, as the user said them."},
    )
    def dim_lights(self, direction: Optional[str] = None, words: Optional[str] = None):
        if direction not in ("down", "up") or not words:
            return {"success": False, "message": "I didn't catch what to dim."}
        return self.home.dim(direction, words)

    @tool(
        "Work the lights through Home Assistant: switch them on or off, set how bright "
        "they are, or change their colour or warmth - one light, or all the lights in a "
        "room. It works lights and nothing else. Name a light by its entity id, from the "
        "list of lights you were given, or a room by its name; with neither, as for 'turn "
        "on the lights' or 'dim the lights', it's the room Nova is in. If Nova's room "
        "isn't known, don't guess a room: ask which one. Work out 'brighter', 'a bit "
        "dimmer' and the like from how bright the lights are now, in that list. To "
        "change a colour or warmth, or brightness, pass on=true. The lights changing, "
        "or a chime, is what the user hears, so just reply 'Okay.'",
        needs="home",
        required=["on"],
        on={
            "type": "boolean",
            "description": "true to switch them on, or to change how they look; false to switch them off.",
        },
        light={"type": "string", "description": "One light's entity id, e.g. 'light.lamp'. Leave out for a room."},
        area={
            "type": "string",
            "description": ("A room's name, e.g. 'Bedroom', for all its lights. Leave out for the room "
                            "Nova is in, or when a light is given."),
        },
        brightness={"type": "integer", "description": "How bright, 1 to 100 percent. Leave out unless asked."},
        colour={
            "type": "string",
            "description": ("A colour, by its name in one or two words, e.g. 'blue' or 'light green'. "
                            "Leave out unless asked."),
        },
        warmth={
            "type": "integer",
            "description": ("A white's colour temperature in kelvin: 2700 for warm white, 4000 for neutral, "
                            "6500 for cool daylight. Lower is warmer. Leave out unless asked."),
        },
    )
    def set_lights(self, on: Optional[bool] = None, light: Optional[str] = None, area: Optional[str] = None,
                   brightness: Optional[int] = None, colour: Optional[str] = None, warmth: Optional[int] = None):
        if on is None:
            return {"success": False, "message": "I didn't catch whether to switch the lights on or off."}
        return self.home.set_lights(on, light=light, area=area, brightness=brightness, colour=colour, warmth=warmth)

    # What each script or scene does is checked before it's run - see HomeAssistant.run_script.
    @tool(
        "Run one of the user's Home Assistant scripts or scenes by name, for wordings like 'do my goodnight "
        "thing'. Only those exposed to Assist run. What happened is said for you, so just reply 'Okay.'",
        needs="home",
        required=["name"],
        name={"type": "string", "description": "Its name, as the user said it, e.g. 'goodnight'."},
    )
    def run_home_script(self, name: Optional[str] = None):
        if not isinstance(name, str) or not name.strip():
            return {"success": False, "message": "I didn't catch which script or scene to run."}
        return self.home.run_script(name)

    # Only ever read, by Claude, to answer from - see HomeAssistant.status.
    @tool(
        "Read the state of things in Home Assistant - the house and its devices - for "
        "'when's sunset?', 'is Navidrome up?', 'any updates?', 'is the PC on?' or 'how warm is the "
        "bedroom?'. Give the words asked about. For batteries, use get_batteries. You get the answer "
        "to reply from.",
        needs="home",
        reads=True,
        required=["about"],
        about={
            "type": "string",
            "description": "The words asked about, e.g. 'sunset', 'navidrome', 'update' or 'bedroom temperature'.",
        },
    )
    def home_status(self, about: Optional[str] = None):
        if not isinstance(about, str) or not about.strip():
            return {"success": False, "message": "I didn't catch what to look up."}
        return self.home.status(about)

    # Only ever read, by Claude, to answer from - see football_words.describe, which says what came
    # of the question in words, or that football can't be got.
    @tool(
        "Read football from Home Assistant: fixtures, live scores, results, tables, who's left in a cup, line-ups, "
        "what happened in a match, the ground and bookmakers' odds - for 'what's the Liverpool score?', 'when do "
        "Arsenal play next?', 'did Stevenage win?', 'is the Champions League on next week?', 'where are Liverpool "
        "in the table?', 'what's the starting 11 for Liverpool?', 'who's left in the Carabao Cup?', 'what happened "
        "in the England match?', 'who scored for Stevenage?' or 'when did Liverpool last play Newcastle?'. Give the "
        "team or the competition asked about, putting right a name that was clearly misheard; leave both out to "
        "ask about the user's own teams in general. Name a competition as it is properly called where you know it, "
        "such as the Carabao Cup for the EFL Cup. 'what happened in the Champions League yesterday?' is a "
        "competition with a date, not a team's match. 'When did Liverpool last play Newcastle?' is 'match' with the "
        "team Liverpool and against Newcastle, never 'matches'; if it finds none, say how far back it looked as you "
        "are told, never that they haven't played, and never guess another team yourself. Where it also gives the "
        "nearest names among the team's opponents, a name may have been misheard: ask the user whether they meant "
        "one of them - 'Did you mean Chorley?' - even where one seems plainly meant, and wait; on a yes, or the "
        "name they meant, ask again with that name as against. "
        "You get what Home Assistant has, to reply from. Answer "
        "fixtures, scores, results, what happened in a match (goals, scorers, red cards), tables, line-ups, who is "
        "left, the ground and the odds only from that, never from memory, and if it hasn't got something - yellow "
        "cards - say Home Assistant's football doesn't have it. Say a mistake cost a game only where one of ESPN's "
        "notes says what happened; a late winner or equaliser may be worked out from the minutes and the score. "
        "Say a score as 'Spain 2, England 3' or in words, and never write digits joined by a dash - a score or a "
        "formation - which is read out as 'dash'. Say how far behind a live score may be only if asked how fresh it is.",
        needs="football",
        reads=True,
        team={"type": "string", "description": "The team asked about, e.g. 'Liverpool' or 'Bayern Munich'."},
        competition={"type": "string", "description": "The league or cup asked about, e.g. 'Premier League' or 'Carabao Cup'."},
        about={"type": "string", "enum": ["matches", "table", "left", "lineups", "match"],
               "description": "'table' for a league table, 'left' for who is still in a cup, 'lineups' for a team's "
                              "starting eleven and bench, 'match' for who scored or what happened in a team's "
                              "match - its goals, penalties, red cards and ESPN's notes, else 'matches'. Use "
                              "'lineups' with the team named, "
                              "even one of the user's own; with neither a team nor a competition, the followed team "
                              "playing now or today. Reply with the side asked for, or both. 'match' is asked with the team "
                              "named too; with neither a team nor a competition it is the followed team whose match is "
                              "in play, else the one whose match is over, on the day (today when no date is given), "
                              "or with no date the one just played (last night's, until the next morning), "
                              "with the day in date if one was asked about, last night's included."},
        date={"type": "string", "description": "The first day of a competition's matches, or the day of a team's match, as "
                                                "YYYY-MM-DD. Leave out for today; a team's match is then the one in play, else its last. "
                                                "A team's match on a day is looked for back through five seasons."},
        days={"type": "integer", "description": "How many days from it, 1 to 31. Leave out for one day."},
        against={"type": "string", "description": "The other team, for 'match': the last time the team played them, back "
                                                    "five seasons. 'When did Liverpool last play Newcastle?' is the team "
                                                    "Liverpool, about 'match', against Newcastle. Leave out for a team's own "
                                                    "match; a date wins over it, and a competition given with it is left out. "
                                                    "It finds only a match played or in play, never one to come: 'when do "
                                                    "Liverpool play Newcastle next?' is the team's fixtures, not against."},
    )
    def get_football(self, team=None, competition=None, about=None, date=None, days=None, against=None):
        return describe_football(self.football, team=team, competition=competition, about=about, date=date, days=days,
                                 against=against)

    # Only ever read, by Claude, to answer from - News.describe says what came of the feeds in
    # words, or that none answered.
    @tool(
        "Read the main headlines now, for 'what's the news?', 'what's going on in the world?' or 'any big news?'. "
        "You get them to choose from and reply from. For the news about one topic, person, company or place, or "
        "more about one story, use look_up. For football, use get_football.",
        needs="news",
        reads=True,
    )
    def get_news(self):
        return self.news.describe()

    # Only ever read, by Claude, to answer from - see listening_words.describe, which says what the
    # latest snapshot of SoulSync's stats holds in words, or why there isn't one. It never waits on
    # SoulSync.
    @tool(
        "Read what the user has listened to, from SoulSync's stats: how much, their top artists, songs, albums and "
        "genres, and when they listen - for 'what have I listened to most this week?', 'who's my top artist this "
        "year?', 'how much music did I play this month?' or 'when do I listen?'. The periods are rolling, not the "
        "calendar: 'week' is the last 7 days, 'month' the last 30 days, 'year' the last 12 months and 'all' is all "
        "time, so say it as that if it matters. You get the facts to reply from. Answer only from them, briefly, "
        "in a sentence or two: never from memory, and never a figure which isn't there. It can't answer for a "
        "calendar month, such as October, or for today: say so, and offer the last 30 days or the last 7 days "
        "instead.",
        needs="listening",
        reads=True,
        period={"type": "string", "enum": ["week", "month", "year", "all"],
                "description": "The last 7 days ('week', the default), the last 30 days, the last 12 months or all time."},
        about={"type": "string", "enum": ["summary", "artists", "songs", "albums", "genres", "when"],
               "description": "'summary' (the default) for plays, time listened, change and top artists; 'artists', "
                              "'songs' or 'albums' for the top five; 'genres' for the top three; 'when' for the "
                              "busiest day and hour, and the longest streak."},
    )
    def get_listening(self, period=None, about=None):
        return describe_listening(self.listening, period, about)

    # Only ever read, by Claude, to answer from - see wrapped.describe, which says what a saved Wrapped
    # holds in words, or that there isn't one yet.
    @tool(
        "Read the user's Wrapped, the recap of their listening Nova makes each month and each year, for 'what's my "
        "Wrapped?', 'what was my 2026 Wrapped?' or 'what was my October Wrapped?'. You get the facts to reply from. "
        "Reply in four or five sentences: the top artist, the top song, the minutes listened, when they listen, and "
        "one more fact you choose. Answer only from the facts, never from memory, and never a figure which isn't "
        "there.",
        needs="wrapped",
        reads=True,
        which={"type": "string",
               "description": "'year' for the newest yearly Wrapped, 'month' for the newest monthly one, or a year or "
                              "month as '2026' or '2026-10'. Leave out for the newest of all."},
    )
    def get_wrapped(self, which=None):
        return describe_wrapped(self.wrapped, which)

    # Changes Home Assistant's teams box through Football, which says what came of it - as it does
    # for the settings page, so both go the same way.
    @tool(
        "Follow or stop following a football team - 'follow Arsenal', 'unfollow Norway'. Nova announces a followed "
        "team's matches. What happened is said for you, so just reply 'Okay.'",
        needs="football",
        required=["team"],
        team={"type": "string", "description": "The team, as the user said it, putting right anything clearly misheard."},
        follow={"type": "boolean", "description": "False to stop following it. Leave out to follow it."},
    )
    def follow_team(self, team: Optional[str] = None, follow: bool = True):
        if not isinstance(team, str) or not team.strip():
            return {"success": False, "message": NO_TEAM}
        return self.football.unfollow(team) if follow is False else self.football.follow(team)

    @tool(
        "Read the user's calendar for a day or a few days, for 'what have I got on "
        "Thursday?', 'what's on tomorrow?', 'am I busy this weekend?' or 'what's planned "
        "for next week?'. Give the first day, worked out from today's date, and how many "
        "days to read - 1 for a single day, 2 for a weekend, 7 for a week. Or look for one "
        "thing on it, for 'when's my MOT?', 'when am I next seeing Sam?' or 'is the "
        "dentist soon?' - give what to search for, and today as the first day, rather "
        "than reading whole days. What's on is read out to the user, so just reply 'Okay.'",
        needs="calendar",
        changes=False,
        required=["start"],
        start={"type": "string", "description": "The first day, as YYYY-MM-DD."},
        days={"type": "integer", "description": "How many days from it, 1 to 14. Leave out for one day."},
        search={
            "type": "string",
            "description": ("Only when looking for one thing: a word from its name as it'd be written "
                            "on the calendar, e.g. 'MOT', 'dentist' or 'Sam' - putting right anything "
                            "clearly misheard. The next three months are looked through."),
        },
    )
    def get_calendar(self, start: Optional[str] = None, days: Optional[int] = None, search: Optional[str] = None):
        if search and search.strip():
            return self._calendar_days(start, None, lambda first, days: self.calendar.find(search, first))
        return self._calendar_days(start, days, self.calendar.agenda)

    @tool(
        "When the user has one of their activities - each of their calendars but their own "
        "is one, by its name - for 'what time do I have work tomorrow?', 'am I working on "
        "Saturday?', 'when do I finish uni today?', 'what shifts have I got this week?' - "
        "or when they next have it, for 'when's my next shift?' or 'what are my next three "
        "lectures?'. Give the activity, the first day, worked out from today's date (today, "
        "for 'next'), and how many days, or for 'next', how many times. The times are read "
        "out to the user, so just reply 'Okay.'",
        needs="calendar",
        changes=False,
        required=["activity", "start"],
        activity={
            "type": "string",
            "description": ("Which of the user's activities - named at the end of this tool's description - "
                            "as they said it."),
        },
        start={"type": "string", "description": "The first day, as YYYY-MM-DD."},
        days={"type": "integer", "description": "How many days from it, 1 to 14. Leave out for one day, or for 'next'."},
        count={
            "type": "integer",
            "description": ("Only for 'next': how many times to say - 1 for 'when do I next have work?' or "
                            "'when's my next shift?', 3 for 'my next three shifts'. Leave out otherwise."),
        },
    )
    def get_activity(self, activity: Optional[str] = None, start: Optional[str] = None, days: Optional[int] = None,
                     count: Optional[int] = None):
        if count:
            # Looked for across the next fortnight, and only the first few said.
            return self._calendar_days(start, MOST_CALENDAR_DAYS, lambda first, days: self.calendar.activity(
                activity or "", first, days, count=max(1, min(int(count), MOST_NEXT))))
        return self._calendar_days(start, days,
                                   lambda first, days: self.calendar.activity(activity or "", first, days))

    @tool(
        "Add an event to the user's Google calendar, for 'put the dentist on Thursday at 3'. Never call this when "
        "the user says remove, cancel, delete, take off or clear - remove_from_calendar is for those, even when the "
        "rest of the sentence is garbled ('Remove, go to the dentist next Thursday' removes the dentist, it never "
        "adds one). start and end are local 'YYYY-MM-DD HH:MM', or 'YYYY-MM-DD' for all day; leave end out for an "
        "hour. Give calendar only when the user names one, e.g. 'work'. Give repeat only when the user says it "
        "repeats - 'every weekday', 'every Tuesday', 'each month', 'every year' - and never otherwise: start is "
        "then the first one. What was added is said for you, so just reply 'Okay.'",
        needs="calendar",
        required=["summary", "start"],
        summary={"type": "string", "description": "What the event is, as it'd be written on the calendar, e.g. "
                                                  "'Dentist'."},
        start={"type": "string", "description": "When it starts, worked out from today's date."},
        end={"type": "string", "description": "When it ends, only when the user said - an end day is included."},
        all_day={"type": "boolean", "description": "Whether it's all day. Leave out for a day without a time."},
        calendar={"type": "string", "description": "The calendar the user named, as they said it."},
        repeat={"type": "string", "enum": ["daily", "weekdays", "weekly", "monthly", "yearly"],
                "description": "How often it repeats, only when the user said it does: 'weekdays' is Monday to "
                               "Friday. Leave out for an event which happens once."},
        repeat_on={"type": "array", "items": {"type": "string", "enum": [
            "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]},
                   "description": "Only for 'weekly': the weekdays it's on, e.g. ['Monday', 'Wednesday']. Leave "
                                  "out for the weekday start falls on."},
        repeat_every={"type": "integer", "minimum": 1,
                      "description": "Every how many days, weeks, months or years, e.g. 2 for 'every other week'. "
                                     "Leave out for every one."},
        repeat_until={"type": "string", "description": "The last day it repeats on, 'YYYY-MM-DD', only when the user "
                                                       "said when it stops."},
        repeat_times={"type": "integer", "minimum": 1,
                      "description": "How many times it happens in all, only when the user said so, e.g. 10 - "
                                     "never with repeat_until."},
    )
    def add_to_calendar(self, summary: Optional[str] = None, start: Optional[str] = None, end: Optional[str] = None,
                        all_day: Optional[bool] = None, calendar: Optional[str] = None,
                        repeat: Optional[str] = None, repeat_on: Optional[List[str]] = None,
                        repeat_every: Optional[int] = None, repeat_until: Optional[str] = None,
                        repeat_times: Optional[int] = None):
        # Only what was given, so a repeat is only ever passed on for one the user asked for.
        repeats = {name: value for name, value in (("repeat", repeat), ("repeat_on", repeat_on),
                                                   ("repeat_every", repeat_every), ("repeat_until", repeat_until),
                                                   ("repeat_times", repeat_times)) if value is not None}
        return self.calendar.add(summary or "", start or "", end=end, all_day=all_day, calendar=calendar, **repeats)

    @tool(
        "Remove an event from the user's Google calendar, for 'cancel the dentist', 'take the gym off my "
        "calendar on Friday' or 'get rid of my yoga classes'. Give search, and the day and time only when the "
        "user said them. Give following only for 'all of them', 'every week' or 'from now on' - it removes "
        "only that one and the ones after it, never earlier ones. Following also means every event of that "
        "name from then on, for 'all my gym sessions', 'all of them' or 'every one', even when each is an event "
        "of its own. What was done is said for you, so just reply 'Okay.' When Nova lists several and asks "
        "which, call again with the day, time or calendar the user picks.",
        needs="calendar",
        required=["search"],
        search={"type": "string", "description": "A word from the event's name as it'd be written on the "
                                                 "calendar, e.g. 'dentist' or 'yoga' - putting right anything "
                                                 "clearly misheard."},
        day={"type": "string", "description": "Only when the user said which day, for the event as it is now: "
                                              "YYYY-MM-DD, worked out from today's date."},
        time={"type": "string", "description": "Only when the user said what time, for the event as it is now: "
                                               "HH:MM, 24-hour."},
        following={"type": "boolean", "description": "True only for 'all of them', 'all my gym sessions', "
                                                     "'every one', 'every week' or 'from now on'. Leave out for "
                                                     "just the one."},
        calendar={"type": "string", "description": "The calendar the user named, as they said it, only when they "
                                                   "named one or Nova asked which."},
    )
    def remove_from_calendar(self, search: Optional[str] = None, day: Optional[str] = None,
                             time: Optional[str] = None, following: Optional[bool] = None,
                             calendar: Optional[str] = None):
        # Found first, so "which one?" or no match is said without asking, and his OK names the real event.
        found = self._calendar_event(self.calendar.find_removal, day, search=search or "", at=time,
                                     following=following is True, calendar=calendar)
        if isinstance(found, dict):
            return found
        return self._approved(found.description, found.run, ActionExecutor.remove_from_calendar, found.undone)

    @tool(
        "Move or rename an event on the user's Google calendar, for 'move the dentist to Friday at 4', 'push my "
        "shift back an hour' or 'call my Tuesday meeting Planning'. Give search, and the day and time only when "
        "the user said them, for the event as it is now. new_start and new_end are local 'YYYY-MM-DD HH:MM', "
        "'YYYY-MM-DD' for the day alone, which keeps its time, or 'HH:MM' for the time alone, which keeps its day. "
        "When only the time changes, give the time alone - never guess a day - and with following, always the "
        "time alone unless the user named a new day. Leave out whatever isn't changing. Give following only for 'all of them', "
        "'every week' or 'from now on' - it changes only that one and the ones after it, never earlier ones, and "
        "only their time, not their days. Following also means every event of that name from then on, for "
        "'all my gym sessions', 'all of them' or 'every one', even when each is an event of its own. What was "
        "done is said for you, so just reply 'Okay.' When Nova lists several and asks which, call again with "
        "the day, time or calendar the user picks.",
        needs="calendar",
        required=["search"],
        search={"type": "string", "description": "A word from the event's name as it'd be written on the "
                                                 "calendar, e.g. 'dentist' or 'yoga' - putting right anything "
                                                 "clearly misheard."},
        day={"type": "string", "description": "Only when the user said which day, for the event as it is now: "
                                              "YYYY-MM-DD, worked out from today's date."},
        time={"type": "string", "description": "Only when the user said what time, for the event as it is now: "
                                               "HH:MM, 24-hour."},
        new_start={"type": "string", "description": "When it should start: 'YYYY-MM-DD HH:MM' worked out from "
                                                    "today's date, 'YYYY-MM-DD' for a day alone, or 'HH:MM' for a "
                                                    "time alone."},
        new_end={"type": "string", "description": "When it should end, only when the user said - an end day is "
                                                  "included, and 'HH:MM' alone is on the start's day."},
        new_name={"type": "string", "description": "What it should be called, as it'd be written on the "
                                                   "calendar, e.g. 'Planning'."},
        following={"type": "boolean", "description": "True only for 'all of them', 'all my gym sessions', "
                                                     "'every one', 'every week' or 'from now on'. Leave out for "
                                                     "just the one."},
        calendar={"type": "string", "description": "The calendar the user named, as they said it, only when they "
                                                   "named one or Nova asked which."},
    )
    def change_calendar_event(self, search: Optional[str] = None, day: Optional[str] = None,
                              time: Optional[str] = None, new_start: Optional[str] = None,
                              new_end: Optional[str] = None, new_name: Optional[str] = None,
                              following: Optional[bool] = None, calendar: Optional[str] = None):
        return self._calendar_event(self.calendar.change, day, search=search or "", at=time, start=new_start,
                                    end=new_end, summary=new_name, following=following is True,
                                    calendar=calendar)

    @staticmethod
    def _calendar_event(act, day: Optional[str], **asked) -> Any:
        """
        Finds an event to remove, or changes one, on the day the model gave, if it gave one which
        can be read.

        Args:
            act: The calendar's find_removal or change.
            day: The event's day as the model gave it, 'YYYY-MM-DD', or None for the user not
                having said one.
            **asked: The rest of what to pass on.

        Returns:
            What the calendar gave - a reply, or a Removal - or that the day wasn't caught.
        """
        when = None
        if day:
            try:
                when = date.fromisoformat(day)
            except (TypeError, ValueError):
                return {"success": False, "message": "I didn't catch which day you meant."}
        return act(day=when, **asked)

    @staticmethod
    def _calendar_days(start: Optional[str], days: Optional[int], read) -> Dict:
        """Reads the calendar for the days the model gave, if it gave a day which can be read."""
        try:
            first = date.fromisoformat(start)
        except (TypeError, ValueError):
            return {"success": False, "message": "I didn't catch which day you meant."}
        return read(first, max(1, min(int(days or 1), MOST_CALENDAR_DAYS)))

    # Lists - see lists.py

    def _assist_first(self, command: Optional[str], intent: str) -> Optional[Dict]:
        """
        Asks Assist to do a list sentence, but only with the one intent live check 1 found
        for it - so "take milk off my shopping list", which Assist reads as removing it, is
        never sent.

        Args:
            command: The request as the local rule had it, or None from the offline fallback.
            intent: The intent Assist may act on it with, e.g. "HassListAddItem".

        Returns:
            What Assist said, or None for Nova to do it itself - when Assist wouldn't act
            on it with that intent, on a list, or Home Assistant couldn't be reached before
            anything was sent. Or when the guard refused it, as for "add a door lock to my
            shopping list": Nova's own lists only ever call todo services.
        """
        if not command:
            return None
        reply = self.home.command(command, wider=True, only=(intent,))
        if reply.get("not_understood") or reply.get("refused"):
            return None
        # Said, not chimed: a list changing isn't seen or heard, as a light's is.
        return {key: value for key, value in reply.items() if key != "chime"}

    @staticmethod
    def _unreached(reply: Dict, said: Optional[str]) -> Dict:
        """
        A list's failure to reach Home Assistant, as Claude's when the words don't say it's
        a list - "I've got a headache" is ticking something off to the local rule, and "put
        Drake on Spotify" adding to a list, but a sentence about the world mustn't end at "I
        can't reach Home Assistant".

        Args:
            reply: What Lists said.
            said: The list as it was said, or None for none.

        Returns:
            The reply, with 'not_understood' when Home Assistant couldn't be reached and
            the words have no "list" in them.
        """
        if not reply.get("success") and reply.get("message") == CANT_REACH and not names_list(said):
            return {**reply, "not_understood": True}
        return reply

    @tool(
        "Add a thing to a list.",
        needs="lists",
        required=["item"],
        for_model=False,
        item={"type": "string", "description": "The thing, as the user said it."},
        list={"type": "string", "description": "The list, as the user said it, or left out for the main one."},
        command={"type": "string", "description": "The request, for Assist to be asked first."},
    )
    def add_to_list(self, item: Optional[str] = None, list: Optional[str] = None, command: Optional[str] = None):
        if not item:
            return {"success": False, "message": "I didn't catch what to add."}
        assisted = self._assist_first(command, "HassListAddItem")
        if assisted:
            return assisted
        reply = self._unreached(self.lists.add([item], list), list)
        # Only the offline fallback gives no command. Its "add a reminder to call mum"
        # isn't a list, so the model's own reply - that Claude can't be reached - is said
        # rather than "I haven't got a list called that.".
        if command is None and reply.get("not_understood"):
            return {**reply, "message": ""}
        return reply

    @tool(
        "Read a list.",
        needs="lists",
        changes=False,
        for_model=False,
        list={"type": "string", "description": "The list, as the user said it, or left out for the main one."},
    )
    def read_list(self, list: Optional[str] = None):
        # Always Nova's own, which says what's on it in a way that can be listened to.
        return self._unreached(self.lists.read(list), list)

    @tool(
        "Tick a thing off a list.",
        needs="lists",
        required=["item"],
        for_model=False,
        item={"type": "string", "description": "The thing, as the user said it."},
        list={"type": "string", "description": "The list, as the user said it, or left out to look through all."},
        command={"type": "string", "description": "The request, for Assist to be asked first."},
        exact={"type": "boolean", "description": "Whether only a thing with the same words will do."},
    )
    def tick_off_list(self, item: Optional[str] = None, list: Optional[str] = None, command: Optional[str] = None,
                      exact: bool = False):
        if not item:
            return {"success": False, "message": "I didn't catch what to tick off."}
        # Anything else Assist would read it as - HassTurnOn, for "tick off milk on my
        # shopping list" - isn't sent, so Nova ticks it off. What Assist itself said is
        # never Claude's, as once sent it may have ticked it off.
        assisted = self._assist_first(command, "HassListCompleteItem")
        if assisted:
            return assisted
        return self._unreached(self.lists.tick_off(item, list, exact=bool(exact)), list)

    @tool(
        "Add things to, read, or tick things off one of the user's to-do lists in Home Assistant. Split several "
        "things into separate items, but keep one thing whole ('salt and vinegar crisps'). Leave list out for their "
        "main list. What happened is said for you, so just reply 'Okay.'",
        needs="lists",
        required=["action"],
        action={"type": "string", "enum": ["add", "read", "tick_off"]},
        items={
            "type": "array",
            "items": {"type": "string"},
            "description": "The things to add or tick off, each as the user said it, e.g. ['eggs', 'milk', 'bread'].",
        },
        list={"type": "string", "description": "The list, as the user said it, e.g. 'shopping' or 'notes'."},
    )
    def manage_list(self, action: Optional[str] = None, items: Optional[List[str]] = None,
                    list: Optional[str] = None):
        if action == "read":
            return self.lists.read(list or None)
        things = _things(items)
        if action not in ("add", "tick_off") or not things:
            return {"success": False, "message": "I didn't catch what to do with the list."}
        if action == "add":
            return self.lists.add(things, list or None)
        # One at a time, as each is found on the list by its own words.
        replies = [self.lists.tick_off(thing, list or None) for thing in things]
        return {"success": all(reply["success"] for reply in replies),
                "message": " ".join(reply["message"] for reply in replies)}

    # Notes

    @tool(
        "Save a note as a text file in the Downloads folder of a computer, for 'make a note', 'take a note', "
        "'write this down' and 'write me notes on ...'. When they dictate it, text is their own words; when they "
        "ask for notes on something, text is plain-text notes of at most about 400 words. Give the note a title "
        "of a few words. Give where only when the user names the computer ('make a note on my PC'): without it "
        "the computer they're talking to is used, or the only one which saves notes. 'Add X to my notes' is the "
        "notes list, not this: use manage_list for that. A note is only saved as a file: don't also use remember "
        "for it, unless the user asks you to remember it too. What happened is said for you, so just reply "
        "'Okay.'",
        needs="notes",
        required=["title", "text"],
        title={"type": "string", "description": "What to call the note, in a few words, e.g. 'Bins'."},
        text={"type": "string", "description": "What the note says."},
        where=ON_A_COMPUTER,
    )
    def save_note(self, title: str = "", text: str = "", where: Optional[str] = None):
        if not isinstance(text, str) or not text.strip():
            return {"success": False, "message": "I didn't catch what to write."}
        try:
            return self.notes(title if isinstance(title, str) else "", text, _where(where))
        except Exception as e:
            # The kind of error only: its message could quote the note, whose text is never logged.
            logger.warning(f"Couldn't save a note: {type(e).__name__}")
            return {"success": False, "message": "I couldn't save the note."}

    # Conversations

    @tool(
        "Start an open conversation, for when the user asks to talk something through, have a conversation or "
        "a chat, in any words - 'can we talk this through', 'let's chat' - or to make a plan. Also when they say "
        "yes to your own offer to start one, even with more said after the yes ('yeah, I want to make a "
        "bridge'): call it then, not only answer. From then on you keep listening after every reply with no "
        "wake word, until it's ended, so never call it unasked. What happened is said for you, so "
        "just reply 'Okay.'",
        needs="conversation",
        not_in_routines=NOT_IN_A_ROUTINE,
    )
    def start_conversation(self):
        if self.muted():
            return ActionResult(False, MICROPHONE_MUTED)
        # Started by this executor, so a session let go of can tell one its own turn started from a newer
        # session's - see Session._leave_conversation.
        started = self.conversation.start(self.satellite, by=self)
        if started == "off":
            # Switched off since the tool was offered.
            return ActionResult(False, UNAVAILABLE["conversation"])
        if started == "elsewhere":
            there = self.conversation.satellite
            where = f"at {self.spoken_name(there)}" if there else "somewhere else"
            return ActionResult(False, f"We're already talking {where}.")
        # Also when one is on here already, which just says it again. No chime: the session plays the
        # listening sound.
        return ActionResult(True, CONVERSATION_STARTED)

    @tool("Start an open conversation to make a plan in, written up from the start.", needs="conversation",
          for_model=False, not_in_routines=NOT_IN_A_ROUTINE)
    def start_plan(self):
        # His plan phrases, so marked as if he'd said "write that up" too: on 30 Nov Claude never offered to.
        before = self.conversation.number_at(self.satellite)
        result = self.start_conversation()
        number = self.conversation.number_at(self.satellite)
        # Only the one just started: one on here already is marked by Conversation, as it asks Claude.
        if not result.ok or number is None or number == before or self.plans is None:
            return result
        # Plans off or not set up: started anyway, with no claim of writing.
        if self.plans.mark(self.satellite, number) != "started":
            return result
        return ActionResult(True, f"{CONVERSATION_STARTED} I'll write it up as we go.")

    @tool(
        "End the open conversation, for when the user says they're done or says goodbye, in any words - 'okay, "
        "I'm done, thanks', 'that's enough for now', 'let's stop planning for now', 'I said that's all' - even with "
        "other speech heard around their words. Not for 'stop', said to stop a reply, nor for a request "
        "which is only finished with. What happened is said for you, so just reply 'Okay.'",
        needs="conversation_open",
    )
    def end_conversation(self):
        # Where it's on here only: it may have ended, and another begun elsewhere, since the tool was offered.
        # And only the one the turn was heard in, should another have begun here.
        if not self.conversation.end("said", satellite=self.satellite, number=self.turn_conversation):
            # It ended itself since the tool was offered.
            return ActionResult(False, UNAVAILABLE["conversation_open"])
        return ActionResult(True, CONVERSATION_ENDED)

    @tool(
        "Move the open conversation up to a bigger model, for when the talk has turned to planning something "
        "through or needs real working-out which a quick answer won't do - a route with several stops, a "
        "schedule, weighing up a choice. Call it and say nothing else: Nova says it's thinking, then the same "
        "request is asked again of the bigger model, whose answer is the reply. Never for ordinary questions or "
        "commands.",
        needs="think_harder",
    )
    def think_harder(self):
        # LLMHandler answers Claude's call itself, by asking again, so it's never run as an action: this is
        # only what the call means.
        return self.use_bigger_model()

    # Plans

    @tool(
        "Write up the plan being talked through in this conversation as a note in the user's vault, kept up to "
        "date as you go on. Call it when they say yes to your offer or ask for it in any words - 'write that "
        "up', 'save this as a plan' - or say they want to make a plan - 'can we make a plan, I need to clear the "
        "garage'. Never unasked.",
        needs="plans",
    )
    def write_up_plan(self):
        # Tied to the conversation it was asked in, which may end before the mark: never the next one.
        # The one the turn was heard in, where the session says, which is "over" to the mark once it has ended.
        conversation = self.turn_conversation
        if conversation is None:
            conversation = self.conversation.number_at(self.satellite)
        if conversation is None:
            return ActionResult(False, UNAVAILABLE["conversation_open"])
        started = self.plans.mark(self.satellite, conversation)
        if started == "started":
            return ActionResult(True, "I'll write it up as we go.")
        if started == "already":
            return ActionResult(True, "I'm already writing it up.")
        if started == "over":
            return ActionResult(False, UNAVAILABLE["conversation_open"])
        # Switched off since the tool was offered.
        return ActionResult(False, self._plans_unready())

    @tool("Say which plans the user has.", needs="plans_list", for_model=False, changes=False)
    def list_plans(self):
        if not self.plans.ready:
            return ActionResult(False, self._plans_unready())
        found = self.plans.latest(self.plans.read_out)
        if not found:
            return ActionResult(True, "You don't have any plans yet.")
        today = _today()
        told = [f"{entry.title}, from {_plan_day(entry.day, today)}" for entry in found]
        names = told[0] if len(told) == 1 else ", ".join(told[:-1]) + ", and " + told[-1]
        return ActionResult(True, f"Your latest {'plan is' if len(told) == 1 else 'plans are'} {names}.")

    # The bigger model, by his words - see Conversation, which asks again once this has moved up.

    @tool("Move the open conversation up to the bigger model.", needs="conversation_open", for_model=False)
    def use_bigger_model(self):
        # Where it's on here only: it may have ended, and another begun elsewhere, since it was asked for.
        if not self.conversation.move_up(self.satellite, number=self.turn_conversation):
            return ActionResult(False, UNAVAILABLE["conversation_open"])
        return ActionResult(True)

    @tool("Go back to the usual model in the open conversation.", needs="conversation_open", for_model=False)
    def use_quick_model(self):
        if not self.conversation.move_down(self.satellite, number=self.turn_conversation):
            return ActionResult(False, UNAVAILABLE["conversation_open"])
        return ActionResult(True, QUICK_ANSWERS)

    # Opening, searching and closing on a computer

    @tool(
        "Open an app, game or program on a computer, for 'open Fortnite', 'fire up Rocket League', 'launch "
        "Discord on my PC'. Give its name as the user said it; the computer's own list is matched for you, and "
        "if none fits you're told the closest names to choose from or ask about. Not for web pages: use "
        "open_web_page. What happened is said for you, so just reply 'Okay.'",
        needs="computer",
        required=["name"],
        name={"type": "string", "description": "The app's name, as the user said it, e.g. 'Fortnite'."},
        where=ON_A_COMPUTER,
    )
    def open_on_computer(self, name: str = "", where: Optional[str] = None):
        if not isinstance(name, str) or not name.strip():
            return {"success": False, "message": "I didn't catch what to open."}
        return self.computer.open(name.strip(), _where(where))

    @tool(
        "Open a web page in the browser on a computer, for 'open the BBC website', 'go to youtube.com'. Give its "
        "address, e.g. 'bbc.co.uk' or 'https://www.bbc.co.uk/sport' - only https pages open. What happened is "
        "said for you, so just reply 'Okay.'",
        needs="computer",
        required=["url"],
        url={"type": "string", "description": "The page's web address, e.g. 'bbc.co.uk'."},
        where=ON_A_COMPUTER,
    )
    def open_web_page(self, url: str = "", where: Optional[str] = None):
        if not isinstance(url, str) or not url.strip():
            return {"success": False, "message": "I didn't catch which page to open."}
        return self.computer.open_url(url.strip(), _where(where))

    @tool(
        "Search the web in the browser on a computer, only when the user names the computer or its browser, or says "
        "'google ...': a plain 'search for ...' wants an answer from you. What happened is said for you, so just "
        "reply 'Okay.'",
        needs="computer",
        required=["words"],
        words={"type": "string", "description": "What to search for."},
        where=ON_A_COMPUTER,
    )
    def search_on_computer(self, words: str = "", where: Optional[str] = None):
        if not isinstance(words, str) or not words.strip():
            return {"success": False, "message": "I didn't catch what to search for."}
        return self.computer.search(words.strip(), _where(where))

    @tool(
        "Close a program on a computer, for 'close Discord', 'quit Steam on my PC' - or the window in front, for "
        "'close this', with name 'this'. It's closed as its own close button does. What happened is said for you, "
        "so just reply 'Okay.'",
        needs="computer",
        required=["name"],
        name={"type": "string", "description": "The program's name, as the user said it, or 'this' for the window "
                                               "in front."},
        where=ON_A_COMPUTER,
    )
    def close_on_computer(self, name: str = "", where: Optional[str] = None):
        if not isinstance(name, str) or not name.strip():
            return {"success": False, "message": "I didn't catch what to close."}
        return self.computer.close(name.strip(), _where(where))

    @tool(
        "Hide a program on a computer, for 'hide Discord', 'minimise Steam on my PC' - or the window in front, for "
        "'hide this', with name 'this'. Its windows go to the taskbar as its own minimise button sends them, and "
        "nothing is closed. What happened is said for you, so just reply 'Okay.'",
        needs="computer",
        required=["name"],
        name={"type": "string", "description": "The program's name, as the user said it, or 'this' for the window "
                                               "in front."},
        where=ON_A_COMPUTER,
    )
    def hide_on_computer(self, name: str = "", where: Optional[str] = None):
        if not isinstance(name, str) or not name.strip():
            return {"success": False, "message": "I didn't catch what to hide."}
        return self.computer.hide(name.strip(), _where(where))

    # Memory

    @tool(
        "Remember something about the user for the future: the people in their life, "
        "their work, home, routines, plans, likes and dislikes - anything a good personal "
        "assistant would want to know later. Call it whenever they mention something like "
        "that, even in passing and without being asked ('I've started a new job at Tesco', "
        "'my sister's called Amy'), as well as when they say 'remember that...' - "
        "alongside answering them, not instead. Not for what you already know, one-off "
        "requests, or passwords, codes or bank details, ever. A complaint about something "
        "you do ('you always ask me that') is never a wish for you to keep doing it: don't "
        "remember it as one. 'I'll remember that' is said for you, after your reply.",
        needs="memory",
        required=["fact"],
        fact={
            "type": "string",
            "description": "One short fact, said to the user, e.g. 'You work at Tesco.' or 'Your sister is called Amy.'",
        },
    )
    def remember(self, fact: Optional[str] = None):
        # Claude remembers alongside answering, so even a failure - a full memory, a full disk - is a
        # note said after the answer, never in its place.
        return {**self.memory.remember(fact), "note": True}

    @tool(
        "Forget something remembered about the user, when they ask you to or say it's "
        "wrong - 'forget that I work at Tesco', 'I don't live there any more'. Pass it "
        "roughly as they said it. To correct something, forget the old fact and "
        "remember the new one.",
        needs="memory",
        required=["fact"],
        fact={"type": "string", "description": "What to forget, roughly as the user put it."},
    )
    def forget(self, fact: Optional[str] = None):
        # What was forgotten, and where, are for the settings page's Undo. Left in, they'd
        # go back to Claude as the tool's answer, and into the history and the logs.
        result = self.memory.forget(fact)
        return {key: value for key, value in result.items() if key not in ("forgotten", "at")}

    @tool(
        "Forget everything remembered about the user - only when they clearly ask for "
        "that, e.g. 'forget everything you know about me'. Never for forgetting one thing.",
        needs="memory",
    )
    def forget_everything(self):
        return self.memory.forget_everything()

    # Run in place of Claude's forget_everything when the user's own words this turn never said "forget" (see
    # LLMHandler.process_query), as pc_power is asked first - so a mishearing, or text Claude read from outside,
    # can't forget everything, which can't be undone. A yes runs it as Nova's own action, never the model's.
    @tool(
        "Ask before forgetting everything remembered about the user, for a plain yes.",
        needs="memory",
        for_model=False,
        not_in_routines="A routine can't stop to ask, so nothing was forgotten.",
    )
    def offer_forget_everything(self):
        return {"success": True, "message": "Forget everything I know about you?",
                "ask_first": Action("forget_everything")}

    @tool(
        "Say what you remember about the user, for 'what do you know about me?' or "
        "'what have I told you?'. It's read out for you, so just reply 'Okay.'",
        needs="memory",
        changes=False,
    )
    def list_memories(self):
        return self.memory.describe()

    # Batteries

    @tool(
        "Say how full the batteries of the user's devices are - their phone, tablet, Mac and "
        "the like - for 'how's my Mac's battery?', 'what's my phone on?' or 'battery levels'. "
        "Give the device as the user said it, or leave it out for all of them. It's read out "
        "for you, so just reply 'Okay.'",
        needs="batteries",
        changes=False,
        device={
            "type": "string",
            "description": ("Which device, as the user said it, e.g. 'mac', 'phone', 'tablet' or "
                            "'galaxy s24'. Leave out for every battery."),
        },
    )
    def get_batteries(self, device: Optional[str] = None):
        try:
            batteries = self.batteries.read()
        except HOME_FAILURES as e:
            logger.warning(f"Couldn't read the batteries: {e}")
            return {"success": False, "message": HomeAssistant.failure_message(e)}
        found = find(batteries, device or "")
        if not found:
            # Nothing asked for is every battery, as find has it, so none found then means there are none.
            if set((device or "").lower().split()) <= {"all"}:
                return {"success": False, "message": "Home Assistant doesn't have any batteries to tell you about."}
            return {"success": False, "message": "You don't have a battery called that."}
        now = time.time()
        if set((device or "").lower().split()) <= {"all"}:
            # Every battery in the house can be dozens, which said_all sums up.
            return {"success": True, "message": said_all(found, now, self.batteries.stale_after)}
        return {"success": True, "message": " ".join(said(battery, now, self.batteries.stale_after)
                                                     for battery in found)}

    # Where the phone is, and ringing it - see devices.py

    # Not HomeAssistant.find_device, which finds Nova's own device for its room.
    @tool(
        "Say where one of the user's devices is - their phone, tablet or Mac, or anything in Home Assistant's "
        "Find My, such as a tracker tag - and ring it if asked ('find my phone', 'make my tablet ring', 'where's "
        "my wallet'). What's found is said for you, so just reply 'Okay.'",
        needs="home",
        required=["device"],
        private=True,
        device={
            "type": "string",
            "description": "Which device, as the user said it, e.g. 'phone', 'tablet', 'mac', 'galaxy s24' or 'wallet'.",
        },
        ring={"type": "boolean", "description": "True to ring it as well, wherever it is."},
    )
    def find_device(self, device: Optional[str] = None, ring: bool = False):
        # Every answer is private: even "I haven't got a device called that" is about the user's devices.
        targets, trouble = self._devices_meant(device or "phone")
        if trouble:
            return {"success": False, "message": trouble, "private": True}
        now = time.time()
        parts, ok = [], True
        for app_device, find_my in targets:
            shown = app_device or find_my
            parts.append(where(shown, now))
            # Never the place itself, which is the user's alone.
            logger.info(f"Said where the {shown.name} is")
            if ring:
                rang, said_of_ringing = self._ring_through(app_device, find_my)
                ok = ok and rang
                parts.append(said_of_ringing)
        return {"success": ok, "message": " ".join(parts), "private": True}

    @tool(
        "Stop a device ringing which find_device rang through Find My - 'stop ringing my phone', 'found it', 'I've "
        "found my wallet'. Leave device out for whatever was rung in the last few minutes. What happens is said "
        "for you, so just reply 'Okay.'",
        needs="home",
        device={"type": "string", "description": "Which device, as the user said it - only when they named one."},
    )
    def stop_finding(self, device: Optional[str] = None):
        if device:
            targets, trouble = self._devices_meant(device)
            if trouble:
                return {"success": False, "message": trouble}
            stopping = []
            for app_device, find_my in targets:
                if find_my is None or find_my.stop is None:
                    return {"success": False, "message": f"I can't stop your {said_as(app_device or find_my)} "
                                                         f"ringing from here."}
                stopping.append((app_device, find_my))
        else:
            stopping = [(None, find_my) for find_my in self.rang.lately()]
            if not stopping:
                return {"success": False, "message": "I haven't rung anything lately."}
        failed = []
        for app_device, find_my in stopping:
            word = said_as(app_device or find_my)
            try:
                self.home.press(find_my.stop)
            except (requests.RequestException, NotAllowed) as e:
                logger.warning(f"Couldn't stop the {find_my.name} ringing through Find My: {e}")
                failed.append(word)
                continue
            self.rang.stopped(find_my)
            logger.info(f"Stopped the {find_my.name} ringing through Find My")
        if failed:
            return {"success": False, "message": f"I couldn't stop your {listed(failed, 'and')} ringing."}
        return {"success": True, "message": "Stopped."}

    def _devices_meant(self, asked: str) -> Tuple[List[Tuple[Optional[AppDevice], Optional[FindMyDevice]]],
                                                   Optional[str]]:
        """
        The devices some words mean, each as the app's device and Find My's for the same
        phone or tablet - either of them None where there's only the other.

        The app's devices are found first, by kind ("phone") or name ("galaxy s24"), as the
        batteries are; else Find My's alone, by their names ("wallet"). Find My being
        unreadable only means there's none of its devices to go by.

        Args:
            asked: The words, e.g. "phone" or "my wallet".

        Returns:
            The devices and None - or no devices and what to say: why Home Assistant couldn't
            be asked, there's no device called that, or - for several of Find My's alone -
            "Which one: Keys or Wallet?".
        """
        try:
            devices = [AppDevice.from_home(found) for found in self.home.app_devices()]
        except HOME_FAILURES as e:
            logger.warning(f"Couldn't read the Home Assistant app's devices: {e}")
            return [], HomeAssistant.failure_message(e)
        try:
            find_mys = [FindMyDevice.from_home(found) for found in self.home.find_my_devices()]
        except HOME_FAILURES as e:
            logger.warning(f"Couldn't read Find My's devices, so the app's are all there is: {e}")
            find_mys = []
        found = find(devices, asked)
        if found:
            return [(app_device, find_my_for(app_device, find_mys)) for app_device in found], None
        theirs = find(find_mys, asked)
        if not theirs:
            return [], "You don't have a device called that."
        if len(theirs) > 1:
            return [], f"Which one: {listed([said_as(find_my) for find_my in theirs], 'or')}?"
        # One the app is on as well, called by Find My's name for it - "the galaxy" - is still the app's too.
        app_device = next((app_device for app_device in devices if find_my_for(app_device, theirs) is theirs[0]), None)
        return [(app_device, theirs[0])], None

    def _ring_through(self, app_device: Optional[AppDevice], find_my: Optional[FindMyDevice]) -> Tuple[bool, str]:
        """
        Rings a device through Find My's Play sound, which is louder and surer, and can be
        stopped by voice - else, if Find My hasn't got it, has its button unavailable (as while
        Google can't be reached) or fails to press it, through the app's
        notification, as before. The Mac always by notification: Google doesn't find it.

        Returns:
            Whether it rang, and what to say: "Ringing your phone.", or why not.
        """
        if find_my is not None and find_my.play and not (app_device is not None and app_device.computer):
            word = said_as(app_device or find_my)
            if not find_my.ready:
                # Pressed, it would do nothing, and Home Assistant would still say it had.
                logger.warning(f"Find My can't ring the {find_my.name} now - its Play sound is unavailable"
                               + (" - ringing it by the app's notification" if app_device else ""))
                if app_device is None:
                    return False, f"I couldn't ring your {word}."
                return self._ring(app_device)
            try:
                self.home.press(find_my.play)
            except (requests.RequestException, NotAllowed) as e:
                # Home Assistant answers with an error when Google can't be reached, too.
                logger.warning(f"Couldn't ring the {find_my.name} through Find My: {e}"
                               + (" - ringing it by the app's notification" if app_device else ""))
            else:
                self.rang.rang(find_my)
                logger.info(f"Rang the {find_my.name} through Find My")
                return True, f"Ringing your {word}."
            if app_device is None:
                return False, f"I couldn't ring your {word}."
        logger.info(f"Ringing the {app_device.name} by the app's notification")
        return self._ring(app_device)

    def _ring(self, device: AppDevice) -> Tuple[bool, str]:
        """
        Rings a device through its notify service.

        Args:
            device: The device.

        Returns:
            Whether Home Assistant took it, and what to say: "Ringing your phone.", or why not.
        """
        word = said_as(device)
        call = ring_call(device)
        outcome, error = self._notify(device, "ring", call["message"], data=call["data"])
        if outcome == "taken":
            return True, f"Ringing your {word}."
        if outcome == "no service":
            return False, f"Your {word} can't be rung, as it doesn't have the Home Assistant app's notifications."
        if outcome == "unanswered":
            # Sent, but unanswered - so it may well be ringing.
            return False, f"{NO_ANSWER}, so I can't tell whether your {word} rang."
        if outcome == "token":
            return False, HomeAssistant.failure_message(error)
        return False, f"I couldn't ring your {word}."

    def _notify(self, device: AppDevice, doing: str, message: str, title: Optional[str] = None,
                data: Optional[Dict] = None) -> Tuple[str, Optional[Exception]]:
        """
        Sends a device a notification through its notify service - one place for ringing
        and sending, so what each says of a failure can't drift apart.

        Args:
            device: The device.
            doing: What for, for the log only, e.g. "ring".
            message: The message.
            title: Its title, or None.
            data: What else the app is given, or None.

        Returns:
            "taken" once Home Assistant took it, "no service" if the device hasn't got a notify
            service, "unanswered" if it was sent but Home Assistant didn't answer in time,
            "token" if it refused Nova's token, else "failed" - with the error, if there was
            one. A connection which timed out before anything was sent is "failed".
        """
        if device.notify is None:
            return "no service", None
        try:
            self.home.notify(device.notify, message, title=title, data=data)
        except requests.ConnectTimeout as e:
            # A Timeout too, but nothing was sent, so it certainly wasn't rung or sent.
            logger.warning(f"Couldn't reach Home Assistant to {doing} the {device.name}: {e}")
            return "failed", e
        except requests.Timeout as e:
            logger.warning(f"Home Assistant didn't answer in time to {doing} the {device.name}: {e}")
            return "unanswered", e
        except (requests.RequestException, NotAllowed) as e:
            logger.warning(f"Couldn't {doing} the {device.name}: {e}")
            if getattr(getattr(e, "response", None), "status_code", None) == 401:
                return "token", e
            return "failed", e
        # Never the words, which may be the user's alone.
        logger.info(f"Notified the {device.name} to {doing}")
        return "taken", None

    # The PC - see pc.py

    @tool(
        "Turn the user's Windows PC on, shut it down, restart it, put it or its screen to sleep, lock it, or say "
        "whether it's on. Only ever for the PC, never the Mac or any other computer: the Mac's done by saying it "
        "at the Mac ('restart the Mac'). What happens is confirmed for you, so just reply 'Okay.' Shutting down "
        "and restarting ask the user first, for you, so never ask yourself.",
        needs="pc",
        required=["action"],
        action={"type": "string", "enum": ["on", "off", "restart", "sleep", "screen_off", "lock", "status"]},
        name={"type": "string", "description": "Which PC, as the user said it - only when they've been asked which."},
    )
    def pc_power(self, action: Optional[str] = None, name: Optional[str] = None, from_model: bool = False):
        at_pc = self.at_pc()
        # With no PC named, at a PC it's that one.
        if at_pc and not name:
            name = self.pc_name()
        # Outside a conversation a deliberate wake word or press came first. In one here none need, so a remark not
        # meant for Nova could shut the PC down: there shutting down and restarting ask first. So they do whenever
        # Claude chose them, which can take the wrong computer, or a yes to its own question for one to this
        # (1 Dec: "restart the Mac", misheard, restarted the PC).
        talking = self.conversation is not None and self.conversation.on_at(self.satellite)
        return self.pc.act(action or "", name or None, defer=at_pc, ask=talking or from_model)

    # Only ever run by the conversation, on the user's yes to pc_power's or offer_pc_power's question - so
    # Claude, which isn't offered it, can't shut the PC down without one.
    @tool(
        "Do what was asked of the PC's power, once the user has said yes.",
        needs="pc",
        required=["action"],
        for_model=False,
        action={"type": "string", "enum": list(OFFERED_POWER)},
        name={"type": "string", "description": "Which PC, as the user said it, or left out."},
    )
    def press_pc_button(self, action: Optional[str] = None, name: Optional[str] = None):
        if action not in OFFERED_POWER:
            return {"success": False, "message": "I didn't catch what to do with your PC."}
        return self.pc.act(action, name or None, defer=self.at_pc())

    # Run in place of Claude's pc_power when the user's own words never asked for the computer's power (see
    # LLMHandler.process_query), as a download is offered - so text Claude read from outside can't work it.
    @tool(
        "Ask before doing something to the PC's power, for a plain yes.",
        needs="pc",
        required=["action"],
        for_model=False,
        action={"type": "string", "enum": list(OFFERED_POWER)},
        name={"type": "string", "description": "Which PC, as Claude gave it, or left out."},
    )
    def offer_pc_power(self, action: Optional[str] = None, name: Optional[str] = None):
        at_pc = self.at_pc()
        return self.pc.act(action or "", name or (self.pc_name() if at_pc else None), defer=at_pc, offer=True)

    # The Mac's power, done by the Mac itself - see computers.py and mac_power.py. Only ever run by the local
    # rules, said at the Mac, and the yes to its question: Claude, which isn't offered it, can't shut the Mac down.
    @tool(
        "Put the Mac the user is talking at to sleep, lock it, turn its screen off, shut it down or restart it.",
        needs="mac",
        required=["action"],
        for_model=False,
        action={"type": "string", "enum": ["on", "off", "restart", "sleep", "screen_off", "lock"]},
        confirmed={"type": "boolean", "description": "Whether the user has said yes to shutting down or restarting."},
    )
    def mac_power(self, action: Optional[str] = None, confirmed: bool = False):
        # As pc_power: in a conversation here a remark not meant for Nova could shut it down, so that asks first.
        talking = self.conversation is not None and self.conversation.on_at(self.satellite)
        return self.computer.power(action or "", confirmed=confirmed is True, talking=talking)

    # Journeys - see journeys.py

    @tool(
        "Say how long a journey takes, or when to leave for one - 'how long's the drive to work?', 'how long to "
        "walk to the station?', 'what time do I leave for uni?', 'when should I set off to be at my gran's "
        "for 6?', 'how long's the drive from my gran's to work?'. Give each place as the user said it, never a "
        "guess at an address. It can start from any place: whenever they name one, always give it as start, as "
        "without it the answer is for a different journey. Leave mode out unless they say how they're travelling: "
        "it's by car then, and on foot on a walk with their headphones on. "
        "Set leave when they ask when to leave or set off, and arrive_at only when they say a time to be there. "
        "What's found is said for you, so just reply 'Okay.' If it asks 'When do you need to be there?', call "
        "this again with leave and arrive_at, and the same start if there was one, once they've said. If they then say "
        "which place they meant - 'no, the one in York', 'I mean the football ground' - call it again with that place, "
        "the same mode they were travelling by, and the rest as it was.",
        needs="journeys",
        required=["place"],
        place={"type": "string", "description": "Where to, as the user said it - 'work', 'my gran's', 'the station', "
               "'the nearest petrol station' - with its 'nearest' or 'closest', and what it is to be near to: 'the nearest "
               "Asda to my gran's' is one place, and has no start. Give a name just as it is, even if it "
               "looks misspelt: it's put right for you by where they are. Only when they say which town it's in, give "
               "both spelt right with a comma between: 'Clifford's Tower, York'."},
        start={"type": "string", "description": "Where from, as the user said it - 'my gran's', 'home', a postcode - "
               "whenever they name where it starts. Leave it out if they don't, or say 'from here'. Given as place is."},
        mode={"type": "string", "enum": ["driving", "walking", "cycling", "transit"],
              "description": "How they're travelling, 'by car' and 'drive' too; left out if they don't say."},
        leave={"type": "boolean", "description": "True when they ask when to leave or set off."},
        arrive_at={"type": "string", "description": "The time they need to be there, only when they said one: "
                   "local 24-hour 'HH:MM', or 'YYYY-MM-DD HH:MM' for another day."},
        day={"type": "string", "description": "The day asked about, as YYYY-MM-DD, worked out from today's date - "
             "only when the user names a day, e.g. tomorrow. Leave it out otherwise."},
        open_in={"type": "string", "enum": ["best", "waze", "maps"],
                 "description": "Only when they ask to be taken there: 'best', or the app if they name one."},
    )
    def journey(self, place=None, mode=None, leave=None, arrive_at=None, day=None, start=None, open_in=None):
        return self._journey_answer(place, mode, leave, arrive_at, day, start, open_in)

    def _journey_answer(self, place, mode, leave, arrive_at, day, start, open_in, **known) -> Dict:
        """What a journey asked for here is answered with - known is the one the user has said yes to, if he has."""
        phone = self._phone_asked_at()
        at_phone = {}
        if phone is not None:
            at_phone = {"phone": phone, "open_in": open_in or None}
            settled = self.driving.ways_settled(self.satellite, phone.drive) if self.driving is not None else ()
            if settled:
                at_phone["settled"] = settled
        # Waze knows the way by car alone.
        mode = mode or ("driving" if open_in == "waze" else self.usual_way())
        answer = self._said_if_slow(lambda: self.journeys.ask(
            place or "", mode, bool(leave), arrive_at or None, satellite=self.satellite, day=day or None,
            start=start or None, **at_phone, **known))
        opens = answer.pop("opens", None)
        if opens is not None:
            # Once the time has been said, as the map app may well talk over it - and not if he talks over that.
            answer.update(after_said=lambda: self._open_way(phone, opens.params, after=True), if_heard=True)
        return answer

    def _said_if_slow(self, work_out: Callable[[], Any], longest: Optional[float] = None) -> Any:
        """
        Works out a journey, or does something else he waits for, saying "Let me check." once in the turn if that takes over
        SLOW_JOURNEY. It goes on while that is said, on a thread of its own, as this one is what may speak. For what wasn't
        asked aloud nothing is said.

        Args:
            work_out: Works it out.
            longest: The longest to wait for it, in seconds, or None for LONGEST_JOURNEY.

        Returns:
            What that gave, or that it takes too long after the longest - what it comes to then is let go of. What
            it raised is raised here.
        """
        came: queue.SimpleQueue = queue.SimpleQueue()
        longest = LONGEST_JOURNEY if longest is None else longest

        def work() -> None:
            try:
                came.put((work_out(), None))
            except Exception as e:
                came.put((None, e))

        began = time.monotonic()
        threading.Thread(target=work, daemon=True, name="journey").start()
        try:
            answer, error = came.get(timeout=SLOW_JOURNEY)
        except queue.Empty:
            if self.asked_aloud() and not self._checked:
                self._checked = True
                try:
                    self.say_after(LET_ME_CHECK)
                except Exception as e:
                    logger.warning(f"Could not say a line first: {type(e).__name__}")
            try:
                answer, error = came.get(timeout=max(0, began + longest - time.monotonic()))
            except queue.Empty:
                logger.warning("A journey took too long to work out, so it was given up on")
                return {"success": False, "message": TOO_LONG}
        if error is not None:
            raise error
        return answer

    # Only ever run by the conversation, on the user's yes to "Is that the one?", asked of a place which is a very long
    # walk away.
    @tool(
        "Say how long a journey takes to a place the user has said is the one.",
        needs="journeys",
        required=["place"],
        for_model=False,
        place={"type": "string", "description": "Where to, as journey was given it, and the rest as well."},
        mode={"type": "string", "description": "How they're travelling."},
        leave={"type": "boolean", "description": "Whether when to leave was asked."},
        arrive_at={"type": "string", "description": "The time they need to be there."},
        day={"type": "string", "description": "The day asked about."},
        start={"type": "string", "description": "Where from."},
        open_in={"type": "string", "description": "The map app to open it in, if they asked to be taken there."},
        known={"type": "object", "description": "The journey they were asked about, as Journeys keeps it."},
    )
    def journey_there(self, place=None, mode=None, leave=None, arrive_at=None, day=None, start=None, open_in=None,
                      known=None):
        return self._journey_answer(place, mode, leave, arrive_at, day, start, open_in, known=known)

    def _open_way(self, phone, way: Dict, after: bool = False) -> Dict:
        """
        Opens the way to a place on the phone it was asked for at.

        Args:
            phone: The phone.
            way: The params of an open_journey Action.
            after: Whether the reply has been said already, so what came of it is said here - unless it is just as
                was asked, which he sees.

        Returns:
            Dict with 'success' and the 'message' to say.
        """
        reply = self.journeys.open_way(**way, phone=phone, satellite=self.satellite)
        if reply["success"] and reply["message"] != LEFT_IT:
            self._settle_way(way)
        if after and not reply.get("as_asked"):
            self.say_after(reply["message"])
        return reply

    def _settle_way(self, way: Dict) -> None:
        """Notes that the way to a place was opened or turned down, so it isn't offered again on this drive or walk."""
        if self.driving is not None and self.phone is not None:
            self.driving.settle_way(self.satellite, self.phone.drive, way["destination"])

    def declined(self, asked: Action) -> None:
        """Told as the user says no to something Nova asked first."""
        if asked.tool == "open_journey":
            self._settle_way(asked.params)

    # Only ever run by the conversation, on the user's yes to journey's "Shall I open it in Waze?" - so Claude,
    # which isn't offered it, opens nothing on the phone which wasn't asked for.
    @tool(
        "Open the way to a place in a map app on the user's phone, once they've said yes.",
        needs="journeys",
        required=["place", "destination", "mode", "app"],
        for_model=False,
        changes=False,
        place={"type": "string", "description": "What the place is called."},
        destination={"type": "string", "description": "Where to, as it was asked."},
        mode={"type": "string", "description": "How they're travelling."},
        app={"type": "string", "enum": ["waze", "maps"], "description": "The map app."},
        metres={"type": "number", "description": "How long the journey is, if it's from where the phone is."},
        latitude={"type": "number", "description": "Where the place is, if that is known."},
        longitude={"type": "number", "description": "The same."},
    )
    def open_journey(self, place=None, destination=None, mode=None, app=None, metres=None, latitude=None, longitude=None):
        phone = self._phone_asked_at()
        if phone is None:
            return {"success": False, "message": "I can only open that when you ask me on your phone."}
        return self._open_way(phone, {"place": place or "", "destination": destination or "",
                                      "mode": mode or "driving", "app": app or "maps", "metres": metres,
                                      "latitude": latitude, "longitude": longitude})

    # Nothing is ever called by this one: it asks, and only his yes to that calls, by the next. Claude can't give a number
    # which isn't said first, nor say that a call is made.
    @tool(
        "Find the phone number of a place or a business and ask the user whether to call it: 'call the Grand Hotel', 'ring "
        "the garage on Example Road', 'ring the closest Domino's'. Only for a place which they or you have named, or the "
        "closest of a chain or a kind they want called now: never give it a sort of place in a town, 'football pitches in "
        "Leeds', which has no number. For 'are there any pitches I can book in Leeds?', 'where can I get a tyre changed in "
        "York?' or 'who does boiler repairs in Leeds?', with 'and what's their number' too, look it up on the web first, and "
        "tell them a place or two by name, with the number of the one which suits. It only ever asks: nothing is called before they "
        "say yes to it, which is heard for you. What's found is said for you, so just reply 'Okay.' Give the place as they "
        "said it, and leave it out for 'call them' and 'ring that number', about a number you've just said. If they then "
        "say which place they meant, call this again with that one. Not for 'call me at seven', which is an alarm, nor for "
        "a reminder to call somebody, 'call it a day' or what something is called. When you tell them a phone number, "
        "write it in digits, one abroad with its country's code. They are asked for you whether to call it, so never ask "
        "that yourself, and never say that you're calling. For an ambulance, the police, the fire brigade or the coastguard "
        "call this at once with that as the place, wherever they are and however they ask: they're told to dial 999.",
        not_in_routines="A routine can't call anybody.",
        changes=False,
        place={"type": "string", "description": "The place, as the user said it, with any 'nearest' or 'closest' - and with "
               "the town after a comma, only if they said which. Or the number itself, if they say one or choose one of "
               "several you've said."},
        name={"type": "string", "description": "With a number as the place: whose it is, as the user should hear it."},
        answer={"type": "string", "description": "Whatever else they asked in the same breath, answered in a sentence or two: "
                "it is said first. Left out if they only want a call."},
        person={"type": "boolean", "description": "True if it's a person they want to call, and not a place or a business."},
    )
    def call_place(self, place=None, name=None, answer=None, person=None, from_model=False):
        # The answer is the Conversation's to say, as it comes before whatever is said here.
        words = " ".join(str(place or "").split())
        # Before anything else, as whoever needs 999 is to be told at once, wherever he asks.
        if re.fullmatch(rf"(?:(?:for|me|us) )*{phone_numbers.EMERGENCY}", words.lower().rstrip(".!")):
            return {"success": False, "message": DIAL_NOW.format(number="999")}
        number = phone_numbers.heard(words) or next(iter(phone_numbers.found(words)), None)
        if number in ("999", "112"):
            return {"success": False, "message": DIAL_NOW.format(number=number)}
        if number is not None and not phone_numbers.may_call(number):
            return {"success": False, "message": f"I can't call {phone_numbers.spoken(number)}, {DIAL_IT}"}
        phone = self._phone_asked_at()
        if phone is None:
            return {"success": False, "message": CALL_FROM_THE_PHONE}
        if not phone.knows_calls:
            return {"success": False, "message": CALL_NEEDS_THE_APP}
        if number is not None:
            whose = " ".join(str(name or "").split()) or (self._numbers_of if self._numbers == [number] else "")
            said = f"{phone_numbers.spoken(number)}."
            heard = self.number_waits() and number in self._numbers or number in phone_numbers.said_by_him(self.his_words)
            if from_model and not whose and not heard:
                # A yes would be to a number of nobody he has heard of.
                return {"success": True, "message": said, "look_further": WHOSE_NUMBER}
            return self._ask_to_call(f"{whose[0].upper()}{whose[1:]}, {said}" if whose else said, number, whose)
        if person or FAMILY.fullmatch(words):
            return {"success": False, "message": ONLY_PLACES_CALLED}
        if not words:
            return self._which_number()
        if self.journeys is None:
            return {"success": False, "message": f"To find a number I need Home Assistant, which isn't set up. {SET_UP_HOME}"}
        return self._call_found(phone, words)

    def _call_found(self, phone, place: str, **known) -> Dict:
        """The question whether to call a place, once it is found - known is the one of two he has just said it is."""
        answer = self._said_if_slow(lambda: self.journeys.number_of(place, self.satellite, phone, **known))
        if "number" not in answer:
            return answer
        return self._ask_to_call(answer["message"], answer["number"], answer["name"])

    def _ask_to_call(self, message: str, number: str, name: str) -> Dict:
        """
        The question whether to call a number which may be, after a message with it in - or the message alone if there is
        another number in it, as in a taxi firm's name, which a yes could be to as well.
        """
        numbers = phone_numbers.found(message)
        self._note_numbers(numbers, name if numbers == [number] else "")
        if numbers != [number]:
            return {"success": True, "message": message}
        return {"success": True, "message": message, "question": SHALL_I_CALL, "ask_first": self._to_call(number, name)}

    def _which_number(self) -> Dict:
        """What "call them" comes to: whether to call the number she said last, or which of those she did."""
        numbers = [each for each in self._numbers if phone_numbers.may_call(each)] if self.number_waits() else []
        if not numbers:
            return {"success": False, "message": WHICH_TO_CALL}
        said = [phone_numbers.spoken(each) for each in numbers]
        if len(numbers) == 1:
            of = self._numbers_of
            return self._ask_to_call(f"{of[0].upper()}{of[1:]}, {said[0]}." if of else f"{said[0]}.", numbers[0], of)
        some = list(zip(numbers, WHICH_NUMBER))
        answers = [(rf"(?:(?:yes|yeah|no|um|oh|call|ring) )*(?:the )?(?:{words})(?: one| number)?", number)
                   for number, (_, words) in some]
        answers.append((r"(?:(?:yes|yeah|no|um|oh|call|ring) )*(?:the )?last(?: one| number)?", numbers[-1]))
        names = [name for _, (name, _) in some]
        return {"success": True, "message": f"I said {', and '.join(said)}. Which one?", "ask_first": WhichOne(
            tuple((words, Action("call_place", {"place": number})) for words, number in answers),
            f"Which one, the {' or the '.join(names)}?")}

    # Only ever run by the conversation, on the user's answer to "Which one?", asked of two shops of a chain's.
    @tool(
        "Ask the user whether to call the place they have said is the one.",
        needs="journeys",
        required=["place"],
        for_model=False,
        changes=False,
        place={"type": "string", "description": "The place, as call_place was given it."},
        known={"type": "object", "description": "The one they said it is, as Journeys keeps it."},
    )
    def call_there(self, place=None, known=None):
        phone = self._phone_asked_at()
        if phone is None or not phone.knows_calls:
            return {"success": False, "message": CALL_FROM_THE_PHONE}
        return self._call_found(phone, place or "", known=known)

    # Only ever run by the conversation, on the user's clear yes to "Shall I call them?", asked of this very number. A wrong
    # call costs somebody else's time, so it goes by all of this once more.
    @tool(
        "Call a number from the user's phone, once they've said yes to it.",
        required=["number"],
        for_model=False,
        not_in_routines="A routine can't call anybody.",
        number={"type": "string", "description": "The number, in its one form."},
        name={"type": "string", "description": "Whose it is, or nothing if that isn't known."},
    )
    def call_number(self, number=None, name=None):
        phone = self._phone_asked_at()
        if phone is None or not phone.knows_calls:
            return {"success": False, "message": CALL_FROM_THE_PHONE}
        if not phone_numbers.may_call(number or ""):
            return {"success": False, "message": f"I can't call that number, {DIAL_IT}"}
        # Once that has been said, as the call takes the sound, and not if he talks over it.
        return {"success": True, "message": f"Calling {name or 'them'}.", "if_heard": True,
                "after_said": lambda: self._call(phone, number, name or "")}

    def _call(self, phone, number: str, name: str) -> Dict:
        """
        Has the phone call a number, and says what came of it unless it simply calls.

        Returns:
            Dict with 'success' and the 'message', which is never the number.
        """
        did = phone.call(number, name)
        if self.noted is not None:
            # Her "Calling them." is all Claude has of it, which says neither whom nor whether it began.
            who = name or phone_numbers.spoken(number)
            self.noted(f"On the user's yes Nova called {who} just before this." if did == "calling"
                       else f"The phone didn't answer, so whether {who} was called isn't known." if did is None
                       else f"No call to {who} was made just before this, though they said yes: it came to \"{did}\".")
        message = NO_ANSWER_TO_CALL if did is None else CALL_CAME_TO.get(did, CANT_CALL)
        if message:
            self.say_after(message)
        return {"success": did in ("calling", "dialler", "notification", "dropped"), "message": message}

    # The user's own place, so what's said is private: Claude's history has only that it was said, as of where
    # their phone is.
    @tool(
        "Say where the user is now, for 'where am I?' - the street and the town. What's found is said for you, so "
        "just reply 'Okay.'",
        needs="phone_place",
        private=True,
        changes=False,
    )
    def where_am_i(self):
        phone = self._phone_asked_at()
        if phone is None:
            return {"success": False, "message": UNAVAILABLE["phone_place"], "private": True, "told_claude": NOT_FOUND_HERE}
        here = phone.ask_where(name=True) or {"problem": "none"}
        if here.get("place"):
            place = here["place"]
            if (here.get("accuracy") or 0) > ROUGH_PLACE:
                # Not that sure of where the phone is, the street is a guess, and the town isn't.
                place = here.get("town")
                if not place:
                    return {"success": False, "message": WHERE_ROUGH, "private": True, "told_claude": NOT_FOUND_HERE}
            return {"success": True, "message": f"You're near {place}.", "private": True,
                    "told_claude": "I said where you are."}
        message = WHERE_NO_NAME if "latitude" in here else WHERE_TROUBLE[here["problem"]]
        return {"success": False, "message": message, "private": True, "told_claude": NOT_FOUND_HERE}

    # Only ever run by the conversation, on the user's yes to journey's "Want a reminder?" - so Claude,
    # which isn't offered it, can't set one without a yes.
    @tool(
        "Set the reminder to leave, once the user has said yes.",
        needs="journeys",
        required=["place", "destination", "origin", "mode", "arrive", "leave_by"],
        for_model=False,
        place={"type": "string", "description": "What the place is called."},
        destination={"type": "string", "description": "Where to, as it was asked."},
        origin={"type": "string", "description": "Where from."},
        mode={"type": "string", "description": "How they're travelling."},
        arrive={"type": "number", "description": "When they need to be there, in epoch seconds."},
        leave_by={"type": "number", "description": "When they need to leave, in epoch seconds."},
        watch={"type": "boolean", "description": "Whether the traffic is watched until then."},
        start={"type": "string", "description": "What the place it starts from is called, if one was named."},
        his_alone={"type": "boolean", "description": "Whether it is the user's alone though it is from home."},
    )
    def set_leave_reminder(self, place=None, destination=None, origin=None, mode=None, arrive=None, leave_by=None,
                           watch=None, start=None, his_alone=None):
        # A reminder like any other, so one set at a push-to-talk satellite rings, and the traffic's changes are
        # said, on the always-on one it's handed to.
        ring = self._ring_on_satellite()
        # It stays there, so "put that on the Pi" said next mustn't move what was set before it.
        self.just_set = []
        return self._say_where_it_rings(
            self.journeys.remind(place or "", destination or "", origin or "zone.home", mode or "driving",
                                 float(arrive or 0), float(leave_by or 0), bool(watch), satellite=ring,
                                 start=start or "", **({"his_alone": True} if his_alone else {})), ring)

    # Notifications

    @tool(
        "Send something to the user's phone, as a notification - for 'send that to my phone', "
        "'text me the recipe', 'put the shopping list on my phone'. Write out in full what "
        "they'd want to read there: it isn't said out loud, so it can be longer and more "
        "detailed than a spoken reply. Leave text out to send exactly what you last said. "
        "Give device only when the user names one other than their phone, e.g. 'mac' or 'tablet'.",
        needs=("ntfy", "home"),
        last_answer="text",
        text={"type": "string", "description": "What to send, written to be read."},
        title={"type": "string", "description": "A few words saying what it is, e.g. 'Pancake recipe'."},
        device={"type": "string", "description": "Which device, if not their phone, e.g. 'mac' or 'tablet'."},
    )
    def send_to_phone(self, text: Optional[str] = None, title: Optional[str] = None,
                      device: Optional[str] = None):
        # Claude's "my mac" or "the phone" is the device itself, so it's "your mac", and the
        # phone is still the phone.
        asked = re.sub(r"^(?:my|the) ", "", (device or "").strip().lower())
        # The phone is ntfy whatever Home Assistant is doing, so it's never looked up.
        phone_only = asked in ("", "phone", "mobile")
        found = []
        if not phone_only:
            if self.home is None:
                return {"success": False,
                        "message": f"Sending to your {asked} needs Home Assistant, which isn't set up. {SET_UP_HOME}"}
            try:
                found = find([AppDevice.from_home(app) for app in self.home.app_devices()], asked)
            except HOME_FAILURES as e:
                logger.warning(f"Couldn't read the Home Assistant app's devices: {e}")
                return {"success": False, "message": HomeAssistant.failure_message(e)}
            if not found:
                return {"success": False, "message": "You don't have a device called that."}
        # Any phones among them go by ntfy, as the phone always has; the rest by notify.
        by_ntfy = phone_only or any(app_device.phone for app_device in found)
        others = [app_device for app_device in found if not app_device.phone]
        phone, trouble = "", None
        if by_ntfy:
            if self.ntfy is None:
                trouble = UNAVAILABLE["ntfy"]
            else:
                # Read once, so a topic cleared on the settings page meanwhile is never sent to as "".
                phone = self.ntfy.phone
                if not phone:
                    trouble = ("Sending to your phone needs its ntfy topic, which isn't set up. "
                               "Add it on the settings page, under Notifications.")
        # Said at once if the phone is all there is to send to - else after the others have it,
        # which don't need ntfy.
        if trouble and not others:
            return {"success": False, "message": trouble}
        if not text:
            if self.last_answer is None:
                return {"success": False, "message": "There's nothing to send yet."}
            asked_for, text = self.last_answer
            title = title or asked_for
        title = (title or "From Nova")[:100]

        sent, failed = [], []
        if trouble:
            failed.append(f"I couldn't send that to your phone. {trouble}")
        elif by_ntfy:
            if self.ntfy.send(phone, text, title=title):
                sent.append("phone")
            else:
                failed.append("I can't reach ntfy right now.")
        for app_device in others:
            failure = self._send_to(app_device, text, title)
            if failure:
                failed.append(failure)
            else:
                sent.append(app_device.name)
        if not failed:
            return {"success": True, "message": "Sent.", "chime": True}
        # Which got it matters when only some did, so it isn't sent again to those.
        got = f"Sent to your {' and your '.join(sent)}. " if sent else ""
        return {"success": False, "message": got + " ".join(failed)}

    def _send_to(self, device: AppDevice, text: str, title: str) -> Optional[str]:
        """
        Sends a notification to a device through its notify service.

        Args:
            device: The device.
            text: What to send.
            title: A few words saying what it is.

        Returns:
            None once Home Assistant took it, else what to say of why not.
        """
        # Words, whatever Claude gave - a number has no strip() to check it with.
        text = str(text)
        if text.strip() in APP_COMMANDS or text.strip().startswith(APP_COMMAND_STARTS):
            text = NOT_A_COMMAND + text
        outcome, error = self._notify(device, "send to", text, title=title)
        if outcome == "taken":
            return None
        if outcome == "no service":
            return f"Your {device.name} doesn't have the Home Assistant app's notifications."
        if outcome == "unanswered":
            return f"{NO_ANSWER}, so I can't tell whether that was sent to your {device.name}."
        if outcome == "token":
            return HomeAssistant.failure_message(error)
        return f"I couldn't send that to your {device.name}."

    @tool(
        "Read out the notifications which came in without being said - at night, or while "
        "they couldn't be fetched - for 'any notifications?' or 'what are my notifications?'. "
        "They're read out for you, so just reply 'Okay.'",
        needs="ntfy",
    )
    def read_notifications(self):
        return self.ntfy.unheard()

    @tool(
        "Read out the whole of the last notification, for 'tell me more' or 'what was that "
        "about?' just after one was said. It's read out for you, so just reply 'Okay.'",
        needs="ntfy",
        changes=False,
    )
    def tell_me_more(self):
        return self.ntfy.tell_more()

    # The helper

    # What's said is the helper's own words - see Helper.hand_over - so Claude is only to say 'Okay.'. This is what
    # Claude is told while the helper only looks: see _hand_over_told for while it makes changes as well.
    @tool(
        "Hand a job to your helper, who looks into it for a minute or more. Its answer is said to the user for you "
        "when it comes. Use it whenever none of your other tools can find something out, or it takes several steps, "
        "such as why something isn't working. What it can do now: {can} Before you tell the user you can't find "
        "something out or do it, call this, unless another tool's answer says what to tell them. Call it once, with "
        "everything they want looked into in one job. Not for what another tool gives, for facts or news on the web, "
        "which are look_up's, or for chat. What happens next is said for you, so just reply 'Okay.'",
        needs="helper",
        not_in_routines="A routine can't hand over a job.",
        required=["job", "kind"],
        job={"type": "string", "description": "The whole job, in the user's words, 2,000 characters at most."},
        kind={"type": "string", "enum": list(JOB_KINDS),
              "description": "look if it only needs finding out, change if anything would be changed, restarted, "
                             "installed, deleted or sent, other if it isn't something the helper can do now."},
        about={"type": "string", "description": "What it's about in a few words, as you'd say it: 'the backup sync'."},
        background={"type": "string", "description": "Anything said just before which the helper needs, or nothing."},
        understood={"type": "string",
                    "description": "For a change: what you understood they want, said back to them in one short "
                                   "sentence. It's said for you, before 'I'll work on it.'"},
        about_nova={"type": "boolean",
                    "description": "true if it's about you, Nova: something you just got wrong, said twice or didn't "
                                   "hear, or can't do and they say you should. The last minutes of your log go with "
                                   "it."},
        # Only offered while the helper uses websites, see _hand_over_told.
        websites={"type": "boolean",
                  "description": "true if it needs a website used right now: whether something is free, in stock or "
                                 "on, or what it costs, at a place or shop. Then kind is look, for 'can I get a "
                                 "table?' as well: it finds out, and never books or buys. The helper is told which "
                                 "town the user is in and finds a place itself if they name none, so never ask them "
                                 "for either or look that up first. Everything they said about it has to stand in "
                                 "job, as nothing else is passed on for these. Their words are heard, not typed, so write "
                                 "what they most likely meant, which is what that shop or place is known for: "
                                 "'pictures' which are free or available are sports pitches, unless they name a film "
                                 "or a cinema, 'Gall's' or 'Gulls' is Goals, the five-a-side centres, and a 'police "
                                 "station five' is a PlayStation 5."},
    )
    def hand_over(self, job=None, kind=None, about=None, background=None, understood=None, about_nova=None,
                  websites=None):
        # Claude's own arguments, whatever their type: each is checked, as the helper's own limits are the contract's.
        if not isinstance(job, str) or not job.strip():
            return {"success": False, "message": "I didn't catch what to look into."}
        if kind not in JOB_KINDS:
            return {"success": False, "message": "I didn't catch whether that's for looking into or changing."}
        if about is not None and not isinstance(about, str) or background is not None and not isinstance(background, str):
            return {"success": False, "message": "I didn't catch what that job's about."}
        about, background = about or "", background or ""
        if len(job) > MOST_JOB:
            return {"success": False, "message": "That job is too long. Put it in fewer words."}
        # A label and a background are Claude's own, so cut to fit rather than refused.
        about = one_line(about, MOST_ABOUT)
        if len(background) > MOST_JOB:
            background = (background[:MOST_JOB].rsplit(None, 1) or [""])[0]
        if kind == "change" and not background.strip() and _NAMES_NOTHING.fullmatch(job.strip()) \
                and self._helper_changes():
            return {"success": False, "message": WHATS_WRONG}
        # The phone is only asked where it is for a job which that goes with.
        for_websites = websites is True and kind == "look" and self._helper_uses_websites(handing_over=True)
        place, trouble = self._where_he_is() if for_websites else (None, None)
        result = self.helper.hand_over(job, about, kind, background, self.satellite,
                                       understood=understood if isinstance(understood, str) else "",
                                       quoted=self._her_log() if about_nova is True else "", web=place)
        if trouble in NO_TOWN and result["success"] and self.journeys is not None:
            hint = self.journeys.once_a_day(self.satellite, NO_TOWN[trouble])
            result = {**result, "message": f"{result['message']} {hint}".strip()}
        return result

    def _where_he_is(self) -> Tuple[Dict[str, str], Optional[str]]:
        """
        Where the user is, for a job for websites: the town, and the first half of the postcode with the town he
        lives in alone, each "" if it isn't known. At a phone the town is the one the phone gives and never the one
        he lives in, as he may be anywhere, and at a computer he has taken out there is none. It's for the helper
        alone: never logged, and Claude isn't told it.

        Returns:
            That, and why the phone couldn't tell, as protocol.WHERE_PROBLEMS has it, or None.
        """
        settings = self.config.section if self.config else lambda name: {}
        home = town = (settings("journeys").get("town") or "").strip()
        here = None
        if self.phone is not None or self.at_phone():
            phone = self._phone_asked_at()
            here = self._said_if_slow(lambda: phone.ask_where(name=True)) if phone is not None else None
            town = ((here or {}).get("town") or "").strip()
        elif not self._is_home():
            town = ""
        lives_there = bool(home) and town.casefold() == home.casefold()
        return ({"town": town, "postcode": (settings("helper").get("outcode") or "") if lives_there else ""},
                (here or {}).get("problem"))

    def _is_home(self) -> bool:
        """Whether the user is at home as he speaks here, for anywhere but a phone - by the rule journeys go by."""
        said = self.at_home()
        return self.journeys.at_home(self.satellite, said) if self.journeys is not None else said is not False

    def _her_log(self) -> str:
        """
        The last minutes of Nova's own log, for the helper to see what went wrong - or "" for one which only
        looks, as only one which makes changes is given it, or if it can't be read. The helper masks it.
        """
        try:
            if CODE not in self.helper.takes():
                return ""
            return last_minutes(os.path.join(paths.LOGS_DIR, "backend.log"))
        except Exception as error:
            logger.error(f"The log couldn't be read for the helper: {type(error).__name__}")
            return ""

    # Only ever read, by Claude, to answer from - Helper.describe quotes what the helper wrote, which isn't the
    # user's, and says so at its head.
    @tool(
        "Read what your helper found and how its jobs are going, for 'what did you find?', 'how's that job going?', "
        "and 'tell me more' or any question about something it found. It gives the full findings of the newest "
        "finished job, or of the one named in about. It only knows what was asked then: another day, time, place or "
        "thing, such as 'any tomorrow then?', is a new job for hand_over.",
        needs="helper",
        reads=True,
        about={"type": "string", "description": "Which job, in a few words, if the user named one."},
    )
    def helper_jobs(self, about=None):
        return self.helper.describe(about if isinstance(about, str) else None)

    @tool(
        "Stop the last job you handed to your helper, or the one the user names, for 'stop that job' or 'never mind "
        "looking into that'. Not for music, timers or anything else. It's said for you, so just reply 'Okay.'",
        needs="helper",
        about={"type": "string", "description": "Which job, in a few words, if the user named one."},
    )
    def stop_job(self, about=None):
        return self.helper.stop_latest(about if isinstance(about, str) else None)

    # The daily article - see article.py. What's said is the article's own, or that it's being written.

    @tool(
        "Say today's daily article, its short spoken version, for 'what's in my article?', 'read me my article' or "
        "'anything I should know today?'. One not written yet is written now and said when it's ready. It's said "
        "for you, so just reply 'Okay.'",
        needs="article",
        changes=False,
    )
    def read_article(self):
        return {"success": True, "message": self.article.ask(self.satellite, "say")}

    @tool(
        "Send today's daily article to the user's phone, for 'send my article to my phone'. One not written yet is "
        "written now and sent when it's ready. What happens is said for you, so just reply 'Okay.'",
        needs="article",
    )
    def send_article(self):
        return {"success": True, "message": self.article.ask(self.satellite, "send")}

    @tool(
        "Write today's daily article again and say it when it's ready, for 'update my article' or 'redo my "
        "article'. What happens is said for you, so just reply 'Okay.'",
        needs="article",
    )
    def update_article(self):
        return {"success": True, "message": self.article.ask(self.satellite, "again")}

    @tool(
        "Read out the rest of today's daily article, part by part, for 'tell me more' or 'read me the rest' just "
        "after its spoken version was said. It's read out for you, so just reply 'Okay.'",
        needs="article",
        changes=False,
    )
    def read_article_rest(self):
        return {"success": True, "message": self.article.rest() or "Today's article isn't written yet."}

    # Undoing

    @tool(
        "Undo the last playlist, calendar or settings change you made - adding, removing, moving or renaming, a new "
        "playlist, a like, or a setting - for 'undo that', 'put it back' or 'take that back'. It only reaches that change "
        "while it's the last thing done. What it did is said for you, so just reply 'Okay.'",
        needs=None,
    )
    def undo_last_change(self):
        taken = self.last_change.take()
        if isinstance(taken, str):
            return {"success": False, "message": taken}
        return taken()
