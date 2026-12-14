"""
Mac Volume Module.

The Mac's own volume and its microphone mute, for SystemVolume (see pc_volume.py) - the
output volume and mute, which scale everything the Mac plays, Nova included, and the input
volume, which is as near to a microphone mute as macOS has. See
docs/superpowers/specs/2026-11-26-mac-app-design.md.

It goes through AppleScript's `get volume settings` and `set volume`, run with osascript:
nothing to install, and no permission to ask for. macOS has no mute for the microphone,
so Nova's mute of it is the input volume at 0, with the level from before kept in a file
so a restart while muted doesn't lose it. Every script is run by run_script, which the
tests replace.

AppleScript only knows the default input, and a mute is of a named microphone, which is put
back by its name whichever input is the default by then (see pc_volume.py). So Core Audio
is asked two things, through ctypes, in MacDevices alone: the name of the default input -
its UID, which macOS keeps for a device across restarts and reconnections - and the volume
of a named input which is not the default. The default input's own volume stays with
AppleScript. Where Core Audio can't be asked, the microphone is the unnamed one, "", and
all is as it was before microphones had names.
"""

import logging
import os
import subprocess
from typing import Any, Callable, Dict, List, Optional, Tuple

from voice_assistant import paths, storage
from voice_assistant.pc_volume import CantBeMuted

logger = logging.getLogger(__name__)

# The most seconds each osascript is waited for. A change is a read and a write, so two of
# them have to fit in pc_volume's JOB_WAIT (3): a hung one is then an OSError of its own
# rather than a timeout of the volume's thread.
SCRIPT_WAIT = 1.2

# The input volume, in percent, an unmute gives when none was saved from before the mute
# (it was muted by hand, or the file was lost).
RESTORE_INPUT = 75

# The input volume of each microphone from before Nova's mute of it, by its name:
# {"levels": {name: 1 to 100}}. An older Nova kept one level and no name, {"level": 1 to 100},
# which is read as the unnamed microphone's where there is no "levels" beside it. Beside
# "levels" it is a copy, for that older Nova, of the level of the default microphone as it was
# last muted, named in "level_of": an update taken back in the middle of a mute lands on code
# which reads "level" alone, and puts the default input back to it as the hour ends.
LEVEL_FILE = os.path.join(paths.DATA_DIR, "mic_level_before_mute.json")


def run_script(script: str) -> str:
    """
    Runs one line of AppleScript.

    Args:
        script: The AppleScript.

    Returns:
        What osascript printed, without the line end.

    Raises:
        OSError: osascript isn't there, failed, or took longer than SCRIPT_WAIT seconds.
    """
    try:
        done = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=True,
                              timeout=SCRIPT_WAIT)
    except subprocess.SubprocessError as e:
        raise OSError(f"osascript failed ({type(e).__name__})") from e
    return done.stdout.strip()


def parse_settings(text: str) -> Dict[str, Any]:
    """
    Reads the line `get volume settings` prints.

    Args:
        text: For example "output volume:44, input volume:75, alert volume:100, output muted:false".

    Returns:
        Each setting by its name: the volumes as whole numbers, the mute as a bool, and None
        for a `missing value` (a device with no volume to set).
    """
    settings: Dict[str, Any] = {}
    for part in text.split(","):
        name, _, value = part.strip().partition(":")
        value = value.strip()
        if value == "missing value":
            settings[name] = None
        elif value in ("true", "false"):
            settings[name] = value == "true"
        else:
            try:
                settings[name] = int(float(value))
            except ValueError:
                settings[name] = None
    return settings


class _Output:
    """The output's volume as 0 to 1, and its mute, in the shape pc_volume's _Endpoint has."""

    def __init__(self, run: Callable[[str], str]):
        # Read by the first thing asked of this object and kept until a change (which clears it), so a
        # job which asks several things reads once.
        self._read: Optional[Dict[str, Any]] = None
        self._run = self._clearing(run)

    def _clearing(self, run):
        def go(script: str) -> str:
            if script != "get volume settings":
                self._read = None
            return run(script)
        return go

    def _settings(self) -> Dict[str, Any]:
        if self._read is None:
            self._read = parse_settings(self._run("get volume settings"))
        return self._read

    def _volume(self) -> int:
        value = self._settings().get("output volume")
        if value is None:
            raise OSError("The output has no volume to set")
        return value

    def level(self) -> float:
        return self._volume() / 100

    def set_level(self, level: float):
        self._run(f"set volume output volume {round(max(0.0, min(1.0, level)) * 100)}")

    def muted(self) -> bool:
        return bool(self._settings().get("output muted"))

    def set_mute(self, mute: bool):
        self._run("set volume with output muted" if mute else "set volume without output muted")


class _Levels:
    """The level each microphone was at before Nova's mute of it, by name, in the level file."""

    def __init__(self, level_file: str):
        self._level_file = level_file

    def _read(self) -> Tuple[Dict[str, int], Optional[str]]:
        """
        Every level kept which makes sense, none if the file isn't there or can't be read -
        and the name of the microphone whose level is copied for an older Nova, if any is.
        """
        try:
            kept = storage.load_json(self._level_file)
        except (OSError, ValueError):
            return {}, None
        if not isinstance(kept, dict):
            return {}, None
        if isinstance(kept.get("levels"), dict):
            levels, copied = dict(kept["levels"]), kept.get("level_of")
        else:
            # As an older Nova kept it, naming no microphone.
            levels, copied = ({"": kept["level"]} if "level" in kept else {}), None
        levels = {name: round(level) for name, level in levels.items()
                  if isinstance(name, str) and isinstance(level, (int, float)) and not isinstance(level, bool)
                  and 0 < level <= 100}
        return levels, copied if isinstance(copied, str) and copied in levels else None

    def _write(self, levels: Dict[str, int], copied: Optional[str]):
        """
        Writes the levels, with the copy for an older Nova of the one named, where it is
        still kept. Raises OSError.
        """
        kept: Dict[str, Any] = {"levels": levels}
        if copied in levels:
            kept.update(level=levels[copied], level_of=copied)
        storage.save_json(self._level_file, kept)

    def keep(self, name: str, level: int, default: bool = False):
        """
        Keeps a microphone's level as it is muted. One which can't be kept is logged: the unmute
        then gives RESTORE_INPUT.

        Args:
            name: The microphone's name.
            level: Its level, in percent.
            default: Whether it is the default input, whose level is the one copied for an
                older Nova - which only ever puts the default input back.
        """
        levels, copied = self._read()
        levels[name] = level
        try:
            self._write(levels, name if default else copied)
        except OSError as e:
            logger.warning(f"Couldn't keep the microphone's level before its mute ({type(e).__name__})")

    def level(self, name: str) -> int:
        """
        The level a microphone was at before its mute: its own, else the one kept with no name
        (by an older Nova, or while Core Audio couldn't name it), else RESTORE_INPUT.
        """
        levels, _ = self._read()
        return levels.get(name, levels.get("", RESTORE_INPUT))

    def forget(self, name: str):
        """
        Forgets a microphone's level once it is back on, and the one kept with no name, which
        was then this one's - and removes the file with the last of them.
        """
        levels, copied = self._read()
        left = {other: level for other, level in levels.items() if other not in (name, "")}
        try:
            if left:
                if left != levels:
                    self._write(left, copied)
            else:
                os.remove(self._level_file)
        except FileNotFoundError:
            pass
        except OSError as e:
            logger.warning(f"Couldn't remove the microphone's saved level ({type(e).__name__})")


class _Input:
    """A microphone's volume as 0 to 1, muted when it is 0, in the shape pc_volume's _Endpoint has, with its name."""

    def __init__(self, id: str, read: Callable[[], int], write: Callable[[int], None], levels: _Levels,
                 default: bool = False):
        """
        Args:
            id: The microphone's name - its UID, or "" for the default one unnamed.
            read: Gives its volume now, in percent. Raises OSError if it has none to give.
            write: Sets its volume, in percent.
            levels: Where its level from before a mute is kept.
            default: Whether it is the default input, reached through AppleScript.
        """
        self.id = id
        self._read = read
        self._write = write
        self._levels = levels
        self._default = default

    def level(self) -> float:
        return self._read() / 100

    def set_level(self, level: float):
        self._write(round(max(0.0, min(1.0, level)) * 100))

    def muted(self) -> bool:
        return self._read() == 0

    def set_mute(self, mute: bool):
        """
        Mutes by setting the input volume to 0, keeping what it was in the level file, or puts
        it back and forgets the level. A mute when it's already 0 keeps the level from before.
        """
        if mute:
            now = self._read()
            if now > 0:
                self._levels.keep(self.id, now, default=self._default)
            self._write(0)
            return
        # An unmute of a microphone which isn't muted leaves its level alone.
        if self._read() == 0:
            self._write(self._levels.level(self.id))
        self._levels.forget(self.id)


def _four(code: str) -> int:
    """One of Core Audio's four-character codes, as the number it takes."""
    return int.from_bytes(code.encode("ascii"), "big")


class MacDevices:
    """
    Core Audio's own word on the Mac's sound devices, through ctypes: which input and which
    output is the default, each by its UID - the name macOS keeps for a device across restarts
    and reconnections - and the volume of an input by that name, default or not. Every call
    to Core Audio and Core Foundation is made here and nowhere else. Raises OSError where
    either can't be loaded, which is anywhere but a Mac, and AttributeError where one hasn't a
    function this uses.

    Nothing Core Audio answers is used until it has been checked: a status which isn't 0, an
    answer which isn't the size asked for, a UID which isn't a string, and a volume which
    isn't 0 to 1 are each an OSError, as an input which isn't there is. So whoever asks either
    falls back to AppleScript or says it couldn't, and nothing wrong is ever acted on.
    """

    AUDIO = "/System/Library/Frameworks/CoreAudio.framework/CoreAudio"
    FOUNDATION = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
    # AudioHardwareBase.h and AudioHardware.h: the one system object, and "no such object".
    SYSTEM = 1
    UNKNOWN = 0
    # Selectors: the system's default input and output device, the device a UID belongs to,
    # a device's UID, and a volume control's value as 0 to 1.
    DEFAULT_INPUT = "dIn "
    DEFAULT_OUTPUT = "dOut"
    DEVICE_FOR_UID = "uidd"
    DEVICE_UID = "uid "
    VOLUME = "volm"
    # Scopes: the object as a whole, and its input side.
    GLOBAL = "glob"
    INPUT = "inpt"
    # Elements: the main one, and the first two channels, for a device with a volume control
    # on each channel instead of one for all.
    MAIN = 0
    CHANNELS = (1, 2)
    # CFString.h: kCFStringEncodingUTF8. The longest UID read, in bytes.
    UTF8 = 0x08000100
    UID_MOST = 1024

    def __init__(self, load: Optional[Callable[[str], Any]] = None):
        """
        Args:
            load: Loads a framework by its path - ctypes.CDLL when left out; tests give fakes
                of the two.
        """
        import ctypes

        load = load if load is not None else ctypes.CDLL
        c_void_p, c_uint32, c_int32, c_ubyte = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int32, ctypes.c_ubyte

        class Address(ctypes.Structure):
            """AudioObjectPropertyAddress."""
            _fields_ = [("selector", c_uint32), ("scope", c_uint32), ("element", c_uint32)]

        self._ctypes = ctypes
        self._Address = Address
        address = ctypes.POINTER(Address)
        audio = load(self.AUDIO)
        foundation = load(self.FOUNDATION)
        # Each as its header declares it: OSStatus is a 32-bit int, Boolean an unsigned char,
        # an AudioObjectID a UInt32, CFIndex a long, a CFStringRef a pointer.
        for library, name, argtypes, restype in (
            (audio, "AudioObjectHasProperty", [c_uint32, address], c_ubyte),
            (audio, "AudioObjectIsPropertySettable", [c_uint32, address, ctypes.POINTER(c_ubyte)], c_int32),
            (audio, "AudioObjectGetPropertyData", [c_uint32, address, c_uint32, c_void_p,
                                                   ctypes.POINTER(c_uint32), c_void_p], c_int32),
            (audio, "AudioObjectSetPropertyData", [c_uint32, address, c_uint32, c_void_p, c_uint32, c_void_p],
             c_int32),
            (foundation, "CFStringCreateWithCString", [c_void_p, ctypes.c_char_p, c_uint32], c_void_p),
            (foundation, "CFStringGetCString", [c_void_p, ctypes.c_char_p, ctypes.c_long, c_uint32], c_ubyte),
            # A CFTypeID is an unsigned long.
            (foundation, "CFGetTypeID", [c_void_p], ctypes.c_ulong),
            (foundation, "CFStringGetTypeID", [], ctypes.c_ulong),
            (foundation, "CFRelease", [c_void_p], None),
        ):
            function = getattr(library, name)
            function.argtypes, function.restype = argtypes, restype
        self._audio = audio
        self._foundation = foundation

    def default_input(self) -> str:
        """The UID of the default input. Raises OSError when the Mac has none."""
        return self._uid(self._default(self.DEFAULT_INPUT))

    def default_output(self) -> str:
        """The UID of the default output. Raises OSError when the Mac has none."""
        return self._uid(self._default(self.DEFAULT_OUTPUT))

    def input_volume(self, uid: str) -> float:
        """
        The input volume of the device with this UID, as 0 to 1 - the loudest of its controls.

        Raises:
            OSError: It isn't there now, has no input volume, or Core Audio refused.
        """
        ctypes = self._ctypes
        device = self._device(uid)
        volumes = [self._get(device, self.VOLUME, self.INPUT, element, ctypes.c_float)
                   for element in self._volume_elements(device)]
        # Said this way round, so that what isn't a number at all is refused too.
        if not all(0.0 <= volume <= 1.0 for volume in volumes):
            raise OSError("Core Audio gave the input a volume which isn't 0 to 1")
        return max(volumes)

    def set_input_volume(self, uid: str, level: float):
        """
        Sets the input volume of the device with this UID, on each of its controls.

        Args:
            uid: The device's UID.
            level: 0 to 1.

        Raises:
            OSError: It isn't there now, has no input volume which can be set, or Core Audio refused.
        """
        ctypes = self._ctypes
        device = self._device(uid)
        value = ctypes.c_float(max(0.0, min(1.0, level)))
        for element in self._volume_elements(device):
            address = self._Address(_four(self.VOLUME), _four(self.INPUT), element)
            settable = ctypes.c_ubyte(0)
            status = self._audio.AudioObjectIsPropertySettable(device, ctypes.byref(address), ctypes.byref(settable))
            if status != 0 or not settable.value:
                raise OSError("The input's volume can't be set")
            status = self._audio.AudioObjectSetPropertyData(device, ctypes.byref(address), 0, None,
                                                            ctypes.sizeof(value), ctypes.byref(value))
            if status != 0:
                raise OSError(f"Core Audio couldn't set the input's volume, error {status}")

    def _volume_elements(self, device: int) -> List[int]:
        """Where a device's input volume is: its main control if it has one, else its first two channels'."""
        ctypes = self._ctypes

        def has(element: int) -> bool:
            address = self._Address(_four(self.VOLUME), _four(self.INPUT), element)
            return bool(self._audio.AudioObjectHasProperty(device, ctypes.byref(address)))

        elements = [self.MAIN] if has(self.MAIN) else [element for element in self.CHANNELS if has(element)]
        if not elements:
            raise OSError("The input has no volume to set")
        return elements

    def _default(self, selector: str) -> int:
        """The system's default device for sound in or out, as Core Audio numbers it for now."""
        device = self._get(self.SYSTEM, selector, self.GLOBAL, self.MAIN, self._ctypes.c_uint32)
        if device == self.UNKNOWN:
            raise OSError("The Mac has no such sound device")
        return device

    def _uid(self, device: int) -> str:
        """A device's UID, read from the CFString Core Audio gives, which is this caller's to release."""
        ctypes = self._ctypes
        text = self._get(device, self.DEVICE_UID, self.GLOBAL, self.MAIN, ctypes.c_void_p)
        if not text:
            raise OSError("Core Audio gave the device no UID")
        try:
            if self._foundation.CFGetTypeID(text) != self._foundation.CFStringGetTypeID():
                raise OSError("Core Audio gave the device a UID which isn't a string")
            buffer = ctypes.create_string_buffer(self.UID_MOST)
            if not self._foundation.CFStringGetCString(text, buffer, self.UID_MOST, self.UTF8):
                raise OSError("The device's UID couldn't be read")
            return buffer.value.decode("utf-8")
        finally:
            self._foundation.CFRelease(text)

    def _device(self, uid: str) -> int:
        """The device with this UID, as Core Audio numbers it for now. Raises OSError when none is there."""
        ctypes = self._ctypes
        text = self._foundation.CFStringCreateWithCString(None, uid.encode("utf-8"), self.UTF8)
        if not text:
            raise OSError("The device's UID couldn't be given to Core Audio")
        try:
            # The UID goes in as the qualifier; no device having it is not an error, but UNKNOWN.
            device = self._get(self.SYSTEM, self.DEVICE_FOR_UID, self.GLOBAL, self.MAIN, ctypes.c_uint32,
                               qualifier=ctypes.c_void_p(text))
        finally:
            self._foundation.CFRelease(text)
        if device == self.UNKNOWN:
            raise OSError("That sound device isn't there now")
        return device

    def _get(self, target: int, selector: str, scope: str, element: int, kind, qualifier=None):
        """
        Reads one property of a Core Audio object (AudioObjectGetPropertyData).

        Args:
            target: The object's id.
            selector, scope, element: The property's address.
            kind: The ctypes type of its value.
            qualifier: What the property is asked about, as a ctypes value, if it takes one.

        Raises:
            OSError: Core Audio refused.
        """
        ctypes = self._ctypes
        address = self._Address(_four(selector), _four(scope), element)
        value = kind()
        size = ctypes.c_uint32(ctypes.sizeof(value))
        status = self._audio.AudioObjectGetPropertyData(
            target, ctypes.byref(address), 0 if qualifier is None else ctypes.sizeof(qualifier),
            None if qualifier is None else ctypes.byref(qualifier), ctypes.byref(size), ctypes.byref(value))
        if status != 0:
            raise OSError(f"Core Audio couldn't read {selector!r}, error {status}")
        if size.value != ctypes.sizeof(value):
            # Anything else is not the value asked for, and part of it is whatever was there before.
            raise OSError(f"Core Audio gave {selector!r} in the wrong size, {size.value} bytes")
        return value.value


class MacAudio:
    """The Mac's output and microphones, as pc_volume.SystemVolume's backend contract has them."""

    def __init__(self, run: Callable[[str], str] = run_script, level_file: str = LEVEL_FILE,
                 devices: Optional[Callable[[], Any]] = None):
        """
        Args:
            run: Runs a line of AppleScript and gives what it printed - run_script, or a fake.
            level_file: Where each microphone's level from before a mute is kept.
            devices: Makes what names the Mac's inputs and reaches one which isn't the default -
                MacDevices when left out, or a fake.
        """
        self._run = run
        self._levels = _Levels(level_file)
        self._make_devices = devices if devices is not None else MacDevices
        self._devices: Optional[Any] = None
        # Whether Core Audio failing to name the default input has been logged, so it is once.
        self._unnamed = False
        # Nothing is run now: a first osascript which is slow, as one can be while the Mac logs
        # in, is then one call's failure, not the volume's for as long as the satellite runs.

    def endpoint(self) -> _Output:
        """The output's volume and mute."""
        return _Output(self._run)

    def microphone(self) -> _Input:
        """The default microphone's volume, and its mute, which is that volume at 0 - with its name."""
        return self._default_input(self._default_name())

    def microphones(self) -> List[_Input]:
        """Every microphone programs listen to unless told otherwise: on a Mac, the default one alone."""
        return [self.microphone()]

    def microphone_named(self, id: str) -> _Input:
        """
        The microphone with this name, whether or not it's the default - or the default one
        for "". The default goes through AppleScript, as ever; another through Core Audio, and
        raises OSError while it isn't there, or has no volume Core Audio can set.
        """
        if id in ("", self._default_name()):
            return self._default_input(id)
        devices = self._core_audio()
        if devices is None:
            raise OSError("Only the default microphone can be reached without Core Audio")

        def volume() -> int:
            return round(devices.input_volume(id) * 100)

        def set_volume(percent: int):
            devices.set_input_volume(id, percent / 100)
            # Looked at again, rather than taken at Core Audio's word: a level which stayed at
            # 0 counted as put back would leave the microphone silent with nothing owed.
            if (volume() == 0) != (percent == 0):
                raise OSError("The input's volume didn't change")

        return _Input(id, volume, set_volume, self._levels)

    def _default_input(self, id: str) -> _Input:
        """The default input through AppleScript, under this name."""
        # Read by the first thing asked and kept until a change, as _Output's is, so a job reads once.
        read: Dict[str, Any] = {}

        def volume() -> int:
            if not read:
                read.update(parse_settings(self._run("get volume settings")))
            value = read.get("input volume")
            if value is None:
                # `missing value`: the input is there, and has no volume of its own.
                raise CantBeMuted("The input has no volume to set")
            return value

        def set_volume(percent: int):
            read.clear()
            self._run(f"set volume input volume {percent}")

        return _Input(id, volume, set_volume, self._levels, default=True)

    def _core_audio(self) -> Optional[Any]:
        """MacDevices, made at its first use and tried again at the next if it couldn't be - or None."""
        if self._devices is None:
            try:
                self._devices = self._make_devices()
            except Exception as e:
                self._say_unnamed(e)
        return self._devices

    def _default_name(self) -> str:
        """The default input's UID, or "" where Core Audio can't say - logged once."""
        devices = self._core_audio()
        if devices is None:
            return ""
        try:
            return devices.default_input()
        except Exception as e:
            self._say_unnamed(e)
            return ""

    def _say_unnamed(self, error: Exception):
        if not self._unnamed:
            self._unnamed = True
            logger.warning("Couldn't ask Core Audio which microphone is the default, so Nova's mute follows "
                           f"whichever is ({type(error).__name__})")
