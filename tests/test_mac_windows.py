"""
Mac Windows Test
Checks which apps the Mac satellite lists, quits, hides and brings to the front, against
a fake of the few Cocoa calls it makes - the Mac itself is never asked.
"""

import logging
from types import SimpleNamespace

import pytest

from voice_assistant import mac_windows

NOVA_PID = 100


class FakeCocoa:
    """Stands in for mac_windows._Cocoa: some running apps, which own a window, and which is in front."""

    def __init__(self, apps, windowed=None, front=None):
        # (pid, own name, bundle id), with each .app's name in files and the hidden ones in hidden.
        self.running = list(apps)
        self.files = {}
        self.hidden = set()
        self.windowed = set(windowed if windowed is not None else (pid for pid, _, _ in apps))
        self.in_front = front
        self.calls = []
        self.trusted = True
        self.browser = None
        # Apps which start once this many looks have been had, as (after, app).
        self.later = []
        self.looks = 0

    def apps(self):
        self.looks += 1
        for after, app in list(self.later):
            if self.looks > after:
                self.running.append(app)
                self.windowed.add(app[0])
                self.later.remove((after, app))
        return [(pid, name, bundle, self.files.get(pid, ""), pid in self.hidden) for pid, name, bundle in self.running]

    def with_windows(self):
        return set(self.windowed)

    def front(self):
        return self.in_front

    def own_pid(self):
        return NOVA_PID

    def terminate(self, pid):
        self.calls.append(("terminate", pid))
        return True

    def hide(self, pid):
        self.calls.append(("hide", pid))
        return True

    def activate(self, pid):
        self.calls.append(("activate", pid))
        return True

    def close_front_window(self, pid):
        if not self.trusted:
            raise PermissionError("Nova may not use the Accessibility API")
        self.calls.append(("close_front_window", pid))
        return True

    def open_bundle(self, bundle_id):
        self.calls.append(("open_bundle", bundle_id))

    def open_url(self, url):
        self.calls.append(("open_url", url))

    def default_browser(self):
        return self.browser


@pytest.fixture
def cocoa(monkeypatch):
    """Gives mac_windows a fake Cocoa holding the apps a test puts in it."""
    def make(apps, windowed=None, front=None):
        fake = FakeCocoa(apps, windowed, front)
        monkeypatch.setattr(mac_windows, "_api", fake)
        monkeypatch.setattr(mac_windows, "FRONT_EVERY", 0)
        monkeypatch.setattr(mac_windows, "BROWSER_SETTLE", 0)
        return fake
    return make


NOVA = (NOVA_PID, "Python", mac_windows.OWN_BUNDLE)
FINDER = (200, "Finder", "com.apple.finder")
SAFARI = (300, "Safari", "com.apple.Safari")
CODE = (400, "Code", "com.microsoft.VSCode")
NOTES = (500, "Notes", "com.apple.Notes")
FIREFOX = (600, "Firefox", "org.mozilla.firefox")


def test_open_windows_are_named_once_in_order(cocoa):
    # Notes runs without a window; Finder and Nova are never listed.
    cocoa([NOVA, FINDER, SAFARI, CODE, NOTES, (301, "Safari", "com.apple.Safari")], windowed={100, 200, 300, 301, 400})
    assert mac_windows.open_windows() == ["Code", "Safari"]


def test_close_quits_the_app_politely(cocoa):
    fake = cocoa([NOVA, FINDER, SAFARI, CODE])
    assert mac_windows.close("safari") == "Safari"
    # By the last part of its bundle id too.
    assert mac_windows.close("VS Code") is None
    assert mac_windows.close("vscode") == "Code"
    assert fake.calls == [("terminate", 300), ("terminate", 400)]
    # Never Nova, never Finder.
    assert mac_windows.close("Finder") is None
    assert mac_windows.close("Python") is None
    assert mac_windows.close("nova") is None
    assert all(call[0] == "terminate" for call in fake.calls) and len(fake.calls) == 2


def test_a_hidden_app_is_listed_and_closed(cocoa):
    # Hidden, it has no window to list, on screen or off.
    fake = cocoa([SAFARI, CODE], windowed={300})
    fake.hidden.add(400)
    assert mac_windows.open_windows() == ["Code", "Safari"]
    assert mac_windows.close("Code") == "Code"
    assert fake.calls == [("terminate", 400)]


def test_an_app_is_named_by_its_app_as_the_catalogue_names_it(cocoa):
    fake = cocoa([NOTES, CODE], front=400)
    fake.files[400] = "Visual Studio Code"
    assert mac_windows.open_windows() == ["Notes", "Visual Studio Code"]
    # By the .app's name, its own, and its bundle id's last part.
    assert mac_windows.close("visual studio code") == "Visual Studio Code"
    assert mac_windows.close("Code") == "Visual Studio Code"
    assert mac_windows.hide("vscode") == "Visual Studio Code"
    assert mac_windows.close_front() == "Visual Studio Code"
    assert fake.calls == [("terminate", 400), ("terminate", 400), ("hide", 400), ("close_front_window", 400)]


def test_close_of_something_not_open_is_none(cocoa):
    fake = cocoa([SAFARI])
    assert mac_windows.close("Steam") is None
    assert mac_windows.close("") is None
    assert fake.calls == []


def test_close_front_closes_the_front_window(cocoa):
    fake = cocoa([NOVA, SAFARI, CODE], front=400)
    assert mac_windows.close_front() == "Code"
    # Its window, never the app quit.
    assert fake.calls == [("close_front_window", 400)]


def test_close_front_without_accessibility_raises_permission_error(cocoa):
    fake = cocoa([SAFARI], front=300)
    fake.trusted = False
    with pytest.raises(PermissionError):
        mac_windows.close_front()
    assert fake.calls == []


def test_a_front_window_which_wont_close_is_none(cocoa):
    fake = cocoa([SAFARI], front=300)
    fake.close_front_window = lambda pid: False
    assert mac_windows.close_front() is None


@pytest.mark.parametrize("front", [None, NOVA_PID, 200, 999])
def test_nova_in_front_is_nothing_to_close(cocoa, front):
    # Nothing in front, Nova, Finder's desktop, or something which isn't a regular app.
    fake = cocoa([NOVA, FINDER, SAFARI], front=front)
    assert mac_windows.close_front() is None
    assert mac_windows.hide_front() is None
    assert fake.calls == []


def test_hide_and_hide_front(cocoa):
    fake = cocoa([NOVA, FINDER, SAFARI, CODE], front=300)
    assert mac_windows.hide("code") == "Code"
    # Hidden, it has no window on screen, but saying it twice says the same.
    fake.windowed.discard(400)
    assert mac_windows.hide("Code") == "Code"
    assert mac_windows.hide("Steam") is None
    assert mac_windows.hide_front() == "Safari"
    assert fake.calls == [("hide", 400), ("hide", 400), ("hide", 300)]


def test_finder_is_hidden_by_name_but_never_closed(cocoa):
    # Hiding Finder by name only hides its windows; "hide this" over the desktop stays nothing.
    fake = cocoa([NOVA, FINDER, SAFARI], front=200)
    assert mac_windows.hide("Finder") == "Finder"
    assert mac_windows.close("Finder") is None
    assert mac_windows.hide_front() is None
    assert fake.calls == [("hide", 200)]


class FakeRunning:
    """An NSRunningApplication whose hide() answers NO, as macOS 27's does even when it hides."""

    def __init__(self, hidden=False, hides_after=1):
        self.hidden, self.hides_after, self.checks, self.asked = hidden, hides_after, 0, 0

    def hide(self):
        self.asked += 1
        return False

    def isHidden(self):
        if self.asked and not self.hidden:
            self.checks += 1
            self.hidden = self.hides_after is not None and self.checks > self.hides_after
        return self.hidden


def _cocoa_with(app):
    api = mac_windows._Cocoa.__new__(mac_windows._Cocoa)
    api._app = lambda pid: app
    return api


def test_hide_trusts_whether_it_hid_not_what_hide_answers(monkeypatch):
    monkeypatch.setattr(mac_windows, "HIDE_EVERY", 0)
    # It hides a moment after being asked, though hide() said NO.
    app = FakeRunning(hides_after=2)
    assert _cocoa_with(app).hide(300) is True
    assert app.asked == 1
    # Already hidden counts, without asking again.
    app = FakeRunning(hidden=True)
    assert _cocoa_with(app).hide(300) is True
    assert app.asked == 0
    # One which never hides, or isn't running, doesn't.
    monkeypatch.setattr(mac_windows, "HIDE_WAIT", 0.05)
    assert _cocoa_with(FakeRunning(hides_after=None)).hide(300) is False
    assert _cocoa_with(None).hide(300) is False


def test_a_web_address_opens_as_a_url_and_an_app_by_its_bundle(cocoa):
    fake = cocoa([])
    mac_windows.start("https://example.com/page")
    mac_windows.start("com.apple.Safari")
    mac_windows.start("HTTPS://example.com")
    assert fake.calls == [("open_url", "https://example.com/page"), ("open_bundle", "com.apple.Safari"),
                          ("open_url", "HTTPS://example.com")]


def test_a_start_which_fails_raises_os_error(cocoa):
    fake = cocoa([])

    def fails(bundle_id):
        raise OSError("open failed")

    fake.open_bundle = fails
    with pytest.raises(OSError):
        mac_windows.start("com.example.gone")


def test_ready_to_open_notes_the_running_apps_and_never_raises(cocoa):
    fake = cocoa([NOVA, SAFARI])
    assert mac_windows.ready_to_open() == frozenset({NOVA_PID, 300})

    def fails():
        raise OSError("/Users/someone")

    fake.apps = fails
    assert mac_windows.ready_to_open() == frozenset()


def test_bring_to_front_activates_the_new_app(cocoa):
    fake = cocoa([NOVA, SAFARI], front=300)
    before = mac_windows.ready_to_open()
    fake.later.append((2, CODE))
    assert mac_windows.bring_to_front(before) is True
    assert fake.calls == [("activate", 400)]


def test_a_new_app_is_brought_forward_only_once_it_shows_a_window(cocoa):
    fake = cocoa([SAFARI])
    before = mac_windows.ready_to_open()
    fake.running.append(CODE)
    assert mac_windows.bring_to_front(before, wait=0) is False
    assert fake.calls == []


def test_bring_to_front_falls_back_to_the_browser(cocoa):
    fake = cocoa([NOVA, FIREFOX, SAFARI], front=300)
    fake.browser = "org.mozilla.firefox"
    before = mac_windows.ready_to_open()
    assert mac_windows.bring_to_front(before, browser=True, wait=5) is True
    assert fake.calls == [("activate", 600)]


def test_nothing_new_brings_nothing_forward_and_never_raises(cocoa, caplog):
    fake = cocoa([SAFARI])
    before = mac_windows.ready_to_open()
    assert mac_windows.bring_to_front(before, wait=0) is False

    def fails():
        raise OSError("/Users/someone")

    fake.apps = fails
    with caplog.at_level(logging.WARNING):
        assert mac_windows.bring_to_front(before) is False
    assert "OSError" in caplog.text and "someone" not in caplog.text
    assert fake.calls == []


def test_set_installed_does_nothing(cocoa):
    cocoa([SAFARI])
    mac_windows.set_installed([{"id": "a", "name": "Game", "kind": "app", "folder": "/Games/Game"}])
    assert mac_windows.open_windows() == ["Safari"]


def test_load_is_false_off_a_mac(monkeypatch):
    monkeypatch.setattr(mac_windows, "_api", None)
    monkeypatch.setattr(mac_windows.sys, "platform", "linux")
    assert mac_windows.load() is False
    assert mac_windows._api is None


def test_a_minimised_window_counts_and_a_tiny_one_doesnt():
    # _Cocoa's own window list, against a fake of Quartz's.
    asked = []

    def window_list(options, relative_to):
        asked.append(options)
        return [
            # A minimised window, which an on-screen-only list would miss.
            {"pid": 300, "layer": 0, "bounds": {"Width": 800, "Height": 600}},
            # A menu bar extra, above the normal level, and an app's empty, unseen window.
            {"pid": 400, "layer": 25, "bounds": {"Width": 800, "Height": 600}},
            {"pid": 500, "layer": 0, "bounds": {"Width": 0, "Height": 0}},
            {"pid": 600, "layer": 0, "bounds": {"Width": 1, "Height": 1}},
        ]

    quartz = SimpleNamespace(kCGWindowListOptionAll=0, kCGWindowListOptionOnScreenOnly=1,
                             kCGWindowListExcludeDesktopElements=16, kCGNullWindowID=0,
                             kCGWindowOwnerPID="pid", kCGWindowLayer="layer", kCGWindowBounds="bounds",
                             CGWindowListCopyWindowInfo=window_list)
    api = mac_windows._Cocoa.__new__(mac_windows._Cocoa)
    api._quartz = quartz
    assert api.with_windows() == {300}
    # Every window, not only those on screen.
    assert asked == [16]
