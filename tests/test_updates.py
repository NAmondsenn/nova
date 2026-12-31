"""
Updates Test
Checks the brain offers each satellite on another commit its own, proved with that
connection's nonces, and keeps how each satellite's update is going for the settings page.
"""

import os
import subprocess
import threading

import pytest

from voice_assistant import code_version, protocol, update_archive
from voice_assistant.updates import Updates

NONCES = ("a" * 32, "b" * 32)


def _git(repo, *arguments):
    result = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *arguments], cwd=repo,
                            check=True, capture_output=True, text=True)
    return result.stdout.strip()


def _commit(path, number):
    (path / "file.txt").write_text(f"version {number}\n" * 200 + os.urandom(2000).hex())
    _git(path, "add", ".")
    _git(path, "commit", "-q", "-m", f"commit {number}")
    return _git(path, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "brain"
    path.mkdir()
    _git(path, "init", "-q")
    return path, [_commit(path, number) for number in range(1, 4)]


class FakeSatellite:
    """A satellite which keeps what it is sent."""

    def __init__(self, name="pi", version=None, updates=True, format="bundle", nonces=NONCES, sends=True,
                 machine=None, app=None):
        self.name, self.version, self.updates, self.machine, self.app = name, version, updates, machine, app
        self.update_format, self.nonces = format, nonces
        self.sent = []
        self.sends = sends

    def send_update(self, version, format, archive, proof, retry):
        self.sent.append((version, format, archive, proof, retry))
        return self.sends


def test_the_app_a_phone_last_had_is_known_while_it_is_away(repo, tmp_path):
    updates, _ = make(repo, tmp_path)
    updates.seen(FakeSatellite("phone", machine="phone", app=7))
    updates.gone("phone")
    again, _ = make(repo, tmp_path)
    assert again.app_of("phone") == 7 and again.app_of("pi") is None


def make(repo, tmp_path, password="secret"):
    path, commits = repo
    return Updates(str(path), commits[2], lambda name: password if name != "stranger" else None,
                   str(tmp_path / "update")), commits


def test_a_satellite_on_another_commit_is_offered_the_brains(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    satellite = FakeSatellite(version=commits[0], format="zip")
    assert updates.offer(satellite, retry=True) is True
    (version, format, archive, proof, retry), = satellite.sent
    assert (version, format, retry) == (commits[2], "zip", True)
    assert update_archive.zip_commit(archive) == commits[2]
    assert proof == protocol.update_proof("secret", *NONCES, commits[2], "zip", archive)


def test_a_satellite_on_the_brains_commit_isnt_offered(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    satellite = FakeSatellite(version=commits[2])
    assert updates.offer(satellite) is False
    assert satellite.sent == []


def test_an_old_satellite_isnt_offered_and_shows_as_old(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    satellite = FakeSatellite(version=None, updates=False, format=None)
    updates.seen(satellite)
    assert updates.offer(satellite) is False
    assert satellite.sent == []
    only, = updates.versions(["pi"])["satellites"]
    assert (only["state"], only["reason"]) == ("old", "Update by hand once")


def test_a_satellite_with_a_version_but_no_format_is_listed_with_its_short_commit(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    mac = FakeSatellite(name="mac", version=commits[1], updates=False, format=None, machine="mac")
    updates.seen(mac)
    only, = updates.versions(["mac"])["satellites"]
    assert only["version"] == commits[1] and only["short"] == code_version.short(commits[1])
    assert only["date"] is not None
    assert only["state"] == "old"


def test_a_mac_which_takes_no_update_is_too_old_to_update_itself_as_any_machine_is(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    mac = FakeSatellite(name="mac", version=None, updates=False, format=None, machine="mac")
    updates.seen(mac)
    assert updates.offer(mac) is False
    assert mac.sent == []
    # It was a state of its own, "updated by its own deploy", while a Mac had no installer: nothing was
    # then out of date. It has one now, so a Mac which takes no update is old, as a Pi or a PC is, and
    # is mended the same way: set up again once.
    only, = updates.versions(["mac"])["satellites"]
    assert (only["state"], only["reason"], only["command"]) == ("old", "Update by hand once", None)
    # Update Nova passes it by.
    assert updates.behind() == []
    # Kept across a restart of the brain, as the page lists a Mac which is away.
    again = Updates(str(repo[0]), commits[2], lambda name: "secret", str(tmp_path / "update"))
    assert again.versions(["mac"])["satellites"][0]["state"] == "old"
    # No state is a kind of machine's own any more.
    states = {again.versions([name])["satellites"][0]["state"] for name in ("mac", "nobody")}
    assert "own_deploy" not in states


def test_a_commits_date_is_looked_up_once_however_often_the_page_asks(repo, tmp_path, monkeypatch):
    updates, commits = make(repo, tmp_path)
    updates.seen(FakeSatellite(version=commits[1]))
    asked = []
    real = code_version.commit_date
    monkeypatch.setattr("voice_assistant.updates.code_version.commit_date",
                        lambda project, version: asked.append(version) or real(project, version))
    first = updates.versions(["pi"])
    again = updates.versions(["pi"])
    assert first == again and first["brain"]["date"] and first["satellites"][0]["date"]
    # Each commit once, as a commit's date never changes.
    assert len(asked) == len(set(asked)) == 2


def test_no_offer_while_the_brains_code_has_moved_under_it(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    _commit(repo[0], 4)
    assert updates.paused()
    # A zip, which would be made and sent for the brain's own commit if nothing stopped it.
    satellite = FakeSatellite(version=commits[0], format="zip")
    updates.seen(satellite)
    assert updates.offer(satellite) is False
    assert satellite.sent == []
    assert updates.versions(["pi"])["satellites"][0]["state"] == "behind"


def test_no_offer_without_a_password(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    satellite = FakeSatellite(name="stranger", version=commits[0])
    assert updates.offer(satellite) is False
    assert satellite.sent == []


def test_a_bundle_is_thin_from_the_satellites_commit(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    satellite = FakeSatellite(version=commits[1])
    assert updates.offer(satellite) is True
    archive = satellite.sent[0][2]
    assert archive == update_archive.make_bundle(repo[0], commits[2], commits[1])
    assert len(archive) < len(update_archive.make_bundle(repo[0], commits[2], None))


def test_an_archive_which_cant_be_made_marks_the_satellite_failed(repo, tmp_path, monkeypatch):
    updates, commits = make(repo, tmp_path)

    def broken(*arguments):
        raise update_archive.ArchiveError("git said no")

    monkeypatch.setattr("voice_assistant.updates.make_bundle", broken)
    satellite = FakeSatellite(version=commits[0])
    assert updates.offer(satellite) is False
    only, = updates.versions(["pi"])["satellites"]
    assert only["state"] == "failed" and only["reason"]


def test_a_zip_is_made_once_and_only_the_last_four_bundles_are_kept(repo, tmp_path, monkeypatch):
    updates, commits = make(repo, tmp_path)
    made = []
    real = update_archive.make_zip
    monkeypatch.setattr("voice_assistant.updates.make_zip", lambda *arguments: made.append(1) or real(*arguments))
    for name in ("pi", "pc"):
        updates.offer(FakeSatellite(name=name, version=commits[0], format="zip"))
    assert len(made) == 1
    bases = [f"{number}" * 40 for number in range(5)]
    for base in bases:
        updates._archive("bundle", base)
    assert list(updates._bundles) == [(commits[2], base) for base in bases[1:]]


def test_a_second_offer_while_one_is_being_sent_is_refused(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    sending, release = threading.Event(), threading.Event()

    class Slow(FakeSatellite):
        def send_update(self, *arguments):
            sending.set()
            release.wait(5)
            return super().send_update(*arguments)

    satellite = Slow(version=commits[0], format="zip")
    first = threading.Thread(target=updates.offer, args=(satellite,))
    first.start()
    try:
        assert sending.wait(5)
        assert updates.offer(satellite) is False
    finally:
        release.set()
        first.join(5)
    assert len(satellite.sent) == 1
    # Once it is done another may be made.
    assert updates.offer(satellite) is True


def test_an_archive_which_fails_after_the_brains_code_moved_isnt_the_satellites_failure(repo, tmp_path,
                                                                                         monkeypatch):
    updates, commits = make(repo, tmp_path)

    def moved_then_broken(*arguments):
        _commit(repo[0], 4)
        raise update_archive.ArchiveError("HEAD moved")

    monkeypatch.setattr("voice_assistant.updates.make_bundle", moved_then_broken)
    satellite = FakeSatellite(version=commits[0])
    updates.seen(satellite)
    assert updates.offer(satellite) is False
    assert updates.versions(["pi"])["satellites"][0]["state"] == "behind"


def test_a_lost_transfer_is_logged_and_marked_failed(repo, tmp_path, caplog):
    updates, commits = make(repo, tmp_path)
    satellite = FakeSatellite(version=commits[0], format="zip", sends=False)
    with caplog.at_level("WARNING"):
        assert updates.offer(satellite) is False
    assert "went while its update was being sent" in caplog.text
    assert updates.versions(["pi"])["satellites"][0]["state"] == "failed"


def test_a_satellite_whose_transfer_failed_isnt_offered_it_again_at_once(repo, tmp_path, monkeypatch):
    # A link too slow even for the brain's slices: it was dropped, connected again two seconds
    # later and was sent the whole update again, for as long as it was behind the brain.
    from voice_assistant import updates as updates_module
    now = [1000.0]
    monkeypatch.setattr(updates_module, "monotonic", lambda: now[0], raising=False)
    updates, commits = make(repo, tmp_path)
    assert updates.offer(FakeSatellite(version=commits[0], format="zip", sends=False)) is False

    # Its next connection, two seconds on: nothing is sent, and the page still says why it failed.
    now[0] += 2
    again = FakeSatellite(version=commits[0], format="zip")
    assert updates.offer(again) is False and again.sent == []
    assert updates.versions(["pi"])["satellites"][0]["reason"] == "The connection went while the update was being sent"
    # Another satellite is offered as ever.
    other = FakeSatellite(name="pc", version=commits[0], format="zip")
    assert updates.offer(other) is True

    # Once the pause is over, the next connection is offered it.
    now[0] += updates_module.HOLD_AFTER_FAILED
    assert updates.offer(again) is True and len(again.sent) == 1


def test_the_update_button_asks_a_satellite_whose_transfer_failed_at_once(repo, tmp_path, monkeypatch):
    from voice_assistant import updates as updates_module
    now = [1000.0]
    monkeypatch.setattr(updates_module, "monotonic", lambda: now[0], raising=False)
    updates, commits = make(repo, tmp_path)
    assert updates.offer(FakeSatellite(version=commits[0], format="zip", sends=False)) is False
    pressed = FakeSatellite(version=commits[0], format="zip")
    assert updates.offer(pressed, retry=True) is True
    # A transfer which went ends the pause, so the next connection is offered as ever.
    later = FakeSatellite(version=commits[0], format="zip")
    assert updates.offer(later) is True


def test_results_show_as_states(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    for name in ("pi", "pc", "mac", "tv"):
        updates.seen(FakeSatellite(name=name, version=commits[0]))
    updates.result("pi", {"version": commits[2], "ok": True})
    updates.result("pc", {"version": commits[2], "ok": True,
                          "needs_you": [{"why": "Python is old", "command": "winget upgrade python"}]})
    updates.result("mac", {"version": commits[0], "ok": False, "error": "It wouldn't start"})
    updates.result("tv", {"version": commits[2], "ok": True, "needs_you": []})
    by_name = {each["name"]: each for each in updates.versions(["pi", "pc", "mac", "tv"])["satellites"]}
    assert by_name["pi"]["state"] == "current"
    assert by_name["pc"]["state"] == "needs_you"
    assert (by_name["pc"]["reason"], by_name["pc"]["command"]) == ("Python is old", "winget upgrade python")
    assert (by_name["mac"]["state"], by_name["mac"]["reason"]) == ("failed", "It wouldn't start")
    assert by_name["tv"]["state"] == "current"


def test_a_refused_install_with_a_note_for_him_shows_its_command_not_a_bare_failure(repo, tmp_path):
    # The Pi refused for local changes, and said what to run: that is "needs you", not "failed".
    updates, commits = make(repo, tmp_path)
    updates.seen(FakeSatellite(version=commits[0]))
    updates.result("pi", {"version": commits[2], "ok": False, "error": "The Pi's code has local changes.",
                          "needs_you": [{"why": "The Pi's code has local changes, so it wasn't updated.",
                                         "command": "cd /home/pi/nova && git status"}]})
    pi = updates.versions(["pi"])["satellites"][0]
    assert pi["state"] == "needs_you"
    assert pi["reason"] == "The Pi's code has local changes, so it wasn't updated."
    assert pi["command"] == "cd /home/pi/nova && git status"


def test_a_needs_you_without_a_command_shows_its_why(repo, tmp_path):
    # The Mac's ad hoc rebuild note: it installed, and there is only something to allow, nothing to run.
    updates, commits = make(repo, tmp_path)
    updates.seen(FakeSatellite(name="mac", version=commits[2], machine="mac", format="zip"))
    why = ("Nova.app was rebuilt, so the Mac needs its permissions again: open Nova on the Mac, allow the "
           "microphone, and turn Nova off and on again under Accessibility and Automation in System Settings.")
    updates.result("mac", {"version": commits[2], "ok": True, "needs_you": [{"why": why, "command": ""}]})
    mac = updates.versions(["mac"])["satellites"][0]
    assert mac["state"] == "needs_you"
    assert mac["reason"] == why
    assert not mac["command"]


def test_a_mac_on_new_code_is_not_old(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    for version, state in ((commits[0], "behind"), (commits[2], "current")):
        updates.seen(FakeSatellite(name="mac", version=version, updates=True, format="zip", machine="mac"))
        mac = updates.versions(["mac"])["satellites"][0]
        assert mac["state"] == state


def test_a_refusal_with_a_note_is_forgotten_once_the_satellite_is_on_the_brains_commit(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    updates.seen(FakeSatellite(version=commits[0]))
    updates.result("pi", {"version": commits[2], "ok": False, "error": "Local changes.",
                          "needs_you": [{"why": "Local changes.", "command": "git status"}]})
    assert updates.versions(["pi"])["satellites"][0]["state"] == "needs_you"
    # He put it right and the Pi reconnects on the brain's commit.
    updates.seen(FakeSatellite(version=commits[2]))
    assert updates.versions(["pi"])["satellites"][0]["state"] == "current"


def test_an_ok_result_for_a_commit_the_brain_has_left_shows_behind_not_failed(repo, tmp_path, caplog):
    # The brain moved on while the satellite installed what it had been offered: that
    # install worked, so the satellite is only behind, and is offered the new commit.
    updates, commits = make(repo, tmp_path)
    updates.seen(FakeSatellite(version=commits[0]))
    updates.installing("pi", commits[1])
    with caplog.at_level("INFO"):
        updates.result("pi", {"version": commits[1], "ok": True, "needs_you": []})
    pi = updates.versions(["pi"])["satellites"][0]
    assert (pi["state"], pi["reason"]) == ("behind", None)
    assert "no longer the brain's" in caplog.text
    assert "failed" not in caplog.text


def test_installing_and_an_offer_show_as_updating(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    updates.installing("pi", commits[2])
    assert updates.versions(["pi"])["satellites"][0]["state"] == "updating"


def test_a_satellite_away_is_still_listed(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    updates.seen(FakeSatellite(version=commits[0]))
    assert updates.behind() == ["pi"]
    updates.gone("pi")
    assert updates.behind() == []
    # A new brain reads the file back, so a satellite it has not heard from yet is listed.
    again = Updates(str(repo[0]), commits[2], lambda name: None, str(tmp_path / "update"))
    only, = again.versions(["pi", "never"])["satellites"][:1]
    assert (only["version"], only["connected"], only["state"]) == (commits[0], False, "behind")
    assert [each["name"] for each in again.versions(["never", "pi"])["satellites"]] == ["never", "pi"]


APP = "https://github.com/example/nova/releases/download/phone-3/nova-phone.apk"


def with_app(repo, tmp_path, number=3, repository="https://github.com/example/nova"):
    """A brain whose code has the phone's app at this number, as a phone's link to it is made."""
    path, commits = repo
    (path / "android").mkdir()
    (path / "android" / "app.properties").write_text(f"number={number}\n")
    updates, _ = make(repo, tmp_path)
    updates.repository = lambda: repository
    return updates


def phone(app, name="phone"):
    """A phone, which says no commit and takes no update from the brain, only its app's number."""
    return FakeSatellite(name=name, updates=False, format=None, machine="phone", app=app)


def test_a_phone_with_an_older_app_has_a_new_one_to_install_and_where_it_is(repo, tmp_path):
    updates = with_app(repo, tmp_path)
    updates.seen(phone(2))
    only, = updates.versions(["phone"])["satellites"]
    assert (only["state"], only["app"], only["newest"], only["get"]) == ("new_app", 2, 3, APP)
    # Never "Update by hand once", which is for what could update itself and doesn't.
    assert (only["reason"], only["command"]) == (None, None)
    # The brain can't install it, so an update neither offers it nor counts it among those it brings up to date.
    assert updates.behind() == [] and updates.offer(phone(2)) is False


@pytest.mark.parametrize("app", [3, 4])
def test_a_phone_with_the_newest_app_is_up_to_date(repo, tmp_path, app):
    updates = with_app(repo, tmp_path)
    updates.seen(phone(app))
    only, = updates.versions(["phone"])["satellites"]
    assert (only["state"], only["app"], only["reason"]) == ("current", app, None)


def test_a_phone_whose_app_says_no_number_has_the_newest_to_install(repo, tmp_path):
    updates = with_app(repo, tmp_path)
    updates.seen(phone(None))
    assert updates.versions(["phone"])["satellites"][0]["state"] == "new_app"


def test_a_brain_which_cant_tell_the_newest_app_says_nothing_of_a_phones(repo, tmp_path):
    updates, _ = make(repo, tmp_path)
    updates.repository = lambda: "https://github.com/example/nova"
    updates.seen(phone(1))
    assert updates.versions(["phone"])["satellites"][0]["state"] == "current"
    assert updates.phone_app() == {} and updates.phone_behind(["phone"]) is False


def test_a_phone_is_told_the_newest_app_and_where_it_is(repo, tmp_path):
    updates = with_app(repo, tmp_path)
    assert updates.phone_app() == {"newest": 3, "get": APP}
    # With nowhere to fetch it from there is nothing to tell a phone, though the page still says it is behind.
    updates.repository = lambda: ""
    assert updates.phone_app() == {}
    updates.seen(phone(2))
    only, = updates.versions(["phone"])["satellites"]
    assert (only["state"], only["get"]) == ("new_app", None)


def test_the_newest_app_is_the_one_the_brain_started_with(repo, tmp_path):
    # As the brain's own commit is: a new one is fetched before the brain restarts into it, or never does.
    updates = with_app(repo, tmp_path)
    (repo[0] / "android" / "app.properties").write_text("number=4\n")
    assert updates.phone_app()["newest"] == 3


def test_a_phone_is_behind_whether_or_not_its_app_is_open_and_until_it_is_removed(repo, tmp_path):
    updates = with_app(repo, tmp_path)
    assert updates.phone_behind(["pi", "phone"]) is False
    updates.seen(FakeSatellite(version=repo[1][0]))
    updates.seen(phone(2))
    # A phone's link closes with its app, so it is usually away; its number outlasts a restart of the brain.
    updates.gone("phone")
    assert updates.phone_behind(["pi", "phone"]) is True
    again, _ = make(repo, tmp_path)
    assert again.phone_behind(["pi", "phone"]) is True
    assert again.phone_behind(["pi"]) is False
    again.seen(phone(3))
    assert again.phone_behind(["pi", "phone"]) is False


def test_only_a_phone_says_anything_of_an_app(repo, tmp_path):
    updates = with_app(repo, tmp_path)
    updates.seen(FakeSatellite(version=repo[1][0]))
    assert set(updates.versions(["pi"])["satellites"][0]) == {"name", "version", "short", "date", "release", "connected",
                                                              "state", "reason", "command"}


def test_the_brain_is_listed_with_its_commit(repo, tmp_path):
    updates, commits = make(repo, tmp_path)
    brain = updates.versions([])["brain"]
    assert brain["version"] == commits[2] and brain["short"] == commits[2][:7] and brain["date"]


def test_each_machine_has_the_release_its_commit_carried_and_it_is_looked_up_once(repo, tmp_path, monkeypatch):
    path, commits = repo
    (path / "VERSION").write_text("0.9.0\n")
    _git(path, "add", "VERSION")
    _git(path, "commit", "-q", "-m", "version")
    released = _git(path, "rev-parse", "HEAD")
    updates = Updates(str(path), released, lambda name: "secret", str(tmp_path / "update"))
    updates.seen(FakeSatellite(version=commits[1]))
    asked = []
    real = code_version.release
    monkeypatch.setattr("voice_assistant.updates.code_version.release",
                        lambda project, version: asked.append(version) or real(project, version))
    first = updates.versions(["pi"])
    again = updates.versions(["pi"])
    assert first == again
    assert first["brain"]["release"] == "0.9.0"
    # The satellite's commit came before VERSION: no release, and not kept, so it is asked again.
    assert first["satellites"][0]["release"] is None
    assert asked.count(released) == 1
    assert asked.count(commits[1]) == 2


def test_the_brain_says_whether_it_is_on_a_release_itself_or_on_work_since(repo, tmp_path, monkeypatch):
    path, commits = repo
    (path / "VERSION").write_text("1.0.1\n")
    _git(path, "add", "VERSION")
    _git(path, "commit", "-q", "-m", "version")
    released = _git(path, "rev-parse", "HEAD")
    updates = Updates(str(path), released, lambda name: "secret", str(tmp_path / "update"))
    # No tag in the clone yet, which is asked again each time, as one may be fetched later.
    assert updates.brain_release() == ("1.0.1", None)
    _git(path, "tag", "v1.0.1")
    asked = []
    real = code_version.release_tag
    monkeypatch.setattr("voice_assistant.updates.code_version.release_tag",
                        lambda project, version: asked.append(version) or real(project, version))
    assert updates.brain_release() == ("1.0.1", "v1.0.1")
    assert updates.brain_release() == ("1.0.1", "v1.0.1")
    assert asked == [released]
    # A brain on a commit from before releases were numbered, and one which can't tell its commit.
    assert Updates(str(path), commits[0], lambda name: "secret", str(tmp_path / "update")).brain_release() == (None, None)
    assert Updates(str(path), None, lambda name: "secret", str(tmp_path / "update")).brain_release() == (None, None)
