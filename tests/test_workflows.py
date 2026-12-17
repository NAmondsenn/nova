"""
Workflows Test
GitHub's workflows can't run here, so this reads them as data, as test_dev_requirements.py
reads checks.yml, and holds what matters about each: what starts it, what its token may do,
which actions it runs and at what pin, and that each job runs Nova's own scripts by their
real paths, so that a script renamed or a check dropped is found by the suite and not only
on GitHub after a push.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
# Every workflow there is, each known by this test, so a new one is never let in unread.
KNOWN = {"checks.yml", "installers.yml"}
# The workflows written for the installers and the release: held to more than checks.yml is.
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


def test_no_job_uses_a_secret():
    for name in KNOWN:
        text = (WORKFLOWS / name).read_text()
        assert "secrets." not in text and "secrets[" not in text, name
        assert "github.token" not in text, name


def test_every_job_says_what_its_token_may_do_and_none_may_write():
    for name, job_name, found in jobs(NEW):
        assert found.get("permissions") is not None, f"{name} {job_name} says nothing of its token"
    for name in KNOWN:
        assert load(name).get("permissions") == {"contents": "read"}, name
    writers = {(name, job_name) for name, job_name, found in jobs()
               for value in (found.get("permissions") or {}).values() if value == "write"}
    assert writers == set()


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


def test_the_mac_uninstall_is_answered_yes_twice_and_must_leave_nothing():
    found = job("installers.yml", "mac-install")
    assert "printf 'y\\ny\\n' | /bin/bash scripts/mac/uninstall.sh" in step(found, "uninstall.sh removes it, told to remove everything")["run"]
    gone = step(found, "Nothing of Nova's is left, and Python 3.13 is")["run"]
    for place in ('"$HOME/Applications/Nova.app"', '"$HOME/Library/Application Support/Nova"', '"$HOME/Library/LaunchAgents/$label.plist"'):
        assert place in gone, place
    again = step(found, "uninstall.sh again finds nothing to remove")["run"]
    nothing = "Nova isn't installed for this user, so there is nothing to remove."
    assert nothing in (ROOT / "scripts/mac/uninstall.sh").read_text() and nothing in again
