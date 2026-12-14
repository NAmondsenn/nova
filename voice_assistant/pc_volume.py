"""
PC Volume Module.

Windows' own volume and mute, on the PC satellite - the master volume of the default
output, which the volume keys change and which scales everything the PC plays, Nova
included - and the default microphone's mute, which every program hears through. See
docs/superpowers/specs/2026-11-19-pc-open-close-and-commands-design.md and
docs/superpowers/specs/2026-11-20-mute-means-the-microphone-design.md.

A microphone has a name, which the computer keeps for it across restarts and across its
being unplugged and plugged in again - on Windows the endpoint's id, on a Mac the device's
UID - so one Nova muted is looked at and turned back on by that name, whichever microphone
is the default by then. The name "" stands for the default one, whichever it is: what a
computer which can't name its microphones gives, and what an hour kept by an older Nova means.

It goes through Core Audio's IAudioEndpointVolume, by COM, with comtypes: the two short
interfaces it needs are written out here rather than taken from another package.
comtypes is only on the PC, imported only on Windows and only on the volume's own
thread, so the Pi and the brain never need it.

On a Mac the same SystemVolume goes through mac_volume's osascript instead, and its
microphone mute is the input volume at 0.
"""

import logging
import queue
import sys
import threading
from typing import Callable, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# The most seconds the satellite waits for the computer's volume to be reached when it starts,
# and for each change to it after - shorter than the brain waits for its answer
# (remote.COMPUTER_WAIT), so the satellite's own sentence for a change which failed is said.
SET_UP_WAIT = 10
JOB_WAIT = 3

# How far "up" or "down" moves it, in percent, when the brain doesn't say.
STEP = 10


class CantBeMuted(OSError):
    """
    A microphone which is there, by its name, but has no mute for Nova to read or set - on a
    Mac, an input with no volume of its own, as some USB and Bluetooth ones have none. Not a
    look which failed: nothing later will mute it.
    """


def _apply(endpoint, direction: Optional[str], step: Optional[int], level: Optional[int],
           mute: Optional[bool]) -> Dict:
    """
    Changes the volume as asked, as Windows' own keys do: a new level, up or down, also
    unmutes.

    Args:
        endpoint: The default output's volume - _Endpoint, or a fake in the tests.
        direction: "up" or "down", or None.
        step: How far up or down, in percent - STEP if None.
        level: The level to set, in percent, kept to 0 to 100 - or None.
        mute: True to mute, False to unmute, or None to leave it.

    Returns:
        {"level": percent, "muted": bool}, as Windows has them now.
    """
    if level is None and direction in ("up", "down"):
        now = round(endpoint.level() * 100)
        change = STEP if step is None else step
        level = now + change if direction == "up" else now - change
    if level is not None:
        endpoint.set_level(max(0, min(100, level)) / 100)
        if endpoint.muted():
            endpoint.set_mute(False)
    if mute is not None:
        endpoint.set_mute(bool(mute))
    return {"level": round(endpoint.level() * 100), "muted": bool(endpoint.muted())}


def _default_backend() -> Optional[Callable[[], object]]:
    """What reaches the volume on this computer: Core Audio on Windows, osascript on a Mac, else none."""
    if sys.platform == "win32":
        return _CoreAudio
    if sys.platform == "darwin":
        from voice_assistant import mac_volume
        return mac_volume.MacAudio
    return None


class SystemVolume:
    """
    Windows' master volume and mute, reached from one thread of its own for as long as
    the satellite runs.
    """

    def __init__(self, backend: Optional[Callable[[], object]] = None):
        """
        Args:
            backend: Makes what reaches Windows' volume, on the volume's own thread -
                _CoreAudio, which is used when this is left out on Windows, and
                mac_volume.MacAudio on a Mac. Elsewhere, left out, there's none. Tests give a fake.
        """
        self._make = backend if backend is not None else _default_backend()
        self._backend = None
        # Whether what the backend needs isn't installed here (comtypes, on a PC), which no
        # later try would change - the one failure which means there's no volume at all.
        self._missing = False
        self._jobs: "queue.Queue" = queue.Queue()
        self._owner: Optional[threading.Thread] = None
        # Set when the last job given up on is done - None while none has been - so a thread
        # which has stopped answering isn't handed more work: see _do.
        self._stuck: Optional[threading.Event] = None
        if self._make is None:
            return
        # Everything to do with COM is done on this one thread, as with Windows' media
        # controls (see windows_media.py): on the PC on 19 November, COM used from the
        # satellite's main thread once PortAudio had started there misbehaved. COM's
        # pointers are made and let go of here too.
        self._owner = threading.Thread(target=self._serve, daemon=True, name="windows-volume")
        self._owner.start()
        # Tried once now, so the hello can say whether there's a volume here at all. A try
        # which fails for any other reason than a missing package - the computer's sound not
        # up yet as he signs in - is only this one's failure: _reach tries again at each use.
        try:
            self._do(self._reach, SET_UP_WAIT)
        except ImportError as e:
            logger.warning(f"The computer's volume can't be reached here, so Nova can't change it ({type(e).__name__})")
        except Exception as e:
            logger.warning("Couldn't reach the computer's volume as Nova started, so it's tried again when it's "
                           f"next needed ({type(e).__name__})")

    def _reach(self):
        """
        The backend, made on the owning thread at its first use - and made again at the next
        use if it couldn't be, rather than given up for as long as the satellite runs.

        Raises:
            Exception: Whatever making it raised.
        """
        if self._backend is None:
            try:
                self._backend = self._make()
            except ImportError:
                self._missing = True
                raise
        return self._backend

    def _ask(self, work: Callable[[object], object]):
        """
        Has the owning thread do something with the backend, and waits for it.

        Args:
            work: Given the backend, on the owning thread.

        Returns:
            What it gave.

        Raises:
            RuntimeError: There's no volume to change here.
            TimeoutError: It took longer than JOB_WAIT seconds - see _do.
            Exception: Whatever it raised, or making the backend did.
        """
        if not self.available:
            raise RuntimeError("The computer's volume can't be reached")
        return self._do(lambda: work(self._reach()), JOB_WAIT)

    @property
    def available(self) -> bool:
        """
        Whether this computer has a volume Nova can change - and so whether the hello says
        there's a system volume. True on any PC or Mac with what the backend needs installed,
        whether or not a speaker or a microphone is connected just now: each call says for
        itself when the device it needs isn't there.
        """
        return self._make is not None and not self._missing

    def _serve(self):
        """The thread which owns COM: does each job handed to it, in turn, until told to stop."""
        while True:
            job = self._jobs.get()
            if job is None:
                return
            work, done, answer = job
            try:
                answer["result"] = work()
            except Exception as e:
                answer["error"] = e
            finally:
                done.set()

    def _do(self, work, wait: float):
        """
        Has the owning thread do something, and waits for it - unless a job given up on is
        still on the thread, when it's refused at once: queued behind the stuck one it could
        only time out too, and every caller would wait its full time for nothing.

        Returns:
            What it gave.

        Raises:
            TimeoutError: It took longer than `wait` seconds, or the thread is still on a job
                which did.
            Exception: Whatever it raised.
        """
        stuck = self._stuck
        if stuck is not None and not stuck.is_set():
            raise TimeoutError("Windows' volume is still on a job which took too long")
        done, answer = threading.Event(), {}
        self._jobs.put((work, done, answer))
        if not done.wait(wait):
            # Callers giving up together may each set it: whichever is kept, nothing more is
            # queued behind the stuck job than the few already there.
            self._stuck = done
            raise TimeoutError("Windows' volume took too long to answer")
        if "error" in answer:
            raise answer["error"]
        return answer.get("result")

    def change(self, direction: Optional[str] = None, step: Optional[int] = None, level: Optional[int] = None,
               mute: Optional[bool] = None) -> Dict:
        """
        Changes Windows' volume, or with nothing asked only says what it is.

        Args:
            direction: "up" or "down", or None.
            step: How far up or down, in percent.
            level: The level to set, in percent.
            mute: True to mute, False to unmute.

        Returns:
            {"level": percent, "muted": bool}, as Windows has them now.

        Raises:
            RuntimeError: There's no volume to change here.
            TimeoutError or OSError: Windows didn't answer, or refused.
        """
        return self._ask(lambda backend: _apply(backend.endpoint(), direction, step, level, mute))

    def unmute_if_muted(self) -> bool:
        """
        Unmutes Windows if it's muted, keeping the level as it is.

        Returns:
            True if it was muted and now isn't, False if it wasn't muted.

        Raises:
            RuntimeError: There's no volume to change here.
            TimeoutError or OSError: Windows didn't answer, or refused.
        """
        return self._unmute(lambda backend: backend.endpoint())

    def microphone(self) -> Tuple[str, bool]:
        """
        Looks at the default microphone.

        Returns:
            Its name (see the module's note), and whether it's muted now, by anything.

        Raises:
            RuntimeError: There's no volume to change here.
            TimeoutError or OSError: The computer didn't answer, or refused - or there's no microphone.
        """
        def work(backend) -> Tuple[str, bool]:
            microphone = backend.microphone()
            return microphone.id, bool(microphone.muted())

        return self._ask(work)

    def microphones(self) -> List[Tuple[str, Optional[bool]]]:
        """
        Looks at every microphone programs listen to unless they're told otherwise: the default
        one, first, and on Windows the default one for calls where that is another device,
        which programs such as Discord listen to.

        Returns:
            The name of each, and whether it's muted now, by anything - None for one which has
            no mute to read or set (CantBeMuted), which is there and live all the same.

        Raises:
            RuntimeError: There's no volume to change here.
            TimeoutError or OSError: The computer didn't answer, or refused - or there's no microphone.
        """
        def work(backend) -> List[Tuple[str, Optional[bool]]]:
            looked: List[Tuple[str, Optional[bool]]] = []
            for microphone in backend.microphones():
                try:
                    looked.append((microphone.id, bool(microphone.muted())))
                except CantBeMuted:
                    looked.append((microphone.id, None))
            return looked

        return self._ask(work)

    def microphone_muted(self) -> bool:
        """
        Whether the default microphone is muted now, by anything.

        Raises:
            RuntimeError: There's no volume to change here.
            TimeoutError or OSError: The computer didn't answer, or refused - or there's no microphone.
        """
        return self.microphone()[1]

    def mute_microphone(self, mute: bool, device: Optional[str] = None) -> Tuple[str, bool]:
        """
        Mutes or unmutes a microphone, for every program which listens to it.

        Args:
            mute: True to mute, False to unmute.
            device: The microphone's name, or None for the default one.

        Returns:
            Its name, and whether it's muted now, as the computer has it.

        Raises:
            RuntimeError: There's no volume to change here.
            TimeoutError or OSError: The computer didn't answer, or refused - or that microphone
                isn't there.
        """
        def work(backend) -> Tuple[str, bool]:
            microphone = backend.microphone() if device is None else backend.microphone_named(device)
            microphone.set_mute(bool(mute))
            return microphone.id, bool(microphone.muted())

        return self._ask(work)

    def unmute_microphone_if_muted(self) -> Tuple[str, bool]:
        """
        Unmutes the default microphone if it's muted, as a press of the key starts listening.

        Returns:
            Its name, and True if it was muted and now isn't, False if it wasn't muted.

        Raises:
            RuntimeError: There's no volume to change here.
            TimeoutError or OSError: The computer didn't answer, or refused - or there's no microphone.
        """
        def work(backend) -> Tuple[str, bool]:
            microphone = backend.microphone()
            return microphone.id, _unmuted(microphone)

        return self._ask(work)

    def unmute_microphones(self, devices: Sequence[str]) -> Dict[str, Optional[bool]]:
        """
        Unmutes each of these microphones which is muted, as a mute of them by Nova ends.

        Args:
            devices: Their names.

        Returns:
            For each name: True if it was muted and now isn't, False if it wasn't muted, and
            None if it couldn't be reached - it isn't there now (a headset switched off), or
            the computer refused - so it is still as it was.

        Raises:
            RuntimeError: There's no volume to change here.
            TimeoutError or OSError: The computer didn't answer, or its volume couldn't be
                reached at all, so nothing is known of any of them.
        """
        def work(backend) -> Dict[str, Optional[bool]]:
            reached: Dict[str, Optional[bool]] = {}
            for device in devices:
                try:
                    reached[device] = _unmuted(backend.microphone_named(device))
                except Exception as e:
                    logger.debug(f"A microphone Nova muted can't be reached now ({type(e).__name__})")
                    reached[device] = None
            return reached

        return self._ask(work)

    def _unmute(self, which: Callable[[object], "_Endpoint"]) -> bool:
        """
        Unmutes an endpoint if it's muted, keeping its level as it is.

        Args:
            which: Gives the endpoint from the backend, on the owning thread - its output or its microphone.

        Returns:
            True if it was muted and now isn't, False if it wasn't muted.
        """
        return bool(self._ask(lambda backend: _unmuted(which(backend))))

    def close(self):
        """Lets the owning thread go, as the satellite stops."""
        if self._owner is not None:
            self._jobs.put(None)


def _unmuted(endpoint) -> bool:
    """Unmutes an endpoint if it's muted, on the owning thread: True if it was muted and now isn't."""
    if not endpoint.muted():
        return False
    endpoint.set_mute(False)
    return True


class _Endpoint:
    """An endpoint's master volume, as 0 to 1, and its mute - the default output's, or a microphone's, which has a name."""

    def __init__(self, volume, id: str = ""):
        self._volume = volume
        self.id = id

    def level(self) -> float:
        return float(self._volume.GetMasterVolumeLevelScalar())

    def set_level(self, level: float):
        self._volume.SetMasterVolumeLevelScalar(level, None)

    def muted(self) -> bool:
        return bool(self._volume.GetMute())

    def set_mute(self, mute: bool):
        self._volume.SetMute(mute, None)


class _CoreAudio:
    """
    Windows' Core Audio, by COM through comtypes - made, and only ever used, on
    SystemVolume's own thread. Raises ImportError where comtypes isn't installed.
    """

    # The public Windows SDK numbers of what's used: the device enumerator's class, and the
    # three interfaces (mmdeviceapi.h, endpointvolume.h).
    CLSID_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
    IID_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
    IID_DEVICE = "{D666063F-1587-4E43-81F1-B948E807363F}"
    IID_ENDPOINT_VOLUME = "{5CDF2C82-841E-4546-9722-0CF74078229A}"
    # Sound out (eRender), sound in (eCapture), and the default device for each (eConsole) -
    # the one the volume keys change, and the microphone programs hear unless told otherwise -
    # and the default device for calls (eCommunications), which Windows lets be another.
    RENDER = 0
    CAPTURE = 1
    CONSOLE = 0
    COMMUNICATIONS = 2
    # Whether asking for the default microphone for calls has failed, so it's logged the once.
    _calls_failed = False

    def __init__(self):
        import ctypes
        from ctypes import POINTER, c_float, c_int, c_uint, c_void_p
        from ctypes.wintypes import BOOL, DWORD, LPCWSTR

        # The first import of comtypes starts COM on the thread importing it - this one.
        import comtypes
        from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

        # And in case something else imported it first, on another thread.
        comtypes.CoInitialize()
        context = POINTER(GUID)

        # Each interface's methods in Windows' order, as far as the last one used: COM finds
        # them by place.
        class IAudioEndpointVolume(IUnknown):
            _iid_ = GUID(self.IID_ENDPOINT_VOLUME)
            _methods_ = [
                COMMETHOD([], HRESULT, "RegisterControlChangeNotify", (["in"], c_void_p, "pNotify")),
                COMMETHOD([], HRESULT, "UnregisterControlChangeNotify", (["in"], c_void_p, "pNotify")),
                COMMETHOD([], HRESULT, "GetChannelCount", (["out", "retval"], POINTER(c_uint), "pnChannelCount")),
                COMMETHOD([], HRESULT, "SetMasterVolumeLevel", (["in"], c_float, "fLevelDB"),
                          (["in"], context, "pguidEventContext")),
                COMMETHOD([], HRESULT, "SetMasterVolumeLevelScalar", (["in"], c_float, "fLevel"),
                          (["in"], context, "pguidEventContext")),
                COMMETHOD([], HRESULT, "GetMasterVolumeLevel", (["out", "retval"], POINTER(c_float), "pfLevelDB")),
                COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar", (["out", "retval"], POINTER(c_float), "pfLevel")),
                COMMETHOD([], HRESULT, "SetChannelVolumeLevel", (["in"], c_uint, "nChannel"),
                          (["in"], c_float, "fLevelDB"), (["in"], context, "pguidEventContext")),
                COMMETHOD([], HRESULT, "SetChannelVolumeLevelScalar", (["in"], c_uint, "nChannel"),
                          (["in"], c_float, "fLevel"), (["in"], context, "pguidEventContext")),
                COMMETHOD([], HRESULT, "GetChannelVolumeLevel", (["in"], c_uint, "nChannel"),
                          (["out", "retval"], POINTER(c_float), "pfLevelDB")),
                COMMETHOD([], HRESULT, "GetChannelVolumeLevelScalar", (["in"], c_uint, "nChannel"),
                          (["out", "retval"], POINTER(c_float), "pfLevel")),
                COMMETHOD([], HRESULT, "SetMute", (["in"], BOOL, "bMute"), (["in"], context, "pguidEventContext")),
                COMMETHOD([], HRESULT, "GetMute", (["out", "retval"], POINTER(BOOL), "pbMute")),
            ]

        class IMMDevice(IUnknown):
            _iid_ = GUID(self.IID_DEVICE)
            _methods_ = [
                COMMETHOD([], HRESULT, "Activate", (["in"], POINTER(GUID), "iid"), (["in"], DWORD, "dwClsCtx"),
                          (["in"], c_void_p, "pActivationParams"),
                          (["out", "retval"], POINTER(POINTER(IUnknown)), "ppInterface")),
                COMMETHOD([], HRESULT, "OpenPropertyStore", (["in"], DWORD, "stgmAccess"),
                          (["out", "retval"], POINTER(c_void_p), "ppProperties")),
                # The id comes as the address of a string which is this caller's to free: see _name.
                COMMETHOD([], HRESULT, "GetId", (["out", "retval"], POINTER(c_void_p), "ppstrId")),
            ]

        class IMMDeviceEnumerator(IUnknown):
            _iid_ = GUID(self.IID_ENUMERATOR)
            _methods_ = [
                COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], c_int, "dataFlow"),
                          (["in"], DWORD, "dwStateMask"), (["out", "retval"], POINTER(c_void_p), "ppDevices")),
                COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], c_int, "dataFlow"), (["in"], c_int, "role"),
                          (["out", "retval"], POINTER(POINTER(IMMDevice)), "ppEndpoint")),
                COMMETHOD([], HRESULT, "GetDevice", (["in"], LPCWSTR, "pwstrId"),
                          (["out", "retval"], POINTER(POINTER(IMMDevice)), "ppDevice")),
            ]

        self._interface = IAudioEndpointVolume
        self._clsctx = comtypes.CLSCTX_ALL
        # Reads the string at an address, and frees one Windows allocated for its caller
        # (CoTaskMemFree, in ole32) - the two halves of reading an endpoint's id.
        free = ctypes.windll.ole32.CoTaskMemFree
        free.argtypes, free.restype = [c_void_p], None
        self._text, self._free = ctypes.wstring_at, free
        # The enumerator alone: no device is asked for until one is used, so a PC with no
        # speaker or microphone connected as Nova starts still has its volume once it has one.
        self._enumerator = comtypes.CoCreateInstance(GUID(self.CLSID_ENUMERATOR), IMMDeviceEnumerator,
                                                     comtypes.CLSCTX_INPROC_SERVER)

    def endpoint(self) -> _Endpoint:
        """The default output's volume - looked up each time, as headphones plugged in change which it is."""
        return self._default(self.RENDER)

    def microphone(self) -> _Endpoint:
        """The default microphone's mute, and its name - looked up each time, as a headset plugged in changes it."""
        device = self._enumerator.GetDefaultAudioEndpoint(self.CAPTURE, self.CONSOLE)
        return self._endpoint(device, self._name(device))

    def microphones(self) -> List[_Endpoint]:
        """
        The default microphone, and after it the default one for calls where Windows has
        another device for them. One which can't be asked for is left out, and said once: the
        default one is still looked at and muted.
        """
        first = self.microphone()
        try:
            device = self._enumerator.GetDefaultAudioEndpoint(self.CAPTURE, self.COMMUNICATIONS)
            id = self._name(device)
            return [first] if id == first.id else [first, self._endpoint(device, id)]
        except Exception as e:
            if not self._calls_failed:
                self._calls_failed = True
                logger.warning("Couldn't ask Windows which microphone is the default for calls, so only the "
                               f"default one is looked at ({type(e).__name__})")
            return [first]

    def microphone_named(self, id: str) -> _Endpoint:
        """
        The mute of the microphone with this name, whether or not it's the default - or of the
        default one for "". Raises while it isn't there: Windows knows an endpoint which is
        unplugged or switched off by its id still, but has no volume to give for it.
        """
        if id == "":
            return self.microphone()
        return self._endpoint(self._enumerator.GetDevice(id), id)

    def _default(self, flow: int) -> _Endpoint:
        """The default endpoint for sound out or in, through the same IAudioEndpointVolume."""
        return self._endpoint(self._enumerator.GetDefaultAudioEndpoint(flow, self.CONSOLE))

    def _endpoint(self, device, id: str = "") -> _Endpoint:
        """A device's volume and mute, through IAudioEndpointVolume."""
        activated = device.Activate(self._interface._iid_, self._clsctx, None)
        return _Endpoint(activated.QueryInterface(self._interface), id)

    def _name(self, device) -> str:
        """
        An endpoint's id (IMMDevice::GetId): the string Windows knows it by, which stays the
        same across restarts and across the device being unplugged and plugged in again.
        """
        got = device.GetId()
        # The address as a number, or still in its c_void_p.
        address = getattr(got, "value", got)
        if not address:
            raise OSError("Windows gave the microphone no id")
        try:
            return self._text(address)
        finally:
            self._free(address)
