"""
Text-to-Speech Test
Checks how Piper is kept loaded and its audio streamed, using a small stand-in
script in place of Piper, which reads a line and writes a burst of raw samples per
word, just as Piper writes a sentence at a time. Needs numpy installed (as it is on
the Pi), and is skipped anywhere it isn't.
"""

import json
import sys
import time

import pytest

np = pytest.importorskip("numpy")

from voice_assistant import text_to_speech
from voice_assistant.text_to_speech import TextToSpeech

FAKE_PIPER = f"""#!{sys.executable}
import os, sys, time
with open(os.environ["FAKE_PIPER_LOG"], "a") as log:
    log.write("started " + " ".join(sys.argv[1:]) + "\\n")
text = sys.stdin.readline().strip()
if text == "fail":
    sys.stderr.write("voice file is broken")
    sys.exit(1)
for word in text.split():
    sys.stdout.buffer.write(int(16384).to_bytes(2, "little", signed=True) * 100)
    sys.stdout.buffer.flush()
    time.sleep(0.2 if text.startswith("slow") else 0)
"""


@pytest.fixture
def make_tts(tmp_path, monkeypatch, make_config):
    """Makes TextToSpeech with a stand-in Piper, which logs each start with its arguments."""
    piper = tmp_path / "models" / "piper" / "piper"
    piper.parent.mkdir(parents=True)
    piper.write_text(FAKE_PIPER)
    piper.chmod(0o755)
    voice = tmp_path / "models" / "en_US-hfc_female-medium.onnx"
    voice.write_text("")
    (tmp_path / "models" / "en_US-hfc_female-medium.onnx.json").write_text(json.dumps({"audio": {"sample_rate": 16000}}))
    log = tmp_path / "piper.log"
    monkeypatch.setenv("FAKE_PIPER_LOG", str(log))
    monkeypatch.setattr(text_to_speech.paths, "MODELS_DIR", str(tmp_path / "models"))

    made = []

    def make(**sections):
        made.append(TextToSpeech(make_config(**sections)))
        made[-1].started = lambda: log.read_text().count("started")
        # The --length_scale each Piper was started with, in the order they started.
        made[-1].scales = lambda: [line.split("--length_scale ")[1].split()[0]
                                   for line in log.read_text().splitlines()]
        return made[-1]

    yield make
    for tts in made:
        tts.close()


@pytest.fixture
def tts(make_tts):
    return make_tts()


def test_the_audio_comes_back_a_piece_at_a_time_at_the_voices_rate(tts):
    pieces = list(tts.stream("one two three"))
    assert tts.sample_rate == 16000
    assert sum(len(piece) for piece in pieces) == 300
    assert np.allclose(np.concatenate(pieces), 0.5)


def test_the_next_piper_is_already_loaded_and_waiting(tts):
    # Piper used to be started afresh for every reply, loading its voice each time.
    list(tts.stream("hello"))
    time.sleep(0.3)
    assert tts._waiting is not None and tts._waiting.poll() is None
    waiting = tts._waiting

    list(tts.stream("hello there"))
    assert tts._waiting is not waiting


def test_the_first_audio_is_timed_before_the_rest_is_ready(tts):
    started = []
    pieces = tts.stream("slow one two three", on_start=lambda: started.append(time.monotonic()))
    began = time.monotonic()
    next(pieces)
    assert started and started[0] - began < 0.2
    list(pieces)


def test_stopping_part_way_stops_piper(tts):
    # The reply is silenced part way when the user says the wake word over an announcement.
    taken = []
    take = tts._take_piper
    tts._take_piper = lambda speed: taken.append(take(speed)) or taken[-1]

    pieces = tts.stream("slow one two three four five six")
    next(pieces)
    pieces.close()
    assert taken[0].poll() is not None


def test_two_sessions_can_speak_at_once(tts):
    # The brain's one Piper is every satellite's, so two of them can be saying
    # something at the same moment - each with a Piper process of its own.
    import threading

    begun = threading.Barrier(2, timeout=5)
    heard = {}

    def speak(satellite, text):
        pieces = tts.stream(text, remember=False)
        first = next(pieces)
        # Neither finishes before both have begun.
        begun.wait()
        heard[satellite] = len(first) + sum(len(piece) for piece in pieces)

    speakers = [threading.Thread(target=speak, args=("bedroom", "slow one two")),
                threading.Thread(target=speak, args=("kitchen", "slow one two three four"))]
    for speaker in speakers:
        speaker.start()
    for speaker in speakers:
        speaker.join(5)
    assert heard == {"bedroom": 300, "kitchen": 500}


def test_something_said_again_soon_is_in_the_log_as_well(tts, caplog):
    with caplog.at_level("INFO"):
        for _ in range(2):
            list(tts.stream("Your timer is done"))
    assert "Synthesising: 'Your timer is done" in caplog.text and "Saying again: 'Your timer is done" in caplog.text


def test_something_said_again_soon_comes_from_memory(tts):
    # A timer says the same thing every round until it's dismissed.
    list(tts.stream("Your timer is done"))
    time.sleep(0.3)
    before = tts.started()
    assert sum(len(piece) for piece in tts.stream("Your timer is done")) == 400
    time.sleep(0.3)
    assert tts.started() == before


def wait_for(condition, seconds=5):
    for _ in range(int(seconds / 0.005)):
        if condition():
            return True
        time.sleep(0.005)
    return False


def test_piper_speaks_at_the_chosen_speed(make_tts):
    # Piper's flag is how long each sound lasts, so a quarter faster is 0.8 of the length.
    # Started twice: the warm-up, then the one left waiting.
    tts = make_tts(voice={"speed": 1.25})
    assert wait_for(lambda: len(tts.scales()) == 2)
    assert tts.speed == 1.25 and tts.scales() == ["0.8", "0.8"]


def test_a_new_speed_starts_the_next_piper_at_once(tts):
    # So the next reply after a change on the page finds one loaded, rather than
    # loading its voice then or being said at the old speed.
    list(tts.stream("Your timer is done"))
    assert wait_for(lambda: len(tts.scales()) == 3)
    waiting = tts._waiting
    assert tts._recent and tts.scales()[-1] == "1.0"

    tts.set_speed(1.25)
    assert waiting.poll() is not None
    assert tts._waiting is not waiting and tts._waiting.poll() is None
    assert wait_for(lambda: len(tts.scales()) == 4)
    assert tts.scales()[-1] == "0.8" and not tts._recent

    # The next reply takes it, starting nothing but the one to wait after it - and
    # nothing at the old speed.
    next_one = tts._waiting
    assert sum(len(piece) for piece in tts.stream("one two")) == 200
    assert next_one.poll() is not None
    assert wait_for(lambda: len(tts.scales()) == 5)
    time.sleep(0.1)
    assert tts.scales()[3:] == ["0.8", "0.8"]


def test_a_reply_under_way_at_the_old_speed_isnt_kept(tts):
    # Kept, it would be said again at the old speed the next time a timer rang.
    pieces = tts.stream("slow one two three")
    next(pieces)
    tts.set_speed(1.25)
    list(pieces)
    assert not tts._recent


def test_hear_it_speaks_at_the_sliders_speed_without_changing_nova(tts):
    # The page's "Hear it" plays the slider's speed before it's saved.
    assert wait_for(lambda: tts._waiting is not None and len(tts.scales()) == 2)
    waiting = tts._waiting
    assert sum(len(piece) for piece in tts.stream("one two", speed=0.75)) == 200
    assert tts.scales()[-1] == "1.3333"
    assert tts.speed == 1.0 and tts._waiting is waiting and not tts._recent


def test_hear_it_at_novas_own_speed_still_leaves_her_piper_and_what_shes_kept(tts):
    # It mustn't take the Piper loaded for the next reply, nor push a timer's phrase
    # out of the ones kept.
    for number in range(text_to_speech.RECENT_PHRASES):
        list(tts.stream(f"Timer {number} is done"))
    assert wait_for(lambda: tts._waiting is not None and tts._waiting.poll() is None)
    waiting, kept = tts._waiting, list(tts._recent)

    assert sum(len(piece) for piece in tts.stream("one two", speed=1.0)) == 200
    assert tts._waiting is waiting and waiting.poll() is None
    assert list(tts._recent) == kept


def test_a_piper_which_died_waiting_has_its_pipes_closed(tts):
    # Not left for the garbage collector to close, whenever that is.
    assert wait_for(lambda: tts._waiting is not None)
    died = tts._waiting
    died.kill()
    died.wait()
    list(tts.stream("one two"))
    assert died.stdin.closed and died.stdout.closed and died.stderr.closed

    assert wait_for(lambda: tts._waiting is not None)
    died = tts._waiting
    died.kill()
    died.wait()
    tts._prepare_next()
    assert died.stdout.closed and tts._waiting is not died


def test_nothing_is_left_waiting_once_closed(tts):
    # A save racing Nova stopping would otherwise start a Piper nobody stops.
    assert wait_for(lambda: tts._waiting is not None)
    tts.close()
    before = tts.started()
    tts.set_speed(1.25)
    list(tts.stream("one two"))
    time.sleep(0.2)
    assert tts._waiting is None and tts.started() == before + 1



def test_a_failed_synthesis_says_nothing_and_doesnt_raise(tts, caplog):
    assert list(tts.stream("fail")) == []
    assert "voice file is broken" in caplog.text


def test_nothing_to_say_says_nothing(tts):
    assert list(tts.stream("  \n ")) == []


def test_a_wav_can_still_be_written_for_trying_the_voice(tts, tmp_path):
    import wave
    path = str(tmp_path / "out.wav")
    assert tts.synthesise("one two", path) == path
    with wave.open(path) as file:
        assert file.getframerate() == 16000 and file.getnframes() == 200


@pytest.mark.parametrize("written, said", [
    # Piper read these digit by digit: "two zero zero P M", "seven zero five".
    ("from 2:00 PM until 10:00 PM", "from 2 PM until 10 PM"),
    ("Your 7:00am alarm.", "Your 7am alarm."),
    ("It's 7:05 AM.", "It's 7 oh 5 AM."),
    ("the 6:00 one", "the 6 o'clock one"),
    # Which it reads properly, so are left alone.
    ("from 3:30 PM until 11:30 PM", "from 3:30 PM until 11:30 PM"),
    ("It's 10:45 PM.", "It's 10:45 PM."),
    # Midnight and noon are said as words, as Nova's own times are.
    ("You're on from 4 PM until 12 AM.", "You're on from 4 PM until midnight."),
    ("Lunch at 12:00 PM today.", "Lunch at noon today."),
    ("It's 12 a.m. now.", "It's midnight now."), ("Until 12 a.m.", "Until midnight."),
    ("It's 12:30 AM.", "It's 12:30 AM."), ("12 amps", "12 amps"),
    # Twelve minutes past is still minutes: "3:12 PM" was said as "3 noon".
    ("It's 3:12 PM.", "It's 3:12 PM."), ("Your alarm is set for 7:12 AM.", "Your alarm is set for 7:12 AM."),
    ("Leave by 10:12 a.m. tomorrow.", "Leave by 10:12 a.m. tomorrow."), ("It was 1.12 pm", "It was 1.12 pm"),
    # A dash between numbers Piper reads as "dash": Claude's "England won 3-2" was "three
    # dash two", though told not to write one. Two numbers are a score or a range, a
    # longer run a formation.
    ("England won 3-2 away to Spain.", "England won 3 to 2 away to Spain."),
    ("a 2–1 win", "a 2 to 1 win"), ("It finished 1 - 1.", "It finished 1 to 1."),
    ("highs of 10-12 degrees", "highs of 10 to 12 degrees"), ("the 2025-26 season", "the 2025 to 26 season"),
    ("They set up 4-2-3-1.", "They set up 4 2 3 1."),
    ("a 1‐0 win", "a 1 to 0 win"), ("a 1‑0 win", "a 1 to 0 win"), ("a 1‒0 win", "a 1 to 0 win"),
    ("from 1.5-2 hours", "from 1.5 to 2 hours"),
    # A dash in the sentence after a score is still a dash, not a third number.
    ("Arsenal won 2-0 – 3 points clear.", "Arsenal won 2 to 0 – 3 points clear."),
    # A phone number's dashes aren't a formation's, and it is said a digit at a time.
    ("It's 0191-498-0123.", "It's zero, one, nine, one; four, nine, eight; zero, one, two, three."),
    # Before the time rules, or "2 o'clock-3 PM" would keep its dash.
    ("Open 2:00-3:00 PM.", "Open 2 o'clock to 3 PM."),
    # Words with a dash are left alone, and a minus sign between numbers is a sum.
    ("COVID-19 and Jay-Z", "COVID-19 and Jay-Z"), ("It's -3 degrees.", "It's -3 degrees."),
    ("10 − 3", "10 − 3"),
])
def test_times_are_written_so_piper_reads_them_properly(written, said):
    from voice_assistant.text_to_speech import speakable
    assert speakable(written) == said


@pytest.mark.parametrize("written, said", [
    # A website's times, and so the helper's: "18:00" was said as "18 o'clock", "20:59" as "twenty fifty-nine".
    ("Slots start at 18:00 to 19:00 and the last is 21:30 to 22:30.",
     "Slots start at 6 PM to 7 PM and the last is 9:30 PM to 10:30 PM."),
    ("That was at 20:59.", "That was at 8:59 PM."), ("That was at 09:15.", "That was at 9:15 AM."),
    ("Open 09:00-17:30", "Open 9 AM to 5:30 PM"), ("18:05 or 08:05", "6 oh 5 PM or 8 oh 5 AM"),
    ("until 00:00, or 00:30", "until midnight, or 12:30 AM"), ("It's 23:59", "It's 11:59 PM"),
    # Which may be either half of the day, so are left as they are.
    ("the 10:30 one", "the 10:30 one"), ("Open 11:00", "Open 11 o'clock"),
    # No time of day, or one which says which half it is.
    ("It took 1:18:30.", "It took 1:18:30."), ("It took 18:30:12.", "It took 18:30:12."), ("25:30", "25:30"),
    ("a 16:9 screen", "a 16:9 screen"), ("07:30 PM", "07:30 PM"),
])
def test_times_on_the_24_hour_clock_are_said_on_the_12_hour_one(written, said):
    from voice_assistant.text_to_speech import speakable
    assert speakable(written) == said


@pytest.mark.parametrize("written, said", [
    # Piper read "£60" as "pound sixty".
    ("It's £60 in total, £6 a player.", "It's 60 pounds in total, 6 pounds a player."),
    ("That's £97, £6.93 a player.", "That's 97 pounds, 6 pounds 93 a player."),
    ("It's £112.", "It's 112 pounds."), ("£1 each, or £1.50", "1 pound each, or 1 pound 50"),
    ("£6.00, £6.5 or £0", "6 pounds, 6 pounds 50 or 0 pounds"),
    # A few pence are named, or "6 pounds 5" could be taken for 6 pounds 50.
    ("£6.05 and £2.01", "6 pounds and 5 pence and 2 pounds and 1 penny"), ("£0.85 or £0.01", "85 pence or 1 penny"),
    ("£1,250.", "1,250 pounds."), ("£1.5m, £20k and £3 billion", "1.5 million pounds, 20 thousand pounds and 3 billion pounds"),
    ("It cost £0.031 a job.", "It cost 0.031 pounds a job."),
    # Before the thing it's the price of, it's one pound's worth of name.
    ("a £60 deposit", "a 60 pound deposit"), ("An £8.50 ticket", "An 8 pound 50 ticket"),
    ("a £5 million deal", "a 5 million pound deal"),
    ("£10-£15", "10 to 15 pounds"), ("£10–15", "10 to 15 pounds"), ("£10 - £15", "10 to 15 pounds"),
    ("£6.50-£7", "6 pounds 50 to 7 pounds"), ("£1m-£2m", "1 million to 2 million pounds"),
    ("£60 - 5-a-side", "60 pounds - 5-a-side"), ("£60-a-month", "60 pounds-a-month"), ("£60pp", "60 pounds pp"),
    ("$20, $1.50 or €15", "20 dollars, 1 dollar 50 or 15 euros"), ("$0.99", "99 cents"),
    ("$3.5 trillion, £2.8tn or $1.5B", "3.5 trillion dollars, 2.8 trillion pounds or 1.5 billion dollars"),
    ("a $1.5-trillion company", "a 1.5 trillion dollar company"),
    ("£1.5-2 million", "1.5 million to 2 million pounds"), ("£2.5-£3bn", "2.5 billion to 3 billion pounds"),
    # A letter on its own after the amount begins the next word.
    ("a £5 M&S voucher", "a 5 pound M&S voucher"), ("a £20 K-pop album", "a 20 pound K-pop album"),
    # Not an amount.
    ("Joey Bada$$ 1999", "Joey Bada$$ 1999"),
    ("The £ sign", "The £ sign"), ("US$20", "US$20"),
])
def test_money_is_said_as_people_say_it(written, said):
    from voice_assistant.text_to_speech import speakable
    assert speakable(written) == said


@pytest.mark.parametrize("written, said", [
    # Piper read "2 January" as "two January".
    ("Saturday 2 January", "Saturday the 2nd of January"),
    ("Yes, on Sunday 3 January 2027 around 8 PM.", "Yes, on Sunday the 3rd of January 2027 around 8 PM."),
    ("on 1 March, 11 May, 22 July and 31 October",
     "on the 1st of March, the 11th of May, the 22nd of July and the 31st of October"),
    ("the 2 January match", "the 2nd of January match"), ("The 2 January match", "The 2nd of January match"),
    ("on 2nd January", "on the 2nd of January"), ("25 Dec and 3 Sept.", "the 25th of December and the 3rd of September."),
    ("2-5 January", "the 2nd to the 5th of January"), ("from 2 to 5 January", "from the 2nd to the 5th of January"),
    ("2 and 3 January", "the 2nd and the 3rd of January"), ("02 January", "the 2nd of January"),
    ("2 or 3 January", "the 2nd or the 3rd of January"),
    # Nothing takes "the" after one of these, but "It's" does.
    ("every 25 December", "every 25th of December"), ("your 2 January appointment", "your 2nd of January appointment"),
    ("an 8 January start", "an 8th of January start"), ("It's 2 January.", "It's the 2nd of January."),
    # Said so already, as Nova's own dates are.
    ("Thursday the 30th of October", "Thursday the 30th of October"), ("January 2nd", "January 2nd"),
    # No day of a month.
    ("January 2027", "January 2027"), ("at 7:30 January", "at 7:30 January"), ("45 January", "45 January"),
    ("2 may be free", "2 may be free"), ("They won 3-2 January", "They won 3 to 2 January"),
    ("10 Marches", "10 Marches"), ("won 3 of December's 5 games", "won 3 of December's 5 games"),
    ("2/3 January", "2/3 January"),
])
def test_dates_are_said_as_people_say_them(written, said):
    from voice_assistant.text_to_speech import speakable
    assert speakable(written) == said
