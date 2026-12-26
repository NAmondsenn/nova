"""
ntfy Test
Checks which alerts are said out loud and which are only kept, what's read out when
the user asks, and what's sent to their phone - with stand-ins for the server and
the time of day.
"""

import json
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
import requests

from voice_assistant import ntfy as ntfy_module
from voice_assistant.ntfy import Alert, Ntfy

NOW = 1_800_000_000.0


class FakeResponse:
    """Stands in for one of the server's answers - or, while listening, its stream of events."""

    def __init__(self, status=200, lines=()):
        self.status_code = status
        self.lines = [json.dumps(line).encode() if isinstance(line, dict) else line for line in lines]
        self.closed = False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")

    def iter_lines(self):
        yield from self.lines

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FakeSession:
    """Stands in for requests, keeping what was sent and giving back what the test lines up."""

    def __init__(self, posted_status=200, streams=()):
        self.posted = []
        self.posted_status = posted_status
        self.listened = []
        self.streams = list(streams)

    def post(self, url, json=None, headers=None, timeout=None):
        self.posted.append({"url": url, "json": json, "headers": headers})
        return FakeResponse(self.posted_status)

    def get(self, url, params=None, headers=None, stream=False, timeout=None):
        self.listened.append({"url": url, "params": params, "headers": headers})
        return self.streams.pop(0)


@pytest.fixture(autouse=True)
def online(monkeypatch):
    monkeypatch.setattr(ntfy_module.network, "online", lambda: True)


def _ntfy(hour=12, minute=0, session=None, clock=lambda: NOW, says=True, **settings):
    """An Ntfy whose alerts are noted in said, and said out loud only if says - or raise it, if it's an error."""
    said = []

    def on_alert(alert):
        said.append(alert)
        if isinstance(says, Exception):
            raise says
        return says

    made = Ntfy("https://ntfy.example.com/", token="tk_secret", alerts=["homelab"], phone="clipboard",
                reminders="reminders", restarts="homelab", on_alert=on_alert, session=session or FakeSession(),
                clock=clock, now=lambda: datetime(2026, 10, 20, hour, minute), **settings)
    return made, said


def _message(title="", message="Something happened.", priority=None, time=NOW, tags=None, id="abc123"):
    event = {"id": id, "time": time, "event": "message", "topic": "homelab", "message": message}
    if title:
        event["title"] = title
    if priority:
        event["priority"] = priority
    if tags:
        event["tags"] = tags
    return event


# Alerts coming in

def test_an_alert_is_said_by_its_title_and_the_rest_kept_for_tell_me_more():
    ntfy, said = _ntfy()
    ntfy._received(_message(title="Backup failed", message="Immich's nightly backup failed. Error 5."))

    assert [alert.headline for alert in said] == ["Backup failed"]
    assert ntfy.just_said()
    assert ntfy.tell_more()["message"] == "Backup failed. Immich's nightly backup failed. Error 5."


def test_without_a_title_its_first_sentence_is_said():
    ntfy, said = _ntfy()
    ntfy._received(_message(message="PVE2's disk is 95% full. Clear something soon."))
    assert said[0].headline == "PVE2's disk is 95% full."


def test_a_long_headline_is_cut_short_between_words():
    headline = Alert("homelab", title="word " * 40, message="").headline
    assert len(headline) <= ntfy_module.HEADLINE_CHARS + 3 and headline.endswith("word...")


@pytest.mark.parametrize("hour, minute, quiet", [(22, 59, False), (23, 0, True), (3, 0, True),
                                                 (6, 59, True), (7, 0, False), (12, 0, False)])
def test_night_runs_from_quiet_from_to_quiet_until(hour, minute, quiet):
    assert _ntfy(hour, minute)[0].quiet() is quiet


def test_quiet_hours_which_dont_cross_midnight_work_too():
    ntfy, _ = _ntfy(hour=14, quiet_from="13:00", quiet_until="15:00")
    assert ntfy.quiet()


def test_at_night_only_the_most_urgent_alerts_are_said():
    ntfy, said = _ntfy(hour=1)
    ntfy._received(_message(title="Update available", priority=3))
    ntfy._received(_message(title="UPS on battery", priority=5))

    assert [alert.headline for alert in said] == ["UPS on battery"]
    # The other's kept for the morning.
    assert ntfy.unheard()["message"] == "One notification. Update available. Something happened."


def test_an_alert_sent_while_nova_couldnt_reach_the_server_isnt_said():
    ntfy, said = _ntfy()
    ntfy._received(_message(title="Backup failed", time=NOW - 700))
    assert said == [] and "Backup failed" in ntfy.unheard()["message"]


@pytest.mark.parametrize("says", [False, RuntimeError("the satellite went")])
def test_an_alert_nobody_heard_is_kept_for_any_notifications(says):
    # With the default satellite away it wasn't said, but it was marked as heard all
    # the same - so "any notifications?" didn't have it either.
    ntfy, said = _ntfy(says=says)
    ntfy._received(_message(title="Backup failed"))

    assert [alert.headline for alert in said] == ["Backup failed"]
    assert not ntfy.just_said()
    assert ntfy.unheard()["message"] == "One notification. Backup failed. Something happened."


def test_whats_not_been_heard_is_still_there_after_a_restart(tmp_path):
    path = str(tmp_path / "alerts.json")
    ntfy, _ = _ntfy(says=False, path=path)
    ntfy._received(_message(title="Backup failed"))

    restarted, _ = _ntfy(path=path)
    assert restarted.unheard()["message"] == "One notification. Backup failed. Something happened."
    # And what's been heard stays heard.
    assert _ntfy(path=path)[0].unheard()["message"] == "No new notifications."


def test_alerts_which_cant_be_read_back_are_started_without(tmp_path, caplog):
    (tmp_path / "alerts.json").write_text("{not json")
    ntfy, _ = _ntfy(path=str(tmp_path / "alerts.json"))
    assert ntfy.unheard()["message"] == "No new notifications."
    assert any("Couldn't read the alerts kept" in message for message in caplog.messages)


def test_novas_own_messages_arent_read_back_out():
    ntfy, said = _ntfy()
    ntfy._received(_message(title="Nova restarted", tags=["nova"]))
    assert said == [] and ntfy.unheard()["message"] == "No new notifications."


def test_any_notifications_reads_out_whats_waiting_once():
    ntfy, _ = _ntfy(hour=2)
    ntfy._received(_message(title="Update available."))
    ntfy._received(_message(title="Certificate renewed"))

    assert ntfy.unheard()["message"] == "2 notifications: Update available; Certificate renewed."
    assert ntfy.unheard()["message"] == "No new notifications."
    # And "tell me more" is then about the last of them.
    assert ntfy.tell_more()["message"] == "Certificate renewed. Something happened."


def test_tell_me_more_is_only_about_an_alert_from_a_moment_ago():
    now = [NOW]
    ntfy, _ = _ntfy(clock=lambda: now[0])
    assert not ntfy.just_said()
    ntfy._received(_message(title="Backup failed", time=NOW))
    assert ntfy.just_said()
    now[0] += ntfy_module.TELL_MORE_WITHIN + 1
    assert not ntfy.just_said()


def test_tell_me_more_with_nothing_to_tell():
    assert _ntfy()[0].tell_more()["message"] == "There haven't been any notifications."


# Listening

def test_listening_carries_on_from_the_last_message_after_a_drop():
    session = FakeSession(streams=[FakeResponse(lines=[{"event": "open"}, {"event": "keepalive"},
                                                       _message(title="Backup failed", id="abc123")]),
                                   FakeResponse(lines=[])])
    ntfy, said = _ntfy(session=session)

    ntfy._listen_once()
    ntfy._listen_once()

    assert session.listened[0]["url"] == "https://ntfy.example.com/homelab/json"
    assert session.listened[0]["params"] == {} and session.listened[1]["params"] == {"since": "abc123"}
    assert session.listened[0]["headers"] == {"Authorization": "Bearer tk_secret"}
    # The server's own "open" and "keepalive" are just that.
    assert [alert.headline for alert in said] == ["Backup failed"]


def test_listening_after_a_restart_carries_on_from_the_last_message_before_it(tmp_path, caplog):
    # An alert posted while the brain was updating or rebooting came in with no place to listen
    # from, so ntfy sent only new ones and it was never said nor kept for "any notifications?".
    path = str(tmp_path / "alerts.json")
    session = FakeSession(streams=[FakeResponse(lines=[_message(title="Backup failed", id="abc123"),
                                                       _message(title="Nova restarted", tags=["nova"], id="def456")])])
    ntfy, _ = _ntfy(session=session, path=path)
    ntfy._listen_once()

    later = FakeSession(streams=[FakeResponse(lines=[])])
    restarted, _ = _ntfy(session=later, path=path)
    restarted._listen_once()
    # From the last message of all, Nova's own included, so nothing is heard twice.
    assert later.listened[0]["params"] == {"since": "def456"}
    # With none kept, or one which can't be read, from now, as before.
    fresh = FakeSession(streams=[FakeResponse(lines=[])])
    _ntfy(session=fresh, path=str(tmp_path / "other.json"))[0]._listen_once()
    assert fresh.listened[0]["params"] == {}
    (tmp_path / "alerts-since.json").write_text("{not json")
    broken = FakeSession(streams=[FakeResponse(lines=[])])
    _ntfy(session=broken, path=path)[0]._listen_once()
    assert broken.listened[0]["params"] == {}
    assert any("Couldn't read where the alerts were listened to" in message for message in caplog.messages)


@pytest.mark.parametrize("error,why", [
    (requests.ConnectionError("Max retries exceeded with url: /SECRET-1,SECRET-2/json"), "ConnectionError"),
    (requests.HTTPError("403 Client Error: Forbidden for url: https://ntfy.example.com/SECRET-1,SECRET-2/json",
                        response=SimpleNamespace(status_code=403)), "it answered with 403")])
def test_a_lost_connection_is_logged_without_the_alert_topics(monkeypatch, caplog, error, why):
    # The address listened to is made of them, and is in the error's own words.
    ntfy, _ = _ntfy()
    ntfy.alerts = ["SECRET-1", "SECRET-2"]

    def fails():
        ntfy._stopping.set()
        ntfy._stopping.is_set = lambda: len(tries) > 1
        tries.append(1)
        raise error

    tries = []
    monkeypatch.setattr(ntfy, "_listen_once", fails)
    with caplog.at_level("DEBUG", logger=ntfy_module.__name__):
        ntfy._listen()
    assert "SECRET" not in caplog.text and f"Lost the connection to ntfy ({why})" in caplog.text


def test_an_alert_topic_is_called_by_its_place_in_the_settings():
    ntfy, _ = _ntfy()
    ntfy.alerts = ["one", "two"]
    assert [ntfy.alerts_topic(topic) for topic in ("one", "two", "three")] == [
        "alerts topic 1", "alerts topic 2", "an alerts topic"]


def test_listening_stops_when_asked():
    ntfy, _ = _ntfy(session=FakeSession(streams=[]))
    ntfy.stop()
    ntfy._listen()


class QuietServer(BaseHTTPRequestHandler):
    """Like ntfy between keepalives: says it's open, then nothing for a long while."""
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        line = b'{"event": "open"}\n'
        self.wfile.write(b"%x\r\n%s\r\n" % (len(line), line))
        self.wfile.flush()
        time.sleep(10)


@pytest.mark.skipif(requests.get is None, reason="needs requests, as on the Pi")
def test_stopping_doesnt_wait_for_the_servers_next_keepalive():
    # Closing the connection waited for the listening thread's read to finish - up to
    # 45 seconds, until ntfy's next keepalive - so Nova took so long to stop that
    # systemd killed it, and its next start was taken for one after a problem.
    server = ThreadingHTTPServer(("127.0.0.1", 0), QuietServer)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        ntfy = Ntfy(f"http://127.0.0.1:{server.server_address[1]}", alerts=["homelab"])
        ntfy.start()
        deadline = time.monotonic() + 5
        while not ntfy.listening and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ntfy.listening

        stopped = threading.Thread(target=ntfy.stop, daemon=True)
        stopped.start()
        stopped.join(2)
        assert not stopped.is_alive()
        ntfy._thread.join(2)
        assert not ntfy._thread.is_alive()
    finally:
        server.shutdown()
        server.server_close()


# Sending

def test_whats_sent_goes_to_the_topic_tagged_as_novas():
    session = FakeSession()
    ntfy, _ = _ntfy(session=session)

    assert ntfy.send("clipboard", "Mix the flour and the eggs...", title="Pancakes")
    assert session.posted == [{"url": "https://ntfy.example.com",
                               "json": {"topic": "clipboard", "message": "Mix the flour and the eggs...",
                                        "tags": ["nova"], "title": "Pancakes"},
                               "headers": {"Authorization": "Bearer tk_secret"}}]


def test_ntfy_click_sent():
    session = FakeSession()
    ntfy, _ = _ntfy(session=session)

    assert ntfy.send("clipboard", "Your 2026 Wrapped is ready.", title="Wrapped",
                     click="https://nova.example.com/wrapped?key=2026")
    assert session.posted[0]["json"] == {"topic": "clipboard", "message": "Your 2026 Wrapped is ready.",
                                         "tags": ["nova"], "title": "Wrapped",
                                         "click": "https://nova.example.com/wrapped?key=2026"}


def test_no_link_no_click():
    session = FakeSession()
    ntfy, _ = _ntfy(session=session)

    assert ntfy.send("clipboard", "Hello", click="")
    assert "click" not in session.posted[0]["json"]


def test_a_click_is_sent_on_the_thread_send_soon_starts():
    session = FakeSession()
    ntfy, _ = _ntfy(session=session)

    sent = threading.Event()
    real = ntfy._try_send
    ntfy._try_send = lambda *args, **kwargs: (real(*args, **kwargs), sent.set())[0]
    ntfy.send_soon("clipboard", "Hello", title="Hi", click="https://nova.example.com/wrapped?key=2026")
    assert sent.wait(5)
    assert session.posted[0]["json"]["click"] == "https://nova.example.com/wrapped?key=2026"


class DroppingSession(FakeSession):
    """A server whose first `drops` posts have their connection reset, as on 21 November."""

    def __init__(self, drops):
        super().__init__()
        self.drops = drops

    def post(self, url, json=None, headers=None, timeout=None):
        self.posted.append({"url": url, "json": json, "headers": headers})
        if len(self.posted) <= self.drops:
            raise requests.ConnectionError("('Connection aborted.', ConnectionResetError(104, "
                                           "'Connection reset by peer'))")
        return FakeResponse(200)


class AnsweringSession(FakeSession):
    """A server which answers each post with the next of `answers`: a status, or an exception raised."""

    def __init__(self, *answers):
        super().__init__()
        self.answers = list(answers)

    def post(self, url, json=None, headers=None, timeout=None):
        self.posted.append({"url": url, "json": json, "headers": headers})
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return FakeResponse(answer)


RESET = requests.ConnectionError("('Connection aborted.', ConnectionResetError(104, 'Connection reset by peer'))")


def _sent_soon(ntfy, waits=None):
    """send_soon with an approval's click, waited for; gives whether it was sent in the end."""
    result = []
    done = threading.Event()
    real = ntfy._send_trying

    def trying(*args):
        result.append(real(*args))
        done.set()

    ntfy._send_trying = trying
    more = {} if waits is None else {"waits": waits}
    ntfy.send_soon("phone", "Remove 'Dentist'", title="Approve?", priority=4,
                   click="https://nova.example.ts.net/approve/0123456789abcdef0123456789abcdef", **more)
    assert done.wait(5)
    return result[0]


def _warnings(caplog):
    return [record for record in caplog.records if record.levelname in ("WARNING", "ERROR")]


@pytest.fixture
def quick_tries(monkeypatch):
    """send_soon's own waits between tries, made short."""
    monkeypatch.setattr(ntfy_module, "RETRY_WAITS", (0.01, 0.01))


def test_send_soon_tries_a_reset_again_and_delivers_one_message(quick_tries, caplog):
    # A download's word dropped by a reset, live on 15 December: tried again, it goes once.
    session = AnsweringSession(RESET, 200)
    ntfy, _ = _ntfy(session=session)
    with caplog.at_level("INFO", logger=ntfy_module.__name__):
        assert _sent_soon(ntfy) is True
    assert len(session.posted) == 2
    assert _warnings(caplog) == []


@pytest.mark.parametrize("failure", [RESET, requests.Timeout("made-up"), 503])
def test_send_soon_tries_three_times_in_all_and_logs_once(quick_tries, caplog, failure):
    session = AnsweringSession(failure)
    ntfy, _ = _ntfy(session=session)
    with caplog.at_level("INFO", logger=ntfy_module.__name__):
        assert _sent_soon(ntfy) is False
    assert len(session.posted) == 3
    assert len(_warnings(caplog)) == 1
    assert "0123456789abcdef" not in caplog.text


def test_send_soon_doesnt_try_a_refusal_again(quick_tries, caplog):
    session = AnsweringSession(403)
    ntfy, _ = _ntfy(session=session)
    assert _sent_soon(ntfy) is False
    assert len(session.posted) == 1
    assert len(_warnings(caplog)) == 1


def test_a_server_error_is_tried_again(quick_tries):
    session = AnsweringSession(502, 200)
    ntfy, _ = _ntfy(session=session)
    assert _sent_soon(ntfy) is True and len(session.posted) == 2


def test_send_trying_waits_and_tells_whether_it_got_there(quick_tries):
    # For who has a thread of its own already, and has to know.
    session = AnsweringSession(RESET, 200)
    ntfy, _ = _ntfy(session=session)
    assert ntfy.send_trying("phone", "Ready: the light", title="Helper", priority=ntfy_module.SILENT,
                            click="https://nova.example.com/jobs#1") is True
    assert len(session.posted) == 2
    session = AnsweringSession(503)
    ntfy, _ = _ntfy(session=session)
    assert ntfy.send_trying("phone", "Hello") is False and len(session.posted) == 3
    assert ntfy.send_trying("", "Hello") is False and len(session.posted) == 3


def test_no_topic_is_named_in_the_log_but_by_its_setting(quick_tries, caplog):
    # On a server anyone can use, a topic's name is all it takes to read what's sent to it.
    outcomes = ((200,), (RESET, 200), (RESET,), (403,))
    with caplog.at_level("DEBUG", logger=ntfy_module.__name__):
        for setting in ("phone", "reminders", "restarts", "none"):
            for answers in outcomes:
                ntfy, _ = _ntfy(session=AnsweringSession(*answers))
                ntfy.phone, ntfy.reminders, ntfy.restarts = "SECRET-1", "SECRET-2", "SECRET-3"
                topic = getattr(ntfy, setting, "SECRET-4")
                ntfy.send(topic, "Hello")
                ntfy.send_trying(topic, "Hello")
                ntfy._send_trying(topic, "Hello", "", 0, "", (), failed=lambda: 1 / 0)
        ntfy, _ = _ntfy(session=AnsweringSession(RESET))
        ntfy.phone = "SECRET-1"
        ntfy.stop()
        ntfy.send_trying("SECRET-1", "Hello")
    assert "SECRET" not in caplog.text
    for words in ("Sent to the phone's topic: 'Hello'", "Couldn't send to the phone's topic: ",
                  "Couldn't send to the reminders topic: ", "Couldn't send to the restarts topic: ",
                  "Couldn't send to a topic: ", "Nova stopped before trying again", "Trying to send to the phone's topic again",
                  "waiting on a message to the phone's topic"):
        assert words in caplog.text, words


def test_send_itself_tries_once(quick_tries):
    # Its callers wait on it, so it never waits to try again.
    session = AnsweringSession(RESET, 200)
    ntfy, _ = _ntfy(session=session)
    assert ntfy.send("phone", "Hello") is False and len(session.posted) == 1


def test_send_soon_tries_again_after_a_failure(caplog):
    session = DroppingSession(drops=1)
    ntfy, _ = _ntfy(session=session)
    with caplog.at_level("INFO", logger=ntfy_module.__name__):
        assert _sent_soon(ntfy, (0.01, 0.01)) is True
    assert len(session.posted) == 2
    # Sent in the end, so no failure is logged.
    assert not [record for record in caplog.records if record.getMessage().startswith("Couldn't send")]
    # The approval's address, with its id, is never in the log.
    assert "0123456789abcdef" not in caplog.text


def test_send_soon_gives_up_after_its_last_try(caplog):
    session = DroppingSession(drops=10)
    ntfy, _ = _ntfy(session=session)
    with caplog.at_level("INFO", logger=ntfy_module.__name__):
        assert _sent_soon(ntfy, (0.01, 0.01)) is False
    assert len(session.posted) == 3
    # Logged once, at the end.
    failures = [record for record in caplog.records if record.getMessage().startswith("Couldn't send")]
    assert len(failures) == 1 and "after 3 tries" in failures[0].getMessage()
    assert "0123456789abcdef" not in caplog.text
    # With no waits, one try only, as before.
    once = DroppingSession(drops=10)
    ntfy, _ = _ntfy(session=once)
    assert _sent_soon(ntfy, ()) is False and len(once.posted) == 1


def test_a_stop_ends_the_tries():
    session = DroppingSession(drops=10)
    ntfy, _ = _ntfy(session=session)
    ntfy.stop()
    assert _sent_soon(ntfy, (5, 5)) is False and len(session.posted) == 1


def test_whoever_counts_on_a_message_is_told_once_every_try_has_failed():
    # An approval waits on the phone: one whose notification never went must stop waiting for
    # an answer that can't come, rather than leave him staring at a phone for two minutes.
    for drops, told in ((10, ["ntfy-send"]), (1, [])):
        ntfy, _ = _ntfy(session=DroppingSession(drops=drops))
        failed = threading.Event()
        calls = []

        def gave_up():
            # On the sending thread, never the caller's, which may hold a lock of its own.
            calls.append(threading.current_thread().name)
            failed.set()

        ntfy.send_soon("phone", "Remove 'Dentist'", title="Approve?", waits=(0.01, 0.01), failed=gave_up)
        if told:
            assert failed.wait(5)
        else:
            time.sleep(0.2)
        assert calls == told
    # A stop is the brain going, not the phone failing: nobody is told.
    ntfy, _ = _ntfy(session=DroppingSession(drops=10))
    ntfy.stop()
    told = []
    ntfy.send_soon("phone", "Remove 'Dentist'", waits=(5, 5), failed=lambda: told.append(True))
    time.sleep(0.2)
    assert told == []



def _told(ntfy, topic, waits):
    """send_soon with a `failed` which notes the thread it was called on; waited for."""
    told = []
    done = threading.Event()
    real = ntfy._send_trying

    def trying(*args):
        real(*args)
        done.set()

    ntfy._send_trying = trying
    ntfy.send_soon(topic, "Remove 'Dentist'", title="Approve?", waits=waits,
                   failed=lambda: told.append(threading.current_thread().name))
    assert done.wait(5)
    return told


def test_whoever_counts_on_a_message_is_told_at_once_when_the_server_refuses_it():
    # A refusal (a 4xx) is never tried again, so there is no reason to wait to say so.
    session = AnsweringSession(403)
    ntfy, _ = _ntfy(session=session)
    assert _told(ntfy, "phone", (5, 5)) == ["ntfy-send"]
    assert len(session.posted) == 1


def test_whoever_counts_on_a_message_with_no_topic_to_go_to_is_told_and_nothing_is_sent():
    session = FakeSession()
    ntfy, _ = _ntfy(session=session)
    assert _told(ntfy, "", (5, 5)) == ["ntfy-send"]
    assert session.posted == []


def test_a_stop_while_waiting_to_try_again_tells_nobody():
    # The first try dropped, then Nova stops during the wait before the second.
    session = DroppingSession(drops=10)
    ntfy, _ = _ntfy(session=session)
    told = []
    ntfy.send_soon("phone", "Remove 'Dentist'", waits=(5, 5), failed=lambda: told.append(True))
    deadline = time.monotonic() + 5
    while not session.posted and time.monotonic() < deadline:
        time.sleep(0.01)
    ntfy.stop()
    time.sleep(0.2)
    assert len(session.posted) == 1 and told == []

def test_sending_says_when_it_didnt_work():
    ntfy, _ = _ntfy(session=FakeSession(posted_status=403))
    assert not ntfy.send("clipboard", "Hello")


def test_nothing_is_sent_with_no_network(monkeypatch):
    session = FakeSession()
    ntfy, _ = _ntfy(session=session)
    monkeypatch.setattr(ntfy_module.network, "online", lambda: False)
    assert not ntfy.send("clipboard", "Hello") and session.posted == []


def test_its_only_set_up_once_config_names_a_server(make_config):
    assert Ntfy.from_config(make_config(ntfy={"url": ""}), "tk_secret") is None
    made = Ntfy.from_config(make_config(ntfy={"url": "https://ntfy.example.com", "alerts": ["homelab"],
                                              "phone": "clipboard"}), "tk_secret")
    assert (made.url, made.alerts, made.phone, made.quiet_from) == ("https://ntfy.example.com", ["homelab"],
                                                                     "clipboard", "23:00")
    # What's not been heard is kept in the data folder.
    assert made.path == ntfy_module.ALERTS_FILE


def test_topics_and_night_changed_straight_away_leave_the_alerts_alone():
    # From the settings page, with no restart - while the alert topics, which ntfy is
    # listening to, wait for one.
    ntfy, _ = _ntfy(hour=22, minute=30)
    assert not ntfy.quiet()
    ntfy.retopic("my-phone", "", "restarts", "22:00", "06:30")

    assert (ntfy.phone, ntfy.reminders, ntfy.restarts) == ("my-phone", "", "restarts")
    assert (ntfy.quiet_from, ntfy.quiet_until) == ("22:00", "06:30") and ntfy.quiet()
    assert ntfy.alerts == ["homelab"]


# Kept with when each came

def test_alert_keeps_its_time():
    ntfy, _ = _ntfy()
    ntfy._received(_message(time=1700000000, id="a"))
    assert ntfy._kept[-1].at == 1700000000
    event = _message(id="b")
    del event["time"]
    ntfy._received(event)
    assert ntfy._kept[-1].at == NOW


def test_since_gives_alerts_after():
    ntfy, _ = _ntfy(clock=lambda: 300, says=False)
    for at in (100, 200, 300):
        ntfy._received(_message(time=at, id=f"id{at}"))
    assert [a.at for a in ntfy.since(200)] == [200, 300]
    # Copies, so a caller can't change what's kept.
    ntfy.since(200)[0].heard = True
    assert not ntfy._kept[1].heard


def test_kept_holds_a_hundred():
    ntfy, _ = _ntfy(says=False)
    for n in range(101):
        ntfy._received(_message(message=f"m{n}", id=f"id{n}"))
    assert len(ntfy._kept) == 100
    assert ntfy._kept[0].message == "m1"


def test_any_notifications_still_reads_only_the_latest_twenty():
    ntfy, _ = _ntfy(says=False)
    for n in range(30):
        ntfy._received(_message(message=f"m{n}", id=f"id{n}"))
    assert ntfy.unheard()["message"].startswith("20 notifications")


def test_old_file_without_times_loads(tmp_path):
    path = tmp_path / "alerts.json"
    path.write_text(json.dumps([{"topic": "homelab", "title": "Old", "message": "m", "priority": 3, "heard": True}]))
    ntfy, _ = _ntfy(path=str(path))
    assert ntfy._kept[0].at == 0.0
    assert ntfy.since(1) == []
