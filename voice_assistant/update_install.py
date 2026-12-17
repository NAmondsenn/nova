"""
Update Install Module (the bundle part and the zip part).

How the Pi installs the update its brain sent: the git bundle is written to the update
folder, checked to hold exactly the commit the brain said, and handed to
scripts/update_satellite.sh in a detached `systemd-run --user` job. The job is detached
because installing stops nova-satellite, and a child of the service would be stopped
with it. The script is copied out of the clone first, so moving the clone's files
underneath it can't change the script while it runs.

The PC has no git, so it gets a zip: the zip is unpacked into the update folder's `new`,
and scripts/windows/update_pc.ps1, run by the scheduled task "Nova update", does the rest.
It is a task of its own because installing stops "Nova start" and the launcher, and a child
of either would be stopped with them.

The Mac gets a zip too, and scripts/mac/update_mac.sh is run by a LaunchAgent of its own,
UPDATE_AGENT, for the same reason: it stops what runs Nova.

macOS lists that agent, and the two which start Nova, under System Settings, General, Login
Items, "Allow in the Background", where each can be switched off - and launchd then starts
none it was told not to. agent_standing asks macOS how one stands, so that is said rather than
taken for an agent which was never installed.
"""

import csv
import io
import json
import logging
import os
import plistlib
import re
import shutil
import subprocess
import sys
from typing import Any, Callable, Dict, Optional

from voice_assistant import mac_identity
from voice_assistant.update_archive import ArchiveError, unpack_zip, zip_commit

logger = logging.getLogger(__name__)

# The installer the running code carries, which is the one that runs.
SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "scripts", "update_satellite.sh")

# The Windows scripts the running code carries; the helper and what it dot-sources.
WINDOWS_SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "scripts", "windows")
HELPER_FILES = ("update_pc.ps1", "stop_nova.ps1")

# The Mac scripts the running code carries; the helper and what it calls.
MAC_SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "scripts", "mac")
MAC_HELPER_FILES = ("update_mac.sh", "stop_nova.sh")

# The three LaunchAgents scripts/mac/install.sh writes, as macOS lists them in Login Items: what
# starts Nova at login, what a deploy and an update start it with, and what installs an update.
# Each is named after the id the Nova.app installed on this Mac goes by, read as this loads:
# never after an id the code would rather have, as the agents which are there are that id's.
NOVA_AGENTS = mac_identity.agents(mac_identity.id_in_use())

# The LaunchAgent which runs the Mac's helper.
UPDATE_AGENT = NOVA_AGENTS[2]

# macOS's answers on a LaunchAgent's file (SMAppServiceStatus), as Nova says them: allowed to
# run, waiting on his approval - switched off in Login Items, or never allowed - and no such
# agent to be found. Its "not registered" (0) is for an app's own items, not a file's, so it is
# no answer here.
AGENT_STANDINGS = {1: "on", 2: "off", 3: "missing"}

# What the page says he has to do when the update agent is switched off, which no install mends.
UPDATES_SWITCHED_OFF = ("Nova's updates are switched off on the Mac. Switch Nova on in System Settings, General, "
                        "Login Items, under Allow in the Background, then press Update Nova again.")

# What mends a Mac whose update agent is missing, or whose update couldn't be taken back or
# signed: Nova's installer, run again on that Mac, where the command is run - from the folder
# its code was put in, which only its user knows. scripts/mac/update_mac.sh, the running
# code's copy and read by bash alone, has the same two written out; a test holds them together.
MAC_INSTALLER = "bash scripts/mac/setup.sh"
RUN_MAC_INSTALLER = "Run Nova's installer again on that Mac, from the folder Nova's code is in."

# What the page says when the code the brain sent would give this Mac's Nova another id: the
# brain is on code from before the Mac's, which is his to put right, on the brain.
BRAIN_IS_OLDER = ("This Mac's Nova is newer than the brain's, and the brain's can't be installed over it. "
                  "Update the brain, then press Update Nova again.")

# The scheduled task which runs the helper.
UPDATE_TASK = "Nova update"

# What a PC which can't update itself is told to run: Nova's installer (scripts/windows/setup.ps1),
# in a PowerShell window on that PC, from the folder Nova's code is in. Run again it is a repair.
PC_INSTALLER = "powershell -ExecutionPolicy Bypass -File scripts\\windows\\setup.ps1"

# What the PC's Nova tells the settings page while its update task runs with highest
# privileges, as installs from before 0.9.9 registered it: the task runs files any program on
# the PC can write, so any of them could run as administrator through it. check_app.ps1 says
# the same, in the same words; only an administrator can take the task away, and the next
# install registers it again at the ordinary level.
ELEVATED_TASK = {"why": "The PC's update task runs with highest privileges, so any program on the PC can run as "
                        "administrator through it. Remove it in an administrator's PowerShell, then install Nova "
                        "again.",
                 "command": "Unregister-ScheduledTask 'Nova update' -Confirm:$false"}

# How long git or systemd-run may take to answer.
RUN_TIMEOUT = 60

# How long a look at whether the installer is still running may take.
CHECK_TIMEOUT = 10


class InstallRefused(Exception):
    """
    The update can't be installed.

    Attributes:
        reason: What to tell the brain, in a sentence.
        needs_you: Optional {"why", "command"} for something he has to do.
    """

    def __init__(self, reason: str, needs_you: Optional[Dict] = None):
        super().__init__(reason)
        self.reason = reason
        self.needs_you = needs_you


class _BackgroundItems:
    """
    The one call of macOS's ServiceManagement Nova makes, loaded when this is made - which
    raises where it can't be: without PyObjC, or before macOS 13, which has no SMAppService.
    PyObjC has no package of its own for the framework among Nova's, so it is loaded by its
    path, and the class looked up by name. Tests give agent_standing a stand-in instead.
    """

    FRAMEWORK = "/System/Library/Frameworks/ServiceManagement.framework"

    def __init__(self):
        import Foundation
        import objc

        objc.loadBundle("ServiceManagement", {}, bundle_path=self.FRAMEWORK)
        self._service = objc.lookUpClass("SMAppService")
        self._url = Foundation.NSURL.fileURLWithPath_

    def status(self, plist: str) -> int:
        """macOS's SMAppServiceStatus for the LaunchAgent whose file this is."""
        return int(self._service.statusForLegacyURL_(self._url(plist)))


# The one _BackgroundItems, made at the first ask - or False once it couldn't be made, so a Mac
# which can't be asked isn't tried again at every look.
_background_items: Any = None


def agent_standing(label: str, items: Any = None, home: Optional[str] = None) -> Optional[str]:
    """
    How macOS stands on running one of Nova's LaunchAgents in the background.

    Args:
        label: The agent, one of NOVA_AGENTS.
        items: What answers for macOS (status(plist) giving an SMAppServiceStatus number) -
            the real one when None.
        home: The home folder its file is under - the running user's when None.

    Returns:
        "on"; "off" - switched off under Login Items, Allow in the Background, or never
        allowed there; "missing" - macOS finds no such agent, and its file isn't there - or
        None when macOS can't be asked or gives an answer Nova can't act on: off a Mac,
        before macOS 13, without PyObjC, a number Nova doesn't know, or "not found" for a file
        which is plainly there. None is never taken for anything being wrong.
    """
    global _background_items
    if items is None:
        if sys.platform != "darwin" or _background_items is False:
            return None
        if _background_items is None:
            try:
                _background_items = _BackgroundItems()
            except Exception as error:
                logger.warning("Couldn't ask macOS which of Nova's agents may run in the background: %s",
                               type(error).__name__)
                _background_items = False
                return None
        items = _background_items
    plist = os.path.join(home or os.path.expanduser("~"), "Library", "LaunchAgents", f"{label}.plist")
    try:
        standing = AGENT_STANDINGS.get(int(items.status(plist)))
    except Exception as error:
        logger.debug("Couldn't ask macOS how %s stands: %s", label, type(error).__name__)
        return None
    # Only believed when Nova can see as much itself: launchd loads a file which is there at
    # the next login whatever this says of it, so there is nothing to install again.
    return None if standing == "missing" and os.path.exists(plist) else standing


def install_bundle(project: str, folder: str, version: str, archive: bytes,
                   run: Callable = subprocess.run) -> None:
    """
    Checks a received git bundle and starts the detached install of it.

    Args:
        project: The clone Nova runs from.
        folder: The update folder, where the bundle and the script's copy are put.
        version: The commit the brain said the bundle holds.
        archive: The bundle's bytes.
        run: subprocess.run, or a stand-in.

    Raises:
        InstallRefused: If the bundle isn't a bundle of that commit, or the job won't start.
    """
    os.makedirs(folder, exist_ok=True)
    bundle = os.path.join(folder, "nova.bundle")
    script = os.path.join(folder, "update_satellite.sh")
    try:
        # Temporary names moved into place, so nothing reads a half-written file.
        with open(bundle + ".tmp", "wb") as file:
            file.write(archive)
        os.replace(bundle + ".tmp", bundle)
        _check_and_start(project, folder, version, bundle, script, run)
    except InstallRefused:
        # A bundle nothing will use is not left lying about.
        try:
            os.remove(bundle)
        except OSError:
            pass
        raise


def _check_and_start(project: str, folder: str, version: str, bundle: str, script: str,
                     run: Callable) -> None:
    """The checks and the start of install_bundle, once the bundle is written."""
    try:
        listed = run(["git", "-C", project, "bundle", "list-heads", bundle, "HEAD"],
                     capture_output=True, text=True, timeout=RUN_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning("Couldn't read the update's bundle: %s", error)
        raise InstallRefused("The update's code isn't the commit it said.")
    heads = listed.stdout.split() if listed.returncode == 0 else []
    if not heads or heads[0] != version:
        logger.warning("The update's bundle isn't commit %s", version[:12])
        raise InstallRefused("The update's code isn't the commit it said.")
    try:
        shutil.copyfile(SCRIPT, script + ".tmp")
        os.replace(script + ".tmp", script)
    except OSError as error:
        logger.warning("Couldn't copy the installer: %s", error)
        raise InstallRefused("The installer couldn't be copied, so the update wasn't started.")
    command = ["systemd-run", "--user", "--collect", "--quiet", "--unit", f"nova-update-{version[:12]}",
               "/bin/bash", script, project, version, bundle, folder]
    try:
        started = run(command, capture_output=True, text=True, timeout=RUN_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning("systemd-run didn't start: %s", error)
        raise InstallRefused("The installer couldn't be started.")
    if started.returncode != 0:
        logger.warning("systemd-run refused: %s", (started.stderr or "").strip()[-200:])
        raise InstallRefused("The installer couldn't be started.")


def install_zip(project: str, folder: str, version: str, previous: Optional[str], archive: bytes,
                run: Callable = subprocess.run) -> None:
    """
    Checks a received zip and starts the PC's helper to install it.

    The zip is unpacked into folder/new, the running code's copies of the helper and
    stop_nova.ps1 are put in the folder (so moving the installed code can't change them
    while they run), job.json says what to do, and the task "Nova update" is run.

    Args:
        project: The code Nova runs from (unused on the PC, kept as install_bundle's is).
        folder: The update folder.
        version: The commit the brain said the zip holds.
        previous: The commit running now, which the helper restores to, or None.
        archive: The zip's bytes.
        run: subprocess.run, or a stand-in.

    Raises:
        InstallRefused: If the zip isn't a zip of that commit, can't be written, or the
            task won't start. Nothing of the attempt is left in the folder.
    """
    _unpack_and_start(folder, version, previous, archive, WINDOWS_SCRIPTS, HELPER_FILES,
                      lambda: _start_task(run))


def install_mac_zip(project: str, folder: str, version: str, previous: Optional[str], archive: bytes,
                    run: Callable = subprocess.run, uid: Optional[int] = None) -> None:
    """
    Checks a received zip and starts the Mac's update agent to install it.

    The same steps as install_zip, with the Mac's helper files, and the LaunchAgent
    UPDATE_AGENT started with `launchctl kickstart`.

    Args:
        project: The code Nova runs from (unused on the Mac, kept as install_bundle's is).
        folder: The update folder.
        version: The commit the brain said the zip holds.
        previous: The commit running now, which the helper restores to, or None.
        archive: The zip's bytes.
        run: subprocess.run, or a stand-in.
        uid: The user whose agent it is; the running user's if None.

    Raises:
        InstallRefused: If the zip isn't a zip of that commit, can't be written, holds code
            which would give Nova another id (see _refuse_another_id), or the agent won't
            start. Nothing of the attempt is left in the folder.
    """
    if uid is None:
        uid = os.getuid()

    def start():
        _refuse_another_id(os.path.join(folder, "new"))
        _start_agent(run, uid)

    _unpack_and_start(folder, version, previous, archive, MAC_SCRIPTS, MAC_HELPER_FILES, start)


def _id_it_would_give(new: str) -> Optional[str]:
    """
    Args:
        new: The folder holding the code an update brought.

    Returns:
        What its scripts/mac/Info.plist has for Nova.app's id: an id, if its installer knows
        only that one; mac_identity.PLACEHOLDER, if it keeps whichever id the Mac has; or None
        if the file can't be read, which that code's own installer will say.
    """
    try:
        with open(os.path.join(new, "scripts", "mac", "Info.plist"), "rb") as file:
            written = plistlib.load(file).get("CFBundleIdentifier")
    except Exception:
        return None
    return written if isinstance(written, str) else None


def _refuse_another_id(new: str) -> None:
    """
    Refuses code whose installer would build Nova.app under an id which isn't this Mac's own.
    macOS keeps the microphone, Accessibility and Automation grants under the id, so that
    install would cost Nova all three with nobody at the Mac, and leave two sets of agents.
    It happens only one way: the Mac was installed from code newer than its brain's, which
    names one id alone, and the brain offers its own.

    Args:
        new: The folder holding the code the update brought.

    Raises:
        InstallRefused: If that code names an id and it isn't the id in use.
    """
    written = _id_it_would_give(new)
    if written is None or written == mac_identity.PLACEHOLDER or written == mac_identity.id_in_use():
        return
    logger.warning("The update's code builds Nova.app under an id which isn't this Mac's, so it isn't installed")
    # Nothing to run anywhere: it is the brain which needs updating.
    raise InstallRefused("The brain's code would give Nova on the Mac another identity.",
                         {"why": BRAIN_IS_OLDER, "command": ""})


def _unpack_and_start(folder: str, version: str, previous: Optional[str], archive: bytes, scripts: str,
                      helper_files: tuple, start: Callable) -> None:
    """The steps install_zip and install_mac_zip share: check, unpack, write the job, start it."""
    if zip_commit(archive) != version:
        logger.warning("The update's zip isn't commit %s", version[:12])
        raise InstallRefused("The update's code isn't the commit it said.")
    new = os.path.join(folder, "new")
    try:
        os.makedirs(folder, exist_ok=True)
        try:
            unpack_zip(archive, new)
        except ArchiveError as error:
            logger.warning("Couldn't unpack the update: %s", error)
            raise InstallRefused(f"The update couldn't be unpacked: {error}"[:200])
        for name in helper_files:
            # Temporary names moved into place, so the helper never reads half a file.
            shutil.copyfile(os.path.join(scripts, name), os.path.join(folder, name) + ".tmp")
            os.replace(os.path.join(folder, name) + ".tmp", os.path.join(folder, name))
        job = os.path.join(folder, "job.json")
        with open(job + ".tmp", "w", encoding="utf-8") as file:
            json.dump({"version": version, "previous": previous, "source": new}, file)
        os.replace(job + ".tmp", job)
        start()
    except OSError as error:
        _clean(folder, helper_files)
        logger.warning("Couldn't prepare the update: %s", error)
        raise InstallRefused(f"The update couldn't be prepared: {error.strerror or type(error).__name__}"[:200])
    except InstallRefused:
        _clean(folder, helper_files)
        raise


def _start_task(run: Callable) -> None:
    """Runs the task "Nova update"; InstallRefused, with the installer to run again, if it won't."""
    # The command is run on the PC itself: the installer registers the task again.
    needs_you = {"why": "The PC has no update task, so run Nova's installer again on that PC, in the folder Nova's "
                        "code is in.",
                 "command": PC_INSTALLER}
    try:
        started = run(["schtasks", "/Run", "/TN", UPDATE_TASK], capture_output=True, text=True,
                      timeout=RUN_TIMEOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning("schtasks didn't start: %s", error)
        raise InstallRefused("The update task couldn't be started.", needs_you)
    if started.returncode != 0:
        logger.warning("schtasks refused: %s", (started.stderr or "").strip()[-200:])
        raise InstallRefused("The update task couldn't be started.", needs_you)


def _start_agent(run: Callable, uid: int) -> None:
    """
    Starts the Mac's update agent; InstallRefused, with what he has to do, if it won't: switch
    Nova back on in Login Items if macOS says the agent is switched off there, which no install
    mends - and otherwise run Nova's installer again, as for an agent which was never installed.
    macOS is only asked once the agent hasn't started, so its answer never stops a try.
    """
    try:
        started = run(["launchctl", "kickstart", f"gui/{uid}/{UPDATE_AGENT}"], capture_output=True,
                      text=True, timeout=RUN_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as error:
        logger.warning("launchctl didn't start: %s", error)
        raise InstallRefused("The update agent couldn't be started.", _agent_needs_you())
    if started.returncode != 0:
        logger.warning("launchctl refused: %s", (started.stderr or "").strip()[-200:])
        raise InstallRefused("The update agent couldn't be started.", _agent_needs_you())


def _agent_needs_you() -> Dict:
    """What he has to do about an update agent which wouldn't start, as {"why", "command"}."""
    if agent_standing(UPDATE_AGENT) == "off":
        # Nothing to run anywhere: it is a switch at the Mac.
        return {"why": UPDATES_SWITCHED_OFF, "command": ""}
    return {"why": f"The Mac has no update agent. {RUN_MAC_INSTALLER}", "command": MAC_INSTALLER}


def installer_running(update_format: str, version: str, run: Callable = subprocess.run,
                      system: str = sys.platform) -> Optional[bool]:
    """
    Says whether the installer a hand-off started is still running.

    The Pi's is a transient systemd user unit, started with --collect so it vanishes when it
    ends; the PC's is the scheduled task "Nova update", whose status is "Running" meanwhile; the
    Mac's is the LaunchAgent, which launchd says is running.

    Args:
        update_format: "bundle" (the Pi) or "zip" (the PC or the Mac).
        version: The commit handed over, which names the Pi's unit.
        run: subprocess.run, or a stand-in.
        system: sys.platform, or a stand-in; "darwin" is the Mac.

    Returns:
        True if it is running, False if it has ended, None if that can't be told (the
        check failed, timed out or gave an answer which isn't understood).
    """
    try:
        if update_format == "zip":
            return _agent_running(run) if system == "darwin" else _task_running(run)
        return _unit_running(version, run)
    except Exception as error:
        # Whatever goes wrong, the hand-off loop must go on, so it is only never known.
        logger.debug("Couldn't tell whether the installer is running: %s", error)
        return None


def _unit_running(version: str, run: Callable) -> Optional[bool]:
    """installer_running for the Pi: systemd's state for the unit, or None if it gave none."""
    answer = run(["systemctl", "--user", "is-active", f"nova-update-{version[:12]}"],
                 capture_output=True, text=True, errors="replace", timeout=CHECK_TIMEOUT)
    state = (answer.stdout or "").strip()
    if state in ("active", "activating", "deactivating"):
        return True
    # is-active prints a state and exits non-zero for every one but active; a unit which
    # has gone is "inactive" (or "failed"), where no answer at all is a failure to ask.
    return False if state in ("inactive", "failed") else None


def _task_running(run: Callable) -> Optional[bool]:
    """installer_running for the PC: the task's status column, or None if it can't be read."""
    answer = run(["schtasks", "/Query", "/TN", UPDATE_TASK, "/FO", "CSV", "/NH"], capture_output=True,
                 text=True, errors="replace", timeout=CHECK_TIMEOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if answer.returncode != 0:
        return None
    rows = [row for row in csv.reader(io.StringIO(answer.stdout or "")) if row]
    if not rows or len(rows[0]) < 3:
        return None
    # Only the plain words count; a localised Windows says something else, and "Queued"
    # is neither, so those can't be told.
    status = rows[0][2].strip()
    if status == "Running":
        return True
    return False if status in ("Ready", "Disabled") else None


def _agent_running(run: Callable) -> Optional[bool]:
    """installer_running for the Mac: launchd's state for the agent, or None if it gave none."""
    answer = run(["launchctl", "print", f"gui/{os.getuid()}/{UPDATE_AGENT}"], capture_output=True,
                 text=True, errors="replace", timeout=CHECK_TIMEOUT)
    # A service which isn't loaded makes print fail, so that is a failure to ask.
    if answer.returncode != 0:
        return None
    lines = [line.strip() for line in (answer.stdout or "").splitlines() if line.strip()]
    if not lines:
        return None
    return "state = running" in lines


def update_task_elevated(run: Callable = subprocess.run) -> Optional[bool]:
    """
    Looks at the PC's task "Nova update", which nothing an update does may change (see
    update_pc.ps1), for the level it runs at. Only a query, which the ordinary token Nova runs
    with may make.

    Args:
        run: subprocess.run, or a stand-in.

    Returns:
        True if it runs at any level but the ordinary one (LeastPrivilege, which is also what a
        task which names none runs at), so a level this doesn't know is never passed over;
        False at the ordinary level; None if the look failed - no task, schtasks failed or
        timed out, or what it gave isn't a task - which says nothing either way.
    """
    try:
        answer = run(["schtasks", "/Query", "/TN", UPDATE_TASK, "/XML"], capture_output=True,
                     timeout=CHECK_TIMEOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as error:
        logger.debug("Couldn't ask schtasks about the update task: %s", error)
        return None
    if answer.returncode != 0:
        return None
    data = answer.stdout or b""
    # schtasks writes the task as UTF-16, with or without its mark, or in the console's own
    # code page: the tags are plain ASCII whichever it was.
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", errors="replace")
    elif b"\x00" in data:
        text = data.decode("utf-16-le", errors="replace")
    else:
        text = data.decode("utf-8", errors="replace")
    if "<Task" not in text or "</Task>" not in text:
        return None
    levels = re.findall(r"<RunLevel>\s*([^<]*?)\s*</RunLevel>", text)
    return any(level != "LeastPrivilege" for level in levels)


def _clean(folder: str, helper_files: tuple) -> None:
    """Removes what an install left in the folder: the unpacked code, job, helper copies and temporary files."""
    shutil.rmtree(os.path.join(folder, "new"), ignore_errors=True)
    for name in ("job.json", "job.json.tmp") + helper_files + tuple(n + ".tmp" for n in helper_files):
        try:
            os.remove(os.path.join(folder, name))
        except OSError:
            pass
