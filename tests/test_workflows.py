"""
Workflows Test
GitHub's workflows can't run here, so this reads them as data, as test_dev_requirements.py
reads checks.yml, and holds what matters about each: what starts it, what its token may do,
which actions it runs and at what pin, and that each job runs Nova's own scripts by their
real paths, so that a script renamed or a check dropped is found by the suite and not only
on GitHub after a push.
"""

import fnmatch
import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
# Every workflow there is, each known by this test, so a new one is never let in unread.
KNOWN = {"checks.yml", "installers.yml", "bare-brain.yml", "phone-app.yml", "release.yml"}
# The workflows written for the installers, the phone and the release: held to more than checks.yml is.
NEW = KNOWN - {"checks.yml"}


def load(name):
    """A workflow as data. YAML 1.1 reads the key `on` as true, so it is put back by name."""
    data = yaml.safe_load((WORKFLOWS / name).read_text())
    if True in data:
        data["on"] = data.pop(True)
    return data


def jobs(names=KNOWN):
    """(file, job name, job) for every job of the workflows named."""
    return [(name, job_name, job) for name in sorted(names) for job_name, job in load(name)["jobs"].items()]


def job(name, job_name):
    return load(name)["jobs"][job_name]


def steps(found):
    return found.get("steps", [])


def step(found, title):
    """The step of a job with this name."""
    matches = [one for one in steps(found) if one.get("name") == title]
    assert len(matches) == 1, f"No one step named {title!r}"
    return matches[0]


def runs(found):
    """Every command a job runs, as one text."""
    return "\n".join(one.get("run", "") for one in steps(found))


def actions_of(name):
    """Every action the workflow's steps use, as written."""
    return {one["uses"] for _, _, found in jobs({name}) for one in steps(found) if "uses" in one}


def test_every_workflow_is_one_this_test_knows():
    assert {path.name for path in WORKFLOWS.glob("*")} == KNOWN


def test_every_workflow_reads_as_yaml_with_jobs():
    for name in KNOWN:
        assert load(name)["jobs"], name


def test_no_workflow_starts_from_a_forks_pull_request_with_this_repositorys_token_or_from_another_run():
    # pull_request_target and workflow_run run with the repository's own token and secrets on
    # code a stranger can write.
    for name in KNOWN:
        triggers = load(name)["on"]
        assert "pull_request_target" not in triggers and "workflow_run" not in triggers, name


# The one job whose token may write: it makes a release, and nothing else.
WRITER = ("release.yml", "publish")


def test_no_job_uses_a_secret_and_only_the_release_is_given_its_token():
    for name in KNOWN:
        assert not re.search(r"\bsecrets\b", (WORKFLOWS / name).read_text()), name
    for name, job_name, found in jobs():
        if (name, job_name) != WRITER:
            assert "github.token" not in yaml.safe_dump(found), f"{name} {job_name}"
    for name in KNOWN:
        outside = {key: value for key, value in load(name).items() if key != "jobs"}
        assert "github.token" not in yaml.safe_dump(outside), name
    assert job(*WRITER)["steps"][0]["env"]["GH_TOKEN"] == "${{ github.token }}"


def test_every_job_says_what_its_token_may_do_and_only_the_release_may_write():
    for name, job_name, found in jobs(NEW):
        assert found.get("permissions") is not None, f"{name} {job_name} says nothing of its token"
    for name in KNOWN:
        assert load(name).get("permissions") == {"contents": "read"}, name
    writers = {(name, job_name) for name, job_name, found in jobs()
               for value in (found.get("permissions") or {}).values() if value == "write"}
    assert writers == {WRITER}
    assert job(*WRITER)["permissions"] == {"contents": "write"}


def test_every_action_is_one_checks_yml_already_runs_at_its_own_pin():
    # GitHub's own actions, pinned as checks.yml pins them and raised by Dependabot with
    # them; nothing from anyone else runs in a job.
    allowed = actions_of("checks.yml")
    assert allowed and all(action.startswith("actions/") for action in allowed)
    for name in NEW:
        assert actions_of(name) <= allowed, name


def test_nothing_github_fills_in_is_written_into_a_command():
    # A branch's or a tag's name is anyone's to choose; written into a command it would be
    # run. What a job needs from GitHub reaches its commands through the environment.
    for name, job_name, found in jobs(NEW):
        for one in steps(found):
            assert "${{" not in one.get("run", ""), f"{name} {job_name}: {one.get('name')}"


def test_no_checkout_leaves_the_token_on_the_runner():
    for name, job_name, found in jobs(NEW):
        for one in steps(found):
            if one.get("uses", "").startswith("actions/checkout@"):
                assert one.get("with", {}).get("persist-credentials") is False, f"{name} {job_name}"


def test_every_job_and_every_step_has_a_time_limit():
    # Nothing may wait for a dialog nobody will answer.
    for name, job_name, found in jobs(NEW):
        # A job which only calls another workflow is held to that workflow's own limits.
        if "uses" in found:
            continue
        assert found.get("timeout-minutes"), f"{name} {job_name}"
        for one in steps(found):
            assert one.get("timeout-minutes"), f"{name} {job_name}: {one.get('name') or one.get('uses')}"


def test_every_script_a_job_runs_is_there_by_that_path():
    for name, job_name, found in jobs(NEW):
        for path in re.findall(r"scripts[/\\][\w./\\-]+\.(?:ps1|sh|py|cs|plist|manifest|ico)", runs(found)):
            assert (ROOT / path.replace("\\", "/")).is_file(), f"{name} {job_name}: {path}"


# The PC's and the Mac's jobs.

def test_the_pc_and_mac_jobs_run_at_every_push_and_every_pull_request():
    assert load("installers.yml")["on"] == {"push": None, "pull_request": None}


def test_the_windows_scripts_are_parsed_by_windows_powershell_5_1_not_pwsh():
    found = job("installers.yml", "windows-scripts")
    assert found["runs-on"] == "windows-latest"
    assert found["defaults"]["run"]["shell"] == "powershell"
    parse = step(found, "Every script parses in Windows PowerShell 5.1")
    assert "shell" not in parse
    assert "$PSVersionTable.PSVersion.Major -ne 5" in parse["run"]
    assert "[System.Management.Automation.Language.Parser]::ParseFile(" in parse["run"]
    assert "Get-ChildItem -Path scripts\\windows -Filter *.ps1 -Recurse" in parse["run"]
    assert "exit 1" in parse["run"]


def test_nova_exe_is_built_by_install_ps1s_own_function_read_out_of_it():
    install = (ROOT / "scripts" / "windows" / "install.ps1").read_text()
    build = step(job("installers.yml", "windows-scripts"), "Nova.exe compiles as install.ps1 compiles it")["run"]
    for function in ("Build-NovaExe", "Get-PeInfo"):
        assert f"function {function}(" in install
        assert f"'{function}'" in build
    assert "scripts\\windows\\install.ps1" in build and "FunctionDefinitionAst" in build
    # A 64-bit, windowed program, as Nova.exe must be.
    assert "$info.Machine -ne '0x8664'" in build and "$info.Subsystem -ne 2" in build


def test_the_pcs_packages_are_installed_as_install_ps1_installs_them_on_python_3_13():
    found = job("installers.yml", "windows-scripts")
    python = [one for one in steps(found) if one.get("uses", "").startswith("actions/setup-python@")]
    assert [one["with"] for one in python] == [{"python-version": "3.13", "architecture": "x64"}]
    pip = step(found, "The PC's packages, ready-made ones only, on Python 3.13")["run"]
    install = (ROOT / "scripts" / "windows" / "install.ps1").read_text()
    flags = "--disable-pip-version-check --no-deps '--only-binary=:all:' -r"
    assert f"-m pip install {flags} $requirements" in install
    assert f"-m pip install {flags} requirements-pc.txt" in pip


# The modules each satellite's own code is made of, which import its own platform's packages.
PC_MODULES = ("pc_*", "windows_*", "tray", "screen_orb", "shortcut")


def test_every_pc_module_is_imported_with_nova_kept_out_of_the_runners_home():
    imports = step(job("installers.yml", "windows-scripts"), "Every PC module imports")
    assert " - " + " ".join(f"'{pattern}'" for pattern in PC_MODULES) in imports["run"]
    assert set(imports["env"]) == {"NOVA_CONFIG", "NOVA_DATA"}
    assert all(value.startswith("${{ runner.temp }}") for value in imports["env"].values())
    modules = {path.stem for pattern in PC_MODULES for path in (ROOT / "voice_assistant").glob(pattern + ".py")}
    assert {"pc_volume", "windows_media", "tray", "screen_orb", "shortcut"} <= modules


def test_the_windows_install_says_a_green_tick_isnt_proof_of_an_ordinary_session():
    notice = step(job("installers.yml", "windows-install"), "What this job can't prove")["run"]
    assert "::notice" in notice and "administrator" in notice and "ordinary Windows session" in notice
    assert "logon task" in notice


def test_the_windows_install_asks_for_python_as_install_ps1_does_and_runs_the_real_scripts():
    found = job("installers.yml", "windows-install")
    assert found["runs-on"] == "windows-latest" and found["defaults"]["run"]["shell"] == "powershell"
    python = step(found, "The py launcher finds a 64-bit Python 3.13, as install.ps1 asks it")["run"]
    assert "'Find-Python'" in python and "function Find-Python {" in (ROOT / "scripts/windows/install.ps1").read_text()
    text = runs(found)
    # install.ps1 twice (the second run is a repair), check_app.ps1, then uninstall.ps1 twice.
    install = "& powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\\windows\\install.ps1 -Source $env:GITHUB_WORKSPACE"
    assert text.count(install) == 2
    assert "-File scripts\\windows\\check_app.ps1" in text
    assert text.count("-File scripts\\windows\\uninstall.ps1") == 2
    # Never setup.ps1, which asks for a password and starts Nova; never Nova itself.
    assert "setup.ps1" not in text and "Start-ScheduledTask" not in text and "launcher.pyw" not in text


def test_the_windows_uninstall_is_answered_yes_twice_and_must_leave_nothing():
    found = job("installers.yml", "windows-install")
    uninstall = step(found, "uninstall.ps1 removes it, told to remove everything")["run"]
    assert uninstall.startswith("'y', 'y' | & powershell.exe")
    gone = step(found, "Nothing of Nova's is left, and Python 3.13 is")["run"]
    script = (ROOT / "scripts/windows/uninstall.ps1").read_text()
    # What install.ps1 makes, by the names uninstall.ps1 removes it by.
    for name in ("'Nova satellite'", "'Nova start'", "'Nova update'",
                 "HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run",
                 "HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Nova.Satellite", "'Nova.lnk'"):
        assert name in script and name in gone, name
    again = step(found, "uninstall.ps1 again finds nothing to remove")["run"]
    nothing = "Nova isn't installed for this Windows account, so there is nothing to remove."
    assert nothing in script and nothing in again


def test_the_mac_jobs_run_their_commands_in_the_bash_macos_ships():
    # bash 3.2, which the Mac's scripts are written for and a new Mac's Terminal runs; the
    # runner's own bash first on its PATH is a newer one.
    for job_name in ("mac-scripts", "mac-install"):
        found = job("installers.yml", job_name)
        assert found["runs-on"] == "macos-latest"
        assert found["defaults"]["run"]["shell"] == "/bin/bash --noprofile --norc -eo pipefail {0}"
    machine = step(job("installers.yml", "mac-scripts"), "An Apple silicon Mac, with bash 3.2 at /bin/bash")["run"]
    assert '"$(uname -m)" = arm64' in machine and "3.2.*" in machine


def test_every_mac_script_is_parsed_by_bash_3_2():
    parse = step(job("installers.yml", "mac-scripts"), "Every Mac script parses in bash 3.2")["run"]
    assert 'for script in scripts/mac/*.sh; do' in parse and '/bin/bash -n "$script"' in parse
    assert 'exit "$failed"' in parse


def test_info_plist_and_nova_app_are_made_by_install_shs_own_functions():
    install = (ROOT / "scripts/mac/install.sh").read_text()
    found = job("installers.yml", "mac-scripts")
    plist = step(found, "Info.plist is well formed, as the code has it and as install.sh fills it in")["run"]
    assert "plutil -lint scripts/mac/Info.plist" in plist
    assert "\nfilled_plist() {\n" in install and "sed -n '/^filled_plist() {$/,/^}$/p' scripts/mac/install.sh" in plist
    assert '. scripts/mac/stop_nova.sh' in plist and 'nova_id="' in (ROOT / "scripts/mac/stop_nova.sh").read_text()
    build = step(found, "Nova.app's program compiles as install.sh compiles it")["run"]
    assert "\ncompile_nova() {\n" in install and "sed -n '/^compile_nova() {$/,/^}$/p' scripts/mac/install.sh" in build
    assert "lipo -archs" in build and "arm64" in build


def test_the_macs_packages_are_installed_as_install_sh_installs_them_on_python_3_13():
    found = job("installers.yml", "mac-scripts")
    python = [one for one in steps(found) if one.get("uses", "").startswith("actions/setup-python@")]
    assert [one["with"] for one in python] == [{"python-version": "3.13"}]
    pip = step(found, "The Mac's packages, ready-made ones only, on Python 3.13")["run"]
    flags = "--disable-pip-version-check --no-deps --only-binary=:all: -r"
    assert f'-m pip install {flags} "$requirements"' in (ROOT / "scripts/mac/install.sh").read_text()
    assert f"-m pip install {flags} requirements-mac.txt" in pip


def _import_check(run):
    """The Python a job's import step feeds its venv, without the lines around it."""
    return run[run.index("import glob"):run.rindex("sys.exit(1 if failed else 0)")]


def test_every_mac_module_is_imported_by_the_same_check_as_the_pcs():
    imports = step(job("installers.yml", "mac-scripts"), "Every Mac module imports")
    assert "- 'mac_*' <<'PY'" in imports["run"]
    assert set(imports["env"]) == {"NOVA_CONFIG", "NOVA_DATA"}
    assert all(value.startswith("${{ runner.temp }}") for value in imports["env"].values())
    pc = step(job("installers.yml", "windows-scripts"), "Every PC module imports")["run"]
    assert _import_check(imports["run"]) == _import_check(pc)
    assert len(list((ROOT / "voice_assistant").glob("mac_*.py"))) >= 10


def test_the_mac_install_says_what_a_green_tick_doesnt_prove():
    notice = step(job("installers.yml", "mac-install"), "What this job can't prove")["run"]
    assert "::notice" in notice and "permissions" in notice and "dialog" in notice


def test_the_mac_install_wants_the_python_install_sh_insists_on_and_runs_the_real_scripts():
    found = job("installers.yml", "mac-install")
    install = (ROOT / "scripts/mac/install.sh").read_text()
    wanted = re.search(r"^python=(/Library/Frameworks/\S+)$", install, re.M).group(1)
    assert f"python={wanted}\n" in step(found, "python.org's Python 3.13, where install.sh looks for it")["run"]
    text = runs(found)
    # install.sh twice (the second run is a repair), check_app.sh, then uninstall.sh twice.
    assert text.count('/bin/bash scripts/mac/install.sh --source "$GITHUB_WORKSPACE" < /dev/null') == 2
    assert "/bin/bash scripts/mac/check_app.sh" in text
    assert text.count("/bin/bash scripts/mac/uninstall.sh") == 2
    # Never setup.sh, which asks for a password and starts Nova; never Nova or its agents.
    assert "setup.sh" not in text and "launchctl kickstart" not in text
    assert not re.search(r"(^|[;&|]|then|do)\s*open\s", text, re.M)


def test_both_mac_installs_say_as_a_notice_what_they_warned_of_and_how_nova_app_was_signed(tmp_path):
    """A job's log can be read only by someone signed in to GitHub; a notice by anyone."""
    found = job("installers.yml", "mac-install")
    install = (ROOT / "scripts/mac/install.sh").read_text()
    assert 'echo "Nova.app rebuilt, signed: $signed"' in install and 'echo "Warning: couldn\'t build Nova.app' in install
    (tmp_path / "scripts/mac").mkdir(parents=True)
    (tmp_path / "scripts/mac/install.sh").write_text(
        "echo 'Warning: signed ad hoc' >&2; echo 'Building Nova.app'; echo 'Nova.app rebuilt, signed: adhoc'\n")
    env = {"PATH": os.environ["PATH"], "GITHUB_WORKSPACE": str(tmp_path), "RUNNER_TEMP": str(tmp_path)}
    for title, which in (("install.sh installs Nova from this checkout", "first"),
                         ("install.sh again, as a repair, installs nothing twice", "second")):
        ran = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step(found, title)["run"]],
                             cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
        said = [line for line in ran.stdout.splitlines() if line.startswith("::notice")]
        assert said == [f"::notice title=The {which} install::Warning: signed ad hoc",
                        f"::notice title=The {which} install::Nova.app rebuilt, signed: adhoc"]
    (tmp_path / "scripts/mac/install.sh").write_text("exit 3\n")
    first = step(found, "install.sh installs Nova from this checkout")["run"]
    assert subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", first], cwd=tmp_path, env=env,
                          capture_output=True, timeout=30).returncode == 3


def test_a_fault_in_the_macs_repair_doesnt_hide_the_checks_after_it():
    """The first runs on GitHub stopped at the repair, so nothing was learnt of the removal."""
    names = [found.get("name") for found in steps(job("installers.yml", "mac-install"))]
    after = steps(job("installers.yml", "mac-install"))[names.index("install.sh again, as a repair, installs nothing twice") + 1:]
    assert len(after) == 5 and all(found["if"] == "${{ !cancelled() }}" for found in after)


def test_the_mac_uninstall_is_answered_yes_twice_and_must_leave_nothing():
    found = job("installers.yml", "mac-install")
    assert "printf 'y\\ny\\n' | /bin/bash scripts/mac/uninstall.sh" in step(found, "uninstall.sh removes it, told to remove everything")["run"]
    gone = step(found, "Nothing of Nova's is left, and Python 3.13 is")["run"]
    for place in ('"$HOME/Applications/Nova.app"', '"$HOME/Library/Application Support/Nova"', '"$HOME/Library/LaunchAgents/$label.plist"'):
        assert place in gone, place
    again = step(found, "uninstall.sh again finds nothing to remove")["run"]
    nothing = "Nova isn't installed for this user, so there is nothing to remove."
    assert nothing in (ROOT / "scripts/mac/uninstall.sh").read_text() and nothing in again



# The bare brain's jobs.

def test_the_bare_brain_runs_only_when_a_file_it_tests_changes_or_by_hand():
    # It downloads about 0.7 GB of models, so not at every push.
    triggers = load("bare-brain.yml")["on"]
    assert set(triggers) == {"push", "pull_request", "workflow_dispatch"} and triggers["workflow_dispatch"] is None
    paths = triggers["push"]["paths"]
    assert triggers["pull_request"] == {"paths": paths} and triggers["push"] == {"paths": paths}
    tested = ["setup.sh", "update.sh", "uninstall.sh", ".github/workflows/bare-brain.yml",
              *(path.name for path in ROOT.glob("requirements*")),
              *(path.name for path in ROOT.glob("nova-*") if path.suffix in (".service", ".path", ".timer"))]
    assert len(tested) >= 13
    for name in tested:
        assert any(fnmatch.fnmatchcase(name, pattern) for pattern in paths), name
    # Nothing else: not Nova's code, which the other workflows test at every push.
    assert not any(fnmatch.fnmatchcase("voice_assistant/brain.py", pattern) for pattern in paths)


def test_the_debian_13_brain_starts_from_a_bare_image_with_what_the_readme_gives():
    found = job("bare-brain.yml", "debian-13-brain")
    assert found["runs-on"] == "ubuntu-latest" and found["container"] == "debian:13"
    assert found["defaults"]["run"]["shell"] == "bash"
    first, checkout = steps(found)[:2]
    # git first, as actions/checkout needs it to make a clone the README's clone is taken from.
    assert "apt-get install -y -qq --no-install-recommends git ca-certificates" in first["run"]
    assert "python3" not in first["run"]
    assert checkout["uses"].startswith("actions/checkout@")
    user = step(found, "A user of its own for Nova, and the clone, as the README has them")["run"]
    assert "useradd --create-home --shell /bin/bash nova" in user
    assert 'runuser -u nova -- git clone --quiet --no-local "$GITHUB_WORKSPACE" /home/nova/nova' in user


# git serves a clone of a folder another user owns only if that folder is named as safe in a
# file the serving side reads: a -c on the cloning side never reaches it.
SAFE = 'git config --system --add safe.directory "$GITHUB_WORKSPACE/.git"'


def test_each_bare_brain_job_lets_nova_clone_roots_checkout_and_nothing_wider():
    readme = "A user of its own for Nova, and the clone, as the README has them"
    for job_name in ("debian-13-brain", "debian-12-refused", "no-systemd-refused"):
        user = step(job("bare-brain.yml", job_name), readme)["run"]
        clone = 'runuser -u nova -- git clone --quiet --no-local "$GITHUB_WORKSPACE" /home/nova/nova'
        assert user.index(SAFE) < user.index(clone), job_name
    text = (WORKFLOWS / "bare-brain.yml").read_text()
    # The one checkout's .git, once a job, and no other folder, user or file made safe.
    assert len(re.findall(r"safe\.directory", text)) == text.count(SAFE) == 3
    assert "safe.directory '*'" not in text and "safe.directory=" not in text and "--global" not in text


SETUP_BRAIN = "bash /home/nova/nova/setup.sh --brain --yes --no-service"


def test_the_debian_13_brain_is_set_up_by_setup_sh_with_no_service():
    found = job("bare-brain.yml", "debian-13-brain")
    no_python = step(found, "Without python3, setup.sh says how to install it, and installs nothing")["run"]
    sentence = "python3 isn't installed. Install it with 'apt install python3', then run this again."
    assert sentence in no_python and sentence.replace("'apt", "'$([ \"$(id -u)\" = 0 ] || echo \"sudo \")apt") in (ROOT / "setup.sh").read_text()
    assert SETUP_BRAIN in no_python and "dpkg -s ffmpeg" in no_python
    assert step(found, "python3, as setup.sh said")["run"].strip() == "apt-get install -y -qq --no-install-recommends python3"
    assert step(found, "setup.sh sets up the brain, with no service, as a container has no systemd")["run"].strip() == SETUP_BRAIN + " < /dev/null"


def test_the_debian_13_brain_checks_what_setup_made_by_setup_shs_own_names():
    found = job("bare-brain.yml", "debian-13-brain")
    files = step(found, "The settings and keys files are Nova's user's alone")["run"]
    for line in ('check "$config" "nova 700"', 'check "$config/config.yaml" "nova 600"', 'check "$config/.env" "nova 600"'):
        assert line in files
    models = step(found, "Every model is in its folder")["run"]
    setup = (ROOT / "setup.sh").read_text()
    assert ". ./setup.sh" in models
    for name in ("MODELS_DIRECTORY", "VOICE_MODEL", "NEMOTRON_NAME", "PARAKEET_NAME"):
        assert "$" + name in models and re.search(rf"^{name}=", setup, re.M), name
    # setup.sh is only borrowed when sourced: its main runs only when it is run.
    assert setup.rstrip().endswith('if [ "${BASH_SOURCE[0]}" = "$0" ]; then\n    main "$@"\nfi')


def test_the_settings_check_is_update_shs_own_between_its_markers():
    check = step(job("bare-brain.yml", "debian-13-brain"), "The settings check update.sh runs passes")["run"]
    assert "sed -n '/^# BEGIN settings check$/,/^# END settings check$/p' update.sh" in check
    update = (ROOT / "update.sh").read_text()
    assert "\n# BEGIN settings check\nsettings_check() {\n" in update and "\n# END settings check\n" in update
    # What it calls only when the check fails, which update.sh has from its take-back.
    assert "take_back() {" in check and "failed_at() {" in check and check.rstrip().endswith('echo "Nova\'s settings start its code"')


def test_add_satellite_gives_a_password_and_the_job_never_shows_it():
    add = step(job("bare-brain.yml", "debian-13-brain"), "backend.py add-satellite gives a password, which is never shown")["run"]
    said = "Added ci-check. Its password, which is not shown again, is:"
    assert said in add and "Its password, which is not shown again, is:" in (ROOT / "backend.py").read_text()
    assert 'said=$(runuser -u nova -- env HOME=/home/nova venv/bin/python backend.py add-satellite ci-check)' in add
    for line in add.splitlines():
        if re.match(r"\s*(echo|printf)\b", line) and "| sed" not in line:
            assert "$said" not in line and "$password" not in line, line


def test_setup_run_again_changes_no_setting():
    again = step(job("bare-brain.yml", "debian-13-brain"), "setup.sh again changes no setting and no key")["run"]
    assert "bash /home/nova/nova/setup.sh --brain --no-service < /dev/null" in again
    assert '[ "$before" = "$after" ]' in again


def _refusal(job_name, image, command, sentence):
    """A short job which must see setup.sh stop with one sentence before anything is installed."""
    found = job("bare-brain.yml", job_name)
    assert found["container"] == image and found["timeout-minutes"] <= 15
    first, checkout = steps(found)[:2]
    assert "apt-get install -y -qq --no-install-recommends git ca-certificates python3" in first["run"]
    assert checkout["uses"].startswith("actions/checkout@")
    readme = "A user of its own for Nova, and the clone, as the README has them"
    assert step(found, readme) == step(job("bare-brain.yml", "debian-13-brain"), readme)
    stops = step(found, "setup.sh stops with one sentence, before anything is installed")["run"]
    assert f"said=$({command} < /dev/null 2>&1) || status=$?" in stops
    assert sentence in stops and sentence in (ROOT / "setup.sh").read_text()
    # One cross, and none of setup's steps after its first check.
    assert "grep -c '✗'" in stops and '"$status" != 1' in stops
    assert "grep -qxF 'System packages'" in stops and "dpkg -s ffmpeg" in stops
    assert len(steps(found)) == 4


def test_on_debian_12_the_brains_setup_stops_with_its_python_sentence():
    _refusal("debian-12-refused", "debian:12", SETUP_BRAIN, "The brain needs Python 3.13, which Debian 13 has; this has ")


def test_without_systemd_the_brains_setup_stops_with_its_sentence_unless_told_no_service():
    _refusal("no-systemd-refused", "debian:13", "bash /home/nova/nova/setup.sh --brain --yes",
             "The brain runs as a systemd service, and systemd isn't running this machine")


# The phone's app.

def test_the_phones_app_is_built_when_a_file_it_is_made_of_or_held_to_changes():
    triggers = load("phone-app.yml")["on"]
    paths = triggers["push"]["paths"]
    # On any branch, but not for a tag, which a release of Nova itself is.
    assert triggers == {"push": {"branches": ["**"], "paths": paths}, "pull_request": {"paths": paths}}
    assert set(paths) == {"android/**", "sounds/**", "tests/fixtures/protocol_examples.json",
                          ".github/workflows/phone-app.yml"}
    for held_to in ("tests/fixtures/protocol_examples.json", "android/app/build.gradle.kts", "sounds/listening.wav"):
        assert (ROOT / held_to).is_file()


def test_the_phones_app_is_tested_and_built_by_a_gradle_checked_before_it_is_opened():
    found = job("phone-app.yml", "build")
    assert found["runs-on"] == "ubuntu-latest" and re.fullmatch(r"[0-9a-f]{64}", found["env"]["GRADLE_SHA"])
    fetch = step(found, "Fetch Gradle, and check it is the one meant")["run"]
    assert fetch.index("curl -fsSL") < fetch.index('echo "$GRADLE_SHA  build/gradle.zip" | sha256sum -c') < fetch.index("unzip")
    assert " testDebugUnitTest assembleDebug " in step(found, "Test and build")["run"]
    # GitHub's bash has pipefail only when it is asked for by name: without it, a build which failed
    # into tee would pass.
    assert found["defaults"]["run"] == {"shell": "bash", "working-directory": "android"}
    # The app is kept nowhere: nothing but the checkout is an action, and nothing is sent anywhere.
    assert all(action.startswith("actions/checkout@") for action in actions_of("phone-app.yml"))
    assert not re.search(r"\bgh |upload|\bgit ", runs(found))


def _phones_notices(folder, results="", log=None):
    """What the phone's last step says for a test's results, as Gradle writes them, and the build's log."""
    tested = folder / "app/build/test-results/testDebugUnitTest"
    tested.mkdir(parents=True, exist_ok=True)
    (tested / "TEST-nova.phone.link.ProtocolTest.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<testsuite name="nova.phone.link.ProtocolTest">{results}</testsuite>')
    if log is not None:
        (folder / "build").mkdir(exist_ok=True)
        (folder / "build/log.txt").write_text(log)
    last = steps(job("phone-app.yml", "build"))[-1]
    # Whatever came before it, as a build which failed is when it is wanted.
    assert last["if"] == "always()"
    ran = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", last["run"]], cwd=folder,
                         env={"PATH": os.environ["PATH"]}, capture_output=True, text=True, timeout=30)
    assert ran.returncode == 0, ran.stderr
    return ran.stdout.splitlines()


def test_what_failed_in_the_phones_app_and_how_much_was_tested_is_said_where_anyone_can_read_it(tmp_path):
    test = '<testcase name="{}" classname="nova.phone.link.ProtocolTest" time="0.1">{}</testcase>'
    broken = '<failure message="m" type="t">java.lang.AssertionError: 50% off\n\tat one\n\tat two\n\tat 3\n\tat 4\n\tat 5\n\tat 6</failure>'
    results = (test.format("it works", "") + test.format("it's broken", broken) + test.format("not today", "<skipped/>")
               + "<system-out><![CDATA[Examples read: 25\nExamples read: 16\n]]></system-out>")
    failed = "\n* What went wrong:\nExecution failed for task ':app:testDebugUnitTest'.\n\n* Try:\n> Run with --info\n"
    assert _phones_notices(tmp_path, results, failed) == [
        "::error title=A test failed::nova.phone.link.ProtocolTest: it's broken%0A"
        "java.lang.AssertionError: 50%25 off%0A\tat one%0A\tat two%0A\tat 3%0A\tat 4%0A\tat 5",
        "::notice title=The phone's tests::2 ran, 1 failed, 1 skipped. Examples read: 41."]


def test_the_phones_compile_errors_are_said_nine_at_most_and_gradles_own_fault_only_alone(tmp_path):
    none = "::notice title=The phone's tests::0 ran, 0 failed, 0 skipped. Examples read: 0."
    wrong = "* What went wrong:\nSDK location not found.\n\nDefine it.\n\n* Try:\n> Run with --info\n"
    assert _phones_notices(tmp_path, log=wrong) == [
        "::error title=The build failed::SDK location not found.%0A%0ADefine it.", none]
    lines = [f"e: file:///nova/android/ProtocolTest.kt:{line}:9 Unresolved reference 'Protocol'." for line in range(12)]
    assert _phones_notices(tmp_path, log="\n".join(["> Task :app:compile", "w: a warning", *lines, "", wrong])) == [
        *(f"::error title=The app didn't compile::{line}" for line in lines[:9]), none]
    # Nor does it fail by itself when nothing was ever built.
    (tmp_path / "build/log.txt").unlink()
    assert _phones_notices(tmp_path) == [none]


# The release.

def test_a_failed_test_is_named_where_anyone_can_read_it_and_still_fails_the_job(tmp_path):
    """The log needs a GitHub login: one failure there could not be told from another."""
    command = step(job("checks.yml", "tests"), "Tests")["run"]
    pytest_stand_in = tmp_path / "pytest"
    env = {"PATH": f"{tmp_path}:{os.environ['PATH']}", "RUNNER_TEMP": str(tmp_path)}
    for said, status, notices in (("3 passed", 0, []),
                                  ("FAILED tests/test_x.py::test_y - assert 1 == 2", 1,
                                   ["::error title=A test failed::FAILED tests/test_x.py::test_y - assert 1 == 2"])):
        pytest_stand_in.write_text(f"#!/bin/bash\necho '{said}'\nexit {status}\n")
        pytest_stand_in.chmod(0o755)
        ran = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", command], env=env,
                             capture_output=True, text=True, timeout=30)
        assert ran.returncode == status
        assert [line for line in ran.stdout.splitlines() if line.startswith("::error")] == notices


def test_checks_yml_can_be_called_by_another_workflow_and_is_otherwise_started_as_before():
    triggers = load("checks.yml")["on"]
    assert set(triggers) == {"push", "pull_request", "schedule", "workflow_call"}
    assert triggers["workflow_call"] is None and triggers["push"] is None and triggers["pull_request"] is None



TAG_PATTERN = "v[0-9]+.[0-9]+.[0-9]+"


def test_a_release_is_started_only_by_a_pushed_tag_of_v_and_three_numbers():
    release = load("release.yml")
    assert release["on"] == {"push": {"tags": [TAG_PATTERN]}}
    # One run at a time for a tag, and none cut short part way.
    assert release["concurrency"] == {"group": "release-${{ github.ref }}", "cancel-in-progress": False}
    assert set(release["jobs"]) == {"checks", "verify", "publish"}
    # Nothing can make a job run whatever the jobs before it said.
    assert all("if" not in found for found in release["jobs"].values())


def test_the_release_runs_the_whole_of_checks_yml_by_calling_it():
    checks = job("release.yml", "checks")
    assert checks == {"uses": "./.github/workflows/checks.yml", "permissions": {"contents": "read"}}
    assert "workflow_call" in load("checks.yml")["on"]
    # No other job anywhere calls a workflow, and none from elsewhere.
    called = [(name, job_name) for name, job_name, found in jobs() if "uses" in found]
    assert called == [("release.yml", "checks")]


def test_the_release_is_verified_by_release_check_sh_with_a_token_which_only_reads():
    verify = job("release.yml", "verify")
    assert verify["permissions"] == {"contents": "read"} and verify["runs-on"] == "ubuntu-latest"
    checkout = steps(verify)[0]
    assert checkout["uses"].startswith("actions/checkout@")
    assert checkout["with"] == {"fetch-depth": 0, "persist-credentials": False}
    check = step(verify, "The tag is one Update Nova would move a brain to")
    assert check["id"] == "check"
    run = check["run"]
    assert '[ "$GITHUB_REF" != "refs/tags/$GITHUB_REF_NAME" ]' in run
    assert 'commit=$(git rev-parse HEAD)' in run
    assert 'bash scripts/release_check.sh "$GITHUB_REF_NAME" "$commit" "$RUNNER_TEMP/notes.md"' in run
    assert (ROOT / "scripts" / "release_check.sh").is_file()
    # The notes go to the next job between two lines nobody could have written into them.
    assert 'delimiter="notes-$(openssl rand -hex 16)"' in run
    assert verify["outputs"] == {key: "${{ steps.check.outputs.%s }}" % key for key in ("tag", "commit", "notes")}


def test_the_release_is_made_only_after_the_checks_and_the_verification_and_attaches_nothing():
    publish = job("release.yml", "publish")
    assert set(publish["needs"]) == {"checks", "verify"}
    # No action at all runs with the token which can write: only GitHub's own gh, on the runner.
    assert len(steps(publish)) == 1 and "uses" not in steps(publish)[0]
    made = steps(publish)[0]
    assert made["env"] == {"GH_TOKEN": "${{ github.token }}", "TAG": "${{ needs.verify.outputs.tag }}",
                           "COMMIT": "${{ needs.verify.outputs.commit }}", "NOTES": "${{ needs.verify.outputs.notes }}"}
    run = made["run"]
    # The tag is held to its shape again before it is used, and must still name the commit checked.
    assert r'[[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]' in run and '[[ "$COMMIT" =~ ^[0-9a-f]{40}$ ]]' in run
    assert 'gh api "repos/$GITHUB_REPOSITORY/git/ref/tags/$TAG"' in run
    # A tag with a release already is said, and changed in nothing.
    assert 'gh release view "$TAG" --repo "$GITHUB_REPOSITORY"' in run
    assert 'gh release create "$TAG" --repo "$GITHUB_REPOSITORY" --verify-tag' in run
    assert "upload" not in run and "--target" not in run and "git push" not in run
