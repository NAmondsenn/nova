"""
Tests for the daily article: keeping it for 14 days, the look which prepares the lab ten minutes before the
set time, the article written at his first talk and said and sent a moment later, asking for it, and the
spoken version once a day. The parts, the writer, ntfy
and the satellites are fakes, and the store is in the test's own folder.

The clock is a fixed time in London in summer, an hour from UTC, so a run in UTC shows the times are read on
London's wall clock and not the machine's.
"""

import json
import logging
import threading
import time
from datetime import date, datetime, time as dt_time, timedelta
from zoneinfo import ZoneInfo

from voice_assistant import article
from voice_assistant.article import (
    AGAIN, GIVE_ME_A_MINUTE, KEEP_DAYS, NO_PHONE, NOT_SENT, ON_ITS_WAY, SENDING_SOON, SENT, TELL_ME_MORE, TITLE,
    Article, ArticleStore)
from voice_assistant.article_parts import PART_ORDER, TITLES, Part

LONDON = ZoneInfo("Europe/London")
WEDNESDAY = date(2026, 7, 15)
PHONE = "phone-topic"
LINK = "https://nova.example"
# A made-up machine name, standing for the lab detail the notification must never carry.
HOST = "server-one"


def at(hour, minute=0, day=WEDNESDAY):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=LONDON)


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class FakeParts:
    def __init__(self, needs_look=True, lab_gate=None):
        self.calls = []
        self.alerts = []
        self.alerts_asked = []
        self.lab_gate = lab_gate
        self.lab = Part("lab", [f"Disk on {HOST}: still wrong (high)."], quoted=True, jobs=["job-1"],
                        needs_look=needs_look)

    def gather(self, keys, since, last_version, reuse_lab=None):
        self.calls.append({"keys": list(keys), "since": since, "last_version": last_version, "reuse_lab": reuse_lab})
        if self.lab_gate is not None and list(keys) == ["lab"]:
            self.lab_gate.wait(5)
        made = {"lab": reuse_lab or self.lab, "weather": Part("weather", ["Sunny, 22 degrees."]),
                "news": Part("news", ["Headline one."], quoted=True)}
        return [made[key] for key in PART_ORDER if key in keys and key in made]


    def alerts_since(self, since):
        self.alerts_asked.append(since)
        return list(self.alerts)

    def lab_calls(self):
        return [call for call in self.calls if call["keys"] == ["lab"]]


class FakeWriter:
    def __init__(self, answer=True, gate=None):
        self.calls = []
        self.answer = answer
        self.gate = gate

    def __call__(self, parts, day):
        self.calls.append((list(parts), day))
        if self.gate is not None:
            self.gate.wait(5)
        if not self.answer:
            return None
        sections = [{"key": part.key, "title": TITLES[part.key], "text": " ".join(part.facts),
                     "said": f"Said for {part.key}.", "jobs": list(part.jobs)} for part in parts]
        return {"spoken": f"Spoken {len(self.calls)}.", "sections": sections, "plain": False}


class Calls:
    """A fake send or announce: notes each call and answers as told."""

    def __init__(self, answer=True):
        self.calls = []
        self.answer = answer

    def __call__(self, *args):
        self.calls.append(args)
        return self.answer


def settings(**changes):
    values = {"enabled": True, "weekday_time": "08:00", "weekend_time": "10:00", "spoken": True,
              **{key: True for key in PART_ORDER}}
    values.update(changes)
    return values


class Made:
    def __init__(self, tmp_path, now=None, chosen=None, writer=None, announce=True, phone=PHONE, needs_look=True,
                 sends=True, lab_gate=None):
        self.clock = Clock(now or at(7, 0))
        self.chosen = chosen if chosen is not None else settings()
        self.parts = FakeParts(needs_look, lab_gate)
        self.writer = writer or FakeWriter()
        self.send = Calls(sends)
        self.announce = Calls(announce)
        self.path = str(tmp_path / "articles.json")
        store = ArticleStore(self.path, today=lambda: self.clock.now.date())
        self.article = Article(lambda: self.chosen, self.parts, self.writer, store, self.send,
                               lambda: phone, lambda: LINK, self.announce, lambda: "0.9.21", now=self.clock)

    def at(self, when):
        self.clock.now = when
        self.article.look()
        settle(self.article)

    def talk(self, when, satellite="pi"):
        """His talking to Nova at a time: what the session asks, then the write it starts is waited for."""
        self.clock.now = when
        said = self.article.first_talk(satellite)
        settle(self.article)
        return said


def settle(made_article):
    """Waits for a write under way, and what it says or sends when done."""
    for thread in (made_article._preparer, made_article._writer, made_article._sender):
        if thread is not None:
            thread.join(5)
            assert not thread.is_alive()


def write(made, when):
    """Writes today's with no one asking and nothing said, as the late tests need it."""
    made.clock.now = when
    made.article._start_write()
    settle(made.article)


def notified(day="Wednesday"):
    return (PHONE, f"Your article for {day} is ready. Something in the lab needs a look.", TITLE,
            f"{LINK}/article")


def test_set_time_weekday_weekend(tmp_path):
    made = Made(tmp_path)
    assert made.article.set_time(WEDNESDAY) == dt_time(8, 0)
    assert made.article.set_time(date(2026, 7, 18)) == dt_time(10, 0)
    assert made.article.set_time(date(2026, 7, 19)) == dt_time(10, 0)
    # The summer bank holiday goes by its day of the week.
    assert made.article.set_time(date(2026, 8, 31)) == dt_time(8, 0)
    made.chosen.update(weekday_time="07:30", weekend_time="8am")
    assert made.article.set_time(WEDNESDAY) == dt_time(7, 30)
    assert made.article.set_time(date(2026, 7, 18)) == dt_time(10, 0)


def test_look_prepares_only_the_lab_ten_minutes_before(tmp_path):
    made = Made(tmp_path, chosen=settings(football=False, news=False))
    made.at(at(7, 49))
    assert made.parts.calls == []
    made.at(at(7, 50))
    assert [call["keys"] for call in made.parts.calls] == [["lab"]]
    assert made.parts.calls[0]["since"] == at(7, 50).timestamp() - 24 * 3600
    # Nothing written or sent, then or at the set time.
    made.at(at(8, 0))
    made.at(at(8, 1))
    assert made.writer.calls == [] and made.send.calls == [] and made.announce.calls == []
    assert made.article.today() is None
    assert len(made.parts.calls) == 1
    prepared = made.article.store.prepared
    assert prepared["day"] == "2026-07-15" and prepared["lab_at"] == at(7, 50).timestamp()
    assert prepared["lab"]["jobs"] == ["job-1"] and prepared["lab"]["needs_look"] is True
    # Kept in the file, so a restart has it.
    assert ArticleStore(made.path, today=lambda: WEDNESDAY).prepared == prepared


def test_look_prepares_once_even_after_a_restart(tmp_path):
    first = Made(tmp_path)
    first.at(at(7, 50))
    second = Made(tmp_path)
    second.at(at(8, 5))
    assert len(first.parts.calls) == 1 and second.parts.calls == []


def test_look_prepares_until_six_and_not_with_the_lab_off(tmp_path):
    late = Made(tmp_path / "late")
    late.at(at(11, 0))
    assert len(late.parts.lab_calls()) == 1
    evening = Made(tmp_path / "evening")
    evening.at(at(18, 0))
    assert evening.parts.calls == []
    off = Made(tmp_path / "off", chosen=settings(lab=False))
    off.at(at(7, 50))
    assert off.parts.calls == [] and off.article.store.prepared is None
    # Two hours after a set time later than six it waits for tomorrow.
    evening_time = Made(tmp_path / "seven", chosen=settings(weekday_time="19:00"))
    evening_time.at(at(18, 49))
    assert evening_time.parts.calls == []
    evening_time.at(at(18, 50))
    assert len(evening_time.parts.calls) == 1
    too_late = Made(tmp_path / "half-nine", chosen=settings(weekday_time="19:00"))
    too_late.at(at(21, 30))
    assert too_late.parts.calls == []


def test_look_prepares_nothing_with_the_switch_off_or_an_article_there(tmp_path):
    off = Made(tmp_path / "off", chosen=settings(enabled=False))
    off.at(at(7, 50))
    assert off.parts.calls == []
    written = Made(tmp_path / "written")
    write(written, at(7, 0))
    written.at(at(7, 50))
    assert written.parts.lab_calls() == []


def test_first_talk_before_the_time_does_nothing(tmp_path):
    made = Made(tmp_path)
    assert made.talk(at(0, 5)) is False
    assert made.talk(at(7, 55)) is False
    assert made.writer.calls == [] and made.send.calls == [] and made.announce.calls == []


def test_first_talk_writes_notifies_once_and_offers_it_without_saying_it(tmp_path):
    made = Made(tmp_path)
    made.at(at(7, 50))
    # He is asked once, and nothing is said by itself.
    assert made.talk(at(8, 30), "kitchen") is True
    assert len(made.writer.calls) == 1
    # Every other part fresh, the prepared lab used.
    write_call = made.parts.calls[-1]
    assert write_call["keys"] == list(PART_ORDER) and write_call["reuse_lab"] is not None
    assert len(made.parts.lab_calls()) == 1
    assert made.announce.calls == []
    assert made.send.calls == [notified()]
    assert made.article.store.spoken_on == "2026-07-15" and made.article.store.sent_on == "2026-07-15"
    # Asked once: his next talk offers nothing, writes nothing and sends nothing.
    assert made.talk(at(8, 40)) is False
    assert made.article.take_offer() is False
    made.at(at(9, 0))
    assert len(made.writer.calls) == 1 and len(made.send.calls) == 1 and made.announce.calls == []


def test_first_talk_with_spoken_off_writes_and_notifies_but_offers_nothing(tmp_path):
    made = Made(tmp_path, chosen=settings(spoken=False))
    assert made.talk(at(8, 30)) is False
    assert len(made.writer.calls) == 1
    assert made.announce.calls == [] and made.send.calls == [notified()]
    assert made.article.store.spoken_on is None
    assert made.talk(at(8, 40)) is False
    assert len(made.writer.calls) == 1


def test_an_offer_given_back_is_made_after_his_next_reply_and_nothing_is_sent_again(tmp_path):
    made = Made(tmp_path)
    assert made.talk(at(8, 30), "pi") is True
    made.article.give_back_spoken()
    assert made.article.store.spoken_on is None
    assert made.talk(at(8, 40), "pi") is True
    assert made.article.store.spoken_on == "2026-07-15"
    assert len(made.send.calls) == 1 and len(made.writer.calls) == 1 and made.announce.calls == []
    assert made.talk(at(8, 50), "pi") is False


def test_a_failing_announce_isnt_needed_the_first_write_never_announces(tmp_path):
    made = Made(tmp_path, announce=False)
    assert made.talk(at(8, 30), "pi") is True
    assert made.announce.calls == [] and made.send.calls == [notified()]


def test_first_talk_offers_the_written_article_when_it_wasnt_offered(tmp_path):
    made = Made(tmp_path)
    write(made, at(7, 0))
    assert made.talk(at(7, 30)) is False
    assert made.talk(at(8, 5)) is True
    assert made.talk(at(8, 6)) is False
    assert len(made.writer.calls) == 1


def test_first_talk_while_writing_starts_no_second_write(tmp_path):
    gate = threading.Event()
    made = Made(tmp_path, writer=FakeWriter(gate=gate))
    made.clock.now = at(8, 30)
    assert made.article.first_talk("pi") is True
    assert made.article.first_talk("pc") is False
    gate.set()
    settle(made.article)
    assert len(made.writer.calls) == 1
    assert made.announce.calls == []


def test_first_talk_during_the_lab_look_waits_for_it_with_one_helper_job(tmp_path):
    gate = threading.Event()
    made = Made(tmp_path, lab_gate=gate)
    made.clock.now = at(7, 55)
    made.article.look()
    for _ in range(100):
        if made.parts.calls:
            break
        time.sleep(0.02)
    made.clock.now = at(8, 5)
    assert made.article.first_talk("pi") is True
    time.sleep(0.2)
    # Still waiting on the lab, so nothing is written yet and no second lab job is asked.
    assert made.writer.calls == [] and len(made.parts.calls) == 1
    gate.set()
    settle(made.article)
    assert len(made.parts.lab_calls()) == 1 and len(made.writer.calls) == 1
    assert made.parts.calls[-1]["keys"] == list(PART_ORDER)
    assert made.parts.calls[-1]["reuse_lab"] == made.parts.lab
    assert made.announce.calls == []


def test_prepared_lab_after_a_restart_gets_the_later_alerts(tmp_path):
    first = Made(tmp_path, needs_look=False)
    first.at(at(7, 50))
    second = Made(tmp_path, needs_look=False)
    second.parts.alerts = ["Backup failed on the server."]
    assert second.talk(at(14, 0)) is True
    assert second.parts.lab_calls() == []
    used = second.parts.calls[0]["reuse_lab"]
    assert second.parts.alerts_asked == [at(7, 50).timestamp()]
    assert used.facts == first.parts.lab.facts + ["Backup failed on the server."]
    assert used.needs_look is True and used.quoted is True
    kept = second.article.today()
    assert kept["lab"]["facts"] == used.facts and kept["lab_at"] == at(14, 0).timestamp()
    # No alerts since: the prepared lab as it was.
    third = Made(tmp_path / "third", needs_look=False)
    third.at(at(7, 50))
    third.talk(at(9, 0))
    assert third.parts.calls[-1]["reuse_lab"] == third.parts.lab
    assert third.parts.calls[-1]["reuse_lab"].needs_look is False


def test_yesterdays_prepared_lab_is_never_used(tmp_path):
    made = Made(tmp_path)
    made.at(at(7, 50, WEDNESDAY - timedelta(days=1)))
    made.clock.now = at(7, 0)
    assert made.article.store.prepared["day"] == "2026-07-14"
    made.talk(at(8, 30))
    assert made.parts.calls[-1]["reuse_lab"] is None and made.parts.alerts_asked == []
    assert len(made.writer.calls) == 1


def test_first_talk_with_no_prepared_lab_gathers_it_live(tmp_path):
    made = Made(tmp_path)
    made.talk(at(19, 0))
    assert len(made.writer.calls) == 1 and made.parts.calls[0]["reuse_lab"] is None
    assert made.parts.alerts_asked == []
    assert made.send.calls == [notified()]


def test_a_failed_prepared_lab_is_used_as_it_is_with_the_later_alerts(tmp_path):
    made = Made(tmp_path)
    made.parts.lab = Part("lab", ["Disk full."], failed="The lab couldn't be had.", quoted=True, needs_look=True)
    made.parts.alerts = ["Backup late."]
    made.at(at(7, 50))
    made.talk(at(8, 30))
    # Not asked again live: one helper job, and the article follows his reply in seconds.
    assert len(made.parts.lab_calls()) == 1
    used = made.parts.calls[-1]["reuse_lab"]
    assert used.failed == "The lab couldn't be had." and used.facts == ["Disk full.", "Backup late."]
    assert made.article.today()["lab"]["failed"] == "The lab couldn't be had."


def test_look_starts_no_lab_job_while_a_write_gathers_it_live(tmp_path):
    gate = threading.Event()
    made = Made(tmp_path, writer=FakeWriter(gate=gate))
    made.clock.now = at(8, 30)
    made.article.first_talk("pi")
    made.article.look()
    assert made.article._preparer is None and made.parts.lab_calls() == []
    gate.set()
    settle(made.article)


def test_a_written_article_he_asked_for_early_is_notified_at_his_first_talk(tmp_path):
    made = Made(tmp_path)
    made.clock.now = at(7, 0)
    made.article.ask("pi", "say")
    settle(made.article)
    assert made.send.calls == []
    made.article.store.spoken_on = None
    assert made.talk(at(8, 6)) is True
    assert made.send.calls == [notified()]
    made.talk(at(8, 7))
    assert len(made.send.calls) == 1


def test_it_is_marked_spoken_before_the_notification_is_sent(tmp_path):
    made = Made(tmp_path)
    seen = []
    real = made.send

    def send(*args):
        seen.append((made.article.store.spoken_on, made.article._before_take))
        return real(*args)
    made.article._send = send
    made.talk(at(8, 30))
    assert seen[0][0] == "2026-07-15"


def test_a_send_asked_for_while_writing_is_the_only_notification(tmp_path):
    gate = threading.Event()
    made = Made(tmp_path, writer=FakeWriter(gate=gate))
    made.clock.now = at(8, 30)
    made.article.first_talk("pi")
    assert made.article.ask("pi", "send") == ON_ITS_WAY
    gate.set()
    settle(made.article)
    assert len(made.send.calls) == 1 and made.announce.calls == []


def test_a_fallback_for_an_ask_isnt_a_second_notification_after_the_first_talks(tmp_path):
    gate = threading.Event()
    made = Made(tmp_path, writer=FakeWriter(gate=gate), announce=False)
    made.clock.now = at(8, 30)
    made.article.first_talk("pi")
    assert made.article.ask("pc", "say") == ON_ITS_WAY
    gate.set()
    settle(made.article)
    assert made.announce.calls == [("pc", f"Spoken 1. {TELL_ME_MORE}")] and len(made.send.calls) == 1


def test_a_read_me_my_article_meanwhile_isnt_undone_by_giving_the_offer_back(tmp_path):
    made = Made(tmp_path)
    assert made.talk(at(8, 30)) is True
    # Said at another satellite as it was asked for there, so it was heard after all.
    assert made.article.ask("pc", "say") == f"Spoken 1. {TELL_ME_MORE}"
    made.article.give_back_spoken()
    assert made.article.store.spoken_on == "2026-07-15"
    assert made.talk(at(8, 40)) is False


def test_the_offer_given_back_during_his_own_write_is_made_after_his_next_reply(tmp_path):
    gate = threading.Event()
    made = Made(tmp_path, writer=FakeWriter(gate=gate))
    made.clock.now = at(8, 30)
    # No follow-up left to hear it: only the write starts.
    assert made.article.first_talk("pi", ask=False) is False
    assert made.article.first_talk("pi", ask=True) is True
    # Woken over it before it was heard: given back, and asked again with the write still going.
    made.article.give_back_spoken()
    assert made.article.first_talk("pi") is True
    # Another satellite, once asked, isn't asked a second time.
    assert made.article.first_talk("pc") is False
    gate.set()
    settle(made.article)
    assert made.announce.calls == [] and len(made.writer.calls) == 1


def test_a_yes_before_it_is_written_then_a_failed_announce_gives_the_day_back(tmp_path):
    gate = threading.Event()
    made = Made(tmp_path, writer=FakeWriter(gate=gate), announce=False)
    made.clock.now = at(8, 30)
    assert made.article.first_talk("pi") is True
    assert made.article.ask("pi", "say") == ON_ITS_WAY
    # Not marked meanwhile, so a restart before it's written asks again.
    assert made.article.store.spoken_on is None
    gate.set()
    settle(made.article)
    assert made.announce.calls == [("pi", f"Spoken 1. {TELL_ME_MORE}")]
    assert made.send.calls == [notified()] and made.article.store.spoken_on is None
    assert made.talk(at(8, 40)) is True


def test_ask_again_after_todays_question_brings_no_second_question(tmp_path):
    gate = threading.Event()
    made = Made(tmp_path)
    assert made.talk(at(8, 30)) is True
    # "Update my article" after the question: written again, with no question while it is.
    made.writer.gate = gate
    assert made.article.ask("pi", "again") == AGAIN
    assert made.article.first_talk("pi") is False
    gate.set()
    settle(made.article)
    assert made.article.first_talk("pi") is False


def test_a_reply_during_the_notification_post_isnt_asked_again(tmp_path):
    gate = threading.Event()
    made = Made(tmp_path, writer=FakeWriter(gate=gate))
    made.clock.now = at(8, 30)
    seen = []
    real = made.send

    def send(*args):
        seen.append(made.article.first_talk("pc"))
        return real(*args)
    made.article._send = send
    assert made.article.first_talk("pi") is True
    # Asked for by voice at another satellite while his own write runs: said where he asked.
    assert made.article.ask("pc", "say") == ON_ITS_WAY
    gate.set()
    settle(made.article)
    assert seen and set(seen) == {False}
    assert made.article.store.spoken_on == "2026-07-15"


def test_a_failed_say_goes_to_the_phone_when_it_cannot_be_offered_again(tmp_path):
    made = Made(tmp_path, chosen=settings(spoken=False), announce=False)
    made.clock.now = at(8, 30)
    made.article.store.sent_on = "2026-07-15"
    made.article.ask("pi", "say")
    settle(made.article)
    # The notification had gone, yet it goes again to the phone: nothing could offer it later.
    assert len(made.send.calls) == 1


def test_a_yes_before_it_is_written_is_heard_and_marked_when_said(tmp_path):
    gate = threading.Event()
    made = Made(tmp_path, writer=FakeWriter(gate=gate))
    made.clock.now = at(8, 30)
    made.article.first_talk("pi")
    made.article.ask("pi", "say")
    gate.set()
    settle(made.article)
    assert made.article.store.spoken_on == "2026-07-15" and made.talk(at(8, 40)) is False


def test_asked_for_before_his_first_talk_there_is_no_offer_that_day(tmp_path):
    made = Made(tmp_path)
    made.clock.now = at(8, 30)
    # Asked for while it is still to be written: written and said at that satellite.
    assert made.article.ask("pc", "say") == GIVE_ME_A_MINUTE
    assert made.article.first_talk("pi") is False
    settle(made.article)
    assert made.talk(at(8, 40)) is False
    assert made.announce.calls == [("pc", f"Spoken 1. {TELL_ME_MORE}")]


def test_two_first_talks_at_once_append_one_write(tmp_path):
    gate = threading.Event()
    made = Made(tmp_path, writer=FakeWriter(gate=gate))
    made.clock.now = at(8, 30)
    made.article.first_talk("pi")
    made.article.first_talk("pc")
    assert made.article._then == [("first", None)]
    gate.set()
    settle(made.article)


def test_first_talk_at_the_weekend_waits_for_ten(tmp_path):
    saturday = date(2026, 7, 18)
    made = Made(tmp_path)
    assert made.talk(at(9, 30, saturday)) is False and made.writer.calls == []
    assert made.talk(at(10, 5, saturday)) is True
    assert len(made.writer.calls) == 1 and made.announce.calls == []
    assert made.send.calls[0][1] == "Your article for Saturday is ready. Something in the lab needs a look."


def test_first_talk_failed_write_isnt_tried_again_each_reply(tmp_path):
    made = Made(tmp_path)
    good = made.parts.gather

    def broken(*args, **kwargs):
        raise RuntimeError("no")
    made.parts.gather = broken
    assert made.talk(at(8, 30)) is True
    assert made.article.store.for_day(WEDNESDAY) is None
    made.parts.gather = good
    assert made.talk(at(8, 40)) is False
    assert made.article.store.for_day(WEDNESDAY) is None
    # Asking still writes it.
    assert made.article.ask("pi", "say") == GIVE_ME_A_MINUTE
    settle(made.article)
    assert made.article.today() is not None


def test_first_talk_with_the_switch_off_does_nothing_but_asking_works(tmp_path):
    made = Made(tmp_path, chosen=settings(enabled=False))
    assert made.talk(at(8, 30)) is False
    assert made.writer.calls == [] and made.send.calls == []
    assert made.article.ask("pi", "say") == GIVE_ME_A_MINUTE
    settle(made.article)
    assert len(made.writer.calls) == 1
    assert made.announce.calls == [("pi", f"Spoken 1. {TELL_ME_MORE}")]


def test_restart_after_first_talk_offers_and_sends_nothing_again(tmp_path):
    first = Made(tmp_path)
    first.talk(at(8, 30))
    second = Made(tmp_path)
    second.at(at(8, 35))
    assert second.talk(at(8, 36)) is False
    assert second.writer.calls == [] and second.send.calls == [] and second.announce.calls == []


def test_off_writes_nothing(tmp_path):
    made = Made(tmp_path, chosen=settings(enabled=False))
    for when in (at(7, 50), at(8, 0), at(11, 0)):
        made.at(when)
        made.article.first_talk("pi")
    assert made.writer.calls == [] and made.send.calls == [] and made.parts.calls == []
    assert made.article.ask("pi", "say") == GIVE_ME_A_MINUTE
    settle(made.article)
    assert len(made.writer.calls) == 1
    assert made.announce.calls == [("pi", f"Spoken 1. {TELL_ME_MORE}")]
    assert made.article.take_offer() is False
    made.at(at(11, 1))
    assert made.send.calls == []


def test_falls_back_to_plain(tmp_path):
    made = Made(tmp_path, writer=FakeWriter(answer=False))
    made.talk(at(11, 0))
    kept = made.article.today()
    assert kept["plain"] is True
    assert [section["key"] for section in kept["sections"]] == ["lab", "weather", "news"]
    assert made.send.calls == [notified()]


def test_notification_has_no_lab_detail(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    made = Made(tmp_path)
    made.talk(at(11, 0))
    kept = made.article.today()
    assert HOST in json.dumps(kept["lab"])
    assert made.article.notification(kept) == (
        TITLE, "Your article for Wednesday is ready. Something in the lab needs a look.")
    assert made.send.calls == [notified()]
    assert HOST not in json.dumps(made.send.calls)
    # Nothing it holds is logged: not a fact, nor the article's words.
    for words in (HOST, "Sunny", "Headline", "Spoken", "Said for"):
        assert words not in caplog.text
    quiet = Made(tmp_path / "quiet", needs_look=False)
    quiet.talk(at(11, 0))
    assert quiet.article.notification(quiet.article.today()) == (TITLE, "Your article for Wednesday is ready.")


def test_keeps_fourteen_days(tmp_path):
    path = str(tmp_path / "articles.json")
    store = ArticleStore(path, today=lambda: date(2026, 7, 16))
    first = date(2026, 7, 1)
    days = [(first + timedelta(days=n)).isoformat() for n in range(16)]
    for day in days:
        store.keep({"day": day, "written_at": 1.0, "version": "0.9.21", "spoken": f"For {day}.", "sections": [],
                    "plain": True, "lab": None})
    # Written again: the day's is replaced, not kept twice.
    store.keep({"day": days[-1], "written_at": 2.0, "version": "0.9.21", "spoken": "Again.", "sections": [],
                "plain": True, "lab": None})
    newest_first = list(reversed(days))[:KEEP_DAYS]
    assert [kept["day"] for kept in store.all()] == newest_first
    assert store.latest()["spoken"] == "Again."
    assert store.for_day(first) is None
    assert store.for_day(date(2026, 7, 3))["spoken"] == "For 2026-07-03."
    assert [kept["day"] for kept in ArticleStore(path, today=lambda: date(2026, 7, 16)).all()] == newest_first


def test_take_offer_only_once_across_threads(tmp_path):
    made = Made(tmp_path)
    write(made, at(8, 0))
    together = threading.Barrier(2)
    taken = []

    def take():
        together.wait(5)
        taken.append(made.article.take_offer())

    threads = [threading.Thread(target=take) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    assert sorted(taken) == [False, True]
    assert made.article.take_offer() is False
    assert ArticleStore(made.path, today=lambda: WEDNESDAY).spoken_on == "2026-07-15"


def test_take_offer_needs_its_switch(tmp_path):
    made = Made(tmp_path, chosen=settings(spoken=False))
    write(made, at(8, 0))
    assert made.article.take_offer() is False
    made.chosen["spoken"] = True
    assert made.article.take_offer() is True


def test_offer_waits_for_the_set_time(tmp_path):
    made = Made(tmp_path)
    write(made, at(7, 50))
    made.clock.now = at(7, 55)
    assert made.article.take_offer() is False
    made.clock.now = at(8, 1)
    assert made.article.take_offer() is True


def test_offer_given_back_waits_for_the_next_reply(tmp_path):
    # Marked to ask after a reply, then not heard - he woke Nova again first - so it's given back.
    made = Made(tmp_path)
    write(made, at(8, 0))
    # Nothing taken, nothing to give back.
    made.article.give_back_spoken()
    assert made.article.store.spoken_on is None
    made.article.store.spoken_on = "2026-07-14"
    assert made.article.take_offer() is True
    made.article.give_back_spoken()
    made.article.give_back_spoken()
    # Saved as it was before the take, so a restart doesn't lose it either.
    assert ArticleStore(made.path, today=lambda: WEDNESDAY).spoken_on == "2026-07-14"
    assert made.article.take_offer() is True
    assert made.article.take_offer() is False


def test_offer_asked_for_meanwhile_isnt_given_back(tmp_path):
    made = Made(tmp_path)
    write(made, at(8, 0))
    assert made.article.take_offer() is True
    # Said at another satellite as it was asked for there, so it was heard after all.
    assert made.article.ask("pc", "say") == f"Spoken 1. {TELL_ME_MORE}"
    made.article.give_back_spoken()
    assert made.article.take_offer() is False


def test_on_demand_before_time_then_nothing_at_the_set_time(tmp_path):
    made = Made(tmp_path)
    # Within STALE_AFTER of 08:00, so the ask then is said as it was written.
    made.clock.now = at(7, 40)
    assert made.article.ask("pi", "say") == GIVE_ME_A_MINUTE
    settle(made.article)
    assert made.announce.calls == [("pi", f"Spoken 1. {TELL_ME_MORE}")]
    made.at(at(7, 50))
    assert len(made.writer.calls) == 1 and made.parts.lab_calls() == []
    made.at(at(8, 0))
    assert made.send.calls == []
    assert made.article.take_offer() is False
    # Asked again once written: said straight away, and still not added after his next reply.
    assert made.article.ask("pc", "say") == f"Spoken 1. {TELL_ME_MORE}"
    assert len(made.writer.calls) == 1 and len(made.announce.calls) == 1


def test_ask_announce_fails_goes_to_phone(tmp_path):
    made = Made(tmp_path, announce=False)
    made.clock.now = at(7, 0)
    assert made.article.ask("pi", "say") == GIVE_ME_A_MINUTE
    settle(made.article)
    title, message = made.article.notification(made.article.today())
    assert made.send.calls == [(PHONE, message, title, f"{LINK}/article")]
    made.at(at(8, 0))
    assert len(made.send.calls) == 1


def test_second_ask_while_writing_is_on_its_way(tmp_path):
    gate = threading.Event()
    made = Made(tmp_path, writer=FakeWriter(gate=gate))
    made.clock.now = at(7, 0)
    assert made.article.ask("pi", "say") == GIVE_ME_A_MINUTE
    assert made.article.ask("pc", "again") == ON_ITS_WAY
    assert made.article.ask("pi", "say") == ON_ITS_WAY
    gate.set()
    settle(made.article)
    assert len(made.writer.calls) == 1
    assert made.announce.calls == [("pi", f"Spoken 1. {TELL_ME_MORE}"), ("pc", f"Spoken 1. {TELL_ME_MORE}")]


def test_ask_send(tmp_path):
    made = Made(tmp_path)
    made.clock.now = at(7, 0)
    assert made.article.ask("pi", "send") == SENDING_SOON
    settle(made.article)
    assert len(made.writer.calls) == 1 and made.send.calls == [notified()]
    assert made.announce.calls == []
    # Sent when he asked, so the set time sends no second.
    made.at(at(8, 0))
    assert len(made.send.calls) == 1
    assert made.article.ask("pi", "send") == SENT
    assert len(made.send.calls) == 2 and len(made.writer.calls) == 1
    no_phone = Made(tmp_path / "no-phone", phone="")
    assert no_phone.article.ask("pi", "send") == NO_PHONE
    settle(no_phone.article)
    assert no_phone.writer.calls == [] and no_phone.send.calls == []


def test_failed_send_says_so_and_is_not_tried_again(tmp_path, caplog):
    made = Made(tmp_path, sends=False)
    write(made, at(8, 0))
    assert made.send.calls == [notified()]
    assert "couldn't be sent" in caplog.text and "Wednesday is ready" not in caplog.text
    made.at(at(8, 1))
    made.article.first_talk("pi")
    settle(made.article)
    assert len(made.send.calls) == 1
    assert ArticleStore(made.path, today=lambda: WEDNESDAY).sent_on == "2026-07-15"
    assert made.article.ask("pi", "send") == NOT_SENT
    assert made.article.send_to_phone() == NOT_SENT


def test_ask_again_reuses_lab_under_an_hour(tmp_path):
    made = Made(tmp_path)
    yesterday = at(8, 0, WEDNESDAY - timedelta(days=1))
    made.article.store.keep({"day": "2026-07-14", "written_at": yesterday.timestamp(), "version": "0.9.20",
                             "spoken": "Yesterday.", "sections": [], "plain": True, "lab": None})
    write(made, at(7, 50))
    assert made.parts.calls[0]["reuse_lab"] is None
    made.clock.now = at(8, 40)
    assert made.article.ask("pi", "again") == AGAIN
    settle(made.article)
    assert len(made.writer.calls) == 2
    assert made.parts.calls[1]["reuse_lab"] == made.parts.lab
    # Written again from the same point as the first, not from this morning's.
    assert [call["since"] for call in made.parts.calls] == [yesterday.timestamp()] * 2
    assert [call["last_version"] for call in made.parts.calls] == ["0.9.20"] * 2
    assert made.announce.calls == [("pi", f"Spoken 2. {TELL_ME_MORE}")]
    assert [kept["day"] for kept in made.article.store.all()] == ["2026-07-15", "2026-07-14"]
    assert made.article.today()["spoken"] == "Spoken 2."
    assert made.article.today()["lab_at"] == at(7, 50).timestamp()
    # The lab was gathered at 07:50, so at 09:30 it's over an hour old, though the last write was at 08:40.
    made.clock.now = at(9, 30)
    made.article.ask("pi", "again")
    settle(made.article)
    assert made.parts.calls[2]["reuse_lab"] is None
    # Gathered afresh at 09:30, it's good again for the next hour.
    made.clock.now = at(10, 0)
    made.article.ask("pi", "again")
    settle(made.article)
    assert made.parts.calls[3]["reuse_lab"] == made.parts.lab


def test_rest_reads_every_said(tmp_path):
    made = Made(tmp_path)
    write(made, at(7, 50))
    sections = made.article.today()["sections"]
    assert made.article.rest() == " ".join(section["said"] for section in sections)
    assert made.article.rest() == "Said for lab. Said for weather. Said for news."


def test_rest_is_todays_only(tmp_path):
    made = Made(tmp_path)
    write(made, at(7, 50, day=WEDNESDAY - timedelta(days=1)))
    assert made.article.today() is not None
    made.clock.now = at(7, 0)
    assert made.article.today() is None and made.article.store.latest() is not None
    assert made.article.rest() == ""


def test_a_stop_while_gathering_keeps_nothing_and_the_next_talk_writes_afresh(tmp_path):
    made = Made(tmp_path, now=at(8, 30))
    real = made.parts.gather

    def gather_then_stop(*args, **kwargs):
        parts = real(*args, **kwargs)
        made.article.stop()
        return parts
    made.parts.gather = gather_then_stop
    made.article.first_talk("pi")
    settle(made.article)
    assert made.article.store.for_day(WEDNESDAY) is None
    # Started again, his next talk writes it afresh: a stop isn't a failed write.
    made.parts.gather = real
    made.article.start()
    try:
        made.article.first_talk("pi")
        for _ in range(100):
            if made.article.store.for_day(WEDNESDAY) is not None:
                break
            time.sleep(0.05)
    finally:
        made.article.stop()
    settle(made.article)
    assert made.article.store.for_day(WEDNESDAY) is not None


def test_a_stop_while_preparing_keeps_no_lab(tmp_path):
    made = Made(tmp_path, now=at(7, 50))
    real = made.parts.gather

    def gather_then_stop(*args, **kwargs):
        parts = real(*args, **kwargs)
        made.article.stop()
        return parts
    made.parts.gather = gather_then_stop
    made.article.look()
    settle(made.article)
    assert made.article.store.prepared is None


def test_start_looks_and_stop_ends(tmp_path):
    made = Made(tmp_path, now=at(7, 50))
    made.article.start()
    try:
        for _ in range(50):
            if made.parts.calls:
                break
            time.sleep(0.05)
        assert len(made.parts.lab_calls()) == 1
    finally:
        made.article.stop()
    settle(made.article)
    assert made.article._thread is None


def test_old_articles_dropped_on_loading(tmp_path):
    path = tmp_path / "articles.json"
    kept = [{"day": day, "written_at": 1.0, "version": "0.9.21", "spoken": f"For {day}.", "sections": [],
             "plain": True, "lab": None} for day in ("2026-07-14", "2026-06-25")]
    path.write_text(json.dumps({"articles": kept, "spoken_on": None, "sent_on": None}))
    store = ArticleStore(str(path), today=lambda: WEDNESDAY)
    assert [article["day"] for article in store.all()] == ["2026-07-14"]
    # Gone from the file too, with nothing else written to it.
    assert [article["day"] for article in json.loads(path.read_text())["articles"]] == ["2026-07-14"]


def test_unreadable_file_kept_aside(tmp_path):
    path = tmp_path / "articles.json"
    path.write_text("{ not json")
    store = ArticleStore(str(path))
    assert store.all() == [] and store.spoken_on is None and store.sent_on is None
    assert [kept.name.startswith("articles.json.unreadable-") for kept in tmp_path.iterdir()] == [True]


def test_file_is_nova_only(tmp_path):
    made = Made(tmp_path)
    write(made, at(8, 0))
    assert (tmp_path / "articles.json").stat().st_mode & 0o077 == 0
    assert article.ARTICLE_FILE.endswith("articles.json")


# Read later in the day

def test_read_within_half_an_hour_of_writing_is_said_at_once(tmp_path):
    made = Made(tmp_path)
    write(made, at(8, 0))
    made.clock.now = at(8, 30)
    assert made.article.ask("pi", "say") == f"Spoken 1. {TELL_ME_MORE}"
    assert len(made.writer.calls) == 1


def test_read_later_is_written_again_first_with_todays_lab_and_said_when_ready(tmp_path):
    # Written at 12:00 and heard at 15:07 on 26 Dec, it gave a 12:30 kick-off long after full time.
    made = Made(tmp_path)
    assert made.talk(at(12, 0)) is True
    assert len(made.send.calls) == 1
    made.clock.now = at(15, 7)
    assert made.article.ask("pi", "say") == article.UP_TO_DATE == "I'll bring it up to date, give me a minute."
    settle(made.article)
    assert len(made.writer.calls) == 2
    # The morning's lab, hours old, with no second helper job; the rest gathered afresh.
    assert made.parts.calls[1]["reuse_lab"] == made.parts.lab
    assert made.parts.calls[1]["keys"] == list(PART_ORDER)
    assert made.announce.calls == [("pi", f"Spoken 2. {TELL_ME_MORE}")]
    assert made.article.today()["spoken"] == "Spoken 2."
    # Kept as gathered, so asking for it to be written again still looks at the lab afresh after the hour.
    assert made.article.today()["lab_at"] == at(12, 0).timestamp()
    assert made.article.store.spoken_on == "2026-07-15"
    # The notification went at his first talk, and isn't sent again.
    assert len(made.send.calls) == 1
    # Just written, it's said at once.
    made.clock.now = at(15, 10)
    assert made.article.ask("pi", "say") == f"Spoken 2. {TELL_ME_MORE}"


def test_alerts_since_the_lab_was_gathered_are_added_once_however_often_it_is_written_again(tmp_path):
    made = Made(tmp_path)
    write(made, at(12, 0))
    made.parts.alerts = ["New alert: a disk filled up."]
    for when in (at(13, 0), at(14, 0)):
        made.clock.now = when
        made.article.ask("pi", "say")
        settle(made.article)
    assert made.parts.alerts_asked == [at(12, 0).timestamp()] * 2
    assert made.parts.calls[2]["reuse_lab"].facts == made.parts.lab.facts + ["New alert: a disk filled up."]


def test_a_later_read_whose_write_fails_says_the_one_written_before(tmp_path):
    made = Made(tmp_path)
    write(made, at(12, 0))
    made.parts.gather = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("down"))
    made.clock.now = at(15, 7)
    assert made.article.ask("pi", "say") == article.UP_TO_DATE
    settle(made.article)
    assert made.announce.calls == [("pi", f"{article.NOT_UP_TO_DATE} Spoken 1. {TELL_ME_MORE}")]
    assert article.NOT_UP_TO_DATE == "I couldn't bring it up to date, so here's the earlier one."
    assert made.article.store.spoken_on == "2026-07-15"


def test_tell_me_more_doesnt_read_again_what_the_spoken_version_said_word_for_word(tmp_path):
    made = Made(tmp_path)
    made.clock.now = at(9, 0)
    made.article.store.keep({
        "day": "2026-07-15", "written_at": at(9, 0).timestamp(), "version": "0.9.33", "plain": False, "lab": None,
        "spoken": "It's sunny. Liverpool play at 17:30.",
        "sections": [{"key": "weather", "title": TITLES["weather"], "text": "Sunny.", "said": "Sunny all day."},
                     {"key": "football", "title": TITLES["football"], "text": "Liverpool.",
                      "said": "Liverpool play at 17:30."}]})
    assert made.article.rest() == "Sunny all day."


def test_a_later_read_while_one_is_being_written_is_on_its_way(tmp_path):
    gate = threading.Event()
    made = Made(tmp_path, writer=FakeWriter(gate=gate))
    gate.set()
    write(made, at(12, 0))
    gate.clear()
    made.clock.now = at(15, 7)
    assert made.article.ask("pi", "say") == article.UP_TO_DATE
    assert made.article.ask("pc", "say") == ON_ITS_WAY
    gate.set()
    settle(made.article)
    assert sorted(made.announce.calls) == [("pc", f"Spoken 2. {TELL_ME_MORE}"), ("pi", f"Spoken 2. {TELL_ME_MORE}")]
