"""
Update Install Test
Checks the bundle part of the Pi's installer: a bundle is only handed to the detached
installer if its head is the commit the brain said, and the installer is the script the
running code carries, copied out of the clone it is about to move.
"""

import os
import subprocess

import pytest

from voice_assistant import update_install


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def make_bundle(tmp_path):
    """A repo with one commit, and the bytes of its bundle; returns (version, bytes)."""
    repo = tmp_path / "brain"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "one")
    bundle = tmp_path / "made.bundle"
    git(repo, "bundle", "create", "-q", str(bundle), "HEAD")
    return git(repo, "rev-parse", "HEAD"), bundle.read_bytes()


class Runs:
    """A run stand-in noting each command."""

    def __init__(self, code=0):
        self.calls = []
        self.code = code

    def __call__(self, command, **kwargs):
        self.calls.append(command)
        if command[0] == "git":
            return subprocess.run(command, **kwargs)
        return subprocess.CompletedProcess(command, self.code, "", "systemd-run said no")


def test_a_bundle_of_the_right_commit_starts_the_detached_install(tmp_path):
    version, archive = make_bundle(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    git(project, "init", "-q")
    folder = tmp_path / "updates"
    run = Runs()
    update_install.install_bundle(str(project), str(folder), version, archive, run=run)
    started = [c for c in run.calls if c[0] == "systemd-run"][0]
    assert started[:4] == ["systemd-run", "--user", "--collect", "--quiet"]
    assert f"nova-update-{version[:12]}" in started
    script = folder / "update_satellite.sh"
    assert script.exists()
    assert started[-6:] == ["/bin/bash", str(script), str(project), version, str(folder / "nova.bundle"),
                            str(folder)][-6:]
    assert (folder / "nova.bundle").read_bytes() == archive


def test_a_bundle_of_another_commit_is_refused_and_starts_nothing(tmp_path):
    version, archive = make_bundle(tmp_path)
    run = Runs()
    with pytest.raises(update_install.InstallRefused) as refused:
        update_install.install_bundle(str(tmp_path), str(tmp_path / "updates"), "b" * 40, archive, run=run)
    assert refused.value.reason == "The update's code isn't the commit it said."
    assert not [c for c in run.calls if c[0] == "systemd-run"]


def test_a_failed_systemd_run_is_refused(tmp_path):
    version, archive = make_bundle(tmp_path)
    with pytest.raises(update_install.InstallRefused):
        update_install.install_bundle(str(tmp_path), str(tmp_path / "updates"), version, archive,
                                      run=Runs(code=1))


def test_a_refused_bundle_is_removed(tmp_path):
    version, archive = make_bundle(tmp_path)
    with pytest.raises(update_install.InstallRefused):
        update_install.install_bundle(str(tmp_path), str(tmp_path / "updates"), "b" * 40, archive, run=Runs())
    assert not (tmp_path / "updates" / "nova.bundle").exists()


def make_zip(version, files=None):
    """A zip of a few files whose comment is a commit, as git archive makes."""
    import io
    import zipfile
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as made:
        for name, text in (files or {"satellite.py": "x"}).items():
            made.writestr(name, text)
        made.comment = version.encode()
    return buffer.getvalue()


class TaskRuns:
    """A run stand-in for schtasks, noting each command and its keyword arguments."""

    def __init__(self, code=0):
        self.calls = []
        self.kwargs = []
        self.code = code

    def __call__(self, command, **kwargs):
        self.calls.append(command)
        self.kwargs.append(kwargs)
        return subprocess.CompletedProcess(command, self.code, "", "ERROR: no such task")


def test_a_zip_of_the_right_commit_is_unpacked_and_the_task_run(tmp_path):
    import json
    version = "a" * 40
    folder = tmp_path / "update"
    run = TaskRuns()
    update_install.install_zip("p", str(folder), version, "b" * 40, make_zip(version), run=run)
    assert (folder / "new" / "satellite.py").read_text() == "x"
    for name in ("update_pc.ps1", "stop_nova.ps1"):
        # Compared first: pytest would otherwise work out how two whole scripts differ.
        with open(os.path.join(update_install.WINDOWS_SCRIPTS, name), "rb") as script:
            same = (folder / name).read_bytes() == script.read()
        assert same, name
    assert json.loads((folder / "job.json").read_text()) == {
        "version": version, "previous": "b" * 40, "source": str(folder / "new")}
    assert run.calls == [["schtasks", "/Run", "/TN", "Nova update"]]
    # Never a window on Windows; on this machine the constant isn't there, so 0.
    assert run.kwargs[0]["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)
    assert not [n for n in os.listdir(folder) if n.endswith(".tmp")]


def test_a_zip_of_another_commit_is_refused_and_runs_nothing(tmp_path):
    folder = tmp_path / "update"
    run = TaskRuns()
    with pytest.raises(update_install.InstallRefused) as refused:
        update_install.install_zip("p", str(folder), "b" * 40, None, make_zip("a" * 40), run=run)
    assert refused.value.reason == "The update's code isn't the commit it said."
    assert run.calls == []
    assert not (folder / "new").exists() and not (folder / "job.json").exists()


def test_no_update_task_says_to_run_the_installer_again_on_the_pc(tmp_path):
    """It named the owner's own deploy script, which runs from a third machine nobody else has."""
    version = "a" * 40
    folder = tmp_path / "update"
    with pytest.raises(update_install.InstallRefused) as refused:
        update_install.install_zip("p", str(folder), version, None, make_zip(version), run=TaskRuns(code=1))
    assert refused.value.needs_you == {
        "why": "The PC has no update task, so run Nova's installer again on that PC, in the folder Nova's code is in.",
        "command": "powershell -ExecutionPolicy Bypass -File scripts\\windows\\setup.ps1"}
    # The installer it names is in the tree, and the whole of each is shown: the brain keeps 200 of either.
    assert os.path.exists(os.path.join(update_install.WINDOWS_SCRIPTS, "setup.ps1"))
    assert all(len(text) <= 200 for text in refused.value.needs_you.values())
    # What was written for a task that won't run is not left to be taken for a job.
    assert not (folder / "new").exists() and not (folder / "job.json").exists()


def test_an_unwritable_folder_is_refused_with_a_reason(tmp_path):
    version = "a" * 40
    blocker = tmp_path / "update"
    blocker.write_text("a file, not a folder")
    with pytest.raises(update_install.InstallRefused) as refused:
        update_install.install_zip("p", str(blocker), version, None, make_zip(version), run=TaskRuns())
    assert refused.value.reason.startswith("The update couldn't be prepared")


class Answers:
    """A run stand-in giving one answer, or raising, and noting what it was asked."""

    def __init__(self, code=0, out="", error=None):
        self.calls = []
        self.kwargs = []
        self.code = code
        self.out = out
        self.error = error

    def __call__(self, command, **kwargs):
        self.calls.append(command)
        self.kwargs.append(kwargs)
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(command, self.code, self.out, "")


VERSION_ID = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize("state, expected", [("active", True), ("activating", True),
                                             ("inactive", False), ("failed", False)])
def test_the_pi_installer_runs_while_its_unit_is_active(state, expected):
    run = Answers(code=0 if expected else 3, out=state + "\n")
    assert update_install.installer_running("bundle", VERSION_ID, run=run) is expected
    assert run.calls == [["systemctl", "--user", "is-active", "nova-update-0123456789ab"]]
    assert run.kwargs[0]["timeout"] == 10


def test_a_pi_installer_check_which_cannot_be_made_is_not_known():
    for error in (OSError("no systemctl"), subprocess.TimeoutExpired("systemctl", 10)):
        assert update_install.installer_running("bundle", VERSION_ID, run=Answers(error=error)) is None
    # An answer which isn't a state, as systemd's own failure to answer is.
    assert update_install.installer_running("bundle", VERSION_ID, run=Answers(code=1, out="")) is None


@pytest.mark.parametrize("out, expected", [('"Nova update","N/A","Running"\r\n', True),
                                           ('"Nova update","N/A","Ready"\r\n', False),
                                           ('"Nova update","30/11/2026 10:00:00","Disabled"\r\n', False)])
def test_the_pc_installer_runs_while_its_task_is_running(out, expected):
    run = Answers(out=out)
    assert update_install.installer_running("zip", VERSION_ID, run=run) is expected
    assert run.calls == [["schtasks", "/Query", "/TN", "Nova update", "/FO", "CSV", "/NH"]]
    assert run.kwargs[0]["timeout"] == 10
    assert "creationflags" in run.kwargs[0]


def test_a_pc_installer_check_which_cannot_be_made_is_not_known():
    assert update_install.installer_running("zip", VERSION_ID, run=Answers(code=1)) is None
    assert update_install.installer_running("zip", VERSION_ID, run=Answers(out="")) is None
    assert update_install.installer_running("zip", VERSION_ID, run=Answers(out="not,csv\n")) is None
    assert update_install.installer_running("zip", VERSION_ID, run=Answers(error=OSError("x"))) is None


def test_a_pc_task_name_in_a_quoted_comma_is_parsed_as_csv():
    run = Answers(out='"Nova, update","N/A","Running"\n')
    assert update_install.installer_running("zip", VERSION_ID, run=run) is True


@pytest.mark.parametrize("out", ['"Nova update","N/A","Queued"\r\n', '"Nova update","N/A","Wird ausgef\u00fchrt"\r\n'])
def test_a_pc_status_which_isnt_plainly_ready_or_running_is_not_known(out):
    assert update_install.installer_running("zip", VERSION_ID, run=Answers(out=out)) is None


def test_a_pi_unit_which_is_deactivating_is_still_running_and_an_odd_state_is_not_known():
    assert update_install.installer_running("bundle", VERSION_ID, run=Answers(out="deactivating\n")) is True
    assert update_install.installer_running("bundle", VERSION_ID, run=Answers(out="reloading\n")) is None


@pytest.mark.parametrize("fmt", ["bundle", "zip"])
def test_a_surprise_in_the_check_is_not_known_rather_than_raised(fmt):
    assert update_install.installer_running(fmt, VERSION_ID, run=Answers(error=ValueError("odd"))) is None
    assert update_install.installer_running(fmt, VERSION_ID, run=Answers(error=UnicodeDecodeError(
        "utf-8", b"\xff", 0, 1, "bad"))) is None


def test_the_check_replaces_what_it_cannot_decode():
    run = Answers(out="inactive\n")
    update_install.installer_running("bundle", VERSION_ID, run=run)
    assert run.kwargs[0]["errors"] == "replace"


class AgentRuns:
    """A run stand-in for launchctl, noting each command and its keyword arguments."""

    def __init__(self, code=0):
        self.calls = []
        self.kwargs = []
        self.code = code

    def __call__(self, command, **kwargs):
        self.calls.append(command)
        self.kwargs.append(kwargs)
        return subprocess.CompletedProcess(command, self.code, "", "Could not find service")


@pytest.fixture
def mac_scripts(tmp_path, monkeypatch):
    """Stand-ins for the Mac's helper files, which are written in a later task."""
    scripts = tmp_path / "mac-scripts"
    scripts.mkdir()
    for name in update_install.MAC_HELPER_FILES:
        (scripts / name).write_text(f"#!/bin/bash\n# stand-in {name}\n")
    monkeypatch.setattr(update_install, "MAC_SCRIPTS", str(scripts))
    return scripts


def test_a_mac_zip_of_the_right_commit_is_unpacked_and_the_agent_kicked(tmp_path, mac_scripts):
    import json
    version = "a" * 40
    folder = tmp_path / "update"
    run = AgentRuns()
    update_install.install_mac_zip("p", str(folder), version, "b" * 40, make_zip(version), run=run, uid=501)
    assert (folder / "new" / "satellite.py").read_text() == "x"
    for name in ("update_mac.sh", "stop_nova.sh"):
        assert (folder / name).read_bytes() == (mac_scripts / name).read_bytes()
    assert json.loads((folder / "job.json").read_text()) == {
        "version": version, "previous": "b" * 40, "source": str(folder / "new")}
    assert run.calls == [["launchctl", "kickstart", f"gui/501/{update_install.UPDATE_AGENT}"]]
    assert not [n for n in os.listdir(folder) if n.endswith(".tmp")]


def mac_tree(bundle_id):
    """A zip's files for code whose Nova.app is built from an Info.plist giving this id."""
    plist = ('<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0">\n<dict>\n\t<key>CFBundleIdentifier</key>\n'
             f'\t<string>{bundle_id}</string>\n</dict>\n</plist>\n')
    return {"satellite.py": "x", "scripts/mac/Info.plist": plist}


def test_a_mac_refuses_code_whose_installer_would_give_nova_another_id(tmp_path, mac_scripts, monkeypatch):
    # A brain on code from before the Mac's sends that code, whose install.sh knows one id
    # alone: it would build a Nova.app macOS had never seen, with nobody there to give it the
    # microphone again, and leave a second set of agents. Refused before anything is started.
    from voice_assistant import mac_identity

    monkeypatch.setattr(mac_identity, "id_in_use", lambda: "org.example.nova")
    version = "a" * 40
    folder = tmp_path / "update"
    run = AgentRuns()
    with pytest.raises(update_install.InstallRefused) as refused:
        update_install.install_mac_zip("p", str(folder), version, None, make_zip(version, mac_tree("org.example.before")),
                                       run=run, uid=501)
    assert refused.value.reason == "The brain's code would give Nova on the Mac another identity."
    assert refused.value.needs_you == {
        "why": "This Mac's Nova is newer than the brain's, and the brain's can't be installed over it. "
               "Update the brain, then press Update Nova again.", "command": ""}
    assert run.calls == []
    assert not (folder / "new").exists() and not (folder / "job.json").exists()


@pytest.mark.parametrize("written", ["org.example.nova", "@NOVA_BUNDLE_ID@"])
def test_a_mac_takes_code_which_keeps_its_id(tmp_path, mac_scripts, monkeypatch, written):
    # Code whose Info.plist leaves the id to be filled in keeps whichever the Mac has, and
    # code from before which names the very id the Mac goes by changes nothing either.
    from voice_assistant import mac_identity

    assert mac_identity.PLACEHOLDER == "@NOVA_BUNDLE_ID@"
    monkeypatch.setattr(mac_identity, "id_in_use", lambda: "org.example.nova")
    version = "a" * 40
    run = AgentRuns()
    update_install.install_mac_zip("p", str(tmp_path / "update"), version, None, make_zip(version, mac_tree(written)),
                                   run=run, uid=501)
    assert run.calls == [["launchctl", "kickstart", f"gui/501/{update_install.UPDATE_AGENT}"]]


def test_the_trees_own_code_is_code_which_keeps_a_macs_id():
    from voice_assistant import mac_identity

    plist = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "mac", "Info.plist")
    assert update_install._id_it_would_give(os.path.dirname(os.path.dirname(os.path.dirname(plist)))) == mac_identity.PLACEHOLDER


def test_a_mac_zip_of_another_commit_is_refused_and_runs_nothing(tmp_path, mac_scripts):
    folder = tmp_path / "update"
    run = AgentRuns()
    with pytest.raises(update_install.InstallRefused) as refused:
        update_install.install_mac_zip("p", str(folder), "b" * 40, None, make_zip("a" * 40), run=run, uid=501)
    assert refused.value.reason == "The update's code isn't the commit it said."
    assert run.calls == []
    assert not (folder / "new").exists() and not (folder / "job.json").exists()


NO_AGENT = "The Mac has no update agent. Run Nova's installer again on that Mac, from the folder Nova's code is in."
MAC_INSTALLER = "bash scripts/mac/setup.sh"


def test_no_update_agent_says_to_run_novas_installer_again_on_the_mac(tmp_path, mac_scripts):
    # It said to run the deploy script, which only runs from a third machine set up to reach
    # both the Mac and the brain over ssh: nobody but its author has one.
    version = "a" * 40
    folder = tmp_path / "update"
    with pytest.raises(update_install.InstallRefused) as refused:
        update_install.install_mac_zip("p", str(folder), version, None, make_zip(version),
                                       run=AgentRuns(code=113), uid=501)
    assert refused.value.reason == "The update agent couldn't be started."
    assert refused.value.needs_you == {"why": NO_AGENT, "command": MAC_INSTALLER}
    # What was written for an agent that won't run is not left to be taken for a job.
    assert not (folder / "new").exists() and not (folder / "job.json").exists()
    assert not [n for n in os.listdir(folder) if n.endswith((".sh", ".tmp"))]


class FakeBackgroundItems:
    """Stands in for macOS's own answer on a LaunchAgent, by its file: SMAppServiceStatus's numbers."""

    def __init__(self, statuses):
        self.statuses = statuses
        self.asked = []

    def status(self, plist):
        self.asked.append(plist)
        answer = self.statuses[os.path.basename(plist)]
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_macos_says_how_each_of_novas_agents_stands_in_the_background(tmp_path):
    # Switched off under Login Items, Allow in the Background, launchd starts none of them, and
    # nothing looked: 1 is allowed, 2 needs his approval, 3 is no agent macOS can find.
    logon, start, update = update_install.NOVA_AGENTS
    items = FakeBackgroundItems({f"{logon}.plist": 1, f"{start}.plist": 2, f"{update}.plist": 3})
    home = str(tmp_path)
    assert [update_install.agent_standing(label, items=items, home=home) for label in update_install.NOVA_AGENTS] == [
        "on", "off", "missing"]
    # Asked by the file install.sh writes, in his own LaunchAgents.
    assert items.asked[0] == os.path.join(home, "Library", "LaunchAgents", f"{logon}.plist")
    # Named after the one id, as install.sh names the files it writes.
    assert (start, update) == (f"{logon}.start", f"{logon}.update")
    assert update == update_install.UPDATE_AGENT


def test_an_agent_macos_says_it_cant_find_is_only_missing_once_its_file_has_gone(tmp_path):
    # "Not found" for a file which is plainly there is no answer Nova can act on: told as missing,
    # the menu would lose its tick and the log say to install Nova again, with nothing wrong.
    logon = update_install.NOVA_AGENTS[0]
    items = FakeBackgroundItems({f"{logon}.plist": 3})
    agents = tmp_path / "Library" / "LaunchAgents"
    agents.mkdir(parents=True)
    (agents / f"{logon}.plist").write_text("<plist/>")
    assert update_install.agent_standing(logon, items=items, home=str(tmp_path)) is None
    (agents / f"{logon}.plist").unlink()
    assert update_install.agent_standing(logon, items=items, home=str(tmp_path)) == "missing"


@pytest.mark.parametrize("answer", [0, 4, -1, RuntimeError("no such class SMAppService")])
def test_an_answer_macos_cant_give_or_nova_doesnt_know_is_none_which_is_as_before(tmp_path, answer):
    # "Not registered" (0) is not an answer about a LaunchAgent's file, so it isn't taken for one.
    items = FakeBackgroundItems({f"{update_install.UPDATE_AGENT}.plist": answer})
    assert update_install.agent_standing(update_install.UPDATE_AGENT, items=items, home=str(tmp_path)) is None


def test_off_a_mac_no_agent_is_asked_about(monkeypatch):
    monkeypatch.setattr(update_install.sys, "platform", "linux")
    monkeypatch.setattr(update_install, "_BackgroundItems", lambda: pytest.fail("made off a Mac"))
    assert update_install.agent_standing(update_install.UPDATE_AGENT) is None


def test_a_mac_whose_service_management_cant_be_loaded_is_asked_once_and_never_again(monkeypatch):
    made = []

    def broken():
        made.append(1)
        raise ImportError("No module named 'objc'")

    monkeypatch.setattr(update_install.sys, "platform", "darwin")
    monkeypatch.setattr(update_install, "_BackgroundItems", broken)
    monkeypatch.setattr(update_install, "_background_items", None)
    for _ in range(3):
        assert update_install.agent_standing(update_install.UPDATE_AGENT) is None
    assert made == [1]


@pytest.mark.parametrize("standing, why, command", [
    ("off", "Nova's updates are switched off on the Mac. Switch Nova on in System Settings, General, Login Items, "
            "under Allow in the Background, then press Update Nova again.", ""),
    ("missing", NO_AGENT, MAC_INSTALLER), ("on", NO_AGENT, MAC_INSTALLER), (None, NO_AGENT, MAC_INSTALLER)])
def test_an_agent_which_wont_start_says_whether_it_is_switched_off_or_not_installed(tmp_path, mac_scripts,
                                                                                   monkeypatch, standing, why, command):
    # Every failure asked for the installer to be run again, which can't mend an agent he has switched off.
    asked = []
    monkeypatch.setattr(update_install, "agent_standing", lambda label: asked.append(label) or standing)
    version = "a" * 40
    folder = tmp_path / "update"
    with pytest.raises(update_install.InstallRefused) as refused:
        update_install.install_mac_zip("p", str(folder), version, None, make_zip(version),
                                       run=AgentRuns(code=113), uid=501)
    assert refused.value.reason == "The update agent couldn't be started."
    assert refused.value.needs_you == {"why": why, "command": command}
    assert asked == [update_install.UPDATE_AGENT]
    assert not (folder / "new").exists() and not (folder / "job.json").exists()


def test_an_agent_which_starts_is_never_asked_about(tmp_path, mac_scripts, monkeypatch):
    # What macOS says of it only ever chooses the words for a failure: it never stops a try.
    monkeypatch.setattr(update_install, "agent_standing", lambda label: pytest.fail("asked of an agent which started"))
    version = "a" * 40
    run = AgentRuns()
    update_install.install_mac_zip("p", str(tmp_path / "update"), version, None, make_zip(version), run=run, uid=501)
    assert run.calls == [["launchctl", "kickstart", f"gui/501/{update_install.UPDATE_AGENT}"]]


@pytest.mark.parametrize("out, code, expected", [("\tstate = running\n", 0, True),
                                                 ("\tstate = not running\n", 0, False),
                                                 ("", 0, None),
                                                 ("", 113, None)])
def test_the_mac_installer_runs_while_its_agent_is_running(out, code, expected):
    run = Answers(code=code, out=out)
    assert update_install.installer_running("zip", VERSION_ID, run=run, system="darwin") is expected
    assert run.calls == [["launchctl", "print", f"gui/{os.getuid()}/{update_install.UPDATE_AGENT}"]]
    assert run.kwargs[0]["timeout"] == 10


class AgentMissing:
    """A run stand-in for a Mac with no launchctl to run."""

    def __call__(self, command, **kwargs):
        raise FileNotFoundError("launchctl")


def test_the_macs_needs_you_names_the_installer_which_is_there_as_the_helper_does():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    assert update_install.MAC_INSTALLER == MAC_INSTALLER
    assert os.path.isfile(os.path.join(root, *MAC_INSTALLER.split(" ")[1].split("/")))
    with open(os.path.join(root, "scripts", "mac", "update_mac.sh"), encoding="ascii") as file:
        helper = file.read()
    # The helper is the running code's copy, read by bash alone, so it has the two written out.
    assert f'installer="{MAC_INSTALLER}"' in helper
    assert f'run_again="{update_install.RUN_MAC_INSTALLER}"' in helper
    # And nothing it says or writes sends anyone to a deploy any more.
    assert len(NO_AGENT) <= 200
    assert "deploy" not in "\n".join(line for line in helper.splitlines() if not line.lstrip().startswith("#"))


def test_a_launchctl_which_cannot_run_says_to_run_novas_installer_again(tmp_path, mac_scripts):
    version = "a" * 40
    folder = tmp_path / "update"
    with pytest.raises(update_install.InstallRefused) as refused:
        update_install.install_mac_zip("p", str(folder), version, None, make_zip(version),
                                       run=AgentMissing(), uid=501)
    assert refused.value.needs_you == {"why": NO_AGENT, "command": MAC_INSTALLER}
    assert not (folder / "new").exists() and not (folder / "job.json").exists()
    assert not [n for n in os.listdir(folder) if n.endswith((".sh", ".tmp"))]


def task_xml(level=None, encoding="utf-16"):
    """The task "Nova update" as schtasks /XML gives it, with this run level, or none."""
    run_level = f"<RunLevel>{level}</RunLevel>" if level else ""
    text = ('<?xml version="1.0" encoding="UTF-16"?>\r\n'
            '<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">\r\n'
            '  <Principals>\r\n    <Principal id="Author">\r\n      <UserId>S-1-5-21-1-2-3-1001</UserId>\r\n'
            f'      <LogonType>InteractiveToken</LogonType>\r\n      {run_level}\r\n    </Principal>\r\n'
            '  </Principals>\r\n</Task>\r\n')
    return text.encode(encoding)


@pytest.mark.parametrize("level, expected", [("HighestAvailable", True), ("LeastPrivilege", False),
                                             # The schema's own default is the ordinary level.
                                             (None, False),
                                             # A level it doesn't know is never passed over.
                                             ("SomethingNew", True)])
def test_the_pcs_update_task_is_looked_at_for_highest_privileges(level, expected):
    run = Answers(out=task_xml(level))
    assert update_install.update_task_elevated(run=run) is expected
    # Only looked at: a query, which an ordinary token may make, never a change.
    assert run.calls == [["schtasks", "/Query", "/TN", "Nova update", "/XML"]]
    assert run.kwargs[0]["timeout"] == 10 and "creationflags" in run.kwargs[0]
    assert "text" not in run.kwargs[0]


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-8"])
def test_the_task_is_read_however_schtasks_wrote_it(encoding):
    assert update_install.update_task_elevated(run=Answers(out=task_xml("HighestAvailable", encoding))) is True


def test_a_look_at_the_task_which_fails_says_nothing_either_way():
    for run in (Answers(code=1, out=b""), Answers(out=b""),
                Answers(out="ERROR: The system cannot find the file specified.\r\n".encode("utf-16")),
                Answers(error=OSError("no schtasks")), Answers(error=subprocess.TimeoutExpired("schtasks", 10))):
        assert update_install.update_task_elevated(run=run) is None


def test_what_the_page_is_told_fits_a_needs_you_and_names_the_one_line_to_run():
    from voice_assistant.update_state import _TEXT_MOST
    note = update_install.ELEVATED_TASK
    assert set(note) == {"why", "command"}
    assert len(note["why"]) <= _TEXT_MOST and len(note["command"]) <= _TEXT_MOST
    assert note["command"] == "Unregister-ScheduledTask 'Nova update' -Confirm:$false"
    assert "highest privileges" in note["why"] and "administrator's PowerShell" in note["why"]
