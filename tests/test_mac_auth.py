"""Tests for TouchID, with a fake of LocalAuthentication's parts - the real ones are only on the Mac."""

import sys
import threading
import time

from voice_assistant import mac_auth
from voice_assistant.mac_auth import TouchID


def wait_for(condition, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


class FakePrompt:
    """One Touch ID prompt, as macOS would show it: answered once, on a thread of its own."""

    def __init__(self, reason, reply):
        self.reason = reason
        self._reply = reply
        self.invalidated = False
        self.answered = False

    def answer(self, success, code):
        """Calls the reply on another thread, as LocalAuthentication does on a queue of its own."""
        if self.answered:
            return
        self.answered = True
        thread = threading.Thread(target=self._reply, args=(success, code), daemon=True)
        thread.start()
        thread.join()


class FakeBackend:
    """
    Stands in for _LocalAuthentication: says whether biometrics can be used, and gives each
    prompt an answer at once - or holds it open until the test answers it.
    """

    def __init__(self, usable=True, success=True, code=None, held=False):
        self.usable = usable
        self.success = success
        self.code = code
        self.held = held
        self.prompts = []
        # The most prompts showing at once.
        self.showing = 0
        self.most_showing = 0
        self._lock = threading.Lock()

    def can_use(self):
        return self.usable

    def evaluate(self, reason, reply):
        def counted(success, code):
            with self._lock:
                self.showing -= 1
            reply(success, code)

        prompt = FakePrompt(reason, counted)
        with self._lock:
            self.showing += 1
            self.most_showing = max(self.most_showing, self.showing)
        self.prompts.append(prompt)
        if not self.held:
            prompt.answer(self.success, self.code)
        return prompt

    def invalidate(self, prompt):
        # As LAContext.invalidate does: the prompt goes, and its reply says the app cancelled it.
        prompt.invalidated = True
        prompt.answer(False, -9)


def asked_in_thread(touch_id, id, description, answers):
    thread = threading.Thread(target=lambda: answers.append((id, touch_id.ask(id, description))), daemon=True)
    thread.start()
    return thread


def test_off_a_mac_it_isnt_available_and_imports_nothing(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    for name in [name for name in sys.modules if name.startswith("LocalAuthentication")]:
        monkeypatch.delitem(sys.modules, name)
    touch_id = TouchID()
    assert not touch_id.available
    assert "LocalAuthentication" not in sys.modules
    assert touch_id.ask("approval-1", "Remove 'Dentist'") is None
    touch_id.cancel("approval-1")
    touch_id.close()


def test_success_approves():
    backend = FakeBackend(success=True)
    touch_id = TouchID(backend)
    assert touch_id.available
    assert touch_id.ask("approval-1", "Remove 'Dentist', Tue 25 Nov 10:00") is True
    assert backend.prompts[0].reason == "approve this: Remove 'Dentist', Tue 25 Nov 10:00"
    touch_id.close()


def test_his_cancel_refuses():
    touch_id = TouchID(FakeBackend(success=False, code=mac_auth.USER_CANCEL))
    assert touch_id.ask("approval-1", "Remove 'Dentist'") is False
    touch_id.close()


def test_any_other_error_is_no_answer():
    # Failed, fallback, system cancel, lockout, our own invalidate, and no code at all: only
    # his own Cancel refuses, so the phone is left to answer (0037).
    for code in (-1, -3, -4, -8, -9, None):
        touch_id = TouchID(FakeBackend(success=False, code=code))
        assert touch_id.ask("approval-1", "Remove 'Dentist'") is None, code
        touch_id.close()


def test_no_biometrics_is_not_available():
    backend = FakeBackend(usable=False, held=True)
    touch_id = TouchID(backend)
    assert not touch_id.available
    started = time.monotonic()
    assert touch_id.ask("approval-1", "Remove 'Dentist'") is None
    assert time.monotonic() - started < 1
    assert backend.prompts == []
    touch_id.close()


def test_a_can_use_which_raises_is_not_available():
    backend = FakeBackend()
    backend.can_use = lambda: 1 / 0
    touch_id = TouchID(backend)
    assert not touch_id.available
    touch_id.close()


def test_a_withdrawn_prompt_is_invalidated_and_gives_no_answer():
    backend = FakeBackend(held=True)
    touch_id = TouchID(backend)
    answers = []
    thread = asked_in_thread(touch_id, "approval-1", "Remove 'Dentist'", answers)
    assert wait_for(lambda: len(backend.prompts) == 1)
    touch_id.cancel("approval-1")
    thread.join(5)
    assert answers == [("approval-1", None)]
    assert wait_for(lambda: backend.prompts[0].invalidated)
    assert touch_id.withdrawn("approval-1")
    touch_id.close()


def test_a_withdrawn_prompt_answered_anyway_gives_no_answer():
    # His finger on the sensor just as the brain withdraws it: the brain no longer wants it.
    backend = FakeBackend(held=True)
    backend.invalidate = lambda prompt: setattr(prompt, "invalidated", True)
    touch_id = TouchID(backend)
    answers = []
    thread = asked_in_thread(touch_id, "approval-1", "Remove 'Dentist'", answers)
    assert wait_for(lambda: len(backend.prompts) == 1)
    ask = touch_id._asks["approval-1"]
    touch_id.cancel("approval-1")
    thread.join(5)
    backend.prompts[0].answer(True, None)
    # The owning thread has taken the late answer once the ask is gone, and left it unset.
    assert wait_for(lambda: "approval-1" not in touch_id._asks)
    assert ask.answer is None
    assert answers == [("approval-1", None)]
    touch_id.close()


def test_a_prompt_withdrawn_before_its_turn_never_shows():
    backend = FakeBackend(held=True)
    touch_id = TouchID(backend)
    answers = []
    first = asked_in_thread(touch_id, "approval-1", "Remove 'Dentist'", answers)
    assert wait_for(lambda: len(backend.prompts) == 1)
    second = asked_in_thread(touch_id, "approval-2", "Remove 'Gym'", answers)
    time.sleep(0.2)
    touch_id.cancel("approval-2")
    second.join(5)
    backend.prompts[0].answer(True, None)
    first.join(5)
    assert sorted(answers) == [("approval-1", True), ("approval-2", None)]
    time.sleep(0.3)
    assert len(backend.prompts) == 1
    # And one withdrawn before it was ever asked is never shown either.
    touch_id.cancel("approval-3")
    assert touch_id.ask("approval-3", "Remove 'Swim'") is None
    assert len(backend.prompts) == 1
    touch_id.close()


def test_one_prompt_at_a_time():
    backend = FakeBackend(held=True)
    touch_id = TouchID(backend)
    answers = []
    first = asked_in_thread(touch_id, "approval-1", "Remove 'Dentist'", answers)
    second = asked_in_thread(touch_id, "approval-2", "Remove 'Gym'", answers)
    assert wait_for(lambda: len(backend.prompts) == 1)
    time.sleep(0.3)
    assert len(backend.prompts) == 1
    backend.prompts[0].answer(True, None)
    assert wait_for(lambda: len(backend.prompts) == 2)
    backend.prompts[1].answer(False, mac_auth.USER_CANCEL)
    first.join(5)
    second.join(5)
    assert len(answers) == 2 and {answer for _, answer in answers} == {True, False}
    assert backend.most_showing == 1
    touch_id.close()


def test_the_same_id_is_asked_once():
    backend = FakeBackend(held=True)
    touch_id = TouchID(backend)
    answers = []
    first = asked_in_thread(touch_id, "approval-1", "Remove 'Dentist'", answers)
    assert wait_for(lambda: len(backend.prompts) == 1)
    assert touch_id.ask("approval-1", "Remove 'Dentist'") is None
    backend.prompts[0].answer(True, None)
    first.join(5)
    assert answers == [("approval-1", True)]
    assert len(backend.prompts) == 1
    touch_id.close()


def test_the_reason_is_cut_to_message_most():
    backend = FakeBackend()
    touch_id = TouchID(backend)
    touch_id.ask("approval-1", "x" * 500)
    assert backend.prompts[0].reason == "approve this: " + "x" * mac_auth.MESSAGE_MOST
    touch_id.close()


def test_a_prompt_which_fails_is_no_answer():
    backend = FakeBackend()

    def fails(reason, reply):
        raise OSError("no LAContext")

    backend.evaluate = fails
    touch_id = TouchID(backend)
    assert touch_id.ask("approval-1", "Remove 'Dentist'") is None
    touch_id.close()


def test_close_ends_the_one_showing():
    backend = FakeBackend(held=True)
    touch_id = TouchID(backend)
    answers = []
    thread = asked_in_thread(touch_id, "approval-1", "Remove 'Dentist'", answers)
    assert wait_for(lambda: len(backend.prompts) == 1)
    touch_id.close()
    thread.join(5)
    assert answers == [("approval-1", None)]
    assert wait_for(lambda: backend.prompts[0].invalidated)
    assert touch_id.ask("approval-2", "Remove 'Gym'") is None


def test_a_prompt_which_wont_go_doesnt_hold_up_the_next(monkeypatch):
    monkeypatch.setattr(mac_auth, "CANCEL_WAIT", 0.3)
    backend = FakeBackend(held=True)
    # An invalidate whose reply never comes.
    backend.invalidate = lambda prompt: setattr(prompt, "invalidated", True)
    touch_id = TouchID(backend)
    answers = []
    first = asked_in_thread(touch_id, "approval-1", "Remove 'Dentist'", answers)
    assert wait_for(lambda: len(backend.prompts) == 1)
    touch_id.cancel("approval-1")
    first.join(5)
    second = asked_in_thread(touch_id, "approval-2", "Remove 'Gym'", answers)
    assert wait_for(lambda: len(backend.prompts) == 2)
    backend.prompts[1].answer(True, None)
    second.join(5)
    assert answers == [("approval-1", None), ("approval-2", True)]
    touch_id.close()


def test_the_backend_is_never_called_on_the_main_thread():
    backend = FakeBackend()
    threads = set()
    evaluate = backend.evaluate

    def noted(reason, reply):
        threads.add(threading.current_thread() is threading.main_thread())
        return evaluate(reason, reply)

    backend.evaluate = noted
    touch_id = TouchID(backend)
    assert touch_id.ask("approval-1", "Remove 'Dentist'") is True
    assert threads == {False}
    touch_id.close()
