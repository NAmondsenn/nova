"""
App Menu Module.

What the app's tray icon shows, worked out from what the app knows: the menu, which icon, and
the text when the pointer rests on it. Nothing here draws anything or reaches the satellite, so
the PC and the Mac each give it their state and put the answer on their own tray.
"""

from typing import Dict, Iterable, List, NamedTuple, Optional

# The most characters of a hover which Windows shows: it cuts a longer one off where it stands.
HOVER_MOST = 127

# The one place for what is wrong: each thing which can be, by its kind, as the hover says it
# after "Nova: " and the menu's first line says it with a capital. Their order here is the order
# which wins when more than one holds - what stops Nova answering first, and of those what never
# mends itself before what may - so a new one is given its place here and nothing else changes.
# {computer} is "Mac" on a Mac and "computer" anywhere else, and {detail} and {file} are AppState's.
REASONS: Dict[str, str] = {
    # A microphone which became the default during Nova's mute and can't be muted: before
    # everything else, as nothing else here is his being heard when he asked not to be.
    "mic_live": "can't mute the microphone that's just been connected, so it's live",
    # Nova hasn't started, and won't until something is put right: {detail} is what ("No
    # password") and {file} the file it is in. Nothing below can hold then, as nothing runs.
    "cant_start": "can't start. {detail} in {file}",
    # The brain turned this satellite's password away, or has no satellite of its name.
    "password": "wrong password. Press New password for this {computer} on the settings page",
    "unknown": "the brain doesn't know this {computer}. Add it on the settings page",
    # The brain's name wasn't found, which is Tailscale's to find.
    "no_name": "can't find the brain. Is Tailscale on?",
    # It didn't answer, refused the connection, or hung up part way - first on a computer which
    # knows it is away from home, where the brain is only reached through Tailscale.
    "no_answer_away": "can't reach the brain from here. Is Tailscale on?",
    "no_answer": "the brain isn't answering",
    # Not connected, with no try having failed yet: starting, or only just lost.
    "not_connected": "not connected",
    # macOS won't let Nova have the microphone, so a press could only record silence. Below the
    # link's, as with no brain a press says that anyway. Its line of the menu opens the pane.
    "mic_refused": "not allowed to use the microphone. Allow Nova in System Settings, Privacy and Security, Microphone",
    # The last recording was given up because the microphone gave nothing at all: unplugged, or
    # the wrong one chosen on the computer. Until a recording next gets audio.
    "mic_silent": "no sound from the microphone. Check it's connected and switched on",
    # macOS has been told not to run one of Nova's LaunchAgents in the background (Login Items),
    # so it doesn't start at login, or can't be started for an update: it stops those, not Nova.
    "background_off": "not allowed to run in the background. Allow Nova in System Settings, General, Login Items",
    # The brain knows no address for the settings page, so its line is greyed - which stops one line
    # of the menu, not Nova. Opening the page at the brain's Tailscale address teaches it one.
    "no_page": "no address for the settings page yet. Open it once at the brain's Tailscale address",
    # Nothing wrong, so last: where the brain takes this computer to be, which decides where
    # what is set at it rings.
    "away": "away from home",
}

# The line which starts the app again, in the menu and in the menu of a Nova which can't start. It
# says where, as the settings page's "Restart Nova" restarts the brain and this one only the app here.
RESTART = "Restart Nova on this computer"

# The reasons whose line of the menu can be chosen, as there is a place on the computer where
# each is put right, with the id the app is given when it is: it opens that place.
OPENS: Dict[str, str] = {"mic_refused": "microphone_pane", "background_off": "login_items_pane"}


class AppState(NamedTuple):
    """
    What the app knows when it works out its menu.

    Attributes:
        connected: Whether the satellite is connected to the brain.
        mic_muted: Whether the microphone is muted, or None when it can't be reached.
        playing: Whether music is playing, or None when the app was never told.
        shortcut: The shortcut as shown ("Ctrl+Alt+N"), or None when there is none or it's taken.
        page: Whether there's an address for the settings page.
        at_logon: Whether the app starts when he signs in: his own choice, and on a Mac
            that macOS hasn't been told not to run what starts it.
        music: Whether the app has media controls, without which the brain ignores a press of
            Play or pause, or Next song, from it.
        mac: Whether this is the Mac's app, which says "Start at login" where Windows says
            "Start with Windows".
        reason: The one thing wrong, as one of REASONS' kinds - first_reason picks it - or None
            when nothing is.
        detail: What the reason's sentence is finished with, where it has a {detail}: only
            "cant_start" has.
        file: The file's whole path, where the sentence has a {file}: "cant_start" again. The
            menu says all of it, and the hover as much of its end as there's room for.
    """

    connected: bool
    mic_muted: Optional[bool]
    playing: Optional[bool]
    shortcut: Optional[str]
    page: bool
    at_logon: bool
    music: bool = True
    mac: bool = False
    reason: Optional[str] = None
    detail: str = ""
    file: str = ""


class Item(NamedTuple):
    """
    One line of the menu.

    Attributes:
        id: What the app does when it's chosen; empty for a separator.
        label: The words on the line; empty for a separator.
        keys: The shortcut shown beside the label, if any.
        ticked: Whether the line has a tick.
        enabled: Whether it can be chosen; a greyed line can't.
    """

    id: str
    label: str
    keys: str = ""
    ticked: bool = False
    enabled: bool = True


SEPARATOR = Item("", "")


def first_reason(holding: Iterable[Optional[str]]) -> Optional[str]:
    """
    Picks the one thing to say is wrong out of everything which is.

    Args:
        holding: The kind of each thing which is wrong, in any order, with None for each
            which isn't - so a caller lists what it looked at and never ranks.

    Returns:
        Whichever comes first in REASONS, or None when nothing is wrong.
    """
    wrong = set(holding)
    return next((kind for kind in REASONS if kind in wrong), None)


def _end_of(path: str, room: int) -> str:
    """
    Args:
        path: A file's whole path.
        room: The most characters there are for it, three or more.

    Returns:
        "..." and the end of the path, in no more than room: from the start of a folder's
        name where one is in reach, so what is left still reads as a path and names the
        file ("...\\AppData\\Local\\nova\\config\\.env"), and otherwise as much of its end as fits.
    """
    kept = path[len(path) - (room - 3):]
    folders = [kept.index(separator) for separator in "\\/" if separator in kept]
    return "..." + kept[min(folders, default=0):]


def _wrong(state: AppState, most: Optional[int] = None) -> Optional[str]:
    """
    Args:
        state: What the app knows.
        most: The most characters there are for it, or None where there's room for all of it.

    Returns:
        What is wrong as its sentence, without a capital, or None when nothing is. Only a
        file's path can take a sentence past most, and then the path loses its start - see
        _end_of - where the sentence would otherwise be cut off before the file's own name.
    """
    if state.reason is None:
        return None

    def said(file: str) -> str:
        return REASONS[state.reason].format(computer="Mac" if state.mac else "computer", detail=state.detail,
                                            file=file)

    whole = said(state.file)
    if most is None or len(whole) <= most or not state.file:
        return whole
    return said(_end_of(state.file, most - (len(whole) - len(state.file))))


def items(state: AppState) -> List[Item]:
    """
    Works out the menu.

    Args:
        state: What the app knows.

    Returns:
        The lines in order: listen, play_pause, next, mute, a separator, settings, at_logon,
        restart and quit. The music is greyed while not connected or without media controls,
        mute while the microphone can't be reached, and settings while there's no address for
        the page. When something is wrong, its sentence comes first, greyed, as "reason", with
        a separator under it - or, for one of OPENS, not greyed and with the id there - and when
        that is "cant_start", only restart and quit follow, as nothing else could work.
    """
    if state.playing is None:
        play_pause = "Play or pause"
    else:
        play_pause = "Pause" if state.playing else "Play"
    music = state.connected and state.music
    wrong = _wrong(state)
    first = [] if wrong is None else [Item(OPENS.get(state.reason, "reason"), wrong[0].upper() + wrong[1:],
                                           enabled=state.reason in OPENS), SEPARATOR]
    if state.reason == "cant_start":
        return first + [Item("restart", RESTART), Item("quit", "Quit")]
    return first + [
        Item("listen", "Listen", keys=state.shortcut or ""),
        Item("play_pause", play_pause, enabled=music),
        Item("next", "Next song", enabled=music),
        Item("mute", "Mute the microphone", ticked=state.mic_muted is True, enabled=state.mic_muted is not None),
        SEPARATOR,
        Item("settings", "Open the settings page", enabled=state.page),
        Item("at_logon", "Start at login" if state.mac else "Start with Windows", ticked=state.at_logon),
        Item("restart", RESTART),
        Item("quit", "Quit"),
    ]


def icon(state: AppState) -> str:
    """
    Picks the icon.

    Args:
        state: What the app knows.

    Returns:
        "offline" when not connected, else "muted" when the microphone is muted, else "ready".
    """
    if not state.connected:
        return "offline"
    return "muted" if state.mic_muted else "ready"


def hover(state: AppState) -> str:
    """
    Works out the text shown when the pointer rests on the icon.

    Args:
        state: What the app knows.

    Returns:
        "Nova: " and what is wrong, when something is - whatever the icon, so one sentence is
        all there ever is, with a file's path shortened from its start if that is what it
        takes to fit HOVER_MOST. Otherwise "Nova: not connected", "Nova: microphone muted" or
        "Nova", by the same rule as icon().
    """
    wrong = _wrong(state, HOVER_MOST - len("Nova: "))
    if wrong is not None:
        return f"Nova: {wrong}"
    return {"offline": "Nova: not connected", "muted": "Nova: microphone muted", "ready": "Nova"}[icon(state)]
