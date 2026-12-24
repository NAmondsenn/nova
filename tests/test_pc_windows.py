"""
PC Windows Test
Checks which windows the PC satellite lists, closes and brings to the front, against a
fake of the few Windows calls it makes - Windows itself is never asked.
"""

import logging
import os
from types import SimpleNamespace

import pytest

from voice_assistant import pc_windows

SELF = os.getpid()


class FakeWindows:
    """Stands in for pc_windows._Win32: some windows, each with its class, process and exe, front first."""

    def __init__(self, windows, front=0):
        # hwnd: (class, pid, exe path)
        self.shown = dict(windows)
        self.front = front
        self.descriptions = {}
        # The id Windows has for a Store app's process, by process.
        self.app_ids = {}
        self.closed = []
        self.minimised = []
        self.raised = []
        self.restored = []
        self.attached = []
        self.allowed = 0
        self.iconic = set()
        # Whether SetForegroundWindow works without the input attached, and with it.
        self.refuse_alone = False
        self.joined = False
        self.browser = None
        self.started = []
        # Windows which appear once this many looks have been had, as (hwnd, entry).
        self.later = []
        self.looks = 0
        # Windows Windows won't let Nova close or minimise: a program running as administrator's,
        # when Nova isn't.
        self.refused = set()

    def windows(self):
        self.looks += 1
        for after, hwnd, entry in list(self.later):
            if self.looks > after:
                self.shown[hwnd] = entry
                self.later.remove((after, hwnd, entry))
        return list(self.shown)

    def window_class(self, hwnd):
        return self.shown.get(hwnd, ("Desktop", 0, ""))[0]

    def pid(self, hwnd):
        return self.shown.get(hwnd, ("", 0, ""))[1]

    def exe(self, pid):
        return next((path for _, each, path in self.shown.values() if each == pid), None)

    def description(self, path):
        return self.descriptions.get(path)

    def app_id(self, pid):
        return self.app_ids.get(pid)

    def foreground(self):
        return self.front

    def post_close(self, hwnd):
        if hwnd in self.refused:
            return False
        self.closed.append(hwnd)
        return True

    def minimise(self, hwnd):
        # As ShowWindow does, whether the window was shown before, not whether it worked.
        self.minimised.append(hwnd)
        if hwnd not in self.refused:
            self.iconic.add(hwnd)
        return True

    def allow_foreground(self):
        self.allowed += 1

    def is_iconic(self, hwnd):
        return hwnd in self.iconic

    def restore(self, hwnd):
        self.restored.append(hwnd)

    def set_foreground(self, hwnd):
        if self.refuse_alone and not self.joined:
            return False
        self.raised.append(hwnd)
        return True

    def thread_of(self, hwnd):
        return 500 if hwnd else 0

    def own_thread(self):
        return 7

    def attach(self, attach, to, on):
        self.attached.append((attach, to, on))
        self.joined = on
        return True

    def start(self, target):
        self.started.append(target)

    def default_browser(self):
        return self.browser


@pytest.fixture
def windows(monkeypatch):
    """Gives pc_windows a fake Windows holding the windows a test puts in it."""
    def make(entries, front=0):
        fake = FakeWindows(entries, front)
        monkeypatch.setattr(pc_windows, "_api", fake)
        monkeypatch.setattr(pc_windows, "_names", {})
        monkeypatch.setattr(pc_windows, "_installed", [])
        monkeypatch.setattr(pc_windows, "_start_names", {})
        monkeypatch.setattr(pc_windows, "FRONT_EVERY", 0)
        monkeypatch.setattr(pc_windows, "BROWSER_SETTLE", 0)
        return fake
    return make


DESKTOP = (10, ("Progman", 4000, r"C:\Windows\explorer.exe"))
TASKBAR = (11, ("Shell_TrayWnd", 4000, r"C:\Windows\explorer.exe"))
FOLDER = (12, ("CabinetWClass", 4000, r"C:\Windows\explorer.exe"))
START = (13, ("Windows.UI.Core.CoreWindow", 4100, r"C:\Windows\SystemApps\StartMenuExperienceHost.exe"))
NOVA = (14, ("Nova", SELF, r"C:\Nova\venv\Scripts\pythonw.exe"))
DISCORD = (20, ("Chrome_WidgetWin_1", 5000, r"C:\Users\x\AppData\Local\Discord\app-1\Discord.exe"))
DISCORD_TOO = (21, ("Chrome_WidgetWin_1", 5000, r"C:\Users\x\AppData\Local\Discord\app-1\Discord.exe"))
NOTEPAD = (30, ("Notepad", 6000, r"C:\Windows\notepad.exe"))
FIREFOX = (40, ("MozillaWindowClass", 7000, r"C:\Program Files\Mozilla Firefox\firefox.exe"))


def test_open_windows_names_programs_once_never_the_shell_or_nova(windows):
    fake = windows(dict([DESKTOP, TASKBAR, START, NOVA, DISCORD, DISCORD_TOO, NOTEPAD]))
    fake.descriptions[r"C:\Windows\notepad.exe"] = "Notepad"
    # Discord's exe says nothing of itself, so it's named after the exe.
    assert pc_windows.open_windows() == ["Discord", "Notepad"]


def test_close_never_the_shell_or_self(windows):
    fake = windows(dict([DESKTOP, TASKBAR, START, NOVA, DISCORD, DISCORD_TOO]))
    assert pc_windows.close("explorer") is None
    assert pc_windows.close("Windows Explorer") is None
    assert pc_windows.close("pythonw") is None
    assert pc_windows.close("StartMenuExperienceHost") is None
    assert fake.closed == []
    # Every window of the program asked for, and only as its X would.
    assert pc_windows.close("discord") == "Discord"
    assert fake.closed == [20, 21]


def test_close_matches_the_exe_name_as_well_as_the_description(windows):
    fake = windows(dict([NOTEPAD]))
    fake.descriptions[r"C:\Windows\notepad.exe"] = "Notepad Editor"
    assert pc_windows.close("notepad") == "Notepad Editor"
    assert fake.closed == [30]


FORTNITE = (50, ("UnrealWindow", 8000, r"D:\Gaming\Fortnite\FortniteGame\Binaries\Win64"
                                          r"\FortniteClient-Win64-Shipping.exe"))


def test_a_games_window_is_named_and_closed_by_its_name_in_the_list(windows):
    fake = windows(dict([FORTNITE, NOTEPAD]))
    fake.descriptions[FORTNITE[1][2]] = "FortniteClient-Win64-Shipping"
    pc_windows.set_installed([{"id": "a", "name": "Fortnite", "kind": "epic", "folder": "d:/gaming/fortnite"},
                              {"id": "b", "name": "Notepad", "kind": "app"},
                              # A folder only starting the same isn't the game's.
                              {"id": "c", "name": "Fort", "kind": "steam", "folder": r"D:\Gaming\Fort"}])
    assert pc_windows.open_windows() == ["Fortnite", "notepad"]
    assert pc_windows.close("fortnite") == "Fortnite"
    assert fake.closed == [50]
    # Its own name still closes it too.
    assert pc_windows.close("FortniteClient-Win64-Shipping") == "Fortnite"
    assert fake.closed == [50, 50]


def test_a_window_is_named_and_closed_as_the_start_menu_names_it(windows):
    # Snipping Tool's exe calls itself "SnippingTool.exe", and so "Snipping Tool isn't open."
    snip, paint = r"C:\Program Files\WindowsApps\Snip_1\SnippingTool.exe", r"C:\Tools\Paint\pp.exe"
    fake = windows(dict([(20, ("Snip", 100, snip)), (21, ("Paint", 101, paint)), (22, ("Pad", 102, r"C:\Other\pad.exe"))]))
    fake.descriptions = {snip: "SnippingTool.exe", paint: "PP Launcher"}
    fake.app_ids = {100: "Snip_8wekyb!App"}
    assert pc_windows.open_windows() == ["pad", "PP Launcher", "SnippingTool.exe"]
    pc_windows.set_installed([
        {"name": "Snipping Tool", "target": "shell:AppsFolder\\snip_8wekyb!App"},
        {"name": "Pixel Painter", "target": "shell:AppsFolder\\{6D809377-6AF0-444B-8957-A3773F02200E}\\Paint\\pp.exe"},
        {"name": "Some Game", "target": "steam://rungameid/1"}, {"name": "No target"}])
    assert pc_windows.open_windows() == ["pad", "Pixel Painter", "Snipping Tool"]
    assert pc_windows.close("Snipping Tool") == "Snipping Tool" and fake.closed == [20]
    # Its own name still does.
    assert pc_windows.close("PP Launcher") == "Pixel Painter" and fake.closed == [20, 21]


def test_a_folder_is_file_explorers_window_and_closes(windows):
    fake = windows(dict([FOLDER, TASKBAR, DESKTOP]), front=12)
    fake.descriptions = {r"C:\Windows\explorer.exe": "Windows Explorer"}
    assert pc_windows.open_windows() == ["File Explorer"]
    assert pc_windows.close("File Explorer") == "File Explorer"
    assert pc_windows.hide("File Explorer") == "File Explorer"
    assert pc_windows.close_front() == "File Explorer"
    # Only the folder's window: never the taskbar or the desktop, which are Explorer's too.
    assert fake.closed == [12, 12] and fake.minimised == [12]


def test_close_of_something_not_open_closes_nothing(windows):
    fake = windows(dict([NOTEPAD]))
    assert pc_windows.close("Steam") is None
    assert fake.closed == []


TASK_MANAGER = (50, ("TaskManagerWindow", 8000, r"C:\Windows\System32\Taskmgr.exe"))


def test_a_program_windows_wont_let_nova_close_is_refused_not_missing(windows):
    # Task Manager runs as administrator on an administrator's account, and Windows refuses an
    # ordinary program's WM_CLOSE to it: it was answered as not open, while it sat on the screen.
    fake = windows(dict([NOTEPAD, TASK_MANAGER]))
    fake.descriptions[r"C:\Windows\System32\Taskmgr.exe"] = "Task Manager"
    fake.refused.add(50)
    with pytest.raises(pc_windows.Refused) as refused:
        pc_windows.close("task manager")
    assert refused.value.name == "Task Manager" and fake.closed == []
    # One window of several closed is a close.
    fake.shown[51] = TASK_MANAGER[1]
    fake.refused = {50}
    assert pc_windows.close("Task Manager") == "Task Manager" and fake.closed == [51]


def test_a_program_windows_wont_let_nova_minimise_is_refused_not_hidden(windows):
    # ShowWindow says whether the window was shown before, not whether it minimised: so it was
    # answered as hidden while it stayed where it was. Looked at afterwards instead.
    fake = windows(dict([NOTEPAD, TASK_MANAGER]))
    fake.descriptions[r"C:\Windows\System32\Taskmgr.exe"] = "Task Manager"
    fake.refused.add(50)
    with pytest.raises(pc_windows.Refused) as refused:
        pc_windows.hide("task manager")
    assert refused.value.name == "Task Manager"
    assert pc_windows.hide("notepad") == "notepad"


@pytest.mark.parametrize("front", [0, 10, 11, 13, 14])
def test_close_front_never_desktop(windows, front):
    # Nothing in front, the desktop, the taskbar, the Start menu, or Nova itself.
    fake = windows(dict([DESKTOP, TASKBAR, START, NOVA, NOTEPAD]), front=front)
    assert pc_windows.close_front() is None
    assert fake.closed == []


def test_close_front_closes_the_program_in_front(windows):
    fake = windows(dict([DESKTOP, NOTEPAD, DISCORD]), front=30)
    assert pc_windows.close_front() == "notepad"
    assert fake.closed == [30]


def test_hide_minimises_every_window_of_the_program_and_closes_none(windows):
    fake = windows(dict([DESKTOP, NOTEPAD, DISCORD]))
    assert pc_windows.hide("discord") == "Discord"
    assert fake.minimised == [20]
    assert fake.closed == []
    # A window already minimised still counts, so saying it twice says the same.
    fake.iconic.add(20)
    assert pc_windows.hide("Discord") == "Discord"
    assert fake.minimised == [20, 20]


def test_hide_of_something_not_open_minimises_nothing(windows):
    fake = windows(dict([NOTEPAD]))
    assert pc_windows.hide("Steam") is None
    assert fake.minimised == []


@pytest.mark.parametrize("front", [0, 10, 11, 13, 14])
def test_hide_front_never_desktop(windows, front):
    # Nothing in front, the desktop, the taskbar, the Start menu, or Nova itself.
    fake = windows(dict([DESKTOP, TASKBAR, START, NOVA, NOTEPAD]), front=front)
    assert pc_windows.hide_front() is None
    assert fake.minimised == []


def test_hide_front_minimises_the_program_in_front(windows):
    fake = windows(dict([DESKTOP, NOTEPAD, DISCORD]), front=30)
    assert pc_windows.hide_front() == "notepad"
    assert fake.minimised == [30]
    assert fake.closed == []


def test_ready_to_open_lets_what_opens_take_the_front(windows):
    fake = windows(dict([NOTEPAD]))
    assert pc_windows.ready_to_open() == frozenset({30})
    assert fake.allowed == 1


def test_a_new_window_is_brought_to_the_front_restored(windows):
    fake = windows(dict([NOTEPAD]), front=30)
    before = pc_windows.ready_to_open()
    fake.later.append((2, 20, DISCORD[1]))
    fake.iconic.add(20)
    assert pc_windows.bring_to_front(before) is True
    assert fake.restored == [20] and fake.raised == [20]
    assert fake.attached == []


def test_a_refused_front_is_tried_again_with_the_input_joined_then_let_go(windows):
    fake = windows(dict([NOTEPAD]), front=30)
    before = pc_windows.ready_to_open()
    fake.later.append((0, 20, DISCORD[1]))
    fake.refuse_alone = True
    assert pc_windows.bring_to_front(before) is True
    assert fake.raised == [20]
    assert fake.attached == [(500, 7, True), (500, 7, False)]


def test_a_browser_already_open_has_its_window_raised(windows):
    fake = windows(dict([NOTEPAD, FIREFOX]), front=30)
    fake.browser = "firefox.exe"
    before = pc_windows.ready_to_open()
    assert pc_windows.bring_to_front(before, browser=True, wait=5) is True
    assert fake.raised == [40]


def test_nothing_new_raises_nothing_and_gives_up(windows, caplog):
    fake = windows(dict([NOTEPAD]))
    before = pc_windows.ready_to_open()
    with caplog.at_level(logging.INFO):
        assert pc_windows.bring_to_front(before, wait=0) is False
    assert fake.raised == []


def test_bringing_to_the_front_never_raises(windows, caplog):
    fake = windows(dict([NOTEPAD]))

    def fails():
        raise OSError(r"C:\Users\someone")

    fake.windows = fails
    with caplog.at_level(logging.WARNING):
        assert pc_windows.bring_to_front(frozenset()) is False
    assert "OSError" in caplog.text and "someone" not in caplog.text


def test_off_windows_nothing_loads(monkeypatch):
    monkeypatch.setattr(pc_windows, "_api", None)
    monkeypatch.setattr(pc_windows.sys, "platform", "linux")
    assert pc_windows.load() is False


class FakeUser32:
    """The few calls _Win32.pid makes: each window's class, title and process, and the frame it is in."""

    def __init__(self, windows):
        # hwnd: [class, title, pid, the frame it's in or None]
        self.shown = windows

    def GetWindowThreadProcessId(self, hwnd, pid):
        pid.value = self.shown[hwnd][2]

    def GetClassNameW(self, hwnd, buffer, size):
        buffer.value = self.shown[hwnd][0]

    def GetWindowTextW(self, hwnd, buffer, size):
        buffer.value = self.shown[hwnd][1]

    def _give(self, each, frame):
        for hwnd, window in list(self.shown.items()):
            if window[3] == frame and not each(hwnd, 0):
                break

    def EnumChildWindows(self, hwnd, each, _):
        self._give(each, hwnd)

    def EnumWindows(self, each, _):
        self._give(each, None)


@pytest.fixture
def store_apps():
    """A _Win32 over FakeUser32, with Calculator (process 7) and Photos (8) in frames of the frame host (5)."""
    core, frame = pc_windows._Win32.CORE_WINDOW, "ApplicationFrameWindow"
    api = object.__new__(pc_windows._Win32)
    api._user32 = FakeUser32({50: [frame, "Calculator", 5, None], 70: [core, "Calculator", 7, 50],
                              60: [frame, "Photos", 5, None], 80: [core, "Photos", 8, 60]})
    api._ctypes = SimpleNamespace(byref=lambda pid: pid, create_unicode_buffer=lambda size: SimpleNamespace(value=""))
    api._wintypes = SimpleNamespace(DWORD=lambda: SimpleNamespace(value=0))
    api._each = lambda function: function
    api._framed = {}
    api.exes = {5: r"C:\Windows\ApplicationFrameHost.exe", 7: r"C:\Apps\CalculatorApp.exe", 8: r"C:\Apps\Photos.exe"}
    api.exe = api.exes.get
    return api


def test_a_hidden_store_app_is_still_known_by_its_own_name(store_apps):
    # Windows takes a minimised Store app's window out of its frame, and "close Calculator"
    # straight after "hide this" answered "Calculator isn't open."
    assert store_apps.pid(50) == 7 and store_apps.pid(60) == 8
    store_apps._user32.shown[70][3] = None
    assert store_apps.pid(50) == 7
    # With no window of its own left at all, as it was last seen.
    del store_apps._user32.shown[70]
    assert store_apps.pid(50) == 7
    # But never by a process which has gone, or whose number another program has now.
    store_apps.exes[7] = r"C:\Apps\Other.exe"
    assert store_apps.pid(50) == 5


def test_a_store_app_first_seen_hidden_is_known_by_its_title(store_apps):
    store_apps._user32.shown[70][3] = store_apps._user32.shown[80][3] = None
    assert store_apps.pid(50) == 7 and store_apps.pid(60) == 8


def test_the_id_windows_has_for_a_store_app_is_read_and_none_for_any_other(store_apps):
    closed = []

    def id_of(handle, length, buffer):
        if handle != 7:
            return 15700  # What Windows answers for a process which isn't a Store app's.
        buffer.value = "Calculator_8wekyb!App"
        return 0
    store_apps._kernel32 = SimpleNamespace(OpenProcess=lambda access, inherit, pid: pid if pid != 9 else 0,
                                           GetApplicationUserModelId=id_of, CloseHandle=closed.append)
    store_apps._wintypes.UINT = lambda value: SimpleNamespace(value=value)
    assert [store_apps.app_id(pid) for pid in (7, 8, 9)] == ["Calculator_8wekyb!App", None, None]
    assert closed == [7, 8]
