"""
Update State Test
What a satellite remembers about its updates.
"""

import json
import os

from voice_assistant.update_state import UpdateState


def test_confirm_only_for_the_pending_version(tmp_path):
    state = UpdateState(str(tmp_path))
    assert state.confirm("a" * 40) is False
    state.begin("a" * 40, "p" * 40)
    assert state.confirm("b" * 40) is False
    assert not (tmp_path / "confirmed").exists()
    assert state.confirm("a" * 40) is True
    assert (tmp_path / "confirmed").read_text() == "a" * 40
    assert not (tmp_path / "pending.json").exists()
    assert state.result_to_send() == {"version": "a" * 40, "ok": True, "needs_you": []}


def test_confirm_carries_the_needs_you_notes(tmp_path):
    state = UpdateState(str(tmp_path))
    state.begin("a" * 40, None)
    (tmp_path / "notes").write_text("why one\tcmd one\n\nwhy two\tcmd two\nthree\tc3\nfour\tc4\n")
    assert state.confirm("a" * 40) is True
    needs = state.result_to_send()["needs_you"]
    assert needs[0] == {"why": "why one", "command": "cmd one"}
    assert len(needs) == 3
    assert not (tmp_path / "notes").exists()


def test_a_failure_is_remembered_for_its_version(tmp_path):
    state = UpdateState(str(tmp_path))
    assert state.failed_before("a" * 40) is None
    state.note_result({"version": "a" * 40, "ok": False, "error": "It broke."})
    assert state.failed_before("a" * 40) == "It broke."
    assert state.failed_before("b" * 40) is None
    state.note_result({"version": "b" * 40, "ok": False, "error": "Again."})
    assert state.failed_before("a" * 40) is None
    # A success doesn't clear or overwrite the latest failure.
    state.note_result({"version": "c" * 40, "ok": True})
    assert state.failed_before("b" * 40) == "Again."


def test_a_result_stays_until_sent(tmp_path):
    state = UpdateState(str(tmp_path))
    state.note_result({"version": "a" * 40, "ok": True})
    assert UpdateState(str(tmp_path)).result_to_send() == {"version": "a" * 40, "ok": True}
    state.sent()
    assert state.result_to_send() is None
    state.sent()


def test_a_broken_file_reads_as_nothing_and_pending_clears(tmp_path):
    state = UpdateState(str(tmp_path))
    (tmp_path / "result.json").write_text("{broken")
    (tmp_path / "failed.json").write_text("[1]")
    assert state.result_to_send() is None
    assert state.failed_before("a" * 40) is None
    state.begin("a" * 40, None)
    state.clear_pending()
    assert not os.path.exists(tmp_path / "pending.json")
    assert state.confirm("a" * 40) is False


def test_a_bad_notes_file_never_stops_a_confirm(tmp_path):
    state = UpdateState(str(tmp_path))
    state.begin("a" * 40, "b" * 40)
    (tmp_path / "notes").write_bytes(b"caf\xe9 \xff\tcmd\n" + b"w" * 500 + b"\t" + b"c" * 500 + b"\n")
    assert state.confirm("a" * 40) is True
    needs = state.result_to_send()["needs_you"]
    assert len(needs) == 2
    assert len(needs[1]["why"]) == 200 and len(needs[1]["command"]) == 200


def test_a_failed_result_is_kept_whole_for_its_version(tmp_path):
    state = UpdateState(str(tmp_path))
    assert state.failed_result("a" * 40) is None
    needs = [{"why": "Local changes.", "command": "git -C ~/Home-Assistant status"}]
    state.note_result({"version": "a" * 40, "ok": False, "error": "It broke.", "needs_you": needs})
    # The whole result, so replaying it keeps the command.
    assert state.failed_result("a" * 40) == {"version": "a" * 40, "ok": False, "error": "It broke.",
                                             "needs_you": needs}
    assert state.failed_result("b" * 40) is None
    # As the installers' scripts write it, and with what makes no sense left out.
    (tmp_path / "failed.json").write_text(json.dumps({"version": "b" * 40, "ok": False, "error": "x"}))
    assert state.failed_result("b" * 40) == {"version": "b" * 40, "ok": False, "error": "x"}
    (tmp_path / "failed.json").write_text(json.dumps({"version": "b" * 40, "ok": True, "error": 5,
                                                      "needs_you": [{"why": 1}, "no"]}))
    assert state.failed_result("b" * 40) == {"version": "b" * 40, "ok": False, "needs_you": []}
    (tmp_path / "failed.json").write_text("{broken")
    assert state.failed_result("b" * 40) is None


def test_a_result_is_cleaned_to_its_own_fields():
    from voice_assistant.update_state import clean_result
    assert clean_result({"version": "a" * 40, "ok": True, "type": "x", "error": "e" * 400,
                         "needs_you": [{"why": "w", "command": "c", "more": 1}, 5]}) == \
        {"version": "a" * 40, "ok": True, "error": "e" * 300, "needs_you": [{"why": "w", "command": "c"}]}
    for junk in ({"ok": True}, {"version": "not a commit", "ok": True}, {"version": "a" * 40, "ok": "yes"}):
        assert clean_result(junk) is None


NOT_RECONNECTED = "The new code didn't reconnect to the brain within 3 minutes, so it was taken back."


def test_a_version_taken_back_as_it_didnt_reconnect_is_tried_once_more_and_only_once(tmp_path):
    state = UpdateState(str(tmp_path))
    state.note_result({"version": "a" * 40, "ok": False, "error": NOT_RECONNECTED})
    assert state.may_try_again("a" * 40) is True
    # Asking uses nothing up: an install which never began leaves its try.
    assert state.may_try_again("a" * 40) is True
    state.begin("a" * 40, "p" * 40)
    # The one more try didn't reconnect either, and its take-back wrote failed.json again.
    state.note_result({"version": "a" * 40, "ok": False, "error": NOT_RECONNECTED})
    assert UpdateState(str(tmp_path)).may_try_again("a" * 40) is False
    # Another version which didn't reconnect has its own one more try.
    state.note_result({"version": "b" * 40, "ok": False, "error": NOT_RECONNECTED})
    assert state.may_try_again("b" * 40) is True


def test_only_a_version_which_didnt_reconnect_is_tried_once_more(tmp_path):
    state = UpdateState(str(tmp_path))
    assert state.may_try_again("a" * 40) is False
    for error in ("The install failed: pip couldn't install numpy", "The update was stopped part way, so it was "
                  "taken back.", "The new code couldn't be taken back."):
        state.note_result({"version": "a" * 40, "ok": False, "error": error})
        assert state.may_try_again("a" * 40) is False
    # Nor a failure of another version.
    state.note_result({"version": "b" * 40, "ok": False, "error": NOT_RECONNECTED})
    assert state.may_try_again("a" * 40) is False
    # A Pi which had nothing to go back to says it without the take-back, and is tried once more too.
    state.note_result({"version": "a" * 40, "ok": False,
                       "error": "The new code didn't reconnect to the brain within 3 minutes."})
    assert state.may_try_again("a" * 40) is True


def test_the_words_looked_for_are_the_ones_every_installer_writes():
    from voice_assistant.update_state import NOT_RECONNECTED as looked_for
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for script in ("scripts/update_satellite.sh", "scripts/windows/update_pc.ps1", "scripts/mac/update_mac.sh"):
        with open(os.path.join(root, script), encoding="utf-8") as file:
            text = file.read()
        said = [line for line in text.splitlines() if "reconnect to the brain" in line and "didn't" in line]
        assert said, script
        assert all(looked_for in line for line in said), script
    assert NOT_RECONNECTED.startswith(looked_for)


def test_a_note_for_him_is_added_to_the_result_of_the_update_just_confirmed(tmp_path):
    state = UpdateState(str(tmp_path))
    note = {"why": "Something to do.", "command": "do it"}
    state.begin("a" * 40, "b" * 40)
    (tmp_path / "notes").write_text("An update's own\trun this\n")
    assert state.confirm("a" * 40) is True
    state.add_needs_you("a" * 40, note)
    # First, as it matters most, and the update's own kept.
    assert state.result_to_send() == {"version": "a" * 40, "ok": True,
                                      "needs_you": [note, {"why": "An update's own", "command": "run this"}]}
    # Once, however often it is added.
    state.add_needs_you("a" * 40, note)
    assert state.result_to_send()["needs_you"].count(note) == 1
    # Sent already, it is a result of its own for the version running.
    state.sent()
    state.add_needs_you("a" * 40, note)
    assert state.result_to_send() == {"version": "a" * 40, "ok": True, "needs_you": [note]}
