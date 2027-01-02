"""
Tests for calling a number from the phone - see docs/decisions/0060: which numbers may be, and whole conversations about one,
from what he says to what the phone is asked. Every number is one Ofcom keeps for drama, or of no real shape.
"""

import json
import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from tests.test_conversation import FakeLLM, _answer, _conversation
from tests.test_llm import FakeClient, _reply, _searched, _tool
from tests.test_journeys import ASDA, BIG, IN_LEEDS, SMALL, ByRoad, Claude, FakePhone, PhoneHome, Search, make
from voice_assistant import actions as actions_module
from voice_assistant import conversation as conversation_module
from voice_assistant import journeys as journeys_module
from voice_assistant import phone_numbers
from voice_assistant.actions import Action, ActionExecutor
from voice_assistant.choices import ChoiceStore
from voice_assistant.conversation import Said
from voice_assistant.google_places import Found
from voice_assistant.intents import LocalIntents
from voice_assistant.journeys import JOURNEY_DEFAULTS
from voice_assistant.llm import LLMHandler
from voice_assistant.place_names import Meant

NUMBERS = json.loads((Path(__file__).parent / "fixtures" / "protocol_examples.json").read_text(encoding="utf-8"))["numbers"]

# In the North Sea, and near where the phone is.
CENTRE = Found("Example Sports Centre", "1 Example Rd, Leeds LS1 1AA, UK", 55.6, 3.3, id="ChIJ-example_centre")
MEANT = Meant("Example Sports Centre", "Leeds", "West Yorkshire", "place")
NUMBER, ITS = "01914980123", "0191 498 0123"
SHALL_I = " Shall I call them?"
FOUND = f"Example Sports Centre in Leeds, {ITS}.{SHALL_I}"
ONLY_AT_THE_PHONE = "I can only call when you ask me on your phone."
DIAL_IT = "so you'd have to dial it yourself."


# The numbers

@pytest.mark.parametrize("number", NUMBERS["called"])
def test_a_number_which_may_be_called(number):
    assert phone_numbers.may_call(number)


@pytest.mark.parametrize("number", NUMBERS["refused"])
def test_a_number_which_never_is(number):
    assert not phone_numbers.may_call(number)


@pytest.mark.parametrize("written, number", [
    ("0191 498 0123", NUMBER), ("+44 (0)191 498 0123", NUMBER), ("+44 191 498 0123", NUMBER), ("0044 191 498 0123", NUMBER),
    ("(0191) 498-0123", NUMBER), ("0191.498.0123", NUMBER), ("+441914980123", NUMBER), ("0191\u00a0498\u20110123", NUMBER),
    ("+49 30 1234567", "+49301234567"), ("0049 30 1234567", "+49301234567"), ("+1 (212) 555-0123", "+12125550123")])
def test_every_way_of_writing_one_comes_to_one_form(written, number):
    assert phone_numbers.national(written) == number


@pytest.mark.parametrize("text, numbers", [
    ("Their number is 0191 498 0123.", [NUMBER]),
    ("It's +44 (0)191 498 0123, open 9 to 5.", [NUMBER]),
    # An extension is said, not dialled.
    ("Ring 0191 498 0123 extension 204.", [NUMBER]), ("Ring 0191 498 0123 ext. 204.", [NUMBER]),
    ("0191 498 0123 or 07700 900123.", [NUMBER, "07700900123"]), ("0191 498 0123, 0191 498 0124", [NUMBER, "01914980124"]),
    ("Call 0191 498 0123. That's 0191 498 0123.", [NUMBER]),
    ("They're at 5. 0191 498 0123 is the number.", [NUMBER]),
    # One which may never be called counts all the same, as a yes could be to either.
    ("0909 879 0123 for bookings, or 0191 498 0123.", ["09098790123", NUMBER]),
    ("In an emergency ring 999, otherwise 0191 498 0123.", ["999", NUMBER]),
    ("The Berlin office is +49 30 1234567.", ["+49301234567"]),
    # Digits which run on into others are no number.
    ("0191 498 0123 (24 hours)", [NUMBER]), ("+44 (0)191 498 0123 (9 to 5)", [NUMBER]), ("0191 498 0123 (0191 498 0124 after six)",
                                                                                          [NUMBER, "01914980124"]),
    ("0191 498 0123 4567", ["019149801234567"]), ("Order AB0191 498 0123", []), ("0191 498 0123#1", []), ("*0191 498 0123", []),
    ("It opened on 12-10-2026 and holds 1,500.", []), ("It's 21 degrees, 1013 millibars.", []), ("The year 1999.", []), ("", [])])
def test_the_numbers_in_what_is_said(text, numbers):
    assert phone_numbers.found(text) == numbers


@pytest.mark.parametrize("words, number", [
    ("0191 498 0123", NUMBER), ("oh one nine one four nine eight oh one two three", NUMBER), ("nine nine nine", "999"),
    ("triple nine", "999"), ("oh double seven double oh nine double oh one two three", "07700900123"),
    ("0 800 000 000", "0800000000"), ("oh eight hundred 000 000", "0800000000"), ("44 191 498 0123", NUMBER), ("111", "111"),
    ("my mum", None), ("five", None), ("a day", None), ("", None), ("one direction", None), ("double", None)])
def test_a_number_as_he_says_it(words, number):
    assert phone_numbers.heard(words) == number


@pytest.mark.parametrize("number, said", [
    (NUMBER, "0191 498 0123"), ("02079460123", "020 7946 0123"), ("07700900123", "07700 900 123"), ("01632960123", "01632 960 123"),
    ("08081570123", "0808 157 0123"), ("0800000000", "0800 000 000"), ("999", "999"), ("+49301234567", "+49301234567")])
def test_a_number_is_said_in_groups(number, said):
    assert phone_numbers.spoken(number) == said and phone_numbers.national(said) == number


@pytest.mark.parametrize("text, said", [
    ("Goals, 0191 498 0123. Shall I call them?", "Goals, zero, one, nine, one; four, nine, eight; zero, one, two, three. Shall I call them?"),
    ("07700 900 123.", "zero, seven, seven, zero, zero; nine, zero, zero; one, two, three."),
    ("Ring 02079460123 or 0800 000 000", "Ring zero, two, zero; seven, nine, four, six; zero, one, two, three or zero, eight, zero, zero; zero, zero, zero; zero, zero, zero"),
    # However it's written, and dear ones as well. One abroad keeps the groups it has.
    ("It's +44 (0)191 498 0123 (24 hours).", "It's zero, one, nine, one; four, nine, eight; zero, one, two, three (24 hours)."),
    ("It's 0909-879-0123.", "It's zero, nine, zero, nine; eight, seven, nine; zero, one, two, three."),
    ("Berlin is +49 30 1234567.", "Berlin is plus, four, nine; three, zero; one, two, three, four, five, six, seven."),
    # What isn't one stays.
    ("I can't call 999.", "I can't call 999."), ("It holds 1234567890 litres.", "It holds 1234567890 litres."),
    ("It's 0.123456789 of it.", "It's 0.123456789 of it."), ("In 2026 they won 3.", "In 2026 they won 3.")])
def test_a_number_is_said_a_digit_at_a_time_with_a_breath_between_its_groups(text, said):
    assert phone_numbers.said_aloud(text) == said


# Whole conversations

class Phone(FakePhone):
    """His phone, which may call: what it was asked to, and what comes of it."""

    knows_calls = True

    def __init__(self, did="calling", **kwargs):
        super().__init__(IN_LEEDS, **kwargs)
        self.did, self.called = did, []

    def call(self, number, name=""):
        self.called.append((number, name))
        return self.did


class Talk:
    """
    A conversation at his phone with everything of the brain's but Claude, who gives the next of the replies: his words, what
    she says, and what the phone is then asked.
    """

    def __init__(self, tmp_path, *replies, phone=None, number="+44 191 498 0123", claude=None, search=None, home=None, at="phone",
                 llm=None, **settings):
        self.phone = Phone() if phone is None else phone
        self.store = ChoiceStore(str(tmp_path / "journeys.json"), JOURNEY_DEFAULTS)
        self.numbers, self.after = [], []

        def find_number(place):
            self.numbers.append(place)
            if isinstance(number, Exception):
                raise number
            return number

        self.search = Search([CENTRE]) if search is None else search
        journeys = make(self.store, home or PhoneHome({"seconds": 60, "clear_seconds": None, "metres": 900}),
                        places_meant=claude or Claude({"example sports centre": MEANT, "Example Sports Centre, Leeds": MEANT}),
                        find_places=self.search if search is not False else None, find_number=find_number)
        journeys.goes_out = lambda satellite: satellite == "phone"
        self.actions = ActionExecutor(satellite=at, journeys=journeys, phone=self.phone if at == "phone" else None,
                                      say_after=self.after.append, noted=lambda note: self.llm.note(note))
        self.llm = llm or FakeLLM(*replies)
        self.conversation = _conversation(
            intents=LocalIntents(satellite=at, goes_places=lambda: at == "phone", number_said=lambda: self.actions.number_waits()),
            llm=self.llm, actions=self.actions, calls=self.actions.number_said, **{"said_last": lambda: self.last, "said_since": lambda at: self.since, **settings})
        self.listens = False
        self.last = None
        # What was said by anybody since her last words, as the session has it.
        self.since = False

    def says(self, text, **kwargs):
        """What she says to it - heard with no wake word if she listened, and after one otherwise."""
        follow_up = kwargs.pop("follow_up", self.listens)
        if not follow_up:
            self.conversation.start()
        self.reply = reply = self.conversation.handle(text, follow_up=follow_up, **kwargs)
        self.listens = reply.listen_again
        self.last = Said(reply.say, time.monotonic()) if reply.say else self.last
        # The phone is asked nothing until she has said it.
        before = list(self.phone.called)
        for each in reply.after_heard:
            each()
        self.while_said = before
        return reply.say

    @property
    def called(self):
        return self.phone.called


def _wants(place=None, **params):
    return _answer("Okay.", Action("call_place", {**({"place": place} if place else {}), **params}, from_model=True))


def _looked_up(text):
    return {**_answer(text), "answers": True}


WEB = f"Their number is {ITS}."


def test_a_place_is_looked_up_said_and_called_on_a_yes_once_that_is_said(tmp_path):
    talk = Talk(tmp_path, _wants("example sports centre"))
    assert talk.says("Call Example Sports Centre.") == FOUND
    assert talk.listens and talk.called == []
    assert talk.says("Yes.") == "Calling Example Sports Centre."
    assert talk.while_said == [] and talk.called == [(NUMBER, "Example Sports Centre")]
    # Talked over, it isn't called: that is Reply.after_heard's.
    assert len(talk.reply.after_heard) == 1 and not talk.reply.after
    # She sees that it calls, so nothing more is said, and Claude knows it was done.
    assert talk.after == [] and talk.llm.remembered[-1] == ("Yes.", "Calling Example Sports Centre.")
    # A second yes is to nothing.
    talk.llm.replies.append(_answer("What about?"))
    assert talk.says("Yes.") == "What about?" and len(talk.called) == 1


def test_the_number_is_asked_of_google_only_for_a_call_and_is_counted(tmp_path):
    talk = Talk(tmp_path, _wants("example sports centre"))
    talk.says("Call Example Sports Centre.")
    assert talk.numbers == ["ChIJ-example_centre"]
    assert talk.store.get("numbers") == 1 and talk.store.get("searches") == len(talk.search.asked) >= 1
    # No journey is asked for.
    assert talk.store.get("requests") == 0


def test_a_number_from_the_web_is_offered(tmp_path):
    talk = Talk(tmp_path, _looked_up(WEB))
    assert talk.says("What's the number for the sports centre?") == WEB + SHALL_I
    assert talk.listens and talk.called == [] and talk.numbers == []
    # Claude has the question too, for whatever he says to it.
    assert talk.llm.recorded[-1][1] == WEB + SHALL_I
    assert talk.says("Yes please.") == "Calling them."
    assert talk.called == [(NUMBER, "")]


@pytest.mark.parametrize("text, said", [
    (f"{WEB} Shall I call them?", WEB + SHALL_I), (f"{WEB} Would you like me to call them for you?", WEB + SHALL_I),
    (f"Their number is {ITS}, do you want me to ring them?", WEB + SHALL_I)])
def test_claudes_own_question_whether_to_call_is_novas(tmp_path, text, said):
    talk = Talk(tmp_path, _looked_up(text))
    assert talk.says("What's their number?") == said
    talk.says("Yes.")
    assert talk.called == [(NUMBER, "")]


@pytest.mark.parametrize("text", [f"{WEB} Do you want their opening times too?", f"{WEB} Shall I call them or text it to you?"])
def test_beside_another_question_nothing_is_offered(tmp_path, text):
    talk = Talk(tmp_path, _looked_up(text), _answer("Nine to five."))
    assert talk.says("What's their number?") == text
    assert talk.says("Yes.") == "Nine to five." and talk.called == []


@pytest.mark.parametrize("no", ["No.", "No thanks.", "Actually no.", "Oh, no, don't.", "Don't call them.", "No, don't ring them.",
                                "Not now.", "Never mind.", "Leave it.", "Wait, no."])
def test_a_no_calls_nothing(tmp_path, no):
    talk = Talk(tmp_path, _wants("example sports centre"))
    talk.says("Call Example Sports Centre.")
    assert talk.says(no) == "Okay, I'll leave it." and not talk.listens
    assert talk.called == [] and len(talk.llm.asked) == 1


@pytest.mark.parametrize("wrong", ["No, that's not it.", "Wrong one.", "That's not the one."])
def test_the_wrong_place_is_asked_about_and_the_right_one_looked_up(tmp_path, wrong):
    talk = Talk(tmp_path, _wants("example sports centre"), _wants("Example Sports Centre, Leeds"))
    talk.says("Call Example Sports Centre.")
    assert talk.says(wrong) == "Okay. Which one did you mean?" and talk.listens
    assert talk.says("The one in Leeds.") == FOUND and talk.called == []


@pytest.mark.parametrize("said", [
    "Yes, but what time do they close?", "Yes, set a timer for ten minutes.", "Yes no.", "Yesterday.", "Which one is that?",
    "What's the weather?", "Call her.", "Is that yes or no?", "Yes, call Mum.", "Yes, 10.", "Call me later.", "Right."])
def test_other_words_are_taken_as_words_and_the_question_is_gone(tmp_path, said):
    talk = Talk(tmp_path, _wants("example sports centre"), _answer("It's on Example Road."), _answer("Hm?"))
    talk.says("Call Example Sports Centre.")
    assert talk.says(said) == "It's on Example Road." and talk.called == []
    # A yes later on is to something else.
    assert talk.says("Yes.") == "Hm?" and talk.called == []


def test_which_one_is_that_and_then_call_them_asks_once_more_and_only_once(tmp_path):
    talk = Talk(tmp_path, _wants("example sports centre"), _answer("The one on Example Road."))
    talk.says("Call Example Sports Centre.")
    talk.says("Which one is that?")
    assert talk.says("Okay, call them.") == f"Example Sports Centre, {ITS}.{SHALL_I}" and talk.called == []
    assert talk.says("Yes.") == "Calling Example Sports Centre." and len(talk.called) == 1
    # Google was asked the once.
    assert len(talk.numbers) == 1


@pytest.mark.parametrize("said", ["Call them.", "Ring that number.", "Can you phone them, please?", "Give them a ring.", "Call that number.", "Call it.",
                                  "Cool it.", "Cool them.", "Yeah, cool them."])
def test_a_number_said_a_moment_ago_is_asked_about_when_he_says_to_call_it(tmp_path, said):
    talk = Talk(tmp_path, _looked_up(f"{WEB} Do you want their opening times too?"), _answer("Hm?"))
    talk.says("What's their number?")
    talk.listens = False
    assert talk.says(said) == f"{ITS}.{SHALL_I}" and talk.called == [] and len(talk.llm.asked) == 1
    assert talk.says("Yes.") == "Calling them." and talk.called == [(NUMBER, "")]


@pytest.mark.parametrize("said", ["Cool O one nine one four nine eight oh one two three.", "Cool 0191 498 0123.", "Okay, cool 01914980123."])
def test_a_call_to_a_number_which_was_heard_as_cool_is_one(tmp_path, said):
    talk = Talk(tmp_path)
    assert talk.says(said) == f"{ITS}.{SHALL_I}" and talk.llm.asked == []
    assert talk.says("Yes.") == "Calling them." and talk.called == [(NUMBER, "")]


@pytest.mark.parametrize("said", ["Cool.", "Cool, one two three.", "Cool it.", "Cool, 999 of them.", "Cool it down in here."])
def test_any_other_cool_is_claudes(tmp_path, said):
    talk = Talk(tmp_path, _answer("Hm?"))
    assert talk.says(said) == "Hm?" and talk.called == []


def test_a_number_said_too_long_ago_is_claudes_to_find(tmp_path, monkeypatch):
    talk = Talk(tmp_path, _looked_up(WEB), _wants())
    talk.says("What's their number?")
    later = time.monotonic() + actions_module.NUMBER_LASTS + 1
    monkeypatch.setattr(actions_module.time, "monotonic", lambda: later)
    talk.listens = False
    assert talk.says("Call them.") == "Which place shall I call?" and talk.listens
    assert talk.called == [] and len(talk.llm.asked) == 2


NAMED = ["Call them.", "Yes, call them.", "Yeah, ring them.", "Please call them.", "Yes, call them now.", "Give them a ring.",
         "Yes, give them a call.", "Yeah, give them a ring.", "Go on, give them a bell.", "Yeah, can you call them?", "Call them, cheers.",
         # Speech to text has "call" as "cool".
         "Cool them.", "Cool it.", "Yes, cool them."]
CLEAR = ["Yes.", "Yes please.", "Yes, yes.", "Yes, Nova.", "Yes, do it.", "Um, yes.", "Yes, thanks.", "Oh yes, please.", "Yes, go on then.",
         "Yes, ta.", "Yes, lovely, thanks.", "Yes, brilliant, thank you.", "Yes, thank you very much.", "Yes, perfect, thanks a lot."]
CASUAL = ["Yeah.", "Yeah, go on.", "Go on then.", "Go for it.", "Yeah, sure.", "Sure.", "Please do.", "Yeah, that's the one.", "Go ahead.",
          "That's the one.", "Yeah, that's it.", "Yeah, that's right.", "Aye.", "Aye, go on.", "Yes, mate.", "Yeah, alright.",
          "Yeah, cheers.", "Yeah, great, thanks.", "Yep, lovely, cheers.", "Go on then, ta.", "Yeah, go on, cheers.", "Aye, ta."]
# What rounds a talk off, or says that he has heard: none of it asks for a call.
ROUNDS_OFF = ["That's it, thanks.", "That's it.", "Oh, that's it, thank you.", "That's right.", "Okay, that's right, thanks.",
              "Lovely, thanks.", "Great, cheers.", "Thanks.", "Thank you.", "Yeah, that's it, thanks.", "Yeah, that's it, lovely, thanks.", "Yes, that's all, thanks.", "No, that's it.", "That's all, ta."]
HEARD_IT = ["Perfect.", "Okay.", "Alright.", "Cool.", "That'll do.", "That's great.", "Got it.", "I'm good.", "Right.", "Fine.",
            "Lovely.", "Yeah, that's great, I'll do it later.", "It's right."]


@pytest.mark.parametrize("said", NAMED + CLEAR + CASUAL)
def test_his_ordinary_yeses_call_at_home(tmp_path, said):
    talk = Talk(tmp_path, _looked_up(WEB))
    talk.says("What's their number?")
    # What "send that to my phone" sends is the answer, and not the question.
    assert talk.actions.last_answer[1] == WEB
    assert talk.says(said) == "Calling them." and len(talk.called) == 1


@pytest.mark.parametrize("settings", [{"in_car": lambda: True}, {"conversing": lambda: True}])
@pytest.mark.parametrize("said", NAMED + CLEAR)
def test_a_clear_yes_calls_where_others_are_heard(tmp_path, said, settings):
    talk = Talk(tmp_path, _looked_up(WEB), **settings)
    talk.says("What's their number?")
    assert talk.says(said) == "Calling them." and len(talk.called) == 1


@pytest.mark.parametrize("settings", [{"in_car": lambda: True}, {"conversing": lambda: True}])
@pytest.mark.parametrize("said", CASUAL)
def test_where_others_are_heard_any_other_yes_is_asked_about_once_and_then_left(tmp_path, said, settings):
    talk = Talk(tmp_path, _looked_up(WEB), _looked_up(WEB), **settings)
    talk.says("What's their number?")
    assert talk.says(said) == "Say yes and I'll call them." and talk.listens and talk.called == []
    # Never silence, with the question gone.
    assert talk.says(said) == "Okay, I'll leave it." and not talk.listens and not talk.reply.ignored
    talk.says("What's their number?", follow_up=False)
    talk.says(said)
    assert talk.says("Yes.") == "Calling them." and len(talk.called) == 1


@pytest.mark.parametrize("said", ROUNDS_OFF)
@pytest.mark.parametrize("in_car", [False, True])
def test_words_which_round_it_off_call_nothing_and_end_it(tmp_path, said, in_car):
    talk = Talk(tmp_path, _looked_up(WEB), _answer("Hm?"), in_car=lambda: in_car)
    talk.says("What's their number?")
    assert talk.says(said) == "Okay." and not talk.listens and talk.called == [] and len(talk.llm.asked) == 1
    assert talk.says("Yes.") == "Hm?" and talk.called == []


@pytest.mark.parametrize("said", HEARD_IT)
def test_words_which_only_say_he_heard_call_nothing(tmp_path, said):
    talk = Talk(tmp_path, _looked_up(WEB), _answer("Right."))
    talk.says("What's their number?")
    assert talk.says(said) == "Right." and talk.called == []


@pytest.mark.parametrize("asked, answer", [
    ("What was the number again?", WEB), ("Which place is that?", f"The one on Example Road, {ITS}."),
    ("Sorry, how do I spell it?", f"It's as it sounds, on {ITS}.")])
@pytest.mark.parametrize("in_car", [False, True])
def test_past_the_limit_what_he_asked_is_still_answered(tmp_path, asked, answer, in_car):
    talk = Talk(tmp_path, _looked_up(WEB), *([] if in_car else [_wants()]), _looked_up(answer), in_car=lambda: in_car)
    talk.says("What's their number?")
    assert talk.says("Yeah." if in_car else "That would be lovely.").endswith((SHALL_I, "Say yes and I'll call them."))
    # Without the question, which he has had twice.
    assert talk.says(asked) == answer and not talk.listens and talk.called == []
    assert talk.says("Call them.") == f"{ITS}.{SHALL_I}"


def test_past_the_limit_the_bare_number_is_the_answer_to_a_question_about_it(tmp_path):
    talk = Talk(tmp_path, _looked_up(WEB), _wants(), _wants())
    talk.says("What's their number?")
    talk.says("That would be lovely.")
    assert talk.says("Which number is it?") == f"{ITS}." and not talk.listens


@pytest.mark.parametrize("conversing", [False, True])
def test_the_same_question_is_never_asked_more_than_twice_in_a_row(tmp_path, conversing):
    # As where he says yes in words she doesn't know, and Claude has her ask again.
    talk = Talk(tmp_path, _looked_up(WEB), _wants(), _wants(), _wants(), conversing=lambda: conversing)
    talk.says("What's their number?")
    assert talk.says("That would be lovely.").endswith(SHALL_I)
    assert talk.says("That would be lovely.") == "I didn't catch a yes, so I'll leave it." and not talk.listens
    assert talk.called == []
    assert talk.says("Call them.", follow_up=False).endswith(SHALL_I)


def test_a_yeah_right_after_a_tap_at_home_is_one(tmp_path):
    talk = Talk(tmp_path, _looked_up(WEB))
    talk.says("What's their number?")
    assert talk.says("Yeah.") == "Calling them."


def test_the_question_doesnt_stand_through_a_noise_or_for_ever(tmp_path, monkeypatch):
    talk = Talk(tmp_path, _looked_up(WEB), _answer("Hm?"), conversing=lambda: True)
    talk.says("What's their number?")
    # A cough in an open conversation, for which another question would stand on.
    assert not talk.conversation.question_may_stand()
    later = time.monotonic() + actions_module.CALL_ASKED_FOR + 1
    monkeypatch.setattr(conversation_module.time, "monotonic", lambda: later)
    assert talk.says("Yes.") == "Hm?" and talk.called == []


def test_a_yes_which_is_typed_or_after_a_new_wake_word_is_no_answer(tmp_path):
    talk = Talk(tmp_path, _looked_up(WEB), _answer("Hm?"), _looked_up(WEB), _answer("Hm?"))
    talk.says("What's their number?")
    assert talk.says("Yes.", typed=True) == "Hm?"
    talk.listens = False
    talk.says("What's their number?")
    # He said nothing, and wakes her for something else.
    talk.listens = False
    assert talk.says("Yes.") == "Hm?" and talk.called == []


def test_said_again_the_number_can_still_be_called(tmp_path):
    talk = Talk(tmp_path, _looked_up(WEB))
    talk.says("What's their number?")
    assert talk.says("Say that again.") == WEB + SHALL_I and talk.listens
    assert talk.says("Yes.") == "Calling them." and talk.called == [(NUMBER, "")]


def test_the_link_lost_between_the_yes_and_the_call_calls_nothing_and_says_so(tmp_path):
    talk = Talk(tmp_path, _looked_up(WEB), phone=Phone(did=None))
    talk.says("What's their number?")
    talk.says("Yes.")
    assert talk.after == ["Your phone didn't answer, so look whether it's calling."]


@pytest.mark.parametrize("did, said", [
    ("dialler", "I can't call by myself yet. The number's in your phone app, ready to call."),
    ("notification", "I can't call by myself yet. The number's in your notifications, to tap and call."),
    ("refused", f"Your phone won't let me call that number, {DIAL_IT}"), ("none", "The call didn't start."),
    ("late", "That took too long to reach your phone, so I haven't called."), ("dropped", None)])
def test_what_came_of_it_is_said_where_it_isnt_called(tmp_path, did, said):
    talk = Talk(tmp_path, _looked_up(WEB), phone=Phone(did=did))
    talk.says("What's their number?")
    talk.says("Yes.")
    assert talk.after == ([said] if said else [])


def test_two_numbers_in_one_answer_are_only_said_and_then_he_is_asked_which(tmp_path):
    both = "Bookings are on 0191 498 0123, and the cafe on 0191 498 0124."
    talk = Talk(tmp_path, _looked_up(both), _answer("Yes what."))
    assert talk.says("What are their numbers?") == both and not talk.listens
    assert talk.says("Yes.") == "Yes what." and talk.called == []
    assert talk.says("Call them.") == "I said 0191 498 0123, and 0191 498 0124. Which one?" and talk.listens
    assert talk.says("Yes.") == "Which one, the first or the second?" and talk.called == []
    assert talk.says("The second one.") == f"0191 498 0124.{SHALL_I}" and talk.called == []
    assert talk.says("Yes.") == "Calling them." and talk.called == [("01914980124", "")]


@pytest.mark.parametrize("kind", ["helper", "alert"])
def test_a_yes_after_anything_else_was_said_isnt_to_the_call(tmp_path, kind):
    talk = Talk(tmp_path, _looked_up(WEB), _answer("I'll put it in."))
    talk.says("What's their number?")
    if kind == "helper":
        talk.last = Said("Your change is ready. Shall I put it in?", time.monotonic(), by_itself=True)
    else:
        talk.since = True
    assert talk.says("Yes.") == "I'll put it in." and talk.called == []


def test_with_no_word_of_what_she_said_last_nothing_is_called(tmp_path):
    talk = Talk(tmp_path, _looked_up(WEB), _answer("Hm?"), said_last=lambda: None)
    talk.says("What's their number?")
    assert talk.says("Yes.") == "Hm?" and talk.called == []


@pytest.mark.parametrize("first", ["The cafe is on 0191 498 0124.", "Did you mean the big one? It's open."])
def test_the_question_goes_where_the_reply_has_more_in_it_than_its_number(tmp_path, first):
    # Claude's own words are said between the place's number and the question.
    talk = Talk(tmp_path, {**_wants("example sports centre"), "response": first, "answers": True}, _answer("Right."))
    said = talk.says("Call the centre, and what's the cafe's number?")
    assert ITS in said and "Shall I call them?" not in said and first in said
    assert talk.says("Yes.") == "Right." and talk.called == []


def test_two_numbers_apart_in_one_turn_are_told_apart_by_call_them(tmp_path):
    talk = Talk(tmp_path, {**_wants("example sports centre"), "response": "The cafe is on 0191 498 0124.", "answers": True})
    talk.says("Call the centre, and what's the cafe's number?")
    talk.listens = False
    assert talk.says("Call them.").endswith("Which one?") and talk.called == []


def test_two_places_in_one_turn_are_only_said(tmp_path):
    both = _answer("Okay.", Action("call_place", {"place": "example sports centre"}, from_model=True),
                   Action("call_place", {"place": "0191 498 0124"}, from_model=True))
    talk = Talk(tmp_path, both, _answer("Right."))
    said = talk.says("Call the centre and the cafe.")
    assert ITS in said and "0191 498 0124" in said and "Shall I" not in said and not talk.listens
    assert talk.says("Yes.") == "Right." and talk.called == []


@pytest.mark.parametrize("asked", ["Who is 07700 900123?", "Whose number is oh seven seven oh oh nine oh oh one two three?"])
def test_a_number_he_said_himself_isnt_offered_back(tmp_path, asked):
    text = "I can't find anything on 07700 900 123."
    talk = Talk(tmp_path, _looked_up(text))
    assert talk.says(asked) == text and not talk.listens


@pytest.mark.parametrize("place", ["an ambulance", "ambulance", "the police", "Police", "the fire brigade", "fire service",
                                   "the coastguard", "emergency services", "me an ambulance"])
@pytest.mark.parametrize("at", ["phone", "bedroom"])
def test_whoever_comes_on_999_is_his_to_dial_whatever_claude_makes_of_it(tmp_path, place, at):
    talk = Talk(tmp_path, _wants(place, person=True), at=at)
    assert talk.says("Somebody's hurt, get help") == "I can't call 999. Dial it yourself."
    assert talk.search.asked == [] and talk.called == []


@pytest.mark.parametrize("said", ["Get me The Police.", "I want The Police.", "Get The Police."])
def test_a_band_is_claudes_to_tell(tmp_path, said):
    talk = Talk(tmp_path, _answer("Playing The Police."), at="bedroom")
    assert talk.says(said) == "Playing The Police."


def test_so_it_is_in_answer_to_a_question(tmp_path):
    talk = Talk(tmp_path, _looked_up(WEB))
    talk.says("What's their number?")
    assert talk.says("No, call an ambulance!") == "I can't call 999. Dial it yourself." and len(talk.llm.asked) == 1


@pytest.mark.parametrize("place", ["the Police Station, Leeds", "the Old Ambulance House"])
def test_a_place_with_such_a_word_in_its_name_is_looked_up(tmp_path, place):
    talk = Talk(tmp_path, _wants(place), _wants(place))
    assert "999" not in talk.says("Call it") and talk.search.asked


def test_a_question_before_the_number_keeps_a_yes_from_being_to_the_call(tmp_path):
    text = f"Did you mean the one on Mill Lane? {WEB} Shall I call them?"
    talk = Talk(tmp_path, _looked_up(text), _answer("That one, then."))
    assert talk.says("What's their number?") == text
    assert talk.says("Yes.") == "That one, then." and talk.called == []


def test_a_place_with_another_number_in_its_name_is_only_said():
    said = f"Example Taxis 0191 498 0999 in Leeds, {ITS}."
    actions = ActionExecutor(satellite="phone", phone=Phone(), journeys=SimpleNamespace(
        number_of=lambda *args, **kwargs: {"success": True, "message": said, "number": NUMBER, "name": "Example Taxis 0191 498 0999"}))
    actions.asked_aloud_on = threading.get_ident()
    result = actions.execute(Action("call_place", {"place": "example taxis"}))
    assert result.say == said and result.ask_first is None and not result.question
    assert actions.execute(Action("call_place")).say.endswith("Which one?")


@pytest.mark.parametrize("text", [
    "It's 0909 879 0123, a premium number.", "It's 0845 000 0000.", "Ring 111.", "The hotel's is +49 30 1234567.",
    "In an emergency dial 999, otherwise 0191 498 0123.", "It's 0191 498 012.", "0191 498 0123 4567 is the reference."])
def test_a_number_which_may_not_be_called_is_said_and_not_offered(tmp_path, text):
    talk = Talk(tmp_path, _looked_up(text), _answer("Hm?"))
    assert talk.says("What's their number?") == text and not talk.listens
    assert talk.says("Yes.") == "Hm?" and talk.called == []


@pytest.mark.parametrize("said, number", [
    ("Call 999.", "999"), ("Ring nine nine nine!", "999"), ("Call an ambulance!", "999"), ("Phone the police.", "999"),
    ("Call me an ambulance!", "999"), ("Call the ambulance.", "999"), ("I need an ambulance.", "999"),
    ("Get me an ambulance, please!", "999"), ("We need the police.", "999"), ("I need the fire brigade!", "999"),
    ("Dial 112.", "112"), ("Call 111.", "111"), ("Call 0909 879 0123.", "0909 879 0123"), ("Ring 118 000.", "118000")])
@pytest.mark.parametrize("at", ["phone", "bedroom"])
def test_these_are_his_to_dial_wherever_he_asks(tmp_path, said, number, at):
    talk = Talk(tmp_path, at=at)
    assert talk.says(said) == (f"I can't call {number}. Dial it yourself." if number in ("999", "112")
                               else f"I can't call {number}, {DIAL_IT}")
    assert not talk.listens and talk.called == [] and talk.llm.asked == []


def test_a_number_he_says_himself_is_asked_about_as_any_other(tmp_path):
    talk = Talk(tmp_path)
    assert talk.says("Call oh one nine one, four nine eight, oh one two three.") == f"{ITS}.{SHALL_I}"
    assert talk.says("Yes.") == "Calling them." and talk.called == [(NUMBER, "")]


@pytest.mark.parametrize("number, said", [
    ("+44 909 879 0123", "0909 879 0123"), ("+44 845 000 0000", "0845 000 0000"), ("+49 30 1234567", "+49 30 1234567"), ("101", "101")])
def test_a_place_with_a_number_which_may_not_be_called(tmp_path, number, said):
    talk = Talk(tmp_path, _wants("example sports centre"), number=number)
    assert talk.says("Call them for me") == (
        f"Example Sports Centre in Leeds is on {said}. I can't call that one, {DIAL_IT}")
    assert not talk.listens


@pytest.mark.parametrize("number, said", [
    (None, "I couldn't find a number for Example Sports Centre."),
    (requests.ConnectionError("no"), "I couldn't look the number up right now.")])
def test_a_place_with_no_number_to_be_had(tmp_path, number, said, caplog):
    talk = Talk(tmp_path, _wants("example sports centre"), _wants("example sports centre"), number=number)
    # Asked twice, as Claude is given it back once.
    assert talk.says("Call the sports centre") == said and not talk.listens
    assert "Example Sports" not in caplog.text


def test_a_place_which_isnt_surely_the_one_is_called_the_nearest_which_was_found(tmp_path):
    far = CENTRE._replace(latitude=51.0, address="1 Example Rd, Exeter EX1 1AA, UK")
    talk = Talk(tmp_path, _wants("example sports centre"), search=Search([far]))
    assert talk.says("Call Example Sports Centre.") == (
        f"The nearest I found is Example Sports Centre in Exeter, {ITS}.{SHALL_I}")


def test_of_a_chain_with_a_small_shop_nearer_he_is_asked_which_and_then_whether(tmp_path):
    big, small = (each._replace(id=f"ChIJ-{name}-example") for each, name in ((BIG, "big"), (SMALL, "small")))
    talk = Talk(tmp_path, _wants("the closest asda"), claude=Claude({"the closest asda": ASDA, "the closest Asda": ASDA}),
                search=Search([small, big]), home=ByRoad({"seconds": 60, "clear_seconds": None, "metres": 900}))
    said = talk.says("Call the closest Asda.")
    assert said.startswith("The closest big Asda is") and said.endswith("Which one?") and talk.numbers == []
    said = talk.says("The Express.")
    # The town is his own, so it goes without saying.
    assert said.startswith("Asda Express Mill Lane Petrol Station on Mill Lane, ") and said.endswith(f"{ITS}.{SHALL_I}") and talk.numbers == ["ChIJ-small-example"]
    assert talk.called == []
    assert talk.says("Yes.") == "Calling Asda Express Mill Lane Petrol Station." and len(talk.called) == 1


@pytest.mark.parametrize("params", [{"place": "Mum"}, {"place": "my mum"}, {"place": "Sam", "person": True}, {"place": "my dentist"}])
def test_people_and_what_only_he_knows_have_no_number(tmp_path, params):
    talk = Talk(tmp_path, _wants(**params))
    said = talk.says("Call them for me")
    assert said == "I only have the numbers of places, not of people. Say what a place is called and I'll look it up."
    assert talk.search.asked == [] and talk.numbers == [] and not talk.listens


def test_a_zone_of_his_has_no_number_and_no_key_says_so(tmp_path):
    talk = Talk(tmp_path, _wants("work"))
    assert talk.says("Call work") == "I don't have a number for Work. Say what the place is called and I'll look it up."
    talk = Talk(tmp_path, *[_wants("example sports centre")] * 2, search=False)
    assert talk.says("Call the centre") == ("To find a number I need a Google Places key. It goes under Keys, in the settings.")


def test_numbers_stop_at_novas_own_count_a_month(tmp_path, monkeypatch):
    monkeypatch.setattr(journeys_module, "NUMBERS_A_MONTH", 1)
    talk = Talk(tmp_path, *[_wants("example sports centre")] * 3)
    talk.says("Call Example Sports Centre.")
    talk.says("No.")
    assert talk.says("Call Example Sports Centre.") == "I've looked up all the numbers I'm allowed this month."
    assert len(talk.numbers) == 1


@pytest.mark.parametrize("at, phone", [("bedroom", None), ("pc", None)])
def test_anywhere_but_the_phone_nothing_is_offered_and_asked_to_call_she_says_where(tmp_path, at, phone):
    talk = Talk(tmp_path, _looked_up(WEB), _wants("example sports centre"), _wants(), at=at)
    assert talk.says("What's their number?") == WEB and not talk.listens
    assert talk.says("Call Example Sports Centre.") == ONLY_AT_THE_PHONE
    assert talk.says("Call them.") == ONLY_AT_THE_PHONE
    assert talk.says("Call 0191 498 0123.") == ONLY_AT_THE_PHONE
    assert talk.called == [] and talk.search.asked == [] and talk.numbers == []


def test_an_app_too_old_for_it_is_offered_nothing(tmp_path):
    phone = Phone()
    phone.knows_calls = False
    talk = Talk(tmp_path, _looked_up(WEB), _wants("example sports centre"), phone=phone)
    assert talk.says("What's their number?") == WEB and not talk.listens
    assert talk.says("Call Example Sports Centre.") == "I can't call until you've updated Nova on your phone."
    assert phone.called == [] and talk.numbers == []


def test_typed_or_in_a_routine_nothing_is_offered_or_called(tmp_path):
    talk = Talk(tmp_path, _looked_up(WEB), _looked_up(WEB), _wants("example sports centre"), _wants("example sports centre"))
    assert talk.says("What's their number?", typed=True) == WEB and not talk.listens
    assert talk.says("What's their number?", in_routine=True) == WEB and not talk.listens
    assert talk.says("Call the centre", typed=True) == ONLY_AT_THE_PHONE
    assert talk.says("Call the centre", in_routine=True) == "A routine can't call anybody."
    assert talk.called == []


def test_claude_can_ask_but_never_call(tmp_path):
    talk = Talk(tmp_path, _answer("Okay.", Action("call_number", {"number": NUMBER, "name": "x"}, from_model=True)),
                _wants("0191 498 0123", name="Example Park"))
    assert talk.says("Read me the page") == "I can't do that." and talk.called == []
    # A number out of a page is asked about as any is, by the number and whose it is.
    assert talk.says("Read me the page") == f"Example Park, {ITS}.{SHALL_I}" and talk.called == []
    offered = {tool["name"]: tool for tool in talk.actions.tool_schemas()}
    assert "call_number" not in offered and "call_place" in offered


def test_the_number_is_checked_again_as_it_is_called(tmp_path):
    talk = Talk(tmp_path)
    talk.actions.asked_aloud_on = threading.get_ident()
    for number in ("999", "09098790123", "+441914980123", ""):
        result = talk.actions.execute(Action("call_number", {"number": number, "name": ""}))
        assert not result.ok and result.after_said is None
    talk.actions.asked_aloud_on = None
    assert not talk.actions.execute(Action("call_number", {"number": NUMBER, "name": ""})).ok


def test_nothing_of_it_is_logged_but_with_what_is_said(tmp_path, caplog):
    from voice_assistant.logging_setup import TRANSCRIPT
    talk = Talk(tmp_path, _wants("example sports centre"))
    with caplog.at_level(logging.DEBUG):
        talk.says("Call Example Sports Centre.")
        talk.says("Yes.")
        talk.says("Call 0909 879 0123.")
    kept = [record.getMessage() for record in caplog.records if not getattr(record, "transcript", False)]
    assert TRANSCRIPT and kept
    assert not any("4980123" in line.replace(" ", "") or "8790123" in line.replace(" ", "") or "Example" in line for line in kept)
    for action in (Action("call_number", {"number": NUMBER, "name": "Example"}), Action("call_place", {"place": ITS, "name": "Example", "answer": "Example"}),
                   Action("call_there", {"place": ITS, "known": "Example"})):
        assert ITS not in str(action.for_log()) and NUMBER not in str(action.for_log()) and "Example" not in str(action.for_log())


def test_a_number_in_a_notification_or_the_news_is_never_offered_but_can_be_asked_for(tmp_path):
    # Which strangers write, and which he didn't ask a number of.
    from voice_assistant.actions import ActionResult
    alert = f"Your parcel is held. Ring {ITS}."
    talk = Talk(tmp_path, {**_looked_up(alert), "news": True}, _answer("Okay.", Action("get_notifications", {}, from_model=True)))
    run = talk.actions.execute
    talk.actions.execute = lambda action: ActionResult(True, alert) if action.tool == "get_notifications" else run(action)
    assert talk.says("What's the news about parcels?") == alert
    talk.listens = False
    assert talk.says("Any notifications?") == alert and not talk.listens
    assert talk.says("Call that number.") == f"{ITS}.{SHALL_I}" and talk.called == []


# What is no call

@pytest.mark.parametrize("said", [
    "Call me at seven.", "Call it a day.", "What do you call a baby goat?", "Call the lights Desk.", "Remind me to call the dentist.",
    "Set an alarm to call Example Sports Centre.", "Who called?", "Call me Sam.", "That's a good call.", "Call them all tomorrow.",
    "Ring a bell.", "Phone.", "Call.", "Call one of them.", "Call Example Sports Centre."])
def test_what_novas_own_rules_leave_to_claude(tmp_path, said):
    talk = Talk(tmp_path, _looked_up(f"{WEB} Do you want more?"), _answer("Claude has it."))
    talk.says("What's their number?")
    talk.listens = False
    assert talk.says(said) == "Claude has it." and talk.called == []


def test_call_them_with_no_number_said_is_claudes(tmp_path):
    talk = Talk(tmp_path, _answer("Who?"))
    assert talk.says("Call them.") == "Who?"


# A sort of place, and one Google hasn't got - after the live try of 30 December

PITCHES = Meant("football pitches", "Leeds", "", "kind")
FOUND_ON_THE_WEB = f"Example Sports Centre has pitches to book, on {ITS}."


def _pitches(tmp_path, *replies, place="football pitches in Leeds", **kwargs):
    odd = CENTRE._replace(name="Football Pitch Hire Insurance", id="ChIJ-shares-a-word")
    return Talk(tmp_path, _wants(place), *replies, claude=Claude({place: PITCHES}), search=Search([odd]), **kwargs)


def test_a_sort_of_place_goes_back_to_claude_who_looks_further(tmp_path):
    talk = _pitches(tmp_path, _looked_up(FOUND_ON_THE_WEB))
    words = "Are there any football pitches I can book in Leeds, and what's their number?"
    assert talk.says(words) == FOUND_ON_THE_WEB + SHALL_I and talk.listens
    # Google was asked for the number of nothing which only shares a word.
    assert talk.numbers == []
    assert talk.llm.asked == [words, words]
    # Claude is told what came of its call, by a note of Nova's own, and the first exchange isn't kept as well.
    assert len(talk.llm.notes) == 1 and "football pitches" in talk.llm.notes[0]
    assert len(talk.llm.history) == 1
    assert talk.says("Yes.") == "Calling them." and talk.called == [(NUMBER, "")]


def test_of_two_found_so_call_them_asks_which(tmp_path):
    both = "Example Sports Centre is on 0191 498 0123, and Example Park on 0191 498 0124."
    talk = _pitches(tmp_path, _looked_up(both))
    assert talk.says("Are there any football pitches I can book?") == both and not talk.listens
    assert talk.says("Call them.").endswith("Which one?")


def test_it_goes_back_once_a_turn_and_then_what_was_found_is_said(tmp_path):
    talk = _pitches(tmp_path, _wants("football pitches in Leeds"))
    assert talk.says("Are there any football pitches I can book?").startswith("I couldn't find")
    assert len(talk.llm.asked) == 2 and talk.numbers == []


def test_what_claude_found_itself_isnt_followed_by_that_nothing_was(tmp_path):
    # Whether it looked before it called or after.
    talk = _pitches(tmp_path, {**_wants("football pitches in Leeds"), "response": FOUND_ON_THE_WEB, "answers": True})
    said = talk.says("Are there any football pitches I can book?")
    assert "couldn't" not in said and said.startswith(FOUND_ON_THE_WEB) and len(talk.llm.asked) == 2


def test_with_no_answer_the_second_time_the_first_stands(tmp_path):
    talk = _pitches(tmp_path, {"response": "Sorry.", "actions": [], "success": False})
    assert talk.says("Are there any football pitches I can book?").startswith("I couldn't find")
    assert len(talk.llm.history) == 1 and talk.llm.notes == []


def test_a_second_ask_never_does_anything_else_twice(tmp_path):
    talk = _pitches(tmp_path)
    talk.llm.replies = [_answer("Okay.", Action("call_place", {"place": "football pitches"}, from_model=True),
                                Action("where_am_i", {}, from_model=True))]
    talk.says("Where am I, and are there any football pitches?")
    assert len(talk.llm.asked) == 1


@pytest.mark.parametrize("kwargs", [{"number": None}, {"search": False}, {"number": requests.ConnectionError("no")}])
def test_a_place_whose_number_couldnt_be_had_is_looked_for_on_the_web(tmp_path, kwargs):
    talk = Talk(tmp_path, _wants("example sports centre"), _looked_up(WEB), **kwargs)
    assert talk.says("Call Example Sports Centre.") == WEB + SHALL_I


@pytest.mark.parametrize("params", [{"place": "Mum"}, {"place": "work"}, {}, {"place": "999"}])
def test_what_no_web_page_can_help_with_isnt_asked_again(tmp_path, params):
    talk = Talk(tmp_path, _wants(**params))
    talk.says("Call them for me")
    assert len(talk.llm.asked) == 1


def test_the_closest_of_a_kind_is_still_found_at_once(tmp_path):
    talk = Talk(tmp_path, _wants("the nearest garage"), claude=Claude({"the nearest garage": Meant("garage", "", "", "kind"),
                                                                     "the closest garage": Meant("garage", "", "", "kind")}),
                search=Search([CENTRE._replace(name="Example Motors", latitude=55.51, longitude=3.25)]))
    assert talk.says("Ring the nearest garage.") == f"Example Motors on Example Road, {ITS}.{SHALL_I}" and len(talk.llm.asked) == 1


@pytest.mark.parametrize("place, kind, found", [
    ("the pharmacy", "pharmacy", ("Example Chemist", ("pharmacy",))), ("a local pharmacy", "pharmacy", ("Example Chemist", ("pharmacy",))),
    ("MOT garage", "MOT garage", ("Example Motors", ("car_repair",))), ("MOT garage near me", "MOT garage", ("Example Motors", ())),
    ("five a side pitch round here", "five a side pitch", ("Example Goals", ()))])
def test_a_sort_of_place_with_no_town_is_the_closest_to_him(tmp_path, place, kind, found):
    # The web doesn't know where he is.
    meant = Meant(kind, "", "", "kind")
    name, types = found
    near = CENTRE._replace(name=name, types=types, latitude=55.51, longitude=3.25)
    # One of no such type is nearer.
    others = [near._replace(name="Example Cafe", types=("cafe",), latitude=55.505)] if kind == "pharmacy" else []
    talk = Talk(tmp_path, _wants(place), claude=lambda heard, town, remember: [meant for _ in heard], search=Search([*others, near]))
    assert talk.says("Call one for me") == f"The nearest I found is {name} on Example Road, {ITS}.{SHALL_I}"
    assert len(talk.llm.asked) == 1 and talk.says("Yes.") == f"Calling {name}."


def test_with_none_near_him_claude_is_told_that_the_web_cant_tell_either(tmp_path):
    talk = Talk(tmp_path, _wants("the pharmacy"), _answer("I couldn't find a pharmacy near you."), search=Search([]),
                claude=lambda heard, town, remember: [Meant("pharmacy", "", "", "kind") for _ in heard])
    assert talk.says("Call the pharmacy.") == "I couldn't find a pharmacy near you." and talk.numbers == []
    for part in ("no town", "in a sentence", "never send them to a website"):
        assert part in talk.llm.notes[0], part


def test_only_at_the_phone_is_claude_told_to_go_by_where_he_is(tmp_path):
    def told(actions):
        return next(tool for tool in actions.tool_schemas() if tool["name"] == "call_place")["description"]
    for part in ("who does MOTs round here", "get me their number", "no town", "never call look_up or where_am_i"):
        assert part in told(ActionExecutor(phone=Phone())) and part not in told(ActionExecutor())


def test_a_chain_which_isnt_about_is_no_other_shops_number(tmp_path):
    talk = Talk(tmp_path, _wants("the closest asda"), _answer("There's none near you."), claude=Claude({
        "the closest asda": ASDA, "the closest Asda": ASDA}), search=Search([CENTRE._replace(latitude=55.51)]))
    assert talk.says("Ring the closest Asda.") == "There's none near you." and talk.numbers == []


# A question and a call at once, with the real handler and a scripted Claude - after the live try of c137c071

ASKED_BOTH = "Is Example Goals open on New Year's Day, and if not can you ring somewhere else that does five a side?"
SHUT = "Example Goals is shut on New Year's Day."


def _scripted(tmp_path, *responses, found=True, **kwargs):
    """A talk with what Claude's API would give, one after another, and whether there is a pitch near him."""
    llm = LLMHandler(api_key=None, satellite="phone")
    llm.client = FakeClient(list(responses))
    near = CENTRE._replace(latitude=55.51, longitude=3.25)
    return Talk(tmp_path, llm=llm, search=Search([near] if found else []),
                claude=lambda heard, town, remember: [Meant("five a side pitch", "", "", "kind") for _ in heard], **kwargs)


def _calls(**params):
    return SimpleNamespace(type="tool_use", id="t9", name="call_place", input=params)


NEAREST = f"The nearest I found is Example Sports Centre on Example Road, {ITS}.{SHALL_I}"


@pytest.mark.parametrize("responses", [
    # Both at once, the search first, or the call only after it.
    [_reply("", _tool("look_up", use_id="t1"), _calls(place="five a side")), _searched(SHUT)],
    [_reply("", _tool("look_up", use_id="t1")), _searched(SHUT, _calls(place="five a side"))]])
def test_a_question_and_a_call_at_once_are_both_answered(tmp_path, responses):
    talk = _scripted(tmp_path, *responses)
    assert talk.says(ASKED_BOTH) == f"{SHUT} {NEAREST}" and talk.listens and talk.called == []
    assert talk.says("Yes.") == "Calling Example Sports Centre." and len(talk.called) == 1


def test_an_answer_which_was_only_okay_is_asked_for_once_more(tmp_path):
    talk = _scripted(tmp_path, _reply("", _tool("look_up", use_id="t1")), _searched("Okay.", _calls(place="five a side")),
                     _reply("", _tool("look_up", use_id="t2")), _searched(f"{SHUT} Example Park is on {ITS}."), found=False)
    assert talk.says(ASKED_BOTH) == f"{SHUT} Example Park is on {ITS}.{SHALL_I}"


def test_where_none_is_found_both_are_still_said(tmp_path):
    talk = _scripted(tmp_path, _reply("", _tool("look_up", use_id="t1"), _calls(place="five a side")), _searched(SHUT), found=False)
    said = talk.says(ASKED_BOTH)
    assert said.startswith(f"{SHUT} I couldn't find") and not talk.listens


def test_claude_never_hears_that_a_call_was_made(tmp_path):
    talk = _scripted(tmp_path, _reply("", _tool("look_up", use_id="t1"), _calls(place="five a side")), _searched(SHUT), _reply("It's shut."))
    talk.says(ASKED_BOTH)
    talk.listens = True
    talk.says("Which one is that?")
    during, after = (json.dumps(request["messages"], default=str) for request in talk.llm.client.requests[1:3])
    for told in (during, after):
        assert "Nobody has been called" in told and "is done." not in told and "Done." not in told
    assert "they've already heard so" not in json.dumps(talk.llm.client.requests[1]["system"])


@pytest.mark.parametrize("did, told", [
    ("calling", "called Example Sports Centre"), ("dialler", "No call to Example Sports Centre was made"),
    ("none", "No call to Example Sports Centre was made"), (None, "whether Example Sports Centre was called isn't known")])
def test_claude_knows_what_became_of_a_call(tmp_path, did, told):
    talk = _scripted(tmp_path, _reply("Okay.", _calls(place="five a side")), _reply("Yes, a minute ago."), phone=Phone(did=did))
    talk.says("Ring somewhere that does five a side.")
    talk.says("Yes.")
    # What Claude says of it is said as it is.
    assert talk.says("Did you call them?", follow_up=False) == "Yes, a minute ago."
    assert told in talk.llm.client.requests[1]["messages"][-1]["content"]


@pytest.mark.parametrize("words", ["I Just Called to Say I Love You is by Stevie Wonder.", "I'm ringing your phone.", "I'll ring at seven."])
def test_words_about_calling_are_said_as_they_are(tmp_path, words):
    talk = _scripted(tmp_path, _reply(words))
    assert talk.says("What's that song?") == words and len(talk.llm.client.requests) == 1


BARE = _calls(place=ITS)
WHOSE = _calls(place=ITS, name="Example Park")


def test_a_number_from_claude_is_asked_about_by_whose_it_is(tmp_path):
    talk = _scripted(tmp_path, _reply("Okay.", WHOSE))
    assert talk.says(ASKED_BOTH) == f"Example Park, {ITS}.{SHALL_I}"
    assert talk.says("Yes.") == "Calling Example Park." and talk.called == [(NUMBER, "Example Park")]


def test_with_nobody_named_claude_is_asked_whose_it_is(tmp_path):
    talk = _scripted(tmp_path, _reply("Okay.", BARE), _reply("Okay.", WHOSE))
    assert talk.says(ASKED_BOTH) == f"Example Park, {ITS}.{SHALL_I}"
    assert "whose number" in talk.llm.client.requests[1]["messages"][-1]["content"]


def test_and_with_nobody_named_again_it_is_only_said(tmp_path):
    talk = _scripted(tmp_path, _reply("Okay.", BARE), _reply("Okay.", BARE), _reply("Right."))
    assert talk.says(ASKED_BOTH) == f"{ITS}." and not talk.listens
    assert talk.says("Yes.") == "Right." and talk.called == []


SEARCH = _reply("", _tool("look_up", use_id="t1"))
UNNAMED = [
    # After the search, together with it, and with what else he asked beside the number, with a search or without.
    [SEARCH, _searched(SHUT, BARE)], [_reply("", _tool("look_up", use_id="t1"), BARE), _searched(SHUT)],
    [_reply("Okay.", _calls(place=ITS, answer=SHUT))], [SEARCH, _searched("Okay.", _calls(place=ITS, answer=SHUT))]]


@pytest.mark.parametrize("first", UNNAMED)
def test_a_number_of_nobody_beside_an_answer_is_never_offered(tmp_path, first):
    talk = _scripted(tmp_path, *first, _reply("Okay.", _calls(place=ITS, answer=SHUT)), _reply("Right."))
    assert talk.says(ASKED_BOTH) == f"{SHUT} {ITS}." and not talk.listens
    assert "whose number" in talk.llm.client.requests[len(first)]["messages"][-1]["content"]
    assert talk.says("Yes.") == "Right." and talk.called == []


@pytest.mark.parametrize("first", UNNAMED)
def test_named_the_second_time_it_is_and_the_first_answer_is_kept(tmp_path, first):
    talk = _scripted(tmp_path, *first, _reply("Okay.", WHOSE))
    assert talk.says(ASKED_BOTH) == f"{SHUT} Example Park, {ITS}.{SHALL_I}"
    assert talk.says("Yes.") == "Calling Example Park."


@pytest.mark.parametrize("asked, before", [
    ("Could you get on the phone to 0191 498 0123?", []), ("Could you give the second one a shout?",
                                                         [_reply(f"The cafe is on 0191 498 0124, and the park on {ITS}.")])])
def test_a_number_he_said_or_heard_needs_no_name(tmp_path, asked, before):
    talk = _scripted(tmp_path, *before, _reply("Okay.", BARE))
    if before:
        talk.says("What are their numbers?")
    assert talk.says(asked, follow_up=False) == f"{ITS}.{SHALL_I}"


TOURS = "The stadium does tours daily."


@pytest.mark.parametrize("responses", [
    [_reply("Okay.", _calls(place="five a side", answer=TOURS))],
    [_reply("", _tool("look_up", use_id="t1")), _searched("Okay.", _calls(place="five a side", answer=TOURS))],
    # Said once, where Claude's own words have it as well.
    [_reply("", _tool("look_up", use_id="t1")), _searched(TOURS, _calls(place="five a side", answer=TOURS))]])
def test_what_else_he_asked_comes_with_the_call_and_is_said_first(tmp_path, responses):
    talk = _scripted(tmp_path, *responses)
    assert talk.says("Check if the stadium does tours and call them for me.") == f"{TOURS} {NEAREST}"
    assert talk.says("Yes.") == "Calling Example Sports Centre."


def test_what_else_he_asked_is_said_where_no_place_is_found(tmp_path):
    talk = _scripted(tmp_path, *[_reply("Okay.", _calls(place="five a side", answer=TOURS))] * 2, found=False)
    assert talk.says("Check if the stadium does tours and call them for me.").startswith(f"{TOURS} I couldn't find")


def test_of_two_places_each_with_a_number_neither_is_offered(tmp_path):
    both = f"The Grand is on 0191 498 0999. Shall I call the Station Hotel on {ITS}?"
    talk = Talk(tmp_path, _looked_up(both), _answer("Right."))
    assert talk.says("Call the Grand for me") == both
    assert talk.says("Yes.") == "Right." and talk.called == []
    assert talk.says("Call them.").endswith("Which one?")


# How a place is said

def test_a_long_name_goes_by_his_word_for_it_and_a_station_by_its_whole_name(tmp_path):
    for found, meant, said in (
            ("Example Hall Farm, Village, and Museum of Everything", Meant("Example Hall", "Leeds", "", "place"), "Example Hall"),
            ("Leeds", Meant("Leeds Station", "Leeds", "", "place"), "Leeds station")):
        talk = Talk(tmp_path, _wants("that one"), claude=Claude({"that one": meant}),
                    search=Search([CENTRE._replace(name=found, types=("train_station",))]))
        assert talk.says("Call it for me").startswith(said) and talk.says("Yes.") == f"Calling {said}."


@pytest.mark.parametrize("name, address, said, calling", [
    ("Domino's Pizza - Leeds - Central", "10 High St W, Leeds LS1 1AA, UK", "Domino's Pizza on High Street West", "Domino's Pizza"),
    ("Domino's Pizza - Leeds", "10 North Rd, Leeds LS1 1AA, UK", "Domino's Pizza on North Road", "Domino's Pizza"),
    ("Domino's Pizza", "Park Ave E, Leeds LS1 1AA, UK", "Domino's Pizza on Park Avenue East", "Domino's Pizza"),
    ("Domino's Pizza", "St James Retail Park, Leeds LS1 1AA, UK", "Domino's Pizza at St James Retail Park", "Domino's Pizza"),
    ("Domino's Pizza St. Mary's", "St. Mary's St, Leeds LS1 1AA, UK", "Domino's Pizza St. Mary's on St. Mary's Street", "Domino's Pizza St. Mary's"),
    ("Domino's Pizza Ave", "10 High St W, Leeds LS1 1AA, UK", "Domino's Pizza Ave on High Street West", "Domino's Pizza Ave")])
def test_the_closest_of_a_chain_is_said_as_somebody_would(tmp_path, name, address, said, calling):
    dominos = Meant("Domino's Pizza", "", "", "chain")
    talk = Talk(tmp_path, _wants("the closest dominos"), claude=Claude({"the closest dominos": dominos, "the closest Domino's": dominos}),
                search=Search([CENTRE._replace(name=name, address=address, latitude=55.51, longitude=3.25)]))
    assert talk.says("Ring the closest Domino's") == f"{said}, {ITS}.{SHALL_I}"
    assert talk.says("Yes.") == f"Calling {calling}."


@pytest.mark.parametrize("name, said", [
    ("Example Police - Hitch Lane Police Station", "Example Police, Hitch Lane Police Station in Leeds"),
    ("Example Police - Leeds", "Example Police in Leeds"), ("Leeds - Example Police", "Example Police in Leeds"),
    ("St James - Leeds", "St James in Leeds"), ("Dr. Patel & Partners", "Dr. Patel & Partners in Leeds"),
    ("St. Mary's Church", "St. Mary's Church in Leeds"), ("Dr S. Khan", "Dr S. Khan in Leeds")])
def test_the_parts_of_a_name_which_say_nothing_go(tmp_path, name, said):
    plain = said.removesuffix(" in Leeds")
    meant = Meant(plain.partition(",")[0], "Leeds", "", "place")
    talk = Talk(tmp_path, _wants("that one"), claude=Claude({"that one": meant}), search=Search([CENTRE._replace(name=name)]))
    assert talk.says("Call it for me") == f"{said}, {ITS}.{SHALL_I}"
    assert talk.says("Yes.") == f"Calling {plain}."


# Who "them" is, and what is near him - after the third live try

ELSEWHERE = [f"The Grand Hotel is closed today. Shall I call the Station Hotel on {ITS} instead?",
             f"The Grand Hotel doesn't take bookings by phone. Would you like me to ring the Station Hotel on {ITS}?",
             f"The Grand Hotel's shut, so shall I call the Station Hotel on {ITS}?"]


@pytest.mark.parametrize("said", ELSEWHERE)
@pytest.mark.parametrize("settings", [{}, {"in_car": lambda: True}, {"conversing": lambda: True}])
def test_a_place_which_is_only_in_claudes_question_is_named_in_what_he_hears(tmp_path, said, settings):
    talk = Talk(tmp_path, _looked_up(said), **settings)
    assert talk.says("Call the Grand Hotel for me") == said and talk.listens
    assert talk.says("Say that again.") == said
    assert talk.says("Yes.") == "Calling them." and talk.called == [(NUMBER, "")]


@pytest.mark.parametrize("said", ELSEWHERE)
def test_that_question_goes_by_the_same_rules(tmp_path, said):
    talk = Talk(tmp_path, *[_looked_up(said)] * 2, _answer("The one by the station."), _looked_up(said), _answer("Right."))
    talk.says("Call the Grand Hotel for me")
    assert talk.says("No.") == "Okay, I'll leave it." and talk.called == []
    talk.says("Call the Grand Hotel for me")
    assert talk.says("Which one?") == "The one by the station." and talk.called == []
    talk.says("Call the Grand Hotel for me", follow_up=False)
    # Something else was said meanwhile.
    talk.since = True
    assert talk.says("Yes.") == "Right." and talk.called == []


def test_asked_so_a_third_time_only_the_question_goes(tmp_path):
    talk = Talk(tmp_path, *[_looked_up(ELSEWHERE[0])] * 3)
    for _ in range(2):
        assert talk.says("Sorry, what's happening?") == ELSEWHERE[0]
    assert talk.says("Sorry, what's happening?") == "The Grand Hotel is closed today." and not talk.listens


@pytest.mark.parametrize("said", [
    f"The Grand is closed. Shall I call the Station Hotel on {ITS} and book a table?",
    f"The Grand is closed. Shall I call the Station Hotel and the Park Hotel on {ITS}?",
    f"The Grand is closed. Shall I call the Station Hotel on {ITS}, or the Park Hotel?",
    f"The Grand is closed. Shall I call the Station Hotel on {ITS}, 0191 498 0124?",
    f"Do you mean the Grand? Shall I call the Station Hotel on {ITS}?",
    "The Grand is closed. Shall I call the Station Hotel on 0909 879 0123?"])
def test_where_claudes_question_may_be_to_more_than_that_nothing_is_offered(tmp_path, said):
    talk = Talk(tmp_path, _looked_up(said), _answer("Right."))
    assert talk.says("Call the Grand for me") == said
    assert talk.says("Yes.") == "Right." and talk.called == []


TWO_PLACES = f"The Example Centre has pitches, on {ITS}. Example Goals takes bookings too, but I don't have a number for them."
NAMED_IN_IT = f" Shall I call {ITS}?"


@pytest.mark.parametrize("said", [TWO_PLACES, TWO_PLACES + SHALL_I, TWO_PLACES + NAMED_IN_IT, TWO_PLACES + f" Do you want me to call {ITS}?"])
@pytest.mark.parametrize("settings", [{}, {"in_car": lambda: True}, {"conversing": lambda: True}])
def test_where_them_may_be_another_place_the_question_has_the_number(tmp_path, said, settings):
    talk = Talk(tmp_path, _looked_up(said), **settings)
    assert talk.says("Where can I play in Leeds, and what's their number?") == TWO_PLACES + NAMED_IN_IT and talk.listens
    # What "send that to my phone" sends has no question.
    assert talk.actions.last_answer[1] == TWO_PLACES
    assert talk.says("Say that again.") == TWO_PLACES + NAMED_IN_IT
    assert talk.says("Yes.") == "Calling them." and talk.called == [(NUMBER, "")]


def test_a_number_only_in_claudes_own_question_is_asked_about_as_ours(tmp_path):
    talk = Talk(tmp_path, _looked_up(f"The Example Centre has pitches. Shall I call {ITS}?"))
    assert talk.says("Where can I play in Leeds?") == "The Example Centre has pitches." + NAMED_IN_IT
    assert talk.says("Yes.") == "Calling them." and len(talk.called) == 1


def test_the_place_he_wants_called_comes_after_what_else_he_asked(tmp_path):
    talk = Talk(tmp_path, {**_wants("example sports centre"), "response": "Example Goals is shut today.", "answers": True})
    said = talk.says("Call the centre, and is Example Goals open?")
    assert said == f"Example Goals is shut today. {FOUND}"
    assert talk.says("Yes.") == "Calling Example Sports Centre." and len(talk.called) == 1


def test_past_the_limit_that_form_of_the_question_goes_too(tmp_path):
    talk = Talk(tmp_path, *[_looked_up(TWO_PLACES)] * 3)
    for _ in range(2):
        assert talk.says("What's their number again?").endswith(NAMED_IN_IT)
    assert talk.says("What's their number again?") == TWO_PLACES and not talk.listens
    assert talk.called == []


def test_the_question_with_the_number_in_it_is_logged_nowhere(tmp_path):
    talk = Talk(tmp_path, _looked_up(TWO_PLACES))
    talk.says("Where can I play in Leeds?")
    assert ITS in talk.conversation.asked_first.params["question"] and ITS not in str(talk.conversation.asked_first.for_log())


@pytest.mark.parametrize("place", ["the doctors", "the doctor's", "my GP", "my doctor's", "the surgery", "the GP surgery", "a medical centre"])
def test_the_doctors_is_a_surgery_near_him(tmp_path, place):
    def about(name, km, *types):
        return CENTRE._replace(name=name, types=types, latitude=55.5 + km / 111.195, longitude=3.25)
    # Whatever Claude makes of the words, and however near the others are.
    talk = Talk(tmp_path, _wants(place), claude=lambda heard, town, remember: [Meant("doctor's surgery", "", "", "kind") for _ in heard],
                search=Search([about("Example Heart Charity", 0.1, "non_profit_organization"), about("Example Vets Surgery", 0.2, "doctor"),
                               about("Example Skin Clinic", 0.3, "medical_clinic"), about("Example Dental Practice", 0.4, "doctor"),
                               about("Example Medical Centre", 2, "medical_center", "health")]))
    assert talk.says("Phone them for me").startswith(f"The nearest I found is Example Medical Centre on Example Road, {ITS}.")


LOST = "I don't know where you are, so I can't search near you."


def test_with_the_web_asked_first_for_what_is_near_him_claude_is_told_of_call_place(tmp_path):
    talk = Talk(tmp_path, _looked_up(LOST), _wants("five a side pitch"), search=Search([CENTRE._replace(latitude=55.51, longitude=3.25)]),
                claude=lambda heard, town, remember: [Meant("five a side pitch", "", "", "kind") for _ in heard])
    words = "Find me somewhere to play five a side near me and get me their number."
    assert talk.says(words) == f"The nearest I found is Example Sports Centre on Example Road, {ITS}.{SHALL_I}"
    assert talk.llm.asked == [words] * 2 and "call_place" in talk.llm.notes[0]


@pytest.mark.parametrize("replies", [
    [_looked_up(LOST), _looked_up("I can't tell where you are.")], [_wants("five a side pitch"), _looked_up(LOST)],
    [_looked_up(LOST), _wants("five a side pitch")], [_looked_up(LOST), {"response": "Sorry.", "actions": [], "success": False}]])
def test_she_never_says_that_she_doesnt_know_where_he_is(tmp_path, replies):
    talk = Talk(tmp_path, *replies, search=Search([]),
                claude=lambda heard, town, remember: [Meant("five a side pitch", "", "", "kind") for _ in heard])
    said = talk.says("Find me somewhere to play five a side near me and get me their number.")
    assert said.startswith("I couldn't find") and said.endswith("near you.") and len(talk.llm.asked) == 2


def test_anywhere_else_or_asked_for_no_number_claudes_words_stand(tmp_path):
    talk = Talk(tmp_path, _looked_up(LOST), at="bedroom")
    assert talk.says("Find me a pitch near me and get me their number.") == LOST and len(talk.llm.asked) == 1
    for asked in ("What's the pollen like near me?", "What number bus do I get into town from round here?",
                  "Why has my phone got no signal round here?"):
        talk = Talk(tmp_path, _looked_up(LOST))
        assert talk.says(asked) == LOST and len(talk.llm.asked) == 1


@pytest.mark.parametrize("asked", ["What's the number of a plumber near me?", "Get me a number for a taxi round here.",
                                   "Phone a taxi near me.", "Ring somebody round here who does boilers.", "Is there a vet nearby? Get their number."])
def test_whoever_wants_a_places_number_near_him_has_call_place_asked(tmp_path, asked):
    talk = Talk(tmp_path, _looked_up(LOST), _looked_up(LOST))
    assert talk.says(asked) == "I couldn't find one near you." and "Only if" in talk.llm.notes[0]


def test_claude_is_told_to_look_up_a_sort_of_place_first():
    told = next(tool for tool in ActionExecutor().tool_schemas() if tool["name"] == "call_place")["description"]
    for part in ("are there any", "where can I", "who does", "look it up", "the closest Domino's"):
        assert part in told, part


def test_claude_is_told_what_is_no_call_and_never_to_ask_itself():
    told = next(tool for tool in ActionExecutor().tool_schemas() if tool["name"] == "call_place")["description"]
    for part in ("only ever asks", "'call me at seven'", "'call it a day'", "reminder", "never ask"):
        assert part in told, part


def test_with_no_journeys_a_place_cant_be_looked_up_but_a_number_can_be_called(tmp_path):
    phone = Phone()
    actions = ActionExecutor(satellite="phone", phone=phone, say_after=[].append)
    actions.asked_aloud_on = threading.get_ident()
    assert "I need Home Assistant" in actions.execute(Action("call_place", {"place": "example sports centre"})).say
    assert actions.execute(Action("call_place", {"place": ITS})).question == "Shall I call them?"


def test_an_answer_which_took_a_moment_says_let_me_check(tmp_path, monkeypatch):
    monkeypatch.setattr(actions_module, "SLOW_JOURNEY", 0.02)
    actions = ActionExecutor(satellite="phone", phone=Phone(), say_after=(said := []).append, journeys=SimpleNamespace(
        number_of=lambda *args, **kwargs: time.sleep(0.2) or {"success": False, "message": "No."}))
    actions.asked_aloud_on = threading.get_ident()
    assert actions.execute(Action("call_place", {"place": "example sports centre"})).say == "No." and said == ["Let me check."]
