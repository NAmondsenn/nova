"""
Conversation Module.

Decides how to answer what the user said: whether it answers a question the
assistant asked, stops something ringing, is an everyday command handled locally or
goes to Claude, which actions to run, and how they're confirmed - a sound, or words,
and whether to listen for an answer afterwards. Or, when Claude takes it for speech from
a film playing in the room, that nothing is done at all.

This used to be tangled up with the recording and playback, with its
ordering rules held in comments and instance flags, so none of it could be tested
without a microphone - or reused for anything which hears the user another way, like
a desktop push-to-talk or a satellite. Now each satellite's session (see session.py)
turns speech into text and the reply back into sound, and everything in between is
here, in plain Python: text in, Reply out.
"""

import logging
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Callable, Dict, List, Optional, Tuple, Union

from voice_assistant.actions import (CALL_ASKERS, CONVERSATION_ENDED, LEFT_IT, LET_ME_THINK, NOBODY_CALLED, SHALL_I_CALL,
                                     Action, ActionExecutor, ActionResult, Choice, WhichOne, bare_acknowledgement, confirm)
from voice_assistant import phone_numbers
from voice_assistant.article import TELL_ME_MORE
from voice_assistant.clock_ringing import Where, heard_in
from voice_assistant.devices import told_claude
from voice_assistant.intents import (told_to_call_999, told_to_end, told_to_pause, told_to_repeat, told_to_snooze, told_to_stop,
                                     wants_a_plan)
from voice_assistant.journeys import LEAVE_REMINDER_SET, NEAR_HIM
from voice_assistant.logging_setup import TRANSCRIPT
from voice_assistant.timeline import Timeline

# Logger setup
logger = logging.getLogger(__name__)

# What was going off at the moment the wake word fired, when nothing was.
NOTHING_RINGING = {"insistent": False, "insistent_entries": [], "reminder": None, "reminder_sounding": False}

# What start() sets afresh for each request: what was ringing as it began, how it began, and the
# questions asked in it - kept aside by aside().
TURN = ("ringing", "talked_over", "pressed", "ignore_lone_word", "unwoken", "in_car", "follow_ups",
        "reminder_offered", "reminder_answer_pending", "asked_first", "after_news", "after_article")

# Seconds to wait for Home Assistant's lights before asking Claude without them. Every
# request to Claude includes the lights, so a Home Assistant which is slow or down must
# cost roughly this much at most, rather than the five seconds anything else waits -
# "what's the weather" shouldn't take longer because the lights couldn't be read.
LIGHTS_TIMEOUT = 1.5

# Said when Claude takes what it heard for speech from what's playing, while it was told
# nothing plays - as when nothing was caught at all.
NOT_CAUGHT = "I didn't catch that."

# Said when the last words are asked for again, and nothing was said lately.
NOTHING_SAID = "I haven't said anything for a while."
# What Claude's history has once they've been said again. They may be somebody else's - a notification's, the helper's -
# or the user's alone, such as where he is, so never the words themselves: see Conversation._say_again.
SAID_AGAIN = "I said the last thing again, word for word."

# Said for a routine's step which would shut down or restart a computer - one rule, however the step is worded
# and whether or not it would have asked first, as a routine may run by itself with nobody there.
POWER_NOT_IN_A_ROUTINE = "A routine can't shut down or restart a computer. Ask me yourself."
# The tools which do that - Claude's, the local rules', the yes to Nova's question and the question itself.
POWER_TOOLS = ("pc_power", "press_pc_button", "mac_power", "offer_pc_power")
# Said for anything else a routine's step would only have asked to do to the PC's power: nobody would be
# listening for the answer, as a routine may run by itself.
OFFER_NOT_IN_A_ROUTINE = "A routine can't stop to ask, so the PC was left as it was."

# Said for an action which raised - see Conversation._execute.
COULDNT_DO = "I couldn't do that."

# A routine's steps by their place, as said when one of them fails - routines.MOST_STEPS of them.
STEP_PLACES = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")

# The whole of what may be said back to "Want me to download it?" to do it, and to leave it. Not
# Clock.answer_to_offer, which takes "stop", "cancel" or "thanks" for a yes - harmless for a
# reminder, but for a download it'd start one - and "yes" with a request after it ("yes, play
# music") for one too. Anything else is a fresh request, and nothing is pressed.
AGREED = {"yes", "yeah", "yep", "yup", "yes please", "do it", "go ahead", "go on", "sure", "ok do it",
          "okay do it"}
DECLINED = {"no", "nope", "nah", "no thanks", "no thank you", "don't", "dont", "don't do it", "no don't",
            "stop", "cancel", "cancel that", "cancel it", "leave it", "no leave it", "never mind", "nevermind",
            "not now", "no not now"}

# What Claude is told with a request begun over its last reply - by the voice, the wake word or a press - as
# nothing else in its history says the reply was stopped part way, so it might build on words never heard.
TALKED_OVER_NOTE = ("The user began speaking before your last reply had finished, so they may not have heard "
                    "the end of it.")

# And with a message which asks for a plan in an open conversation - see Conversation._ask_claude.
PLAN_ASKED_NOTE = ("The user is asking for a plan, and from now on this conversation is being written up as one. "
                   "Tell them in a few words that you'll write it up as you go, and answer what they said.")

# What Claude is told while Nova's own question about the daily article stands, as it never hears the question.
ARTICLE_OFFER_NOTE = ('Nova has just asked the user: "Do you want to hear your daily article?" Nova reads it when it '
                      "is asked for: the read_article tool.")

# The whole of what says yes at a phone in the car, where a passenger or the radio says "yeah" and "go on" too: to a
# journey to open, and to something big which was read back.
CLEAR_YES = r"(?:hey nova )?yes(?: yes)*(?: please)?(?: do it)?(?: nova)?"
# What does to a journey besides, as it names what is to be done. Speech-to-text may hear Waze as "ways".
CLEAR_OPEN = (r"(?:hey nova )?(?:(?:yes|yeah) )*(?:please )?open (?:it(?: in (?:google )?(?P<within>maps|waze|ways))?|"
              r"(?:google )?(?P<app>maps|waze|ways))(?: nova)?")
# What's said to any other yes to a journey there.
SAY_YES = "Say yes and I'll open it."

# What says yes and no to "Is that the one?" besides a plain yes and no, and what a no is answered with.
THE_ONE = (r"(?:(?:hey nova|yes|yeah|yep|yup|ok|okay) )*(?:(?:that's|thats|that is) (?:it|right|correct|(?:the )?one)|that one|"
           r"(?:it|that) is|correct|the one)(?: yes| yeah)?(?: nova)?")
NOT_THE_ONE = (r"(?:no|nope|nah)|(?:(?:no|nope|nah) )*(?:it isn't|it's not|it is not|that isn't (?:it|right|the one)|"
               r"(?:that's|that is) not (?:it|right|the one)|(?:that's|that is) wrong|not that one|(?:that's |it's )?(?:the )?wrong one)")
WHICH_ONE = "Okay. Which one did you mean?"
# What says no to both of two shops, besides a plain no.
NEITHER = r"(?:no )?(?:neither|none)(?: of (?:them|those|these))?(?: one)?(?: thanks| thank you)?"

# What says yes to "Shall I call them?", in all the ways he says it at home: words which name the call, or a yes, with small
# words round either. A call can't be taken back and rings at somebody else's, so with others to be heard, in the car and in
# an open conversation, only one with a "yes" in it or the call named does: see _says_to_call.
CALL_NAMED = (r"(?:(?:call|ring|phone) (?:them|it|that|that one|(?:that|the) number)|give (?:them|it) a (?:ring|call|bell|buzz)|"
              # As speech to text often has "call".
              r"cool (?:them|it))(?: up| back| for me)*")
_YES = r"(?:yes|yeah|yep|yup|aye)"
_THANKS = r"(?:thanks|thank you|cheers|ta)"
_NICE = r"(?:lovely|great|brilliant|perfect|very much|a lot|mate|alright|all right)"
_SMALL = rf"(?:hey nova|nova|um|uh|er|oh|well|ok|okay|please|now|then|and|(?:can|could|will|would) you|{_THANKS})"
# "That's it" says by itself that he wants no more: see ROUNDS_OFF. It is only a yes straight after one, with no thanks after.
_ENOUGH = r"(?:that's|that is) (?:it|right|all)"
_GOES = (rf"(?:{_YES}(?: (?:that's|that is) (?:it|right)(?!.*\b(?:{_THANKS}|{_NICE})\b))?|sure|definitely|absolutely|of course|"
         rf"go on|go ahead|go for it|please do|do it|do that|(?:that's|that is) the one|{CALL_NAMED})")
YES_TO_CALL = rf"(?:{_SMALL} )*{_GOES}(?: (?:{_SMALL}|{_NICE}|{_GOES}))*"
# What rounds the talk off instead, looked at only once it is no yes: thanks with no yes in it, or that it was all he wanted. She
# only says "Okay." to it.
ROUNDS_OFF = (rf"(?=.*\b{_ENOUGH}\b|(?!.*\b{_YES}\b).*\b{_THANKS}\b)"
              rf"(?:(?:{_SMALL}|{_NICE}|{_YES}|{_ENOUGH}|no|right|cool|good|for now|that's great)(?: |$))+")
# What says no to it, besides a plain no, and what's said to a yes which isn't clear enough, and once he was asked twice.
DONT_CALL = (r"(?:(?:no|nope|nah|oh|um|actually|sorry|wait|hang on|okay|ok) )*(?:no|nope|nah|not now|leave it|never mind|"
             rf"(?:don't|do not)(?: (?:do it|bother|{CALL_NAMED}))?)(?: thanks| thank you| nova)*")
SAY_YES_TO_CALL = "Say yes and I'll call them."
NO_YES_CAUGHT = "I didn't catch a yes, so I'll leave it."
# How often in a row he is asked whether to call one number. Claude, given a yes she doesn't know for one, asks for it again.
MOST_CALL_ASKS = 2
# Claude's own question whether to call, at the end of what it says, though it's told not to ask: Nova asks in its place, as
# a yes to Claude's would only have her ask again. Not one which asks something else as well: "or text it to you?". Where the
# number is in that question alone, it is kept instead: see _claudes_question.
CLAUDE_ASKS = re.compile(r"[\s,;]*(?:and |so )?(?:shall|should|can) i (?:call|ring|phone|dial)\b(?![^.!?]*\bor\b)[^.!?]*\?\s*$|"
                         r"[\s,;]*(?:and |so )?(?:do you want|would you like|want|like) me to (?:call|ring|phone|dial)\b"
                         r"(?![^.!?]*\bor\b)[^.!?]*\?\s*$", re.IGNORECASE)

# What says yes to "Shall I open it in Waze?" besides a plain yes - AGREED - by the app which was offered.
OPEN_IT = (r"(?:(?:yes|yeah|yep|sure|okay|ok) )*(?:(?:open|start) (?:it|that)(?: up)?(?: in (?:google )?{app})?|open (?:google )?{app}|"
           r"take me there)")

# What Claude is told as it is asked once more, once call_place found no number for what it gave it.
LOOK_FURTHER = (
    "You gave call_place \"{place}\" for this just now, and Google has no number for that: {said} The user hasn't heard so. If "
    "it is a sort of place and not one by name, or Google hasn't got it, look it up on the web, and tell them a place or two "
    "by name with the number of the one which suits, or that you found none. If they named no town, the web can't tell what "
    "is near them: just say in a sentence that you found none near them. Either way "
    "never send them to a website. Don't give call_place the same again.")

# And where it went to the web for what is near him, which tells it that nobody knows where he is.
ASK_CALL_PLACE = ("You said that you don't know where the user is, who hasn't heard so. The call_place tool finds a sort of place "
                  "near where they are, with its number. Only if they want a place's number, or to call one: call it now with "
                  "the sort of place, in a word or two. If they want something else, answer as you did.")
KNOWS_NOT_WHERE = re.compile(r"\b(?:don't|do not|can't|cannot|couldn't|not sure|no idea)\b[^.?!]*\bwhere (?:exactly )?you(?:'re| are)\b|"
                             r"\bwithout (?:knowing )?(?:your location|where you(?:'re| are))\b|"
                             r"\b(?:don't have|can't see|don't know) your (?:current |exact )?location\b", re.IGNORECASE)
NONE_NEAR = "I couldn't find one near you."
WANTS_NUMBER = re.compile(r"\b(?:(?:their|its|the|a) numbers? (?:of|for)|(?:their|its) numbers?|"
                          r"(?:call|ring|phone) (?:up )?(?:a|an|the|some|somebody|someone|one|any|them))\b", re.IGNORECASE)

# What a question's answer may go on to with a question of its own: the time to the one he said, or whether to call it.
GOES_ON = ("journey_there", "call_there", "call_place")

# The tools of an open conversation's own phrases, whose local rules are matched even in the
# answer to a question while one is on - as at any other turn of it, where "that's all" ends it,
# and "think harder" moves it up to the bigger model.
CONVERSATION_TOOLS = ["end_conversation", "use_bigger_model", "use_quick_model", "write_up_plan",
                      "list_plans"]
# Those of a snooze, matched in the answer to a question too - see told_to_snooze.
SNOOZE_TOOLS = ["snooze", "cancel_snooze"]


@dataclass(frozen=True)
class Said:
    """
    The last words said aloud at a satellite - see Session._said_last.

    Attributes:
        words: All of them, however far they got.
        at: When they began, by time.monotonic().
        by_itself: Whether Nova said them by itself - a timer's, a notification's, the helper's - and not as
            its reply to the user.
    """
    words: str
    at: float
    by_itself: bool = False


@dataclass
class Reply:
    """
    What the assistant does in answer to one thing the user said.

    Attributes:
        say: What to say out loud, or nothing.
        sounds: Sounds to play first, as (file name, volume category) pairs.
        shown: A line to show without saying it - what a chime stood for, when the
            chime is switched off and nothing needs saying.
        listen_again: Whether the assistant asked something, or gave the news or the day's
            article, and should listen for the answer, or for more, without the wake word.
        after: Things to do once the reply has been said, each giving {"success",
            "message"} - the PC's sleep, so it isn't put to sleep mid-sentence.
        after_heard: The same, but let go of if the user talks over the reply - opening a map app.
        told: What's kept of the reply where Claude reads it later, in place of say, when any of that is the
            user's alone - "I said where you are." - or may be somebody else's words, said again. None when it's
            say itself.
        claude_answered: Whether Claude answered it, rather than Nova's own rules -
            for which model an open conversation notes answered it.
        not_for_me: Whether Claude took what was heard for speech from what's playing, so
            nobody answered it - which an open conversation counts towards its end.
        ignored: Whether it was a lone word heard between an open conversation's turns, taken
            for a mishearing: nothing is said or done, and the conversation neither keeps it
            as a turn nor counts it towards its end, as it may as well be the user's own "Okay.".
    """
    say: str = ""
    sounds: List[Tuple[str, str]] = field(default_factory=list)
    shown: str = ""
    listen_again: bool = False
    after: List[Callable[[], Dict]] = field(default_factory=list)
    after_heard: List[Callable[[], Dict]] = field(default_factory=list)
    told: Optional[str] = None
    claude_answered: bool = False
    not_for_me: bool = False
    ignored: bool = False


class Conversation:
    """The rules for answering the user, from one wake word to the end of any follow-ups."""

    def __init__(self, clock, intents, llm, actions, music, chime_enabled: Union[bool, Callable[[], bool]] = True,
                 max_follow_ups: int = 3, routines=None, satellite: Optional[str] = None,
                 playing: Optional[Callable[[], List[str]]] = None, progress: Optional[Callable[[], None]] = None,
                 room: Optional[Callable[[], List[str]]] = None, here: Optional[Callable[[], str]] = None,
                 conversing: Optional[Callable[[], bool]] = None,
                 say_first: Optional[Callable[[str], None]] = None, in_car: Callable[[], bool] = lambda: False,
                 said_last: Callable[[], Optional[Said]] = lambda: None,
                 calls: Callable[[str, bool], Optional[Action]] = lambda words, offers: None,
                 said_since: Callable[[float], bool] = lambda at: False):
        """
        Args:
            clock: The Clock, for what's ringing and for dismissing it.
            intents: The LocalIntents, for the everyday commands handled without Claude.
            llm: The LLMHandler, for everything else.
            actions: The ActionExecutor, which runs what was asked for.
            music: The MusicHold, whose pause has to land before anything else is
                sent to the music player.
            chime_enabled: Whether a success is confirmed with the chime - or a function
                giving that, asked at each use so a setting saved mid-session is used
                from the next answer.
            max_follow_ups: How many times in a row the assistant may ask a question,
                or give the news, and listen for the answer or for more without the
                wake word, so it can't hold the microphone indefinitely.
            routines: The user's Routines, or None, for the words which start one.
            satellite: The satellite the user is talking to, whose ringing - and its
                room's - alone they can hear, and so stop - or None for anything
                ringing anywhere.
            playing: Gives the names of what's playing in the user's room - see
                Session.playing_here - or None for nothing ever playing.
            progress: Called with nothing as a turn gets on - as each of Claude's responses
                comes in, and after each step of a routine - so a look-up in several rounds,
                or a routine of several slow steps, isn't taken for one which is stuck (see
                Session.moved_at). Never while waiting on anything, so one which is stuck
                still stops calling it.
            room: Gives every satellite in the user's room, theirs first, and the one
                what's set at theirs rings on - see ActionExecutor.stop_reaches - or None
                for a room of its own. What rings on any of them is stopped from here.
            here: Says which satellite the user is speaking through, for Claude - see
                Session._here - or None to say nothing of it.
            conversing: Says whether an open conversation is on at the user's satellite -
                see OpenConversation - in which every reply is listened after: so a question
                is listened for however many came before it, and the conversation's own
                phrases are heard even in its answer. None for never.
            say_first: Says something to the user and returns once it's been said, or None to say nothing -
                for "Let me think about that." before the slow request to the bigger model.
            in_car: Says whether the user is at a phone in the car, hands-free, where others are heard as well as
                him - so only a clear yes opens a journey. Never, by default.
            said_last: Gives the last words said at the user's satellite, for "say that again" - or None once
                they're too long ago, or if there are none. None by default.
            calls: Told what is about to be said, and whether he may be asked something after it, and gives what a yes
                to SHALL_I_CALL would do if a phone number in it is to be offered - ActionExecutor.number_said. None is,
                by default.
            said_since: Says whether anything else was said or rang since a moment, by time.monotonic(), which a yes may
                be to instead - Session._said_since. Nothing was, by default.
        """
        self.clock = clock
        self.intents = intents
        self.llm = llm
        self.actions = actions
        self.music = music
        self._chime_enabled = chime_enabled
        self.max_follow_ups = max_follow_ups
        self.routines = routines
        self.satellite = satellite
        self.playing = playing
        self.progress = progress or (lambda: None)
        self.room = room
        self.here = here
        self.conversing = conversing or (lambda: False)
        self.say_first = say_first
        self.at_phone_in_car = in_car
        self.said_last = said_last
        self.calls = calls
        self.said_since = said_since
        # The question which was last answered with SAY_YES, which a conversation says once of each.
        self._told_how: Optional[Action] = None
        self.start()

    def _heard_here(self) -> Where:
        """What rings where the user can hear it, to ask the clock about: their satellite's room."""
        return heard_in(self.room() if self.room is not None else [self.satellite])

    @property
    def chime_enabled(self) -> bool:
        """Whether a success is confirmed with the chime, as it is set now."""
        return self._chime_enabled() if callable(self._chime_enabled) else self._chime_enabled

    def start(self, ringing: Optional[Dict] = None, talked_over: bool = False, pressed: bool = False,
              ignore_lone_word: bool = False, unwoken: bool = False):
        """
        Starts a new conversation, as the wake word is heard.

        Args:
            ringing: What was audibly going off at that moment - Clock.ringing_state(),
                read before the conversation quietens anything, since what matters is
                what the user could hear when they started talking.
            talked_over: True when the wake word was said over the assistant's last
                reply, which was stopped there and then.
            pressed: True when it began on a press of a key, which is deliberate - so
                nothing said in it is taken for speech from what's playing.
            ignore_lone_word: True for a turn heard through an open conversation's open
                listen, with no wake word, press or typing before it, while the setting
                for it is on: a lone word there which no rule takes is ignored - see
                _lone_word.
            unwoken: True for a turn heard through a listen left open, with no wake word, press or
                typing before it - an open conversation's, or after something Nova said by itself.
                Claude is told so, and may take it for talk not meant for Nova (see _handle).
        """
        self.ringing = ringing or dict(NOTHING_RINGING)
        self.talked_over = talked_over
        self.pressed = pressed
        self.ignore_lone_word = ignore_lone_word
        self.unwoken = unwoken
        # Whether a turn of an open conversation was heard on a phone in the car just after Nova spoke, as its session
        # says once it has been heard. Claude is told so of an unwoken one.
        self.in_car = False
        # Whether the turn being answered was heard so - see _handle.
        self.unwoken_turn = False
        # Counted per conversation, not per question, so a long back and forth still
        # ends after the cap is reached.
        self.follow_ups = 0
        # The number he was last asked about calling, and how often in a row.
        self._call_asked: Tuple[str, int] = ("", 0)
        # A reminder is only offered up once per conversation, however many
        # follow-up questions it runs to. The answer to that offer is only expected
        # within the same conversation, so a question left unanswered doesn't colour
        # the next one.
        self.reminder_offered = False
        self.reminder_answer_pending = False
        if _is_article_offer(getattr(self, "asked_first", None)):
            self.llm.unnote(ARTICLE_OFFER_NOTE)
        # What a yes to the question just asked would do - setting the reminder to leave, after
        # "Want a reminder?" - or, for a question with set answers, what each would do
        # ("The microphone or the sound?"), or None. Only ever the very next thing said in the same
        # conversation answers it, so a new wake word drops it.
        self.asked_first: Union[Action, Choice, None] = None
        # Whether the reply just given was the news, listened after for "tell me more" - which, as no
        # question was asked, is no answer to one: what's said next is taken as after the wake word.
        self.after_news = False
        # The same for the day's article, said by request or added after a reply (see Session._reply_to).
        self.after_article = False
        # Earlier conversations are only remembered for a few minutes, so this
        # morning's "play that one" doesn't colour tonight's "yes".
        self.llm.forget_stale_history()
        if talked_over:
            self.llm.note(TALKED_OVER_NOTE)

    def question_may_stand(self) -> bool:
        """
        Whether the question just asked may be left standing through a turn which was no answer to it -
        a noise, or speech from what's playing (see Session._still_asked) - as any may but one whose yes
        would shut down or restart a computer, or forget everything.
        """
        return _may_stand(self.asked_first)

    def wants_quiet(self, text: str) -> bool:
        """
        Whether the turn wants nothing added after its reply, as the day's article is (see Session._reply_to):
        it was said over a reply, or as a timer or alarm went off, or it only stops something - the music
        among them - or asks for the last words again. Asked before handle, which quietens what was ringing.

        Args:
            text: What the user said.
        """
        return (self.talked_over or bool(self.ringing.get("insistent")) or self.clock.looks_like_dismissal(text)
                or told_to_stop(text) or told_to_pause(text) or told_to_snooze(text) or told_to_repeat(text))

    @contextmanager
    def aside(self):
        """
        Starts afresh, as start() does, for a routine run by itself during an open conversation - and puts
        back what the conversation's own turn had once it's done, so a question Nova had just asked there
        is still answered by what the user says next, and what was ringing as the turn began still is.
        """
        kept = {name: getattr(self, name) for name in TURN}
        self.start()
        try:
            yield
        finally:
            for name, value in kept.items():
                setattr(self, name, value)

    def offer_article(self) -> None:
        """Notes that Nova asked "Do you want to hear your daily article?": a yes reads it, and Claude is told of it."""
        self.asked_first = Action("read_article")
        self.llm.note(ARTICLE_OFFER_NOTE)

    def offer_longer_walk(self) -> None:
        """Notes that Nova asked "Shall I keep going?" as a walk is nearly over, in place of any question before it."""
        self.asked_first = Action("walk_longer")

    def drop_question(self) -> None:
        """Lets go of the question Nova asked first, and with it what Claude was told about it."""
        offered = _is_article_offer(self.asked_first)
        self.asked_first = None
        if offered:
            self.llm.unnote(ARTICLE_OFFER_NOTE)

    def handle(self, text: str, follow_up: bool = False, timeline: Optional[Timeline] = None,
               in_routine: bool = False, typed: bool = False) -> Reply:
        """
        Works out the answer to one thing the user said (see _handle). The note about an offered article goes with
        the turn, so it never heads a later message, unless the question stands again after a noise.
        """
        offered = _is_article_offer(self.asked_first)
        # What's big may be read back for a yes only to someone who said it aloud and hears that - see
        # ActionExecutor.asked_aloud. A routine's steps, in the middle of such a turn, weren't said.
        before = getattr(self.actions, "asked_aloud_on", None)
        self.actions.his_words = text
        self.actions.asked_aloud_on = None if in_routine or typed else threading.get_ident()
        try:
            return self._handle(text, follow_up=follow_up, timeline=timeline, in_routine=in_routine, typed=typed)
        finally:
            self.actions.asked_aloud_on = before
            if offered and not _is_article_offer(self.asked_first):
                self.llm.unnote(ARTICLE_OFFER_NOTE)

    def _handle(self, text: str, follow_up: bool = False, timeline: Optional[Timeline] = None,
                in_routine: bool = False, typed: bool = False) -> Reply:
        """
        Works out the answer to one thing the user said.

        Args:
            text: What they said, as transcribed, without the wake word.
            follow_up: True when it answers a question the assistant just asked, or is what
                was said after the news or the day's article - which is then taken as after the
                wake word.
            timeline: The Timeline to mark each stage on, if it's being timed.
            in_routine: True for a step of a routine, said for the user - see run_routine.
            typed: True when it was typed rather than said, so no microphone is opened for more.

        Returns:
            The Reply.
        """
        timeline = timeline or Timeline()
        # A turn heard with no wake word, press or typing: a follow-up (the answer to Nova's question, or what's
        # said after the news or the article), or one begun so (see start). Not in a conversation begun by a
        # press, which is deliberate throughout, so nothing in it is taken for a film or the room's talk.
        heard_open = (follow_up or self.unwoken) and not typed and not in_routine

        # Answering "Want a reminder?" or "Want me to download it?" - read before
        # anything else, the follow-up window's going straight to Claude included, and only
        # once: whatever's said next drops it. Only a yes runs it, and as Nova's own action,
        # never the model's. A question with set answers ("The microphone or the sound?") runs the
        # one said back.
        asked_first, self.asked_first = self.asked_first, None
        if isinstance(asked_first, Action) and asked_first.tool == "walk_longer":
            # Asked by itself, perhaps in the middle of a conversation, so the next turn is its answer only if it's
            # a plain one, and otherwise a request like any other.
            follow_up = agreed(text) is not None
        # Only the turn straight after the news, or the day's article, is heard so. It still counts towards
        # max_follow_ups, which start() alone resets, so the microphone can't be kept open by what a television says.
        after_news, self.after_news = self.after_news, False
        after_article, self.after_article = self.after_article, False
        if (after_news or after_article) and follow_up:
            follow_up = False
            # Nor is the wake word's being said over a reply, or a press, still what's going on: nobody is
            # talking over anything, so "Stop." and "Mute." are commands, and a film's line may be heard.
            self.talked_over = self.pressed = False
        self.unwoken_turn = heard_open and not self.pressed
        if asked_first is not None:
            # A yes to something big on a drive is said, where the question was heard: one typed in Home
            # Assistant could be anyone's.
            answers = (follow_up and not (typed and (_big_aloud(asked_first) or _is_call(asked_first)))
                       and (not _is_call(asked_first) or self._call_stands(asked_first)))
            in_car = self.at_phone_in_car() or _is_call(asked_first) and self.conversing()
            if (answers and _is_call(asked_first) and not (self.conversing() and told_to_end(text))
                    and _answer_to(asked_first, text)[1] is None and re.fullmatch(ROUNDS_OFF, _plain_answer(text))):
                timeline.note(outcome="asked_first_answer")
                self.llm.remember(text, "Okay.")
                return Reply(say="Okay.")
            chosen, answer = _answer_to(asked_first, text, in_car) if answers else (None, None)
            which_one = answers and answer is None and isinstance(asked_first, WhichOne)
            if which_one and (agreed(text) is False or re.fullmatch(NEITHER, _plain_answer(text))):
                timeline.note(outcome="asked_first_answer")
                self.llm.remember(text, LEFT_IT)
                return Reply(say=LEFT_IT)
            # A yes says neither of two.
            unclear = (asked_first.again if which_one and (agreed(text) or re.fullmatch(THE_ONE, _plain_answer(text)))
                       else SAY_YES if answers and answer is None and in_car and _answer_to(asked_first, text)[1] else "")
            if unclear and _is_call(asked_first):
                # Asked about once, and then left, never in silence.
                timeline.note(outcome="unclear_yes")
                said = SAY_YES_TO_CALL if self._may_ask_to_call(asked_first) and self._may_ask(own=True) else LEFT_IT
                self.llm.remember(text, said)
                if said == LEFT_IT:
                    return Reply(say=LEFT_IT)
                self.asked_first = asked_first
                return Reply(say=said, listen_again=True)
            if unclear:
                # As good as a yes anywhere else, so the question stands for a clear one. In a conversation he is only
                # told so once, or a radio's "yeah" would be answered over and over.
                self.asked_first = asked_first
                timeline.note(outcome="unclear_yes")
                if self.conversing() and self._told_how is asked_first:
                    return Reply(ignored=True)
                self._told_how = asked_first
                if self._may_ask(own=isinstance(asked_first, WhichOne)):
                    return Reply(say=unclear, listen_again=True)
                # Nobody would hear a clear one any more.
                self.asked_first = None
                return Reply(say=LEFT_IT)
            if answer is not None:
                timeline.note(outcome="asked_first_answer")
                result = self._run([Action(chosen.tool, chosen.params)])[0] if answer else None
                # The time he is told of once he is sure of the place has an offer of its own.
                asks = result.ask_first if result is not None and result.ok and chosen.tool in GOES_ON else None
                if asks and not self._may_ask(own=True):
                    result, asks = replace(result, question="", ask_first=None), None
                said = result.say if result is not None else LEFT_IT
                # Another place was meant, most likely. "Never mind" leaves it.
                which = (not answer and re.fullmatch(NOT_THE_ONE, _plain_answer(text))
                         and (chosen.tool == "journey_there" or _is_call(chosen) and agreed(text) is not False)
                         and self._may_ask(own=True))
                if which:
                    said = WHICH_ONE
                logger.info(f"{chosen.tool} {'run' if answer else 'not run'} on the user's answer")
                if not answer:
                    self.actions.declined(chosen)
                # Kept for Claude even when nothing's said now - "Asked SoulSync for Gooba. It
                # usually takes a few minutes..." - as the API refuses an exchange with no reply.
                # A private one's stand-in in its place, as for any turn - see _stand_ins.
                stand_ins = _stand_ins([chosen], [result]) if result is not None else {}
                told = stand_ins.get(0, said)
                if asks:
                    told = f"{told} {result.question}".strip()
                self.llm.remember(text, told)
                if result is None:
                    return Reply(say=said, listen_again=bool(which))
                if result.ok and result.confirm == "later":
                    # "Gooba requested." comes once SoulSync has it.
                    return Reply()
                # As if asked for outright: the mic's own sound, rather than "Microphone muted.", and
                # at the PC its shutdown pressed once the chime has played.
                sounds, messages = confirm([result], self.chime_enabled)
                after = [result.after_said] if result.ok and result.after_said and not result.if_heard else []
                after_heard = [result.after_said] if result.ok and result.after_said and result.if_heard else []
                if asks:
                    if _is_call(asks):
                        self._may_ask_to_call(asks)
                    self.asked_first = asks
                    return Reply(say=" ".join(messages), sounds=sounds, listen_again=True, told=told)
                if result.ok and _big_aloud(result.ask_first) and self._may_ask():
                    # What the yes was to is big, so on a drive it's read back in turn: a third album,
                    # say, after "Want me to download it?".
                    self.asked_first = result.ask_first
                    return Reply(say=" ".join(messages), sounds=sounds, after=after, listen_again=True)
                if self._article_said([chosen], [result]) and self._listen_for_more(typed=typed):
                    self.after_article = True
                    return Reply(say=" ".join(messages), sounds=sounds, after=after, listen_again=True)
                return Reply(say=" ".join(messages), sounds=sounds, after=after, after_heard=after_heard, told=told)
            # Anything else is a fresh request, and nothing is done.

        # Answering the assistant's own "shall I turn that reminder off?". Checked
        # before anything else bar that, since "no" here means leave it alone, while "no"
        # said to something ringing means make it stop - opposite outcomes from the
        # same word, told apart only by the question having just been asked.
        reminder_asked = self.reminder_answer_pending
        if self.reminder_answer_pending:
            self.reminder_answer_pending = False
            timeline.note(outcome="reminder_answer")
            # "No, snooze it" is neither, nor is "I did not hear that", so they fall through too.
            answer = None if told_to_snooze(text) or told_to_repeat(text) else self.clock.answer_to_offer(text)
            if answer is False:
                logger.info("Reminder left running at the user's request")
                return Reply(say=LEFT_IT)
            if answer:
                self.clock.dismiss(satellite=self._heard_here())
                logger.info("Reminder dismissed after being offered")
                return self._chime("Okay.")
            # Anything else is a fresh request, so it falls through and is handled
            # normally - the reminder simply carries on.

        # Anything short said while a timer is going off means "make it stop", so it's
        # handled here rather than going to the model, making it quicker and easier
        # to silence.
        # In an open conversation, one of the phrases which end it does that as well, whatever was
        # ringing or being said: "Okay, that's all." and "I'm done." are a dismissal's words, every
        # one, and taken only for that they left the conversation on, listening, with nothing said.
        ending = self.conversing() and told_to_end(text)
        here = self._heard_here()
        if self.clock.is_ringing(satellite=here) and self.clock.looks_like_dismissal(text):
            result = self.clock.dismiss(satellite=here)
            timeline.note(outcome="dismissed_locally")
            logger.info("Dismissed by voice without asking the model")
            if not ending:
                return self._chime(result["message"])

        # "Hey Nova, stop" or "Hey Nova, okay" over a reply only means stop talking,
        # which the wake word already did. Taken as a command, "stop" would pause the
        # music as well - which was only quiet while the assistant was talking. In an open
        # conversation, where being told to stop ends it, so is "stop talking": over a reply
        # each only stops the reply, and it's said again in the quiet to end it. An end phrase
        # is never that, and goes on to the rules, which end it.
        if self.talked_over and not follow_up and not ending and (
                self.clock.looks_like_dismissal(text) or self.conversing() and told_to_stop(text)):
            timeline.note(outcome="stopped_talking")
            logger.info("Told to stop talking, so said nothing more")
            return Reply()

        # One of the user's routines, said by its own words or asked for by name - see
        # routines.py. Not as one of a routine's own steps, which would start it again.
        routine = None if follow_up or in_routine or self.routines is None else self.routines.called(text)
        if routine:
            timeline.note(outcome="routine")
            return self.run_routine(routine, timeline=timeline)

        # A timer or alarm going off is silenced by the user saying anything at all,
        # since talking to the assistant means they've heard it. Read as the request
        # began - the wake word, or the start of a turn of an open conversation -
        # rather than now, so one which came due while it was being answered isn't
        # silenced along with it: until a reply is over it waits unheard, as
        # announcements wait for a request to end, and in an open conversation for
        # its next gap.
        heard_ringing = self.ringing.get("insistent_entries", [])

        # The last words asked for again, in the middle of a question or not. Nova has them, and Claude may not: what
        # Nova says by itself is never in its history, so asked, it said something else again.
        if told_to_repeat(text):
            timeline.note(outcome="said_again")
            if heard_ringing:
                self.clock.silence_insistent(heard_ringing)
            waited = follow_up or asked_first is not None or reminder_asked
            return self._say_again(text, waited, (asked_first, reminder_asked), (after_news, after_article),
                                   in_routine=in_routine, typed=typed)

        # The everyday commands which don't need a language model are handled straight
        # away without going to Claude, so they still work offline. Not the answer to
        # a question the assistant asked, though, which needs the conversation so far
        # to make sense of. See intents.py.
        # Bar one whose tool's answer is the user's alone - "where's my phone?" - which can't be
        # the answer to anything Nova asks, and which Claude, once asked, would hear. And in an
        # open conversation, its own phrases, as the user may end it in answer to anything, and so a
        # drive. A snooze said as one is no answer either, where "another ten minutes" may be.
        if follow_up:
            only = (ActionExecutor.private_tools() + ["end_driving_mode"]
                    + (CONVERSATION_TOOLS if self.conversing() else [])
                    + (SNOOZE_TOOLS if told_to_snooze(text) else [])
                    # Whoever needs 999 is told so at once, whatever was asked.
                    + (["call_place"] if told_to_call_999(text) else []))
            result = self.intents.match(text, only=only)
        else:
            result = self.intents.match(text)
        if result is not None and self.unwoken_turn and any(action.params.get("open_in") for action in result["actions"]):
            # "Take me to the shops", heard with no wake word or press, may be said to somebody else, so it's
            # Claude's to tell.
            logger.info("Being taken somewhere wasn't plainly asked of Nova, so asking Claude")
            result = None
        local = result is not None
        before = result.get("before") if local else None
        if before:
            # The command which ends an open conversation, heard after other words (see
            # intents.END_COMMAND_LAST). The words are still the turn, with the conversation still on for
            # them: a request said first is carried out, a video's line gets one answer or none. Then it
            # ends, whatever came of them. As the answer to Nova's question they may be its yes, which
            # the whole of what was said wasn't.
            if follow_up and _may_stand(asked_first):
                self.asked_first, self.reminder_answer_pending = asked_first, reminder_asked
            try:
                reply = self.handle(before, follow_up=follow_up, timeline=timeline, in_routine=in_routine, typed=typed)
            finally:
                self._run(result["actions"], in_routine=in_routine)
            # The end is said when nothing else was, so it's never only the falling sound.
            return reply if reply.say else Reply(say=CONVERSATION_ENDED, sounds=reply.sounds, shown=reply.shown,
                                                 after=reply.after, after_heard=reply.after_heard)
        # A lone word between an open conversation's turns, which none of the rules above took: most
        # likely a mishearing, so it isn't Claude's to answer - see _lone_word.
        if not local and self.ignore_lone_word and not follow_up and not in_routine and _lone_word(text):
            timeline.note(outcome="lone_word")
            logger.info("A lone word between a conversation's turns, so ignored")
            return Reply(ignored=True)
        claude_answered = not local
        # "Think harder", by the user's words: the conversation moves up, and what is asked of the bigger
        # model is answered as any other of Claude's answers is, from here.
        moved_up = local and any(action.tool == "use_bigger_model" for action in result["actions"])
        earlier = None
        if moved_up:
            asked = self._asked_of_the_bigger_model(text, result["actions"][0])
            if asked is None:
                return Reply(say="Okay.")
            text, earlier = asked
            local, claude_answered = False, True
            # Asked for in the user's own words, so what's asked again is plainly meant for Nova - told it was heard
            # with no wake word, the remark it was, without the reply it had, was let go.
            self.unwoken_turn = False
            # The wait for the slower model isn't silence, as when Claude moves up by itself.
            if self.say_first is not None and not in_routine:
                try:
                    self.say_first(LET_ME_THINK)
                except Exception as e:
                    logger.warning(f"Could not say a line first: {type(e).__name__}")
            result = self._ask_claude(text, in_routine=in_routine)
            # A turn nobody answered leaves the exchange it was to replace as it was.
            if earlier is not None and (not result.get("success") or result.get("not_for_me")):
                # A failure may still have something to run, which asking the same again would run twice.
                if result.get("actions"):
                    earlier["plain"] = False
                self.llm.put_back(earlier)
                # Its reply, talked over, still stands, so Claude is told so after all - see
                # _asked_of_the_bigger_model.
                if self.talked_over:
                    self.llm.note(TALKED_OVER_NOTE)
        elif local:
            timeline.note(local_intent=True)
        else:
            result = self._ask_claude(text, in_routine=in_routine)
        timeline.mark("llm_done")
        # Before anything is run or done with the turn: speech from a film has nothing ringing
        # silenced, as the user said nothing, nor kept to send to the phone.
        if result.get("not_for_me"):
            if follow_up and _may_stand(asked_first):
                # Heard where the answer to Nova's question was waited for, it wasn't the answer: the
                # question stands, with what a yes to it would do, for what the user says next.
                self.asked_first, self.reminder_answer_pending = asked_first, reminder_asked
            return self._not_for_me(result["playing"], timeline, in_routine, result.get("unwoken", False))
        actions = result.get("actions", [])

        # Every action asked for is run, in order - "pause the music and set a ten
        # minute timer" is two of them.
        action_results = self._run(actions, in_routine=in_routine)

        # Home Assistant's Assist only knows so many sentences. "Dim the lights" isn't
        # one of them, though Claude can set a brightness - so what Assist matched
        # nothing in is asked of Claude, as if no local command had matched. Only
        # remembered once that's known, or the request would be in the model's history
        # twice: here, and again from its own answer.
        if local and all(action_result.understood for action_result in action_results):
            stand_ins = _stand_ins(actions, action_results)
            self.llm.remember(text, next(iter(stand_ins.values()), result["response"]))
        elif local:
            logger.info("Home Assistant didn't understand that, so asking Claude")
            timeline.note(local_intent=False)
            claude_answered = True
            result = self._ask_claude(text, in_routine=in_routine)
            timeline.mark("llm_done")
            if result.get("not_for_me"):
                return self._not_for_me(result["playing"], timeline, in_routine, result.get("unwoken", False))
            actions = result.get("actions", [])
            action_results = self._run(actions, in_routine=in_routine)
        if claude_answered and not in_routine:
            result, actions, action_results = self._looked_further(text, result, actions, action_results)
        beside = _beside_the_call(result, actions)
        if beside:
            result = {**result, "response": beside, "answers": True}
        response_text = result["response"]
        action_results = self._without_offer(action_results, answered=bool(result.get("answers")))
        if actions:
            # Marked here rather than as each run finishes, so Assist's failed attempt
            # can't leave a time from before Claude was asked if Claude's answer has no
            # actions of its own.
            timeline.mark("action_done")
            timeline.note(actions=", ".join(action.tool for action in actions))

        # Done after the action has run, so a request which was itself about the timer
        # ("cancel the timer") still finds it ringing and dismisses it, rather than
        # finding it already silent and deleting a pending one instead.
        if heard_ringing:
            self.clock.silence_insistent(heard_ringing)

        # An action either confirms itself - the music changing, or a sound - or has
        # its message said in place of the model's own reply, which for a tool call is
        # usually just "Okay." - but not in place of what the user asked to know, which
        # nothing else would say. See confirm().
        sounds, messages = confirm(action_results, self.chime_enabled, fallback=response_text,
                                   answer=response_text if result.get("answers") else None)
        if any(_is_call(r.ask_first) for r in action_results):
            # "Shall I call them?" is only asked where a yes can't be to anything else: it's the one question, and its number
            # the one number in all that's said. Otherwise that is only said, and "call them" asks which.
            asked, reply = _only_question(" ".join(messages), action_results), " ".join(messages)
            if not (_is_call(asked) and phone_numbers.found(reply) == [asked.params["number"]]):
                action_results = [replace(r, question="", ask_first=None) if _is_call(r.ask_first) else r for r in action_results]
                sounds, messages = confirm(action_results, self.chime_enabled, fallback=response_text,
                                           answer=response_text if result.get("answers") else None)
        # A place he wants called comes after whatever else he asked, and what is asked of him last.
        places = [r.say for action, r in zip(actions, action_results) if action.tool in CALL_ASKERS]
        messages.sort(key=lambda message: 2 if message.endswith("?") else message in places)
        if action_results:
            response_text = " ".join(messages)
        after = [r.after_said for r in action_results if r.ok and r.after_said and not r.if_heard]
        after_heard = [r.after_said for r in action_results if r.ok and r.after_said and r.if_heard]
        # In Claude's own words a question may have a sentence after it. In what an action says it may be a title.
        asking = (response_text.rstrip().endswith("?")
                  or claude_answered and not action_results and _asks(response_text))

        # A phone number in what Claude says is offered to be called, last of all it says, and any number is noted for "call
        # them". Not one in a notification or the news, which nobody asked for.
        own = any(_of_a_journey(result.ask_first) for result in action_results)
        his = claude_answered and (not action_results or bool(result.get("answers"))) and not result.get("news")
        without, kept = _claudes_question(response_text) if his else (response_text, "")
        # Nor beside any other question, as a yes could be to that.
        # Nor a number which Claude gave without saying whose it is.
        may_offer = (his and "?" not in without and (not asking or without != response_text)
                     and not any(r.ask_first or isinstance(r.look_further, str) for r in action_results))
        call = self.calls(f"{without} {kept}", may_offer and self._may_ask(count=False, own=True))
        if call is not None and call.params["number"] in phone_numbers.said_by_him(text):
            # "Who is 07700 900123?" He has it already.
            call = None
        asked = call or _only_question(response_text, action_results)
        if not _is_call(asked):
            self._call_asked = ("", 0)
        elif not self._may_ask_to_call(asked):
            # Only the question goes, and what he may have asked for stays: "which number is it?"
            number, call, asked, asking = asked.params["number"], None, None, False
            action_results = [replace(r, question="", ask_first=None) for r in action_results]
            response_text = without.rstrip().removesuffix(SHALL_I_CALL).rstrip()
            if not _asks_about_it(text) and re.fullmatch(rf"(?:[^.,]+, )?{phone_numbers.spoken(number)}\.?", response_text):
                response_text = NO_YES_CAUGHT
        if _is_call(asked):
            asking = own = True
            without = without.rstrip().removesuffix(SHALL_I_CALL).rstrip()
            without += "" if not without or without.endswith((".", "!")) else "."
            question = kept or _whether_to_call(without, asked)
            asked = replace(asked, params={**asked.params, "question": question})
            response_text = f"{without} {question}".strip()

        # A reminder is left alone by all of that - it isn't insistent enough to count
        # as heard just because the user happened to speak. One caught in the quiet gap
        # between its rounds is easy to forget is even pending, so once the actual
        # request is dealt with the user is asked about it. One that was
        # mid-announcement isn't: it's loud and obvious, so it can be acknowledged
        # outright rather than needing an offer. Not tacked onto a question the model
        # is already asking, which would leave two to answer at once - and added last,
        # so it trails the answer rather than interrupting it.
        # Nor in a routine, whose next step would be taken for the answer.
        reminder = self.ringing.get("reminder")
        if (reminder and not in_routine and not self.ringing.get("reminder_sounding") and not self.reminder_offered
                and self.clock.is_ringing(satellite=self._heard_here()) and not asking):
            asking = True
            self.reminder_offered = True
            self.reminder_answer_pending = True
            response_text = f"{response_text} Also, your {reminder} reminder is still going. Want me to turn it off?".strip()

        if not response_text:
            # A download asked for says nothing until SoulSync has it, but Claude is still
            # told what its call did - "Asked SoulSync for X. It usually takes..." - rather
            # than "Done.", which it took for the download finished.
            if result.get("success") and any(r.ok and r.confirm == "later" for r in action_results):
                self.llm.record_reply(text, "", _tool_answers(actions, action_results))
            logger.info(f"Action confirmed itself: {[r.say for r in action_results]}", extra=TRANSCRIPT)
            return Reply(sounds=sounds, after=after, after_heard=after_heard, claude_answered=claude_answered)

        # Kept for "send that to my phone" - unless this was that, or the next one would
        # send "Sent.".
        if not any(action.tool == "send_to_phone" for action in actions):
            self.actions.last_answer = (text, without if _is_call(asked) else response_text)

        # The model's history only has its own text for this turn - usually "Okay." when
        # it called a tool - so it's told what's actually being said. Otherwise a
        # question an action asked ("Which one?") would be missing when the answer
        # comes back on the next turn. Only what's spoken is recorded: an action
        # confirmed by a chime or by the music changing keeps the model's own "Okay.".
        # What each action said goes with it, as the tools' own answers.
        # Where the phone is - a private answer - is the user's alone, whoever asked for it:
        # Claude's history goes to Anthropic with every later request, so it only has that it
        # was said, in place of the words. Claude needs no place to answer anything it's asked.
        # So has whatever else is kept of the turn for Claude to read, as a plan being written up - see Reply.told.
        recorded = response_text
        for index, stand_in in _stand_ins(actions, action_results).items():
            if action_results[index].say:
                recorded = recorded.replace(action_results[index].say, stand_in)
        if result.get("success"):
            self.llm.record_reply(text, recorded, _tool_answers(actions, action_results))

        # If the assistant asked something, it listens straight away for the answer -
        # but only so many times in a row, unless in an open conversation, which listens
        # after every reply anyway.
        listen_again = asking and self._may_ask(count=False, own=own)
        if asking and not listen_again and not in_routine and not typed:
            logger.info("Asked something, but enough has been asked in a row, so nothing is listened for")
        if result.get("news") or result.get("helper_read"):
            # Listened after or not, "tell me more" is about it now.
            self.intents.news_given()
        # The day's article said, ending "Say tell me more for the rest." - not one still being written, said when
        # it's ready.
        article = self._article_said(actions, action_results)
        # The news is listened after too, for more of it, and the article - not when it ends in a question, whose
        # rules hold as they are, nor in a routine, whose next step would be taken for what's asked, nor in an open
        # conversation, which listens after every reply anyway, nor when it was typed, which opens no
        # microphone.
        more = (not listen_again and (bool(result.get("news")) or article) and not in_routine
                and self._listen_for_more(typed=typed))
        if more:
            self.after_news, self.after_article = bool(result.get("news")), article
            listen_again = True
        elif listen_again:
            self.follow_ups += 1
            # A question one of the actions asks first, answered by what's said next. Not one
            # nobody's listening for an answer to, nor one asked in a routine, whose next step
            # would be taken for the answer.
            if not in_routine:
                self.asked_first = asked
        return Reply(say=response_text, sounds=sounds, listen_again=listen_again, after=after, after_heard=after_heard,
                     told=None if recorded == response_text else recorded, claude_answered=claude_answered)

    def _say_again(self, text: str, waited: bool, question: Tuple[Union[Action, Choice, None], bool],
                   more: Tuple[bool, bool], in_routine: bool, typed: bool) -> Reply:
        """
        Says the last words said here again, whole, whoever's they were. Nothing new is said, so all is left as it
        was: a question is still asked, and what was listened after is listened after again. What "send that to my phone"
        sends is the same too.

        Args:
            text: What the user said.
            waited: Whether the answer to a question was being listened for.
            question: What a yes to it does - see asked_first - and whether it's about the reminder still going.
            more: Whether the news, and whether the day's article, was being listened after.
            in_routine: True for a step of a routine, which nothing is listened after.
            typed: True when it was typed.

        Returns:
            The Reply.
        """
        last = self.said_last()
        if last is None:
            self.llm.remember(text, NOTHING_SAID)
            return Reply(say=NOTHING_SAID)
        logger.info("Saying the last words again")
        self.llm.remember(text, SAID_AGAIN)
        after_news, after_article = more
        if last.words.endswith(TELL_ME_MORE):
            after_article = True
            self.intents.article_given()
        if in_routine:
            listen = False
        elif waited or last.words.rstrip().endswith("?"):
            listen = self._may_ask()
        else:
            listen = (after_news or after_article) and self._listen_for_more(typed=typed)
        if listen:
            self.after_news, self.after_article = after_news, after_article
            asked_first, reminder_asked = question
            # A yes is to what was said last, which something Nova has said by itself since the question, such as a
            # timer's words, is not - unless it asked by itself, as it does whether to go on walking.
            if not last.by_itself or isinstance(asked_first, Action) and asked_first.tool == "walk_longer":
                self.asked_first, self.reminder_answer_pending = asked_first, reminder_asked
        return Reply(say=last.words, listen_again=listen, told=SAID_AGAIN)

    def _looked_further(self, text: str, result: Dict, actions: List[Action],
                        action_results: List[ActionResult]) -> Tuple[Dict, List[Action], List[ActionResult]]:
        """
        A turn in which Claude asked for the number of a place and none was found, once Claude was asked once more to look for
        it on the web - or in which Claude looked on the web for the number of something near him, and is told of the tool
        which knows where he is. Only where that is all the turn did, as anything else would be done twice.

        Args:
            text: What the user said.
            result: Claude's answer.
            actions: What it asked for.
            action_results: What came of each.

        Returns:
            All three as they came the second time - or as they were, if nothing is to be looked for, or Claude had no answer.
        """
        def nothing_found(some: List[ActionResult]) -> bool:
            return bool(some) and all(each.look_further for each in some)

        def without(answer: Dict, some: List[ActionResult]) -> List[ActionResult]:
            # Claude has told him of one by itself, so that none was found isn't said after it.
            has_one = answer.get("answers") and phone_numbers.found(answer.get("response") or "")
            return [replace(each, say="") if each.look_further else each for each in some] if has_one else some

        def lost(answer: Dict) -> bool:
            return KNOWS_NOT_WHERE.search((answer.get("response") or "").replace("\u2019", "'")) is not None

        near = (getattr(getattr(self.actions, "phone", None), "knows_calls", False) and NEAR_HIM.search(text) is not None
                and WANTS_NUMBER.search(text) is not None and self.actions.asked_aloud())
        if near and not actions and lost(result) and self.llm.history:
            note = ASK_CALL_PLACE
        elif (nothing_found(action_results) and len(actions) == 1 and self.llm.history
              and (not result.get("answers") or bare_acknowledgement(result["response"])
                   or isinstance(action_results[0].look_further, str))):
            told = action_results[0].look_further
            note = told if isinstance(told, str) else LOOK_FURTHER.format(
                place=actions[0].params.get("place") or "", said=action_results[0].say)
        else:
            return result, actions, without(result, action_results)
        logger.info("No number was found for the place, so Claude is asked to look further")
        earlier = self.llm.take_back()
        self.llm.note(note)
        again = self._ask_claude(text)
        if not again.get("success") or again.get("not_for_me"):
            self.llm.unnote(note)
            self.llm.put_back(earlier)
            return ({**result, "response": NONE_NEAR} if lost(result) else result), actions, action_results
        if lost(again):
            again = {**again, "response": NONE_NEAR}
        # What else he asked was answered the first time, and may not be again.
        before, actions = _beside_the_call(result, actions), again.get("actions", [])
        if before and actions and not lost(result) and not _beside_the_call(again, actions):
            again = {**again, "response": before, "answers": True}
        return again, actions, without(again, self._run(actions))

    def _call_stands(self, asked: Action) -> bool:
        """
        Whether a yes now can only be to "Shall I call them?": it was the very last thing she said, all of it was heard, and
        nothing was said or rang since which he may be answering, not even at a satellite beside this one.
        """
        last = self.said_last()
        questions = (asked.params.get("question", SHALL_I_CALL), SAY_YES_TO_CALL)
        return (last is not None and not last.by_itself and last.words.rstrip().endswith(questions)
                and time.monotonic() <= asked.params["until"] and not self.said_since(last.at))

    def _may_ask_to_call(self, asked: Action) -> bool:
        """Whether he may be asked once more in a row whether to call a number, which is counted."""
        number, times = self._call_asked
        times = times + 1 if number == asked.params["number"] else 1
        self._call_asked = (asked.params["number"], times)
        return times <= MOST_CALL_ASKS

    def _without_offer(self, results: List[ActionResult], answered: bool) -> List[ActionResult]:
        """
        A turn's results without the offer to open a journey, if anything else of the turn asks something, as two
        questions can't both be answered - or, in an open conversation, if the turn was about more than the journey,
        which the talk then goes on from.

        Args:
            results: What each action of the turn said.
            answered: Whether Claude's own words answer something in the turn as well.
        """
        offers = [result for result in results if isinstance(result.ask_first, Action)
                  and result.ask_first.tool == "open_journey"]
        others = [result for result in results if not any(result is offer for offer in offers)]
        asks = len(offers) > 1 or any(other.ask_first or other.question or other.say.rstrip().endswith("?")
                                      for other in others)
        if not offers or not (asks or self.conversing() and (others or answered)):
            return results
        return [replace(result, question="", ask_first=None) if any(result is offer for offer in offers) else result
                for result in results]

    def _article_said(self, actions: List[Action], results: List[ActionResult]) -> bool:
        """Whether the day's article was said, ending "Say tell me more...", noting it so "tell me more" is about it."""
        said = any(action.tool == "read_article" and outcome.ok and outcome.say.rstrip().endswith(TELL_ME_MORE)
                   for action, outcome in zip(actions, results))
        if said:
            self.intents.article_given()
        return said

    def _may_ask(self, count: bool = True, own: bool = False) -> bool:
        """
        Whether one more question may be listened after: only so many in a row, unless in an open conversation.

        Args:
            count: Whether to count it as asked.
            own: Whether it is one of Nova's own of a journey or a call: "Is that the one?". Those come one after another, and one
                which nobody listens after is heard as Nova cut off, so twice as many may have been asked then.
        """
        if self.follow_ups >= self.max_follow_ups * (2 if own else 1) and not self.conversing():
            return False
        self.follow_ups += count
        return True

    def _listen_for_more(self, typed: bool) -> bool:
        """
        Counts a follow-up, if one is left, for listening after the news or the article for more: not typed, which
        opens no microphone, nor in an open conversation, which listens after every reply anyway.
        """
        if typed or self.conversing() or self.follow_ups >= self.max_follow_ups:
            return False
        self.follow_ups += 1
        return True

    def _asked_of_the_bigger_model(self, text: str, move: Action) -> Optional[Tuple[str, Optional[Dict]]]:
        """
        Moves the conversation up to the bigger model, and says what it is to be asked.

        Args:
            text: What the user said, e.g. "think harder about the route to Leeds".
            move: The use_bigger_model action the user's words matched, whose "rest" is what came after
                them.

        Returns:
            None when it has moved up and that is all - the user said it alone and the last exchange
            can't be asked again: it ran something, which would be run twice, or it was a local command
            or phrase the user gave, which isn't a request to answer, or there is none; or it couldn't be
            moved up. Else the request to ask: the whole of what the user said when they said more, as
            Claude copes with the words before it, with None; or the last request when the user said it
            alone and Claude answered it without running anything, with that exchange - taken out of the
            history, to be replaced by the answer.
        """
        if not self._run([Action("use_bigger_model")])[0].ok:
            return None
        if move.params.get("rest"):
            return text, None
        if not self.llm.history or not self.llm.history[-1].get("plain"):
            return None
        # The reply the user may have talked over is the one the answer replaces, so they've missed
        # nothing of it - and noted, it would head the request asked again, whose reply before it
        # nobody talked over.
        if self.talked_over:
            self.llm.unnote(TALKED_OVER_NOTE)
        earlier = self.llm.take_back()
        return earlier["user"], earlier

    def _ask_claude(self, text: str, in_routine: bool = False) -> Dict:
        """
        Asks Claude to answer what the user said, along with what's going on around it.

        Args:
            text: What they said.
            in_routine: True for a step of a routine - the user's own words for it, never
                something heard, so Claude isn't told what's playing.

        Returns:
            What LLMHandler.process_query gives - with 'playing', what Claude was told
            plays in the room, when it took what it heard for speech from that, and
            'news' True as well when the headlines were read, which this sets itself
            and LLMHandler.process_query doesn't.
        """
        # Sent along with what's currently on the clock, so a mangled label like
        # "walk the frogs" can still be matched to the real "walk the dogs" reminder.
        timers = "; ".join(self.clock.describe_all()) or None
        # And the lights, with the room Nova is in, so "dim the lights" means that
        # room's. Left out if Home Assistant isn't there, or is too slow to wait for.
        home = self.actions.home
        lights = (home.describe_lights(timeout=LIGHTS_TIMEOUT) if home else "") or None
        # The tools afresh, so a calendar added in Google is named to Claude from the next
        # request - the API's cache only changes when they do. The tools only read from are
        # the same executor's, at the same time, so none is ever run as an action.
        self.llm.tools = self.actions.tool_schemas()
        self.llm.read_tools = set(self.actions.read_tools())
        # A plan asked for in a conversation is written up from here on, whatever words it was asked in: left to
        # Claude, it was only talked about. The tool is offered just where one can be and isn't yet, and is kept
        # back now, as calling it would leave what they said unanswered.
        wants_plan = not in_routine and wants_a_plan(text)
        offered = [tool for tool in self.llm.tools if tool["name"] != "write_up_plan"]
        writes_plan = wants_plan and len(offered) < len(self.llm.tools)
        if writes_plan:
            self.llm.tools = offered
            self.llm.note(PLAN_ASKED_NOTE)
        # Read once, as the request is built, so what Claude is told plays is what decides
        # whether its not_for_me counts - a film which stops while it thinks changes neither.
        # Nothing for a press, which no film can make, so it's never dropped as one.
        playing = [] if in_routine or self.pressed or self.playing is None else list(self.playing())
        # Whether the headlines were read: each read of them says whether it worked, whatever it said, and any one
        # which worked makes the reply news - as long as the request itself then succeeded, so a failed or refused
        # one is not the news and Nova doesn't listen on for more of it.
        news_read = []
        # And whether the helper's findings were: "tell me more" is then about them, not an alert said before.
        helper_read = []

        def read(action):
            outcome = self.actions.execute(action)
            if action.tool == "get_news":
                news_read.append(outcome.ok)
            elif action.tool == "helper_jobs":
                helper_read.append(outcome.ok)
            return outcome.say

        # What Claude reads, such as home_status, goes back to it to answer from.
        unwoken = self.unwoken_turn and not in_routine
        result = self.llm.process_query(text, context=timers, lights=lights, playing=playing, read=read,
                                        # Nobody spoke a routine's steps, so no device was spoken through. And
                                        # what they say is said together at the end, with no "Let me check."
                                        # before each.
                                        device=self.here() if self.here and not in_routine else None,
                                        quiet=in_routine, progress=self.progress, unwoken=unwoken,
                                        **({"in_car": True} if unwoken and self.in_car else {}))
        self.progress()
        if writes_plan:
            if result.get("success") and not result.get("not_for_me"):
                self.actions.execute(Action("write_up_plan"))
            else:
                self.llm.unnote(PLAN_ASKED_NOTE)
        elif wants_plan and result.get("actions"):
            # A conversation Claude starts for one is written up from its start, as one his plan phrases start is.
            result = {**result, "actions": [Action("start_plan") if action.tool == "start_conversation" else action
                                            for action in result["actions"]]}
        if result.get("success") and any(news_read):
            result = {**result, "news": True}
        if result.get("success") and any(helper_read):
            result = {**result, "helper_read": True}
        if result.get("not_for_me"):
            result["playing"], result["unwoken"] = playing, unwoken
        return result

    def _not_for_me(self, playing: List[str], timeline: Timeline, in_routine: bool = False,
                    unwoken: bool = False) -> Reply:
        """
        The reply when Claude took what it heard for speech from what's playing - a line
        from a film, heard as the wake word and a request - or, heard with no wake word, for
        talk not meant for Nova.

        Args:
            playing: What Claude was told plays in the room.
            timeline: The Timeline the turn is marked on.
            in_routine: True for a step of a routine, whose turn stays noted as the routine.
            unwoken: Whether Claude was told it was heard with no wake word.

        Returns:
            Nothing at all while something played, so a film is never answered, and the
            music comes back as after any reply with nothing to say. So too for a turn heard
            with no wake word: the room's talk isn't Nova's to answer, and "I didn't catch that."
            over it is said to nobody. Else NOT_CAUGHT, as Claude had no grounds for it.
        """
        if not playing and unwoken:
            timeline.note(outcome="not_for_me_unwoken")
            logger.info("Taken as talk not meant for Nova, heard with no wake word, so ignored")
            return Reply(not_for_me=True)
        if not playing:
            # It counts how often Claude takes what it heard for a film with nothing playing,
            # which tunes the prompt. A routine's step wasn't heard - it's the user's own words.
            if not in_routine:
                timeline.note(outcome="not_for_me_unfounded")
            logger.info("Claude took that for speech from what's playing, with nothing playing, "
                        "so it wasn't caught")
            return Reply(say=NOT_CAUGHT, not_for_me=True)
        timeline.note(outcome="not_for_me")
        logger.info("Taken as speech from what's playing, so ignored")
        return Reply(not_for_me=True)

    def _run(self, actions: List[Action], in_routine: bool = False) -> List[ActionResult]:
        """
        Runs the actions asked for, in order.

        Args:
            actions: The Actions, if any.
            in_routine: True for a step of a routine, which never runs a tool that needs the user
                there - see ActionExecutor.routine_refusals - but says why in its place, as a
                routine may be running by itself.

        Returns:
            The ActionResult of each.
        """
        if not actions:
            return []
        # Music and volume actions talk to the music player too, so the pause has
        # to have landed first.
        self.music.wait()
        self.actions.new_turn()
        refused = ActionExecutor.routine_refusals() if in_routine else {}
        results = [ActionResult(False, refused[action.tool]) if action.tool in refused
                   else ActionResult(False, POWER_NOT_IN_A_ROUTINE) if in_routine and _power(action)
                   else ActionResult(False, OFFER_NOT_IN_A_ROUTINE) if in_routine and action.tool == "offer_pc_power"
                   else self._execute(action)
                   for action in actions]
        # Done as it is without an answer, and there may be nobody to give one.
        return [replace(result, question="", ask_first=None) if in_routine and result.question else result
                for result in results]

    def _execute(self, action: Action) -> ActionResult:
        """
        Runs one action, a fault in it said as not done - so the rest of the turn, or of a routine, still runs
        and is said. Claude's tool calls aren't checked for type, and "loud" for a number would otherwise end
        the turn with the others unconfirmed.
        """
        try:
            return self.actions.execute(action)
        except Exception:
            logger.exception(f"{action.tool} failed")
            return ActionResult(False, COULDNT_DO)

    def run_routine(self, routine: Dict, timeline: Optional[Timeline] = None) -> Reply:
        """
        Runs a routine's steps in turn, each as if the user had said it, and says what
        they say, together - after any sounds, each played once. A question a step
        asks isn't listened for an answer to, as nobody asked it.

        Args:
            routine: The routine, as Routines has it.
            timeline: The Timeline to mark each stage on, if it's being timed.

        Returns:
            The Reply.
        """
        logger.info(f"Running the {routine['name']} routine", extra=TRANSCRIPT)
        said, told, shown, sounds, after = [], [], [], [], []
        for number, step in enumerate(routine["steps"]):
            # One step's fault is said by its place, and the steps after it still run.
            try:
                reply = self.handle(step, timeline=timeline, in_routine=True)
            except Exception:
                logger.exception(f"Step {number + 1} of the {routine['name']} routine failed")
                reply = Reply(say=f"The {STEP_PLACES[number]} step didn't work." if number < len(STEP_PLACES)
                              else f"Step {number + 1} didn't work.")
            self.progress()
            said.append(reply.say)
            told.append(reply.say if reply.told is None else reply.told)
            shown.append(reply.shown)
            sounds.extend(sound for sound in reply.sounds if sound not in sounds)
            after.extend(reply.after)
        return Reply(say=" ".join(part for part in said if part), sounds=sounds,
                     shown=" ".join(part for part in shown if part), after=after,
                     told=None if told == said else " ".join(part for part in told if part))

    def _chime(self, message: str) -> Reply:
        """A success confirmed by the chime - or, with it switched off, only shown."""
        if self.chime_enabled:
            return Reply(sounds=[("success_chime.wav", "general")])
        return Reply(shown=message)


def _power(action: Action) -> bool:
    """Whether an action would shut down or restart a computer."""
    return action.tool in POWER_TOOLS and action.params.get("action") in ("off", "restart")


def _may_stand(asked: Union[Action, Choice, None]) -> bool:
    """
    Whether a question may be left standing when what's heard next is no answer to it. Not "Shut down
    the PC?" or "Restart the PC?", nor "Forget everything I know about you?", whose yes can't be undone,
    nor "Shall I call them?", which rings at somebody else's, nor anything big read back on a drive, whose yes stands in
    for a fingerprint:
    left open through the noises of a conversation, for minutes, a stray "yes" from the room or a film
    would do it. So the first thing heard uses such a question up, whatever it is, and it has to be
    asked for again.

    Args:
        asked: What a yes to the question would do, or its set answers - or None for none which asks first.
    """
    return not (isinstance(asked, Action) and (_power(asked) or asked.tool == "forget_everything" or _big_aloud(asked)
                                               or _is_call(asked)))


def _of_a_journey(asked: Union[Action, Choice, None]) -> bool:
    """Whether a question is which place a journey or a call is to, or whether to open the way there or call."""
    return isinstance(asked, WhichOne) or isinstance(asked, Action) and asked.tool in ("journey_there", "open_journey", "call_number")


def _is_call(asked: Union[Action, Choice, None]) -> bool:
    """Whether a question is "Shall I call them?"."""
    return isinstance(asked, Action) and asked.tool == "call_number"


def _beside_the_call(result: Dict, actions: List[Action]) -> str:
    """What else he asked, as Claude answered it beside a call_place: in words of its own, or given with the call - or ""."""
    if not any(action.tool in CALL_ASKERS for action in actions):
        return ""
    if result.get("answers") and not bare_acknowledgement(result["response"]):
        return result["response"]
    return next((str(action.params["answer"]) for action in actions if action.params.get("answer")), "")


def _claudes_question(reply: str) -> Tuple[str, str]:
    """
    What Claude says without its own question whether to call, for Nova to ask in its place - and that question, to be asked
    just as it is, where the number is in it alone, as who has that is said nowhere else: "The Grand is closed. Shall I call the
    Station Hotel on 0191 498 0123 instead?" One which could be about more than that number is left in, as any other question.
    """
    without = CLAUDE_ASKS.sub("", reply)
    numbers = phone_numbers.found(without)
    if without == reply or numbers:
        # One place's number, and a question about another's, are both said, so that "call them" asks which.
        return (without if phone_numbers.found(reply) == numbers else reply), ""
    question = re.split(r"(?<=[.!?])\s+", reply.strip())[-1]
    if len(phone_numbers.found(question)) != 1 or re.search(r"\b(?:and(?! shall| should| can)|or)\b", question, re.IGNORECASE):
        return reply, ""
    return reply.strip().removesuffix(question).rstrip(), question


def _whether_to_call(words: str, asked: Action) -> str:
    """
    The question whether to call a number, as it's asked after some words. "Them" is whoever the last of them are about, so where
    the number isn't there it is said again, or the name of a place Google gave it for.
    """
    last = re.split(r"(?<=[.!?])\s+", words.strip())[-1]
    number = asked.params["number"]
    if phone_numbers.found(last) == [number]:
        return SHALL_I_CALL
    return f"Shall I call {asked.params['name'] or phone_numbers.spoken(number)}?"


def _asks_about_it(text: str) -> bool:
    """Whether what the user said is a question, by its mark or its first word: "what was the number again"."""
    return text.rstrip().endswith("?") or re.match(
        r"(?:(?:sorry|and|but|so|wait|hang on|oh|no|yes|yeah|ok|okay) )*"
        r"(?:what|which|who|whose|where|when|why|how|is|are|does|do)\b", _plain_answer(text)) is not None


def _says_to_call(said: str, careful: bool) -> bool:
    """
    Whether an answer, as _plain_answer has it, is a yes to "Shall I call them?".

    Args:
        said: The answer.
        careful: Whether others may be heard as well, so that it takes a "yes", or the call named.
    """
    if not re.fullmatch(YES_TO_CALL, said):
        return False
    if not careful or re.search(CALL_NAMED, said):
        return True
    return re.search(r"\byes\b", said) is not None and re.search(r"\b(?:mate|alright|all right)\b", said) is None


def _big_aloud(asked: Union[Action, Choice, None]) -> bool:
    """Whether a question is something big read back on a drive - see Approvals.gate."""
    return isinstance(asked, Action) and asked.tool == "do_it_aloud"


def _asks(text: str) -> bool:
    """
    Whether a reply of Claude's asks the user something, with its last sentence or the one before it. It is told
    to ask only the question, and adds a sentence to some all the same: "Which city? I didn't catch the end of that."
    Unheard, the user's answer would be lost. A joke told as one is listened after too, which costs a few
    seconds of an open microphone.
    """
    return any(sentence.endswith("?") for sentence in re.split(r"(?<=[.!?])\s+(?![a-z])", text.strip())[-2:])


def _lone_word(text: str) -> bool:
    """
    Whether what was heard is one word which is neither a question nor a plain yes or no - "Lasso.",
    "Gold.", "Okay." - and so, heard between an open conversation's turns with no wake word or press
    before it, as likely a cough, a door or a voice from the next room as the user. Nothing guards
    such a turn but the words themselves, and Claude, asked, answers the word - often with a question,
    which the next noise then answers.

    What it costs is a real one-word remark or request there ("Exactly.", "Leeds.", "Jazz."), which
    has to be said in more words, with the wake word or a press, or typed. "Why?", "Yes." and "No."
    are kept, as are the commands and end phrases the local rules take first.
    """
    return (len(re.findall(r"[^\W_]+(?:'[^\W_]+)*", text)) == 1 and not text.rstrip().endswith("?")
            and agreed(text) is None)


def agreed(text: str) -> Optional[bool]:
    """
    Whether what was said back to a question that asks first - "Want me to download it?" - agreed.

    Args:
        text: What the user said, e.g. "Nova, yes please."

    Returns:
        True for the whole of it a plain yes (AGREED), False for a plain no (DECLINED), else
        None - after its punctuation and quote marks, a "nova" at the start and a "please" at
        the end are taken off.
    """
    said = _plain_answer(text)
    if said in AGREED:
        return True
    if said in DECLINED:
        return False
    return None


def _is_article_offer(asked) -> bool:
    """Whether the question asked first is "Do you want to hear your daily article?"."""
    return isinstance(asked, Action) and asked.tool == "read_article"


def _answer_to(asked: Union[Action, Choice], text: str, in_car: bool = False) -> Tuple[Optional[Action], Optional[bool]]:
    """
    What the answer to a question asked first does.

    Args:
        asked: The Action a yes runs, or a Choice of answers.
        text: What the user said back.
        in_car: Whether it was heard at a phone in the car, where only a clear yes opens a journey, or does
            something big which was read back - or, for a call, anywhere others may be heard as well.

    Returns:
        (the Action to run or not, True to run it, False for a no) - or (None, None) when it isn't
        an answer, so it's a fresh request. A Choice has no no: only an answer it knows counts.
    """
    if isinstance(asked, Choice):
        chosen = asked.chosen(_plain_answer(text))
        return (chosen, True) if chosen is not None else (None, None)
    answer, said = agreed(text), _plain_answer(text)
    clear = in_car and bool(re.fullmatch(CLEAR_YES, said))
    if in_car and _big_aloud(asked):
        # What can't be undone isn't left standing for a clearer yes, so any other is a no.
        answer = clear or (None if answer is None else False)
    elif asked.tool == "journey_there":
        # With the app to open it in, a yes opens a map.
        if re.fullmatch(NOT_THE_ONE, said):
            answer = False
        elif answer is not False:
            answer = (clear if in_car and asked.params.get("open_in") else answer) or bool(re.fullmatch(THE_ONE, said)) or None
    elif _is_call(asked):
        if re.fullmatch(DONT_CALL, said) or re.fullmatch(NOT_THE_ONE, said):
            answer = False
        elif answer is not False:
            answer = _says_to_call(said, careful=in_car) or None
    elif asked.tool == "open_journey" and answer is not False:
        if in_car:
            opens = re.fullmatch(CLEAR_OPEN, said)
            app = opens and (opens["within"] or opens["app"])
            if app:
                # He may name the other of the two.
                asked = Action(asked.tool, {**asked.params, "app": "maps" if app == "maps" else "waze"})
            answer = True if clear or opens else None
        else:
            answer = answer or bool(re.fullmatch(OPEN_IT.format(app=asked.params["app"]), said)) or None
    return (asked, answer) if answer is not None else (None, None)


def _plain_answer(text: str) -> str:
    """
    An answer to a question tidied to its words: lower case, without its punctuation and quote
    marks, a "nova" at the start or a "please" at the end.
    """
    # Digits and other scripts stay words, so "Yes, 10." - most likely in ten minutes - isn't a
    # plain yes. Only the quote marks around a word go, so "'yes'" is one and "don't" stays.
    text = text.lower().replace("\u2018", "'").replace("\u2019", "'")
    words = [word.strip("'") for word in re.sub(r"[^\w' ]", " ", text).split()]
    words = [word for word in words if word]
    if words[:1] == ["nova"]:
        words = words[1:]
    if words[-1:] == ["please"]:
        words = words[:-1]
    return " ".join(words)


def _only_question(reply: str, results: List[ActionResult]) -> Union[Action, Choice, None]:
    """
    What a yes (or, for a Choice, each answer) to the reply would do - only when exactly one result asks first and its
    question is the whole of what's asked: the reply's last sentence, with no other ending
    "?". "Want me to download it? Which light?" asks two things, so a yes does neither. Several which
    ask the same after what they did (see ActionResult.question) ask it once, and count as one.

    Args:
        reply: The whole reply, as it's said.
        results: What each of the turn's actions said.

    Returns:
        The Action to run on a yes, or None.
    """
    asking = [result for result in results if result.ok and result.ask_first]
    reply = reply.rstrip()
    if not asking:
        return None
    first, *others = asking
    asked = first.ask_first
    for other in others:
        if not first.question or other.question != first.question or not isinstance(asked, Choice):
            return None
        asked = asked.along_with(other.ask_first)
    question = first.question or first.say
    if not question or not reply.endswith(question):
        return None
    return None if "?" in reply[:-len(question)] else asked


def _stand_ins(actions: List[Action], results: List[ActionResult]) -> Dict[int, str]:
    """
    What Claude's history has in place of each private answer, by its action's place in the
    turn - e.g. {0: "I said where your phone is."}, for the reminder to leave for a journey from
    where the user is, only that it was set - or the stand-in the answer gave itself, as a list of
    timers does.

    Args:
        actions: The actions the turn ran.
        results: What each said, in the same order.
    """
    def stand_in(action: Action, result: ActionResult) -> str:
        if result.told_claude is not None:
            return result.told_claude
        if action.tool == "set_leave_reminder":
            return LEAVE_REMINDER_SET
        return told_claude(str(action.params.get("device") or "phone"))

    return {index: stand_in(action, result)
            for index, (action, result) in enumerate(zip(actions, results)) if result.private}


def _tool_answers(actions: List[Action], results: List[ActionResult]) -> List[str]:
    """
    What Claude's history has as each action's answer, in the order they ran - what it
    said, or a private answer's stand-in. One which asks whether to call has with it that nobody
    was called: with nothing but its words there, Claude took the call for made.

    Args:
        actions: The actions the turn ran.
        results: What each said, in the same order.
    """
    stand_ins = _stand_ins(actions, results)
    return [stand_ins.get(index, f"{result.say} {result.question}".strip())
            + (f" ({NOBODY_CALLED})" if action.tool in CALL_ASKERS else "")
            for index, (action, result) in enumerate(zip(actions, results))]
