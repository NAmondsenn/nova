"""
PC Volume Test
Checks how the PC satellite changes Windows' own volume and mute, against a fake of Core
Audio's endpoint - comtypes is never imported: it's only on the PC.
"""

import ctypes
import sys
import threading
import time
import types

import pytest

from voice_assistant import pc_volume, remote
from voice_assistant.pc_volume import CantBeMuted, SystemVolume


class FakeEndpoint:
    """An endpoint's volume, as 0 to 1, its mute and its name - noting the thread each call is made on."""

    def __init__(self, level=0.4, muted=False, id="desk"):
        self._level = level
        self._muted = muted
        self.id = id
        self.threads = set()

    def level(self):
        self.threads.add(threading.current_thread().name)
        return self._level

    def set_level(self, level):
        self.threads.add(threading.current_thread().name)
        self._level = level

    def muted(self):
        self.threads.add(threading.current_thread().name)
        return self._muted

    def set_mute(self, mute):
        self.threads.add(threading.current_thread().name)
        self._muted = mute


class FakeCoreAudio:
    """Core Audio with one output and its microphones by name, one of them the default; any may be away."""

    def __init__(self, endpoint, microphone=None):
        self.made_on = threading.current_thread().name
        self._endpoint = endpoint
        self.inputs = {} if microphone is None else {microphone.id: microphone}
        self.default = None if microphone is None else microphone.id
        # The default for calls, where Windows has another for them than the default device.
        self.communications = None
        self.away = set()

    def endpoint(self):
        return self._endpoint

    def microphone(self):
        if self.default is None:
            raise OSError("no microphone")
        return self.inputs[self.default]

    def microphones(self):
        both = [self.microphone()]
        if self.communications not in (None, self.default):
            both.append(self.inputs[self.communications])
        return both

    def microphone_named(self, id):
        if id == "":
            return self.microphone()
        if id in self.away or id not in self.inputs:
            raise OSError("not there now")
        return self.inputs[id]


@pytest.fixture
def endpoint():
    return FakeEndpoint()


@pytest.fixture
def microphone():
    return FakeEndpoint(level=0.8)


@pytest.fixture
def volume(endpoint, microphone):
    made = SystemVolume(lambda: FakeCoreAudio(endpoint, microphone))
    yield made
    made.close()


def test_a_level_is_set_and_kept_to_0_to_100(volume, endpoint):
    assert volume.change(level=30) == {"level": 30, "muted": False}
    assert volume.change(level=140) == {"level": 100, "muted": False}
    assert volume.change(level=-5) == {"level": 0, "muted": False}


def test_up_and_down_move_by_the_step_given_or_ten(volume, endpoint):
    assert volume.change(direction="up", step=5) == {"level": 45, "muted": False}
    assert volume.change(direction="down") == {"level": 35, "muted": False}
    endpoint._level = 0.97
    assert volume.change(direction="up", step=10) == {"level": 100, "muted": False}


def test_a_level_or_direction_change_also_unmutes(volume, endpoint):
    endpoint._muted = True
    assert volume.change(direction="up") == {"level": 50, "muted": False}
    endpoint._muted = True
    assert volume.change(level=20) == {"level": 20, "muted": False}


def test_mute_and_unmute_leave_the_level(volume, endpoint):
    assert volume.change(mute=True) == {"level": 40, "muted": True}
    assert volume.change(mute=False) == {"level": 40, "muted": False}


def test_nothing_asked_only_says_what_it_is(volume, endpoint):
    endpoint._muted = True
    assert volume.change() == {"level": 40, "muted": True}


def test_core_audio_is_only_used_on_its_own_thread(volume, endpoint):
    volume.change(level=50)
    volume.change(direction="down")
    assert volume._backend.made_on == "windows-volume"
    assert endpoint.threads == {"windows-volume"}


def test_a_failure_is_raised_to_the_caller(endpoint):
    def broken():
        raise OSError("no output device")

    endpoint.level = broken
    made = SystemVolume(lambda: FakeCoreAudio(endpoint))
    try:
        with pytest.raises(OSError):
            made.change(direction="up")
    finally:
        made.close()


def test_a_backend_whose_package_is_missing_leaves_no_volume_and_isnt_tried_again(caplog):
    tries = []

    def missing():
        tries.append(1)
        raise ImportError("No module named 'comtypes'")

    made = SystemVolume(missing)
    try:
        assert made.available is False
        with pytest.raises(RuntimeError):
            made.change(level=10)
        assert len(tries) == 1
        assert "The computer's volume can't be reached here, so Nova can't change it (ImportError)" in caplog.text
    finally:
        made.close()


# Started with no speaker connected, or with a first call which fails: nothing is lost for the
# run. The volume is made without asking for a device, each device is looked up at each use,
# and a set-up which failed is tried again at the next use.

def test_a_set_up_which_fails_as_nova_starts_is_tried_again_at_the_next_use(endpoint, microphone, caplog):
    tries = []

    def not_yet():
        tries.append(threading.current_thread().name)
        if len(tries) == 1:
            raise OSError("the audio service isn't up yet")
        return FakeCoreAudio(endpoint, microphone)

    made = SystemVolume(not_yet)
    try:
        # Still a computer with a volume, as the hello says: only this first try failed.
        assert made.available is True
        assert ("Couldn't reach the computer's volume as Nova started, so it's tried again when it's next "
                "needed (OSError)") in caplog.text
        assert made.change(level=30) == {"level": 30, "muted": False}
        assert made.microphone() == ("desk", False)
        # Made at the first use after, once, and on the volume's own thread as ever.
        assert tries == ["windows-volume", "windows-volume"]
    finally:
        made.close()


def test_a_set_up_which_goes_on_failing_fails_each_call_and_is_tried_at_each(endpoint):
    tries = []

    def broken():
        tries.append(1)
        raise OSError("no audio service")

    made = SystemVolume(broken)
    try:
        assert made.available is True
        with pytest.raises(OSError):
            made.change(level=10)
        with pytest.raises(OSError):
            made.unmute_microphones(["desk"])
        assert len(tries) == 3
    finally:
        made.close()


class NoOutputYet(FakeCoreAudio):
    """A PC whose only speaker is a headset which is switched off: no default output until it's on."""

    def __init__(self, endpoint, microphone):
        super().__init__(endpoint, microphone)
        self.output = False

    def endpoint(self):
        if not self.output:
            raise OSError("Element not found")
        return super().endpoint()


def test_a_pc_with_no_output_keeps_its_microphone_and_has_its_volume_once_there_is_one(endpoint, microphone):
    made = SystemVolume(lambda: NoOutputYet(endpoint, microphone))
    try:
        assert made.available is True
        # Each call says for itself what isn't there.
        with pytest.raises(OSError):
            made.change(level=10)
        with pytest.raises(OSError):
            made.unmute_if_muted()
        assert made.mute_microphone(True) == ("desk", True)
        assert made.unmute_microphones(["desk"]) == {"desk": True}
        # The headset is switched on: nothing has to be restarted.
        made._backend.output = True
        assert made.change(level=10) == {"level": 10, "muted": False}
    finally:
        made.close()


def test_off_windows_there_is_no_volume(monkeypatch):
    monkeypatch.setattr(pc_volume.sys, "platform", "linux")
    made = SystemVolume()
    assert made.available is False
    assert made._owner is None


def test_a_change_gives_up_before_the_brain_stops_waiting():
    # So the satellite's own "couldn't" reaches the brain, rather than the brain's.
    assert pc_volume.JOB_WAIT < remote.COMPUTER_WAIT


class StuckCoreAudio(FakeCoreAudio):
    """Core Audio whose microphone never answers until let go - as a stuck COM call."""

    def __init__(self, endpoint, microphone):
        super().__init__(endpoint, microphone)
        self.let_go = threading.Event()

    def microphone(self):
        self.let_go.wait(10)
        return super().microphone()


def test_a_stuck_thread_is_given_no_more_work_until_it_answers(monkeypatch, endpoint, microphone):
    monkeypatch.setattr(pc_volume, "JOB_WAIT", 0.2)
    made = SystemVolume(lambda: StuckCoreAudio(endpoint, microphone))
    try:
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            made.microphone_muted()
        assert time.monotonic() - started >= 0.2
        # The first job is still on the thread: the next is refused at once, and not queued. Shown by
        # which "couldn't" it is, rather than by timing it: one which had waited for an answer would
        # say it took too long to answer, while the stuck job holds on until it's let go below.
        for _ in range(3):
            with pytest.raises(TimeoutError, match="still on a job"):
                made.mute_microphone(True)
        assert made._jobs.qsize() == 0
        assert microphone._muted is False
        # Once it answers, calls work again.
        made._backend.let_go.set()
        deadline = time.monotonic() + 5
        while True:
            try:
                assert made.microphone_muted() is False
                break
            except TimeoutError:
                assert time.monotonic() < deadline
                time.sleep(0.01)
        assert made.mute_microphone(True) == ("desk", True) and microphone._muted is True
    finally:
        made._backend.let_go.set()
        made.close()


def test_unmute_if_muted_unmutes_and_keeps_the_level(volume, endpoint):
    endpoint._muted = True
    assert volume.unmute_if_muted() is True
    assert endpoint._muted is False and endpoint._level == 0.4


def test_unmute_if_muted_changes_nothing_when_not_muted(volume, endpoint):
    assert volume.unmute_if_muted() is False
    assert endpoint._muted is False and endpoint._level == 0.4


def test_unmute_if_muted_without_a_volume_raises():
    made = SystemVolume(lambda: (_ for _ in ()).throw(ImportError("none")))
    with pytest.raises(RuntimeError):
        made.unmute_if_muted()
    made.close()


# The microphone (20 Nov): "mute the mic" at the PC mutes Windows' own, for everything.

def test_the_microphone_is_muted_and_unmuted_on_its_own_thread(volume, endpoint, microphone):
    assert volume.mute_microphone(True) == ("desk", True)
    assert microphone._muted is True and microphone._level == 0.8
    assert volume.mute_microphone(False) == ("desk", False)
    assert microphone._muted is False
    assert microphone.threads == {"windows-volume"}
    # The output is left as it was.
    assert endpoint._muted is False and endpoint.threads == set()


def test_microphone_muted_reads_it_on_its_own_thread(volume, microphone):
    assert volume.microphone_muted() is False
    microphone._muted = True
    assert volume.microphone_muted() is True
    assert microphone.threads == {"windows-volume"}


def test_unmute_microphone_if_muted_only_unmutes_a_muted_one(volume, endpoint, microphone):
    assert volume.unmute_microphone_if_muted() == ("desk", False)
    microphone._muted = True
    assert volume.unmute_microphone_if_muted() == ("desk", True)
    assert microphone._muted is False and microphone._level == 0.8
    assert endpoint._muted is False


# A microphone has a name: a mute by Nova is of the one which was the default then, and is
# looked at and turned back on by that name, whichever is the default by now.

def with_a_headset(volume):
    """A headset is switched on, and its microphone is the default."""
    headset = FakeEndpoint(level=0.6, id="headset")
    volume._backend.inputs["headset"] = headset
    volume._backend.default = "headset"
    return headset


def test_the_default_microphone_is_looked_at_with_its_name(volume, microphone):
    assert volume.microphone() == ("desk", False)
    microphone._muted = True
    assert volume.microphone() == ("desk", True)
    with_a_headset(volume)
    assert volume.microphone() == ("headset", False)
    assert microphone.threads == {"windows-volume"}


def test_a_microphone_is_muted_and_unmuted_by_its_name_whichever_is_the_default(volume, microphone):
    assert volume.mute_microphone(True) == ("desk", True)
    headset = with_a_headset(volume)
    # The default now is the headset, which a mute of the default takes.
    assert volume.mute_microphone(True) == ("headset", True)
    assert volume.mute_microphone(False, device="desk") == ("desk", False)
    assert microphone._muted is False and headset._muted is True
    # The name "" is the default one, whichever it is.
    assert volume.mute_microphone(False, device="") == ("headset", False)


def test_each_microphone_nova_muted_is_turned_back_on_by_name_and_one_which_is_away_is_said(volume, microphone):
    headset = with_a_headset(volume)
    spare = volume._backend.inputs["spare"] = FakeEndpoint(id="spare")
    microphone._muted = headset._muted = True
    volume._backend.away.add("headset")
    volume._backend.default = "spare"
    # Muted and now on, away, and on already.
    assert volume.unmute_microphones(["desk", "headset", "spare"]) == {"desk": True, "headset": None, "spare": False}
    assert microphone._muted is False and headset._muted is True and spare._muted is False
    volume._backend.away.clear()
    assert volume.unmute_microphones(["headset"]) == {"headset": True}
    assert volume.unmute_microphones([]) == {}


def test_every_default_microphone_is_looked_at_the_one_for_calls_too_where_it_is_another(volume, microphone):
    # Windows keeps a second default, for calls, which programs such as Discord listen to.
    assert volume.microphones() == [("desk", False)]
    headset = volume._backend.inputs["headset"] = FakeEndpoint(id="headset", muted=True)
    volume._backend.communications = "headset"
    assert volume.microphones() == [("desk", False), ("headset", True)]
    assert headset.threads == {"windows-volume"}
    # The same device for both is one microphone, once.
    volume._backend.communications = "desk"
    assert volume.microphones() == [("desk", False)]
    # And the tray's look is still of the default device alone.
    volume._backend.communications = "headset"
    assert volume.microphone() == ("desk", False)


def test_no_microphone_is_raised_to_the_caller(endpoint):
    made = SystemVolume(lambda: FakeCoreAudio(endpoint))
    try:
        with pytest.raises(OSError):
            made.mute_microphone(True)
        with pytest.raises(OSError):
            made.unmute_microphone_if_muted()
        with pytest.raises(OSError):
            made.mute_microphone(True, device="headset")
        # The output still works.
        assert made.change(level=20) == {"level": 20, "muted": False}
    finally:
        made.close()


def test_the_microphone_without_a_volume_raises():
    made = SystemVolume(lambda: (_ for _ in ()).throw(ImportError("none")))
    with pytest.raises(RuntimeError):
        made.mute_microphone(True)
    with pytest.raises(RuntimeError):
        made.unmute_microphone_if_muted()
    with pytest.raises(RuntimeError):
        made.microphone()
    with pytest.raises(RuntimeError):
        made.unmute_microphones(["desk"])
    made.close()


class FakeEnumerator:
    """Windows' device enumerator: the default endpoint for each flow, and any endpoint by its id."""

    def __init__(self, asked):
        self.asked = asked
        # The address GetId gave for each id's string, so a fake of reading it gives the id back.
        self.strings = {}
        # The id of the default capture device for calls (eCommunications), or None for none.
        self.communications = "{0.0.1.00000000}.{default}"

    def GetDefaultAudioEndpoint(self, flow, role):
        self.asked.append((flow, role))
        if role == 2:
            if self.communications is None:
                raise OSError("Element not found")
            return FakeDevice(self.asked, self.communications, self.strings)
        return FakeDevice(self.asked, "{0.0.1.00000000}.{default}", self.strings)

    def GetDevice(self, id):
        self.asked.append(("GetDevice", id))
        return FakeDevice(self.asked, id, self.strings)


class FakeDevice:
    def __init__(self, asked, id, strings):
        self.asked = asked
        self.id = id
        self.strings = strings

    def Activate(self, iid, context, params):
        return self

    def QueryInterface(self, interface):
        return f"volume of {self.id}"

    def GetId(self):
        # The address of a string which is the caller's to free.
        self.asked.append("GetId")
        address = 0x5000 + len(self.strings)
        self.strings[address] = self.id
        return address


def fake_core_audio(asked):
    """_CoreAudio over a fake enumerator, with fakes of the two calls which read and free an id's string."""
    core = pc_volume._CoreAudio.__new__(pc_volume._CoreAudio)
    core._enumerator, core._interface, core._clsctx = FakeEnumerator(asked), type("I", (), {"_iid_": "iid"}), 0
    core._text = lambda address: (asked.append(("read", address)), core._enumerator.strings[address])[1]
    core._free = lambda address: asked.append(("free", address))
    return core


def test_core_audio_asks_for_the_default_capture_endpoint_for_the_microphone():
    # eCapture and eConsole, through the same IAudioEndpointVolume as the output.
    asked = []
    core = fake_core_audio(asked)
    core.microphone()
    core.endpoint()
    assert [ask for ask in asked if isinstance(ask, tuple) and isinstance(ask[0], int)] == [(1, 0), (0, 0)]


def test_core_audio_names_the_default_microphone_by_its_endpoint_id_and_frees_the_string():
    asked = []
    microphone = fake_core_audio(asked).microphone()
    assert microphone.id == "{0.0.1.00000000}.{default}"
    assert microphone._volume == "volume of {0.0.1.00000000}.{default}"
    # Read, then freed, as the id's string is Windows' to allocate and the caller's to free.
    assert asked == [(1, 0), "GetId", ("read", 0x5000), ("free", 0x5000)]
    # The output is asked for no name.
    asked.clear()
    assert fake_core_audio(asked).endpoint().id == "" and asked == [(0, 0)]


def test_core_audio_frees_the_ids_string_even_when_it_cant_be_read():
    asked = []
    core = fake_core_audio(asked)

    def unreadable(address):
        raise ValueError("not a string")

    core._text = unreadable
    with pytest.raises(ValueError):
        core.microphone()
    assert asked[-1] == ("free", 0x5000)


def test_core_audio_reaches_a_named_microphone_through_get_device_and_the_unnamed_one_as_the_default():
    asked = []
    core = fake_core_audio(asked)
    microphone = core.microphone_named("{0.0.1.00000000}.{headset}")
    assert microphone.id == "{0.0.1.00000000}.{headset}"
    assert microphone._volume == "volume of {0.0.1.00000000}.{headset}"
    assert asked == [("GetDevice", "{0.0.1.00000000}.{headset}")]
    asked.clear()
    assert core.microphone_named("").id == "{0.0.1.00000000}.{default}" and asked[0] == (1, 0)


def test_a_default_microphone_with_no_mute_is_looked_at_as_neither_muted_nor_on(volume, microphone):
    # A Mac's input with no volume of its own: it is there, by its name, and can't be muted.
    headset = with_a_headset(volume)

    def no_mute():
        raise CantBeMuted("The input has no volume to set")

    headset.muted = no_mute
    assert volume.microphones() == [("headset", None)]
    # The tray's own look says it couldn't, as it always has, and the menu's line greys.
    with pytest.raises(CantBeMuted):
        volume.microphone()
    # Any other failure to look is still a failure of the whole look.
    headset.muted = lambda: (_ for _ in ()).throw(OSError("osascript failed (TimeoutExpired)"))
    with pytest.raises(OSError):
        volume.microphones()


def test_core_audio_gives_the_default_microphone_for_calls_too_where_it_is_another_device(caplog):
    asked = []
    core = fake_core_audio(asked)
    # One device for both, as on most PCs: one microphone.
    assert [microphone.id for microphone in core.microphones()] == ["{0.0.1.00000000}.{default}"]
    # eCapture with eConsole, then eCapture with eCommunications.
    assert [ask for ask in asked if isinstance(ask, tuple) and isinstance(ask[0], int)] == [(1, 0), (1, 2)]
    # Every id's string was freed.
    assert [ask[1] for ask in asked if ask[0] == "free"] == sorted(core._enumerator.strings)
    core._enumerator.communications = "{0.0.1.00000000}.{headset}"
    both = core.microphones()
    assert [microphone.id for microphone in both] == ["{0.0.1.00000000}.{default}", "{0.0.1.00000000}.{headset}"]
    assert both[1]._volume == "volume of {0.0.1.00000000}.{headset}"


def test_core_audio_with_no_default_for_calls_still_gives_the_default_microphone_and_says_so_once(caplog):
    core = fake_core_audio([])
    core._enumerator.communications = None
    for _ in range(3):
        assert [microphone.id for microphone in core.microphones()] == ["{0.0.1.00000000}.{default}"]
    assert caplog.text.count("Couldn't ask Windows which microphone is the default for calls") == 1


def fake_comtypes(monkeypatch, enumerator):
    """
    comtypes and ole32 as _CoreAudio's set-up uses them, so the real set-up runs off Windows:
    interfaces are declared as it declares them, and the enumerator it is given is this one.
    """
    made = types.SimpleNamespace(enumerator_interface=None)

    class GUID(ctypes.Structure):
        _fields_ = [("bytes", ctypes.c_byte * 16)]

        def __init__(self, text=""):
            super().__init__()
            self.text = text

    class IUnknown(ctypes.c_void_p):
        pass

    def create(clsid, interface, clsctx):
        made.enumerator_interface = interface
        return enumerator

    module = types.ModuleType("comtypes")
    module.COMMETHOD = lambda idlflags, restype, name, *arguments: (name, arguments)
    module.GUID, module.HRESULT, module.IUnknown = GUID, ctypes.c_long, IUnknown
    module.CoInitialize = lambda: None
    module.CoCreateInstance = create
    module.CLSCTX_ALL, module.CLSCTX_INPROC_SERVER = 23, 1
    monkeypatch.setitem(sys.modules, "comtypes", module)
    ole32 = types.SimpleNamespace(CoTaskMemFree=lambda address: None)
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(ole32=ole32), raising=False)
    return made


def test_core_audio_is_made_without_asking_for_an_output(monkeypatch):
    # A PC whose only sound device is a headset which is off as he signs in has no default
    # output: asked for one as it was made, Core Audio failed, and with it the microphone's
    # mute, the menu's line and the hour's timer, until Nova was restarted.
    asked = []

    class NoDevices:
        def GetDefaultAudioEndpoint(self, flow, role):
            asked.append((flow, role))
            raise OSError("Element not found")

    fake_comtypes(monkeypatch, NoDevices())
    core = pc_volume._CoreAudio()
    assert asked == []
    # Each is looked up when it is used, and says then that it isn't there.
    with pytest.raises(OSError):
        core.endpoint()
    with pytest.raises(OSError):
        core.microphone()
    assert asked == [(0, 0), (1, 0)]


def test_core_audio_declares_each_interfaces_methods_in_windows_order(monkeypatch):
    # COM finds a method by its place, so each list is mmdeviceapi.h's and endpointvolume.h's
    # own order, as far as the last method used.
    made = fake_comtypes(monkeypatch, object())
    core = pc_volume._CoreAudio()

    def names(interface):
        return [name for name, _ in interface._methods_]

    enumerator = made.enumerator_interface
    assert names(enumerator) == ["EnumAudioEndpoints", "GetDefaultAudioEndpoint", "GetDevice"]
    # The device's interface, from the type GetDefaultAudioEndpoint gives a pointer to.
    device = enumerator._methods_[1][1][-1][1]._type_._type_
    assert names(device) == ["Activate", "OpenPropertyStore", "GetId"]
    assert names(core._interface) == [
        "RegisterControlChangeNotify", "UnregisterControlChangeNotify", "GetChannelCount", "SetMasterVolumeLevel",
        "SetMasterVolumeLevelScalar", "GetMasterVolumeLevel", "GetMasterVolumeLevelScalar", "SetChannelVolumeLevel",
        "SetChannelVolumeLevelScalar", "GetChannelVolumeLevel", "GetChannelVolumeLevelScalar", "SetMute", "GetMute"]
    assert (enumerator._iid_.text, device._iid_.text, core._interface._iid_.text) == (
        "{A95664D2-9614-4F35-A746-DE8DB63617E6}", "{D666063F-1587-4E43-81F1-B948E807363F}",
        "{5CDF2C82-841E-4546-9722-0CF74078229A}")


def test_the_mac_uses_osascript(monkeypatch):
    from voice_assistant import mac_volume

    monkeypatch.setattr(pc_volume.sys, "platform", "darwin")
    system = SystemVolume()
    try:
        assert system._make is mac_volume.MacAudio
    finally:
        system.close()
