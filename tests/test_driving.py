"""Tests for what a phone on a drive may have done by saying yes: its key, its drive and what is read back."""

import base64
import json
import logging
import os
import stat
import threading

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from tests.fake_phone_key import PhoneKey
from voice_assistant.driving import Driving


class FakeClock:
    """Monotonic and wall time, moved by hand."""

    def __init__(self):
        self.time = 1000.0

    def now(self):
        return self.time

    def move(self, seconds):
        self.time += seconds


class World:
    """One brain's driving, and which phones' connections have said they're on a drive."""

    def __init__(self, tmp_path):
        self.path = str(tmp_path / "driving_keys.json")
        self.clock = FakeClock()
        self.connected = set()
        self.stop_minutes = 15
        self.driving = self.new()

    def new(self):
        return Driving(self.path, on_a_drive=lambda name: name in self.connected,
                       stop_minutes=lambda: self.stop_minutes, now=self.clock.now)

    def off(self, phone):
        """The phone connects on a drive, with a key it already has let in, and no fingerprint yet."""
        self.driving.add_key(phone.name, phone.spki)
        self.connected.add(phone.name)
        self.driving.begin(phone.name)
        return phone

    def unlocked(self, phone=None, how="car"):
        """As off, with his fingerprint given too."""
        phone = self.off(phone or PhoneKey())
        assert self.driving.start(phone.name, how, phone.sign(self.driving.challenge(phone.name), how))
        assert self.driving.covers(phone.name)
        return phone


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def _done():
    return {"success": True, "message": "Done."}


def test_the_right_signature_starts_it_and_the_same_one_never_again(world):
    phone = world.off(PhoneKey())
    challenge = world.driving.challenge("phone")
    assert len(challenge) == 32 and not world.driving.covers("phone")
    signature = phone.sign(challenge)
    assert world.driving.start("phone", "car", signature) is True
    assert world.driving.covers("phone")

    # Heard on the way and sent again, it opens nothing: not on this drive, not on the next.
    world.driving.pause("phone")
    assert world.driving.start("phone", "car", signature) is False
    world.driving.end("phone")
    world.driving.begin("phone")
    assert world.driving.challenge("phone") != challenge
    assert world.driving.start("phone", "car", signature) is False
    assert not world.driving.covers("phone")


def test_a_signature_for_another_phone_another_way_or_an_old_challenge_is_refused(world):
    phone, other = world.off(PhoneKey()), world.off(PhoneKey("phone-2"))

    def refused(make, how="car"):
        signature = make(world.driving.challenge("phone"))
        return not world.driving.start("phone", how, signature) and not world.driving.covers("phone")

    assert refused(other.sign)
    assert refused(lambda challenge: other.sign(challenge, name="phone"))
    assert refused(lambda challenge: phone.sign(challenge, name="phone-2"))
    assert refused(lambda challenge: phone.sign(challenge, how="walk"))
    assert refused(lambda challenge: phone.sign(challenge, how="boat"), how="boat")
    assert refused(lambda challenge: phone.sign(world.driving.challenge("phone-2")))
    for rubbish in (b"", b"rubbish", bytes(72)):
        assert refused(lambda challenge: rubbish)
    # One replaced by a newer, and one a minute old.
    old = world.driving.challenge("phone")
    assert refused(lambda challenge: phone.sign(old))
    signature = phone.sign(world.driving.challenge("phone"))
    world.clock.move(60.1)
    assert world.driving.start("phone", "car", signature) is False and not world.driving.covers("phone")


def test_a_challenge_is_used_up_by_a_wrong_signature_too(world):
    phone = world.off(PhoneKey())
    challenge = world.driving.challenge("phone")
    assert world.driving.start("phone", "car", b"wrong") is False
    assert world.driving.start("phone", "car", phone.sign(challenge)) is False


def test_it_covers_only_that_phone_and_only_while_on(world):
    world.unlocked()
    world.off(PhoneKey("phone-2"))
    assert not world.driving.covers("phone-2")
    assert not world.driving.covers("bedroom") and not world.driving.covers(None)
    # Its connection now is one which said no drive: the brain hears of that before it is told.
    world.connected.discard("phone")
    assert not world.driving.covers("phone")
    world.connected.add("phone")
    assert world.driving.covers("phone")
    world.driving.end("phone")
    assert not world.driving.covers("phone")


def test_a_signature_with_no_drive_on_covers_nothing(world):
    phone = PhoneKey()
    world.driving.add_key("phone", phone.spki)
    signature = phone.sign(world.driving.challenge("phone"))
    assert world.driving.start("phone", "car", signature) is False
    world.connected.add("phone")
    world.driving.begin("phone")
    assert not world.driving.covers("phone")


def test_a_pause_locks_big_things_at_once_and_a_resume_within_the_stop_opens_them(world):
    world.unlocked()
    id = world.driving.hold("phone", "Remove 'Dentist'", _done)
    world.driving.pause("phone")
    assert not world.driving.covers("phone")
    world.clock.move(14 * 60)
    assert world.driving.resume("phone") is True and world.driving.covers("phone")
    # What was read back before the stop is gone with it.
    assert world.driving.take("phone", id) is None


def test_a_second_pause_doesnt_start_the_stop_again(world):
    world.unlocked()
    world.driving.pause("phone")
    world.clock.move(10 * 60)
    # As a new connection without a drive says it again.
    world.driving.pause("phone")
    world.clock.move(6 * 60)
    assert world.driving.resume("phone") is False


def test_a_resume_after_the_stop_is_refused(world):
    phone = world.unlocked()
    world.driving.pause("phone")
    # As set now, not as it was when he stopped.
    world.stop_minutes = 5
    world.clock.move(5 * 60 + 1)
    assert world.driving.resume("phone") is False and not world.driving.covers("phone")
    # Nor does being back on the road bring it back: only his fingerprint does.
    world.driving.begin("phone")
    assert world.driving.resume("phone") is False and not world.driving.covers("phone")
    assert world.driving.start("phone", "car", phone.sign(world.driving.challenge("phone")))
    assert world.driving.covers("phone")


def test_a_resume_never_makes_a_cover_where_there_was_none(world):
    world.off(PhoneKey())
    assert world.driving.resume("phone") is False and not world.driving.covers("phone")
    world.driving.pause("phone")
    assert world.driving.resume("phone") is False and not world.driving.covers("phone")


def test_thirty_minutes_without_hearing_from_the_phone_ends_it(world):
    world.unlocked()
    for _ in range(4):
        world.clock.move(29 * 60)
        world.driving.heard("phone")
    assert world.driving.covers("phone")
    world.clock.move(30 * 60 + 1)
    assert not world.driving.covers("phone")
    # Hearing from it again is too late.
    world.driving.heard("phone")
    assert not world.driving.covers("phone") and world.driving.resume("phone") is False


def test_a_stop_may_be_longer_than_the_phone_may_go_unheard(world):
    # He may set an hour's stop, and a phone put away says nothing through it.
    world.stop_minutes = 60
    world.unlocked()
    world.driving.pause("phone")
    world.clock.move(45 * 60)
    world.driving.heard("phone")
    assert world.driving.resume("phone") is True


def test_a_restarted_brain_covers_nobody(world):
    phone = world.unlocked()
    id = world.driving.hold("phone", "Remove 'Dentist'", _done)
    world.driving = world.new()
    assert not world.driving.covers("phone") and world.driving.take("phone", id) is None
    world.driving.begin("phone")
    assert world.driving.resume("phone") is False and not world.driving.covers("phone")
    # Its key is still known, so his fingerprint is all it takes.
    assert world.driving.start("phone", "car", phone.sign(world.driving.challenge("phone")))


def test_a_key_which_couldnt_be_taken_off_the_disk_is_forgotten_there_by_another_go(world, monkeypatch):
    # Told apart from one which is gone, or a second go would find nothing to do and it would be back after a restart.
    world.unlocked()

    def full(*args, **kwargs):
        raise OSError("No space left on device")

    with monkeypatch.context() as full_disk:
        full_disk.setattr("voice_assistant.driving.save_json", full)
        for _ in range(2):
            with pytest.raises(OSError):
                world.driving.forget("phone")
        assert not world.driving.has_key("phone") and world.driving.is_kept("phone")
    world.driving.forget("phone")
    assert not world.driving.is_kept("phone")
    with open(world.path) as file:
        assert json.load(file) == {}


def test_a_new_password_or_a_removed_phone_forgets_its_key_and_ends_its_drive(world):
    phone = world.unlocked()
    world.unlocked(PhoneKey("phone-2"))
    id = world.driving.hold("phone", "Remove 'Dentist'", _done)
    signature = phone.sign(world.driving.challenge("phone"))
    world.driving.forget("phone")
    assert not world.driving.covers("phone") and not world.driving.has_key("phone")
    assert world.driving.start("phone", "car", signature) is False
    assert world.driving.challenge("phone") is None and world.driving.take("phone", id) is None
    # Not another's, and not after a restart either.
    assert world.driving.covers("phone-2") and world.new().has_key("phone-2") and not world.new().has_key("phone")


def test_a_key_which_cant_be_forgotten_on_the_disk_still_ends_the_drive_and_says_so(world, monkeypatch):
    world.unlocked()

    def full(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("voice_assistant.driving.save_json", full)
    with pytest.raises(OSError):
        world.driving.forget("phone")
    assert not world.driving.covers("phone")


def test_a_new_key_locks_a_drive_begun_with_the_old(world):
    old = world.unlocked()
    new = PhoneKey()
    world.driving.add_key("phone", new.spki)
    assert not world.driving.covers("phone")
    assert world.driving.start("phone", "car", old.sign(world.driving.challenge("phone"))) is False
    assert world.driving.start("phone", "car", new.sign(world.driving.challenge("phone"))) is True


def test_what_is_held_is_done_once_within_a_minute_at_that_phone_while_it_is_still_driving(world):
    world.unlocked()
    world.unlocked(PhoneKey("phone-2"))

    def held():
        return world.driving.hold("phone", "Remove 'Dentist'", _done)

    id = held()
    assert world.driving.take("phone-2", id) is None and world.driving.take("phone", "another") is None
    assert world.driving.take("phone", id) is _done
    assert world.driving.take("phone", id) is None

    # Only the last thing read back.
    first, second = held(), held()
    assert first != second
    assert world.driving.take("phone", first) is None and world.driving.take("phone", second) is _done

    id = held()
    world.clock.move(60.1)
    assert world.driving.take("phone", id) is None

    # The drive over, paused or gone from the connection between the question and the yes.
    for over in (lambda: world.driving.pause("phone"), lambda: world.driving.let_go("phone"),
                 lambda: world.connected.discard("phone"), lambda: world.driving.end("phone")):
        id = held()
        over()
        assert world.driving.take("phone", id) is None
        world.connected.add("phone")
        world.driving.resume("phone")
    # A question from one drive is never answered on the next.
    id = held()
    world.driving.end("phone")
    world.unlocked()
    assert world.driving.take("phone", id) is None


def test_asking_for_a_challenge_locks_big_things_until_its_signed(world):
    phone = world.unlocked()
    challenge = world.driving.challenge("phone")
    assert not world.driving.covers("phone")
    assert world.driving.start("phone", "walk", phone.sign(challenge, "walk"))


def test_only_a_p256_key_is_taken(world):
    rsa_spki = rsa.generate_private_key(65537, 2048).public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    for spki in (PhoneKey(curve=ec.SECP384R1()).spki, PhoneKey(curve=ec.SECP256K1()).spki, rsa_spki, b"", b"rubbish"):
        with pytest.raises(ValueError):
            world.driving.add_key("phone", spki)
    assert not world.driving.has_key("phone") and world.driving.challenge("phone") is None


def test_the_keys_are_kept_private_to_this_user_and_only_public_halves(world):
    phone = PhoneKey()
    world.driving.add_key("phone", phone.spki)
    assert stat.S_IMODE(os.stat(world.path).st_mode) == 0o600
    kept = json.loads(open(world.path).read())
    assert list(kept) == ["phone"] and base64.b64decode(kept["phone"]["key"]) == phone.spki
    # One a phone: a new one takes the old one's place.
    new = PhoneKey()
    world.driving.add_key("phone", new.spki)
    assert base64.b64decode(json.loads(open(world.path).read())["phone"]["key"]) == new.spki


@pytest.mark.parametrize("written", ["{not json", "[]", '{"phone": 5}', '{"phone": {"key": "rubbish"}}',
                                     '{"phone": {"key": 5}}'])
def test_a_keys_file_which_cant_be_read_knows_no_keys(world, caplog, written):
    with open(world.path, "w") as file:
        file.write(written)
    world.connected.add("phone")
    world.driving.begin("phone")
    assert world.driving.challenge("phone") is None and not world.driving.has_key("phone")
    assert "rubbish" not in caplog.text


def test_only_one_request_for_a_key_waits_a_phone_and_a_new_password_voids_it(world):
    first = world.driving.ask_for_key("phone")
    assert first and world.driving.ask_for_key("phone") is None
    assert world.driving.ask_for_key("phone-2")
    # Approved after the phone was set up afresh, it is the old phone's key which was approved.
    world.driving.forget("phone")
    assert world.driving.add_asked_key("phone", first, PhoneKey().spki) is False
    assert not world.driving.has_key("phone")
    again = world.driving.ask_for_key("phone")
    assert again and world.driving.add_asked_key("phone", again, PhoneKey().spki) is True
    assert world.driving.has_key("phone")
    # Settled, another may be asked for.
    world.driving.key_settled("phone", again)
    assert world.driving.ask_for_key("phone")


def test_a_drive_joins_the_car_once_and_the_next_one_again(world):
    world.off(PhoneKey())
    assert world.driving.joins_car("phone") is True and world.driving.joins_car("phone") is False
    world.driving.pause("phone")
    world.driving.resume("phone")
    assert world.driving.joins_car("phone") is False
    world.driving.end("phone")
    assert world.driving.joins_car("phone") is False
    world.driving.begin("phone")
    assert world.driving.joins_car("phone") is True


def test_a_drive_is_new_once_and_the_same_one_across_a_lost_link(world):
    phone = world.off(PhoneKey())
    assert world.driving.is_new("phone") is True and world.driving.is_new("phone") is False
    world.driving.start("phone", "car", phone.sign(world.driving.challenge("phone")))
    world.driving.pause("phone")
    world.driving.begin("phone")
    assert world.driving.is_new("phone") is False
    world.driving.end("phone")
    world.driving.begin("phone")
    assert world.driving.is_new("phone") is True


def test_that_big_things_are_locked_is_to_be_said_once_a_drive(world):
    world.off(PhoneKey())
    assert world.driving.may_say_locked("phone") is True and world.driving.may_say_locked("phone") is False
    world.driving.end("phone")
    assert world.driving.may_say_locked("phone") is False
    world.driving.begin("phone")
    assert world.driving.may_say_locked("phone") is True
    # Not said after all, it's still to be.
    world.driving.locked_unsaid("phone")
    assert world.driving.may_say_locked("phone") is True


def test_a_drive_he_locked_himself_is_locked_with_nothing_to_say_of_it(world):
    world.unlocked()
    world.driving.turn_off("phone")
    assert not world.driving.covers("phone") and world.driving.on("phone")
    assert world.driving.may_say_locked("phone") is False


def test_a_yes_and_the_end_of_the_drive_at_once_never_both_have_it(world):
    # Whichever is first, it is never done twice, nor after the end was told.
    for _ in range(50):
        world.unlocked()
        id = world.driving.hold("phone", "Remove 'Dentist'", _done)
        took = []
        both = [threading.Thread(target=lambda: took.append(world.driving.take("phone", id))) for _ in range(2)]
        both.append(threading.Thread(target=world.driving.end, args=("phone",)))
        for thread in both:
            thread.start()
        for thread in both:
            thread.join()
        assert len([each for each in took if each]) <= 1
        assert world.driving.take("phone", id) is None


def test_no_key_challenge_or_signature_is_logged(world, caplog):
    caplog.set_level(logging.DEBUG)
    phone = world.off(PhoneKey())
    challenge = world.driving.challenge("phone")
    signature = phone.sign(challenge)
    world.driving.start("phone", "car", signature)
    world.driving.start("phone", "car", signature)
    id = world.driving.hold("phone", "Remove 'Dentist'", _done)
    for secret in (challenge, signature, phone.spki):
        for written in (secret.hex(), base64.b64encode(secret).decode(), repr(secret)):
            assert written not in caplog.text
    assert id not in caplog.text
    # What is read back may name anything, so it's only where what he says is.
    assert all(getattr(record, "transcript", False) for record in caplog.records if "Dentist" in record.getMessage())
