"""
Windows Scripts Test
Checks, by reading them as text (nothing here can run PowerShell), that install.ps1 builds
Nova.exe into the venv from files the repository has, registers the logon task and a second
task for a deploy to start, makes the Start-menu shortcut open Nova, and never touches the
user's logon choice; that deploy_pc.sh finds the old pythonw Nova and the new Nova.exe, notes
what was running before it stops anything, and starts Nova again only then, in a command
short enough for the computer's shell; that check_app.ps1 only looks; and that no task is
registered above the ordinary level, an update registers none at all, and a task an earlier
install left elevated is replaced by an install and shown by check_app.ps1; and that a Nova.exe
which can't run Python says so in one message box and the launcher's log when nobody reads its
stderr. The real proof is the first deploy on the computer.
"""

import base64
import os
import re

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WINDOWS = os.path.join(ROOT, "scripts", "windows")
INSTALL = os.path.join(WINDOWS, "install.ps1")
CHECK_APP = os.path.join(WINDOWS, "check_app.ps1")
DEPLOY = os.path.join(ROOT, "scripts", "deploy_pc.sh")
HELPER = os.path.join(WINDOWS, "update_pc.ps1")
STOP = os.path.join(WINDOWS, "stop_nova.ps1")
UNINSTALL = os.path.join(WINDOWS, "uninstall.ps1")

# cmd.exe's longest command line, which Windows' ssh server runs a command through by default.
CMD_LONGEST = 8191


def read(path: str) -> str:
    with open(path, encoding="ascii") as file:
        return file.read()


def statements(script: str) -> list:
    """
    Args:
        script: A PowerShell script's text.

    Returns:
        Its lines with comments left out and each backtick continuation joined to the next.
    """
    code = "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))
    return code.replace("`\n", " ").splitlines()


def deploy_powershell() -> str:
    """The PowerShell deploy_pc.sh runs on the computer, as written between its POWERSHELL marks."""
    return re.search(r"<<'POWERSHELL'\n(.*?)\nPOWERSHELL\n", read(DEPLOY), re.DOTALL).group(1)


def registration(name: str) -> str:
    """The Register-ScheduledTask statement in install.ps1 for the task of this name."""
    found = [line for line in statements(read(INSTALL))
             if "Register-ScheduledTask" in line and f"-TaskName '{name}'" in line]
    assert len(found) == 1
    return found[0]


def assigned(variable: str) -> str:
    """The statement in install.ps1 which gives this variable its value."""
    found = [line for line in statements(read(INSTALL)) if line.strip().startswith(f"{variable} = ")]
    assert len(found) == 1
    return found[0]


def test_install_builds_nova_exe_into_the_venv():
    script = read(INSTALL)
    for name in ("nova_exe.cs", "nova.manifest", "icons\\nova.ico"):
        assert name in script
        assert os.path.exists(os.path.join(WINDOWS, *name.split("\\")))
    assert "venv\\Scripts\\Nova.exe" in script
    # What made it on his computer: a windowed 64-bit program, by Add-Type or by csc itself.
    assert "/target:winexe /platform:x64" in script
    assert "-CompilerParameters" in script
    assert "csc.exe" in script


def test_install_never_leaves_a_half_written_nova_exe():
    # Written beside it and moved into place, so a failure part way leaves the old one whole.
    code = "\n".join(statements(read(INSTALL)))
    staged = re.search(r"^\s*(\$\w+) = \$novaExe \+ '\.new'$", code, re.MULTILINE)
    assert staged
    name = re.escape(staged.group(1))
    removed = re.search(r"Remove-Item -LiteralPath " + name, code)
    copied = re.search(r"Copy-WithStack \$built " + name + r" \$reserve", code)
    moved = re.search(r"Move-Item -LiteralPath " + name + r" -Destination \$novaExe -Force", code)
    assert removed and copied and moved
    assert removed.start() < copied.start() < moved.start()
    assert "Copy-WithStack $built $novaExe" not in code
    # The mark which says it's built is written only once it's in place.
    assert moved.start() < code.index("Set-Content -LiteralPath $exeMark")


def test_install_registers_both_tasks():
    logon = registration("Nova satellite")
    start = registration("Nova start")
    assert "-Trigger" in logon
    assert "-Trigger" not in start
    logon_action = re.search(r"-Action (\$\w+)", logon).group(1)
    start_action = re.search(r"-Action (\$\w+)", start).group(1)
    assert "--logon" in assigned(logon_action)
    assert "--logon" not in assigned(start_action)
    # Both run the launcher, through the same program.
    for action in (logon_action, start_action):
        assert "-Execute $program" in assigned(action)
        assert "$launcher" in assigned(action)
    # --logon is said twice: by the logon task, and by the Run entry which stands in for it.
    assert "\n".join(statements(read(INSTALL))).count("--logon") == 2


def test_the_shortcut_opens():
    assert "--open" in assigned("$link.Arguments")
    assert "$program" in assigned("$link.TargetPath")
    assert "[NovaInstall.AppUserModel]::SetId($shortcut, 'Nova.Satellite')" in read(INSTALL)


def test_install_never_touches_the_logon_choice():
    assert "no_logon_start" not in read(INSTALL)


def test_deploy_finds_both_old_and_new():
    # Through stop_nova.ps1, which it dot-sources.
    script = read(STOP)
    assert "Name = 'Nova.exe'" in script
    assert "ExecutablePath" in script
    assert "venv\\Scripts" in script
    assert "Name = 'pythonw.exe'" in script
    assert "'satellite.py'" in script
    assert "'scripts\\windows\\launcher.pyw'" in script


def test_deploy_starts_only_what_was_running():
    script = deploy_powershell()
    noted = max(script.index("$wasRunning = "), script.index("$firstInstall = "))
    assert "Test-Path (Join-Path $app 'satellite.py')" in script[:noted + 100]
    assert noted < script.index("Stop-Nova")
    assert noted < script.index("install.ps1')")
    # Both tasks are stopped, either of which may not be there yet, by stop_nova.ps1.
    assert "'Nova satellite', 'Nova start'" in read(STOP)
    started = script.index("Start-ScheduledTask -TaskName 'Nova start'")
    assert "($wasRunning -or $firstInstall)" in script[:started]
    # And only once the password for the brain is there, which a first install has yet to be given.
    env_check = script.index("Test-Path (Join-Path $base 'config\\.env')")
    assert script.index("$wasRunning -or $firstInstall") < env_check < started
    assert script.count("Start-ScheduledTask") == 1
    assert "Nova wasn't running, so it is left stopped" in script


def test_the_deploy_command_fits_the_computers_shell():
    script = "$COMMIT = '" + "0" * 40 + "'\n" + deploy_powershell() + "\n"
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    command = "powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + encoded
    assert len(command) < CMD_LONGEST


def test_install_is_plain_ascii():
    with open(INSTALL, "rb") as file:
        assert all(byte < 128 for byte in file.read())


@pytest.mark.parametrize("name", ["check_app.ps1", "nova_exe.cs", "nova.manifest"])
def test_the_other_windows_files_are_plain_ascii(name):
    with open(os.path.join(WINDOWS, name), "rb") as file:
        assert all(byte < 128 for byte in file.read())


NOVA_EXE = os.path.join(WINDOWS, "nova_exe.cs")


def csharp_method(code: str, name: str) -> str:
    """The text of the method of this name in nova_exe.cs, from its signature to the next method's comment."""
    start = re.search(r"private static \w+ " + name + r"\(", code).start()
    end = code.find("\n\n        //", start)
    return code[start:end if end != -1 else len(code)]


def test_nova_exe_which_cant_run_python_shows_one_box_when_nobody_reads_its_stderr():
    # With the Python it was installed from removed, Nova.exe is the launcher which can't start: no
    # launcher's log, no stderr log, no icon and no window. Only the task's last result said so.
    code = read(NOVA_EXE)
    fail = csharp_method(code, "Fail")
    # Started by the launcher, which reads stderr and tells the user itself, it only writes there
    # as before, and has returned before any box - or every restart would raise one.
    reads = fail.index("if (StderrLeadsSomewhere())")
    assert reads < fail.index("Console.Error.WriteLine(line)") < fail.index("return code;") < fail.index("MessageBoxW(")
    # One box, and the line added to the launcher's log first, so it is there whatever the box does.
    assert fail.count("MessageBoxW(") == 1 and code.count("MessageBoxW(") == 2
    assert fail.index("AddToLaunchersLog(line)") < fail.index("MessageBoxW(")
    assert '"the Python it was installed with has gone."' in fail and '"Install Nova again."' in fail
    assert "code == NoHome || code == NoDll" in fail
    # Named Nova, and never brought to the front, which could take a key meant for something else.
    assert '"Nova", NativeMethods.MB_OK | NativeMethods.MB_ICONWARNING | NativeMethods.MB_TOPMOST' in fail
    assert "SETFOREGROUND" not in code
    # Whether anybody reads stderr is asked of Windows, as the C runtime asks it.
    asked = csharp_method(code, "StderrLeadsSomewhere")
    assert "GetStdHandle(NativeMethods.STD_ERROR_HANDLE)" in asked and "GetFileType(handle)" in asked
    assert "internal const int STD_ERROR_HANDLE = -12;" in code
    for function in ("GetStdHandle", "GetFileType", "MessageBoxW"):
        assert re.search(r"\[DllImport\(\"(kernel32|user32)\.dll\"[^\]]*\)\]\s+internal static extern \w+ "
                         + function + r"\(", code), function


def test_nova_exe_adds_its_failure_to_the_launchers_own_log():
    code = read(NOVA_EXE)
    added = csharp_method(code, "AddToLaunchersLog")
    # The folder the launcher itself logs to, found as the launcher finds it.
    assert 'Environment.GetEnvironmentVariable("LOCALAPPDATA")' in added
    assert 'Path.Combine(local, "nova", "data", "logs")' in added and '"launcher.log"' in added
    launcher = open(os.path.join(WINDOWS, "launcher.pyw"), encoding="utf-8").read()
    assert 'os.path.join(local, "nova")' in launcher and 'os.path.join(base, "data")' in launcher
    assert 'os.path.join(data, "logs")' in launcher and 'os.path.join(logs, "launcher.log")' in launcher
    # In the launcher's own form - the time, the level, the words - and never failing Nova.exe further.
    assert '"yyyy-MM-dd HH:mm:ss,fff"' in added and '" ERROR "' in added
    assert '"%(asctime)s %(levelname)s %(message)s"' in launcher
    assert "catch (Exception)" in added


def test_nova_exe_keeps_to_the_c_sharp_windows_own_compiler_takes():
    # C# 5, as the file's first comment says: nothing here can compile it, so what it mustn't use is looked for.
    code = "\n".join(line for line in read(NOVA_EXE).splitlines() if not line.lstrip().startswith("//"))
    for newer in ('$"', "nameof(", "?.", "=>", " is null", "out var ", "out int "):
        assert newer not in code, newer
    # Every brace it opens it closes, and every statement's bracket.
    assert code.count("{") == code.count("}") and code.count("(") == code.count(")")


def test_check_app_only_looks():
    code = "\n".join(statements(read(CHECK_APP)))
    # What it tells the reader to run is words it shows, not something it runs.
    run = re.sub(r'Write-Host "[^"\n]*"', "Write-Host", code)
    # A cmdlet's noun starts with a capital, which "Start-menu" in its messages doesn't.
    changing = r"\b(Set|Remove|Stop|Start|Register|Unregister|Enable|Disable|Copy|Move|Rename|Clear|Invoke)-[A-Z]"
    assert not re.search(changing, run)
    for call in ("New-Item", "Out-File", "Add-Content", ".Save("):
        assert call not in code
    for name in ("Nova satellite", "Nova start", "Nova.lnk", "no_logon_start", "Nova.exe", "Get-ScheduledTaskInfo",
                 "LastTaskResult"):
        assert name in code


def test_check_app_shows_all_three_tasks_and_their_run_level():
    code = "\n".join(statements(read(CHECK_APP)))
    assert "foreach ($name in @('Nova satellite', 'Nova start', 'Nova update'))" in code
    assert '$level = "$($task.Principal.RunLevel)"' in code
    shown = [line for line in code.splitlines() if line.strip().startswith('Write-Host "$($name): $($task.State)')]
    assert len(shown) == 1 and "run level $level" in shown[0]


def test_check_app_says_when_the_update_task_still_runs_elevated_and_what_to_run():
    """An install from before updates ran at the ordinary level leaves the task elevated until someone removes it."""
    code = "\n".join(statements(read(CHECK_APP)))
    # Anything but the ordinary level is said, so a level it doesn't know is never passed over.
    warned = re.search(r"if \(\$name -eq 'Nova update' -and \$level -notin @\('Limited', '0'\)\) \{\s*"
                       r"Write-Host \"([^\"]*)\"", code)
    assert warned
    said = warned.group(1)
    assert "highest privileges" in said and "administrator" in said
    assert "In an administrator's PowerShell: Unregister-ScheduledTask 'Nova update' -Confirm:`$false" in said
    assert "install Nova again" in said


def test_check_app_fits_the_computers_shell():
    # As its header says to send it: without its comment lines.
    code = "".join(line for line in read(CHECK_APP).splitlines(keepends=True) if not re.match(r" *#", line))
    encoded = base64.b64encode(code.encode("utf-16-le")).decode("ascii")
    command = "powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + encoded
    assert len(command) < CMD_LONGEST


def helper_code() -> str:
    """update_pc.ps1 without its comments, one statement per line."""
    return "\n".join(statements(read(HELPER)))


def before(code: str, first: str, second: str):
    """Asserts that first is in the code, and comes before second."""
    assert first in code, first
    assert second in code, second
    assert code.index(first) < code.index(second)


def task_block() -> str:
    """The one block of install.ps1 which an update (-FromUpdate) skips, without its comments."""
    code = "\n".join(statements(read(INSTALL)))
    found = re.search(r"^if \(-not \$FromUpdate\) \{\n.*?^\}", code, re.DOTALL | re.MULTILINE)
    assert found
    return found.group(0)


def test_every_task_is_registered_at_the_ordinary_level():
    """A task run any higher, over files the user's programs can write, gives them administrator rights."""
    lines = statements(read(INSTALL))
    code = "\n".join(lines)
    # One principal in the whole file, and it is the ordinary one.
    principals = [line for line in lines if "New-ScheduledTaskPrincipal" in line]
    assert len(principals) == 1
    assert principals[0].strip().startswith("$principal = ")
    assert "-RunLevel Limited" in principals[0] and "-LogonType Interactive" in principals[0]
    assert "-RunLevel Highest" not in code
    registered = [line for line in lines if "Register-ScheduledTask" in line]
    assert len(registered) == 3
    for task in ("Nova satellite", "Nova start", "Nova update"):
        assert "-Principal $principal " in registration(task)
    # And no other way to make a task, which could give it a level of its own.
    assert "schtasks" not in code.lower() and "-Xml" not in code


def test_an_update_registers_no_task():
    """An update runs from an ordinary token, so nothing it runs may need a task registered or changed."""
    code = "\n".join(statements(read(INSTALL)))
    assert "[switch]$FromUpdate" in code
    block = task_block()
    for task in ("Nova satellite", "Nova start", "Nova update"):
        assert registration(task) in block
    # Outside the block an update skips there is no task cmdlet of any kind, nor schtasks.
    outside = code.replace(block, "")
    assert "ScheduledTask" not in outside
    assert "schtasks" not in outside.lower()
    # The switch does nothing but skip that block, and keep an update from making again a Python
    # environment which is there.
    assert code.count("$FromUpdate") == 3


def test_the_update_task_runs_the_helper_from_the_update_folder():
    update = registration("Nova update")
    assert "-Trigger" not in update
    assert "-Settings $taskSettings" in update
    action = re.search(r"-Action (\$\w+)", update).group(1)
    assert "-Execute 'powershell.exe'" in assigned(action)
    for text in ("-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File",
                 "update_pc.ps1"):
        assert text in assigned(action)


def test_an_install_replaces_an_update_task_which_ran_elevated_and_says_so():
    """An earlier install gave the update task highest privileges, which only an install can put right."""
    block = task_block()
    looked = block.index("$before = Get-ScheduledTask -TaskName 'Nova update'")
    registered = block.index("Register-ScheduledTask -TaskName 'Nova update'")
    read_back = block.index("$after = Get-ScheduledTask -TaskName 'Nova update'")
    assert looked < registered < read_back
    # Replaced whole, whatever it was.
    assert "-Force" in registration("Nova update")
    # Never taken on trust: the level is read back, and an install which left it higher fails.
    after = block[read_back:]
    failed = re.search(r"if \(\"\$\(\$after\.Principal\.RunLevel\)\" -notin \$ordinary\) \{\s*throw \"([^\"]*)\"",
                       after)
    assert failed
    assert "Unregister-ScheduledTask 'Nova update' -Confirm:`$false" in failed.group(1)
    assert "$ordinary = @('Limited', '0')" in block
    # Only then does it say the old one is gone.
    said = re.search(r"if \(\$wasHigher\) \{\s*Write-Host \"([^\"]*)\"", after)
    assert said and failed.start() < said.start()
    assert "highest privileges" in said.group(1) and "ordinary level" in said.group(1)


def test_the_helper_and_the_stop_change_no_task():
    """What an update runs may start and stop Nova's tasks: it never registers, changes or removes one."""
    for script in (read(HELPER), read(STOP)):
        code = "\n".join(statements(script))
        cmdlets = set(re.findall(r"\b\w+-ScheduledTask\w*", code))
        assert cmdlets <= {"Start-ScheduledTask", "Stop-ScheduledTask"}
        assert "schtasks" not in code.lower()
        assert "runas" not in code.lower()


def test_the_pcs_page_installs_and_removes_with_the_scripts_which_are_there():
    """
    The page gave a removal by hand, three tasks unregistered in an administrator's PowerShell,
    which an install made without an administrator never needs. It names the installer and the
    uninstaller instead, each by the line its own header gives; that the uninstaller removes
    every task the install registers is held further down.
    """
    from voice_assistant import update_install

    with open(os.path.join(ROOT, "docs", "install", "pc.md"), encoding="utf-8") as file:
        page = file.read()
    removal = "powershell -ExecutionPolicy Bypass -File scripts\\windows\\uninstall.ps1"
    assert update_install.PC_INSTALLER in page and update_install.PC_INSTALLER in read(SETUP)
    assert removal in page and removal in read(UNINSTALL)
    # Nothing by hand, and nothing as an administrator: the uninstaller names the one line where it is needed.
    assert "Unregister-ScheduledTask" not in page


def test_the_helper_snapshots_before_it_installs():
    code = helper_code()
    stop = code.index("        Stop-Nova\n")
    saved = code.index("        Save-Snapshot\n")
    installed = code.index("install.ps1')")
    assert stop < saved < installed
    assert "robocopy $From $To /MIR /XD $Leave" in code
    assert "Copy-Tree $app (Join-Path $snapshot 'app') @($venv, 'venv')" in code
    for name in ("Scripts\\Nova.exe", "requirements-pc.sha256", "nova-exe.sha256"):
        assert f"'{name}'" in code
    assert "venv-files" in code
    # The code is only counted as replaced once the snapshot is whole.
    assert saved < code.index("$touched = $true") < installed


def test_the_helper_installs_from_update_and_writes_the_commit():
    code = helper_code()
    assert "$confirmWait = 180" in code
    assert "-Source $source -FromUpdate" in code
    assert "Start-Transcript -Path (Join-Path $folder 'update_pc.log')" in code
    assert ". (Join-Path $folder 'stop_nova.ps1')" in code
    assert "$ErrorActionPreference = 'Stop'" in code
    installed = code.index("-FromUpdate")
    commit = code.index("Set-Content -LiteralPath (Join-Path $app 'COMMIT') -Value $version")
    # A stale confirmed can't pass the wait, so it goes before the new code is started.
    removed = code.index("Remove-Item -LiteralPath $confirmedFile")
    started = code.index("Start-ScheduledTask -TaskName 'Nova start'")
    waited = code.index("Test-Confirmed")
    assert installed < commit < removed < started < code.index("$before = [DateTime]::UtcNow")
    assert "Remove-Item -LiteralPath (Join-Path $folder 'new')" in code
    assert code.index("finally {") < code.index("Remove-Item -LiteralPath (Join-Path $folder 'new')")
    assert waited > 0


def test_the_helpers_three_minutes_are_awake_in_one_stretch():
    """A deadline by the clock was met by a PC asleep past it the moment it woke, and the update taken back."""
    code = helper_code()
    assert "$deadline" not in code and "Get-Date" not in code
    start = code.index("while (-not (Test-Confirmed) -and $waited -lt $confirmWait) {")
    wait = code[start:code.index("if (-not (Test-Confirmed)) {")]
    lines = [line.strip() for line in wait.splitlines()]
    assert lines[:4] == ["while (-not (Test-Confirmed) -and $waited -lt $confirmWait) {",
                         "$before = [DateTime]::UtcNow", "Start-Sleep -Seconds 1",
                         "if (([DateTime]::UtcNow - $before).TotalSeconds -ge $sleptAtLeast) {"]
    # A wait it slept through starts the count again, said once; any other counts one.
    slept, counted = wait.index("$waited = 0"), wait.index("else { $waited++ }")
    assert slept < counted
    assert "if (-not $slept) { Write-Host 'The PC slept, so the 3 minutes start again each time it wakes' }" in wait
    # The count starts from nothing, after the hold's wait has used the same name.
    assert code[:start].rstrip().endswith("$waited = 0\n        $slept = $false")


def test_the_helper_restores_and_restarts_without_confirmation():
    code = helper_code()
    assert "The new code didn't reconnect to the brain within 3 minutes, so it was taken back." in code
    assert '"The install failed: $message"' in code
    assert "$message.Substring(0, 200)" in code
    failed = code.index("if ($failure) {")
    after = code[failed:]
    before(after, "Stop-Nova", "Restore-Snapshot")
    before(after, "Restore-Snapshot", "Set-Content -LiteralPath (Join-Path $app 'COMMIT') -Value $previous")
    # The result is written, both files, before the old code starts.
    before(after, "Write-Failure $failure $needsYou", "Start-ScheduledTask -TaskName 'Nova start'")
    assert "Write-Atomic 'failed.json' $text" in code and "Write-Atomic 'result.json' $text" in code
    assert "Move-Item -LiteralPath ($path + '.tmp') -Destination $path -Force" in code
    assert "ok = $false" in code
    # A restore which fails still starts what is there, and says what to run: the installer, on the PC.
    assert '$failure = "The new code couldn\'t be taken back."' in code
    assert "deploy" not in code
    needs = re.search(r"\$needsYou = @\{ why = \"([^\"]*)\"; command = '([^']*)' \}", code)
    assert needs.group(2) == "powershell -ExecutionPolicy Bypass -File scripts\\windows\\setup.ps1"
    assert os.path.exists(SETUP)
    # Every path ends with Nova started: the outer catch starts it too.
    assert code.count("Start-ScheduledTask -TaskName 'Nova start'") == 3


def test_the_helper_never_starts_nova_over_one_still_running():
    # A failure before the code was touched - the hold wait, or a Stop-Nova which threw -
    # can leave the old satellite running, and a second start over it would run two.
    code = helper_code()
    assert "$touched -or $wasRunning" not in code
    gone = function_body(read(HELPER), "Test-NovaGone")
    assert "@(Find-Running).Count -eq 0" in gone
    # When it can't tell - stop_nova.ps1 never loaded - it says no.
    assert "catch { $false }" in gone
    failed = code[code.index("if ($failure) {"):]
    assert failed.count("if ($touched -or ($wasRunning -and (Test-NovaGone))) {") == 2


def test_the_helper_snapshots_the_venv_only_when_the_packages_change():
    code = helper_code()
    assert "$wanted -ne $installed" in code
    assert "requirements-pc.txt" in code and "requirements-pc.sha256" in code
    whole = "Copy-Tree $venv (Join-Path $snapshot 'venv')"
    assert code.index("$wanted -ne $installed") < code.index(whole)
    assert code.count(whole) == 1
    # Restoring the whole venv is conditional on it having been kept.
    assert "if (Test-Path -LiteralPath $whole) { Copy-Tree $whole $venv }" in code


def function_body(code: str, name: str) -> str:
    """The text of a function in a PowerShell script, up to its closing brace at line start."""
    found = re.search(r"^function " + re.escape(name) + r"\b.*?^}", code, re.DOTALL | re.MULTILINE)
    assert found, name
    return found.group(0)


def test_deploy_and_the_helper_stop_nova_the_same_way():
    stop = read(STOP)
    # Today's finding and stopping, now defined once.
    assert "function Find-Running" in stop and "function Stop-Nova" in stop
    body = function_body(stop, "Stop-Nova")
    assert "'Nova satellite', 'Nova start'" in body
    assert "$try -lt 20" in body
    assert "throw 'Nova is still running" in body
    assert "Nova update" not in "\n".join(statements(stop))
    for line in ("Name = 'Nova.exe'", "Name = 'pythonw.exe'", "'satellite.py'", "'scripts\\windows\\launcher.pyw'"):
        assert line in stop
    deploy = deploy_powershell()
    helper = read(HELPER)
    for script in (deploy, helper):
        assert "stop_nova.ps1" in script
    # Neither carries a copy of it.
    for script in (deploy, helper):
        assert "function Find-Running" not in script
        assert "Stop-ScheduledTask" not in script
    # Deploy expands the archive first, and notes what was running before it stops anything.
    before(deploy, "Expand-Archive", ". (Join-Path $src 'scripts\\windows\\stop_nova.ps1')")
    before(deploy, "$firstInstall = ", "Stop-Nova")
    before(deploy, "$wasRunning = ", "Stop-Nova")
    before(deploy, "Stop-Nova", "install.ps1")
    assert "-FromUpdate" not in deploy


def test_the_stop_asks_nova_to_end_with_this_runs_key_before_ending_it_by_force():
    """Ended by force, Nova left its icon in the tray, dead, until the pointer passed over it."""
    from voice_assistant import press
    stop = read(STOP)
    code = "\n".join(statements(function_body(stop, "Request-NovaEnd")))
    # The port and the key from the running mark the satellite wrote in this account's data folder.
    assert "Get-Content -LiteralPath (Join-Path $base 'data\\running') -Raw | ConvertFrom-Json" in code
    assert "$port = [int]$mark.press_port" in code and "$key = [string]$mark.quit_key" in code
    assert "[System.Net.HttpWebRequest]::Create(\"http://127.0.0.1:$port/quit\")" in code
    assert "$request.Method = 'POST'" in code
    assert f"$request.Headers.Add('{press.PRESS_HEADER}', '1')" in code
    assert f"$request.Headers.Add('{press.QUIT_HEADER}', $key)" in code
    # Only Nova's removal says the end is for good, which an update's and a deploy's never is.
    assert code.startswith("function Request-NovaEnd([switch]$ForGood) {")
    assert f"if ($ForGood) {{ $request.Headers.Add('{press.FOR_GOOD_HEADER}', '1') }}" in code
    assert "-ForGood" not in function_body(stop, "Stop-Nova")
    # Never through a proxy, never for long, and the key is never shown.
    assert "$request.Proxy = $null" in code and "$request.Timeout = 5000" in code
    assert "Write-Host" not in code
    # An older Nova, whose mark has no key, or one which doesn't answer, is only ended by force.
    assert "if (-not $key -or $port -lt 1 -or $port -gt 65535) { return $false }" in code
    assert "catch { return $false }" in code
    body = "\n".join(statements(function_body(stop, "Stop-Nova")))
    # Asked first, given a few seconds to go, then the tasks and the hard stop as before.
    before(body, "if (Request-NovaEnd) {", "Stop-ScheduledTask")
    wait = body[body.index("if (Request-NovaEnd) {"):body.index("Stop-ScheduledTask")]
    assert "for ($try = 0; $try -lt 10 -and @(Find-Running).Count -gt 0; $try++) { Start-Sleep -Milliseconds 500 }" in wait
    assert "Stop-Process -Id $process.ProcessId -Force" in body


def test_the_key_the_stop_reads_is_the_one_the_satellite_writes():
    with open(os.path.join(ROOT, "satellite.py"), encoding="utf-8") as file:
        satellite = file.read()
    assert 'mark["quit_key"] = self.press_listener.quit_key' in satellite
    assert 'mark["press_port"] = self.press_listener.port' in satellite
    assert "$mark.quit_key" in read(STOP) and "$mark.press_port" in read(STOP)


@pytest.mark.parametrize("path", [HELPER, STOP, UNINSTALL])
def test_the_new_scripts_are_plain_ascii(path):
    with open(path, "rb") as file:
        assert all(byte < 128 for byte in file.read())


def test_the_deploy_command_still_fits_after_sharing_the_stop():
    script = "$COMMIT = '" + "0" * 40 + "'\n" + deploy_powershell() + "\n"
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    command = "powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand " + encoded
    assert len(command) < CMD_LONGEST


def test_the_helper_waits_while_the_satellite_holds_it_off():
    code = helper_code()
    assert "$holdFile = Join-Path $folder 'hold'" in code
    assert "$holdMost = 600" in code
    wait = code.index("while ((Test-Path -LiteralPath $holdFile) -and $waited -lt $holdMost)")
    assert "Start-Sleep -Seconds 2; $waited += 2" in code[wait:wait + 200]
    # Before the first stop, which is the one that would cut the satellite off.
    assert wait < code.index("        Stop-Nova\n")


def test_the_environment_is_made_from_python_3_13_and_never_from_the_newest():
    """`py -3` takes the newest Python on the PC, which a pinned package may have no ready-made build for."""
    code = "\n".join(statements(read(INSTALL)))
    calls = re.findall(r"& py [^\n]*", code)
    assert len(calls) == 2 and all(call.startswith("& py -3.13 ") for call in calls)
    # Cleared first, so what a making which was cut short left behind is never taken for packages.
    assert "& py -3.13 -m venv --clear $venv" in code
    # Nowhere, the comments included, is the newest Python asked for.
    assert not re.search(r"\bpy -3(?![.\d])", read(INSTALL))
    # No Python 3.13, or the 32-bit one, is said before anything is made, with the line which installs it.
    made = function_body(read(INSTALL), "New-Venv")
    before(made, "throw $noPython", "& py -3.13 -m venv")
    before(made, "throw $python32", "& py -3.13 -m venv")
    for sentence in (assigned("$noPython"), assigned("$python32")):
        assert "winget install -e --id Python.Python.3.13" in sentence and "python.org" in sentence
        assert "open a new PowerShell window and run Nova's installer again." in sentence


def test_pip_takes_ready_made_packages_only_and_its_failure_says_what_to_do():
    """A package built from source needs a compiler no PC has, and "pip install failed (exit code 1)" reached the page."""
    lines = statements(read(INSTALL))
    pip = [line for line in lines if "-m pip install" in line]
    assert len(pip) == 1
    # Quoted, so PowerShell hands the colons on as they are.
    assert " '--only-binary=:all:' " in pip[0] and " --no-deps " in pip[0]
    code = "\n".join(lines)
    assert "pip install failed" not in code and "venv failed" not in code
    thrown = re.search(r'-m pip install[^\n]*\n\s*if \(\$LASTEXITCODE -ne 0\) \{ throw "([^"]*)" \}', code)
    assert thrown
    said = thrown.group(1)
    assert said.startswith("The packages Nova needs couldn't be installed")
    assert said.endswith("Check this PC is online, then run Nova's installer again.")
    # Whole on the settings page, where an update's helper cuts what it is given at 200.
    assert len(said.replace("$LASTEXITCODE", "1")) <= 200


def test_an_update_never_makes_again_an_environment_which_is_there():
    """Only an install, with the user there, replaces an environment which can't run or isn't Python 3.13."""
    lines = [line.strip() for line in statements(read(INSTALL))]
    looked = [line for line in lines if "(Test-Venv)" in line]
    assert looked == ["$remake = (Test-Path -LiteralPath $venvPython) -and -not $FromUpdate -and -not (Test-Venv)"]
    assert "if ($remake -or -not (Test-Path -LiteralPath $venvPython)) { New-Venv }" in lines
    # The look itself: the environment's own Python, with pip, saying which Python it is - quietly.
    look = function_body(read(INSTALL), "Test-Venv")
    assert "$ErrorActionPreference = 'Continue'" in look and "2>$null" in look
    assert "import pip, sys" in look and "-eq '3.13'" in look


def test_a_clones_git_folder_is_never_copied_into_the_install():
    """With a .git in its code folder Nova says it takes git bundles, and a PC can only take a zip."""
    from voice_assistant import code_version
    copied = [line for line in statements(read(INSTALL)) if line.startswith("robocopy $Source $app ")]
    assert len(copied) == 1
    assert "/XD $venv venv (Join-Path $Source '.git') " in copied[0]
    # Why it matters: any folder with a .git is taken for a checkout.
    assert 'os.path.isdir(os.path.join(project, ".git"))' in open(code_version.__file__, encoding="utf-8").read()


def test_the_tasks_with_no_trigger_come_first_and_a_refusal_gives_the_one_line_for_an_administrator():
    """Tasks an administrator's session registered can't be replaced from an ordinary one, and Windows' own words said nothing to do."""
    block = task_block()
    start = block.index("Register-ScheduledTask -TaskName 'Nova start'")
    update = block.index("Register-ScheduledTask -TaskName 'Nova update'")
    logon = block.index("Register-ScheduledTask -TaskName 'Nova satellite'")
    assert start < update < logon
    # Whether there were tasks before is looked at first, as that is what a refusal then means.
    before(block, "$startBefore = Get-ScheduledTask -TaskName 'Nova start'", "Register-ScheduledTask -TaskName 'Nova start'")
    refused = block[update:block.index("$after = Get-ScheduledTask -TaskName 'Nova update'")]
    thrown = re.findall(r'throw "([^"]*)"', refused)
    assert len(thrown) == 2
    earlier, never = thrown
    assert "if ($before -or $startBefore) {" in refused
    assert earlier.endswith("then run Nova's installer again: Unregister-ScheduledTask -TaskName 'Nova satellite', "
                            "'Nova start', 'Nova update' -Confirm:`$false")
    assert "administrator's PowerShell" in earlier and "($why)" in earlier and "($why)" in never
    # An install never asks for administrator rights itself.
    code = "\n".join(statements(read(INSTALL)))
    assert "-Verb" not in code and "runas" not in code.lower()


def test_the_logon_start_is_the_task_where_windows_allows_one_and_the_users_own_run_entry_where_not():
    """An ordinary session may be refused a task with a logon trigger, and an install must never need an administrator."""
    block = task_block()
    # Tried, never trusted: a refusal is kept, not thrown, and the task is read back.
    tried = re.search(r"\n    try \{\n(.*?)\n    \}\n    catch \{ \$refused = ", block, re.DOTALL)
    assert tried
    assert "$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user" in tried.group(1)
    assert "Register-ScheduledTask -TaskName 'Nova satellite'" in tried.group(1)
    before(block, "catch { $refused = ", "$logonTask = Get-ScheduledTask -TaskName 'Nova satellite'")
    chosen = "if (-not $refused -and $logonTask -and @($logonTask.Triggers).Count -gt 0) {"
    before(block, "$logonTask = Get-ScheduledTask -TaskName 'Nova satellite'", chosen)
    by_task, by_entry = block[block.index(chosen):].split("\n    else {\n", 1)
    # The entry is the user's own, runs what the task would have, and is told from other starts the same way.
    assert "$runKey = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run'" in block
    assert assigned("$logonCommand").strip() == "$logonCommand = '\"' + $program + '\" \"' + $launcher + '\" --logon'"
    written = "New-ItemProperty -LiteralPath $runKey -Name 'Nova satellite' -Value $logonCommand -PropertyType String -Force"
    assert written in by_entry and written not in by_task
    # One or the other: the task's way takes an earlier entry away, the entry's way a task which is there.
    assert "Remove-ItemProperty -LiteralPath $runKey -Name 'Nova satellite'" in by_task
    assert "Unregister-ScheduledTask -TaskName 'Nova satellite' -Confirm:$false" in by_entry
    # And which was done is said.
    assert "Write-Host" in by_task and "Write-Host" in by_entry
    # Nothing of the machine's own is written, which would need an administrator.
    assert "HKLM" not in "\n".join(statements(read(INSTALL)))
    # An update's install never comes here, so what was written names files no release may move.
    assert "can never move in a later release" in read(INSTALL)


# Removing Nova from a PC: uninstall.ps1, and the entry under Windows' Installed apps which runs it.

def uninstall_code() -> str:
    """uninstall.ps1 without its comments, one statement per line."""
    return "\n".join(statements(read(UNINSTALL)))


def test_the_uninstaller_removes_everything_the_install_makes_each_by_its_name():
    """What an install wrote and the removal didn't name stayed on the PC: before this, one task of the three."""
    install = "\n".join(statements(read(INSTALL)))
    code = uninstall_code()
    # The tasks, taken from the install's own registrations.
    tasks = re.findall(r"Register-ScheduledTask -TaskName '([^']+)'", install)
    assert sorted(tasks) == ["Nova satellite", "Nova start", "Nova update"]
    assert "$tasks = @('Nova satellite', 'Nova start', 'Nova update')" in code
    assert "Unregister-ScheduledTask -TaskName $task -Confirm:$false" in code
    # The logon entry: the same key and the same name.
    key = re.search(r"^\s*\$runKey = ('HKCU:[^']+')$", install, re.MULTILINE).group(1)
    assert f"$runKey = {key}" in code
    name = re.search(r"New-ItemProperty -LiteralPath \$runKey -Name ('[^']+') ", install).group(1)
    assert f"Remove-ItemProperty -LiteralPath $runKey -Name {name}" in code
    # The entry under Installed apps: the same key.
    listed = re.search(r"^\s*\$installedKey = ('HKCU:[^']+')$", install, re.MULTILINE).group(1)
    assert f"$installedKey = {listed}" in code and "Remove-Whole $installedKey" in code
    # The shortcut, found as the install finds it.
    found = "$shortcut = Join-Path ([Environment]::GetFolderPath('Programs')) 'Nova.lnk'"
    assert found in install and found in code and "Remove-Whole $shortcut" in code
    # The folders: the same base, and each folder the install makes under it.
    assert "$base = Join-Path $env:LOCALAPPDATA 'nova'" in install and "$base = Join-Path $env:LOCALAPPDATA 'nova'" in code
    for folder in ("app", "config", "data", "uninstall"):
        made = f"= Join-Path $base '{folder}'"
        assert made in install and made in code, folder
    assert "$going = @($app, $uninstallFolder)" in code and "if ($everything) { $going += @($config, $data) }" in code
    # And what a run which was cut short leaves in the Temp folder, the deploy's among it.
    for leftover in ("nova-speexdsp", "nova-exe-build"):
        assert f"'Temp\\{leftover}'" in install
    assert "nova-deploy.zip" in read(DEPLOY) and "'nova-deploy'" in read(DEPLOY)
    assert "$leftovers = @('nova-speexdsp', 'nova-exe-build', 'nova-deploy', 'nova-deploy.zip')" in code


def test_the_uninstaller_removes_only_what_is_this_installs():
    code = uninstall_code()
    # A shortcut or a Run entry of the same name which runs something else is left, and said.
    assert "\"$target\".StartsWith($base + '\\', [StringComparison]::OrdinalIgnoreCase)" in code
    assert ".IndexOf($base + '\\', [StringComparison]::OrdinalIgnoreCase) -ge 0" in code
    assert code.count("so it is left") == 2
    # Nothing is found by a pattern: no wildcard goes to anything which removes.
    for line in code.splitlines():
        if re.search(r"\b(Remove-Item|Remove-ItemProperty|Unregister-ScheduledTask|Remove-Whole)\b", line):
            assert "*" not in line, line
    # Nothing of the machine's own, and no administrator asked for.
    assert "HKLM" not in code and "-Verb" not in code and "runas" not in code.lower()
    # Never from inside the folder which is going.
    before(code, "[Environment]::CurrentDirectory = $env:USERPROFILE", "Unregister-ScheduledTask")
    before(code, "[Environment]::CurrentDirectory = $env:USERPROFILE", "if (Remove-Whole $path)")


def test_the_uninstaller_asks_before_the_settings_the_password_and_the_logs_go():
    code = uninstall_code()
    asked = re.findall(r"\$answer = Read-Host '([^']*)'", code)
    assert len(asked) == 2
    assert asked[0].startswith("Remove Nova from this PC?")
    assert asked[1].startswith("Remove the settings, the password and the logs too?")
    # Only a yes removes anything: Enter alone leaves Nova, and then keeps the settings.
    assert "if ($answer -notmatch '^\\s*y(es)?\\s*$') {" in code
    assert "$everything = $answer -match '^\\s*y(es)?\\s*$'" in code
    before(code, asked[0], "Stop-Nova")
    before(code, asked[1], "Stop-Nova")
    # Kept, the logs stay in the data folder and everything else in it goes.
    assert "Where-Object { $_.Name -ne 'logs' }" in code
    # It takes nothing which could carry a password, or anything else typed: one switch.
    assert re.search(r"param\(\s*\[switch\]\$Pause\s*\)", code)


def test_the_uninstaller_asks_nova_to_end_for_good_and_says_when_the_microphone_is_still_muted():
    """Ended as an update ends it, Nova keeps its mute of the microphone for a next Nova which will never come."""
    code = uninstall_code()
    # The stop every install uses, from beside the uninstaller wherever that is.
    before(code, "$stop = Join-Path $PSScriptRoot 'stop_nova.ps1'", ". $stop")
    before(code, ". $stop", "if (Request-NovaEnd -ForGood) {")
    # Longer than an update gives it, then the stop which ends by force and stops the removal if it can't.
    asked = code[code.index("if (Request-NovaEnd -ForGood) {"):]
    assert "for ($try = 0; $try -lt 30 -and @(Find-Running).Count -gt 0; $try++) { Start-Sleep -Milliseconds 500 }" in asked
    before(asked, "try { Stop-Nova }", "Nothing was removed.")
    before(asked, "Nothing was removed.", "Unregister-ScheduledTask")
    # The file Nova keeps while a microphone it muted is still to be turned back on, as satellite.py names it.
    with open(os.path.join(ROOT, "satellite.py"), encoding="utf-8") as file:
        assert 'MIC_MUTE_FILE = os.path.join(paths.DATA_DIR, "mic_muted_until.json")' in file.read()
    looked = "$micLeftMuted = Test-Path -LiteralPath (Join-Path $data 'mic_muted_until.json')"
    before(asked, "try { Stop-Nova }", looked)
    before(asked, looked, "Remove-Whole $path")
    said = re.search(r'if \(\$micLeftMuted\) \{\s*Write-Host "([^"]*)"', code)
    assert said and "Turn it back on yourself" in said.group(1)


def test_the_uninstaller_ends_by_saying_what_is_left_and_to_press_remove_on_the_settings_page():
    code = uninstall_code()
    last = code[code.index("Write-Host \"Python is left as it is"):]
    # A task an administrator's session registered gets the one line for an administrator's PowerShell.
    assert "catch { $refusedTasks += $task }" in code
    line = re.search(r'if \(\$refusedTasks\.Count -gt 0\) \{.*?Write-Host "([^"]*)"', last, re.DOTALL).group(1)
    assert line.endswith("Run this line in an administrator's PowerShell: Unregister-ScheduledTask -TaskName $named "
                         "-Confirm:`$false")
    # The brain still lets the PC in, which only the page's Remove ends.
    ending = 'Write-Host "The brain still lets this PC in: press Remove beside $beside on the settings page, under Satellites."'
    assert ending in last
    assert last.index("$refusedTasks.Count -gt 0") < last.index(ending)
    # By the name the brain knows it by, read from the settings before they go.
    before(code, "'^\\s+satellite:\\s*\"?([a-z0-9-]+)\"?\\s*$'", "Stop-Nova")
    # And the window Installed apps opened stays until Enter, so it can be read.
    assert "if ($Pause) { Read-Host 'Press Enter to close this window' | Out-Null }" in function_body(read(UNINSTALL), "Finish")
    assert code.rstrip().endswith("Finish 1\n}")


def test_the_install_lists_nova_under_installed_apps_with_an_uninstaller_no_update_takes_away():
    """An update mirrors the code folder, so an uninstaller kept there goes with any update from an older brain."""
    lines = statements(read(INSTALL))
    code = "\n".join(lines)
    # The uninstaller and the stop it needs are copied beside each other, outside the code folder, at every run.
    copied = code[code.index("$uninstallFolder = Join-Path $base 'uninstall'"):code.index("if (-not $FromUpdate) {")]
    assert "foreach ($name in @('uninstall.ps1', 'stop_nova.ps1')) {" in copied
    assert "Copy-Item -LiteralPath (Join-Path $windows $name) -Destination (Join-Path $uninstallFolder $name) -Force" in copied
    assert os.path.exists(UNINSTALL)
    # The entry is the user's own, an install's alone, and runs that copy in a window which stays to be read.
    block = task_block()
    assert "$installedKey = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\Nova.Satellite'" in block
    command = assigned("$uninstallCommand")
    assert "-NoProfile -ExecutionPolicy Bypass -File" in command and "(Join-Path $uninstallFolder 'uninstall.ps1')" in command
    assert command.rstrip().endswith("+ '\" -Pause'")
    for name, value in (("DisplayName", "'Nova'"), ("UninstallString", "$uninstallCommand"), ("NoModify", "1"),
                        ("NoRepair", "1")):
        assert re.search(r"New-ItemProperty -LiteralPath \$installedKey -Name '" + name + r"' -Value "
                         + re.escape(value) + r" ", block), name
    assert "installedKey" not in code.replace(block, "")


@pytest.mark.parametrize("name", sorted(name for name in os.listdir(WINDOWS) if name.endswith(".ps1")))
def test_no_sentence_runs_a_variable_into_a_colon(name):
    """PowerShell reads "$folder: gone" as a variable called `folder:`, of a drive or a scope, and says nothing where the folder's name should be."""
    scopes = ("env", "global", "script", "local", "private", "using")
    for line in statements(read(os.path.join(WINDOWS, name))):
        for found in re.finditer(r"\$([A-Za-z_]\w*):(?!:)", line):
            # A backtick before the dollar makes it words, not a variable.
            if found.start() > 0 and line[found.start() - 1] == "`":
                continue
            assert found.group(1) in scopes, line.strip()


def unclosed(script: str):
    """
    Reads a PowerShell script far enough to say whether every string, comment and bracket in
    it closes: single- and double-quoted strings with their doubled quotes and backticks,
    here-strings, `$( )` inside a double-quoted string, and comments. Nothing here can run
    PowerShell, and an apostrophe inside a single-quoted sentence, or a brace too few, is a
    script which doesn't start at all.

    Args:
        script: The script's text.

    Returns:
        None if everything closes, else what was left open and the line it was opened on.
    """
    closes = {"(": ")", "{": "}", "[": "]"}
    # Each bracket open in code: what closes it, its line, and whether a double-quoted string
    # carries on once it has closed, as after the `$(` inside one.
    opened = []
    at, line, end = 0, 1, len(script)
    mode, since = "code", 1
    while at < end:
        char, two = script[at], script[at:at + 2]
        if char == "\n":
            line += 1
        if mode == "comment":
            if char == "\n":
                mode = "code"
        elif mode == "block comment":
            if two == "#>":
                mode, at = "code", at + 1
        elif mode == "single":
            if two == "''":
                at += 1
            elif char == "'":
                mode = "code"
        elif mode in ("single here", "double here"):
            if script.startswith("\n'@" if mode == "single here" else '\n"@', at):
                mode, at, line = "code", at + 2, line + 1
        elif mode == "double":
            if char == "`" or two == '""':
                at += 1
            elif two == "$(":
                opened.append((")", line, True))
                mode, at = "code", at + 1
            elif char == '"':
                mode = "code"
        elif char == "`":
            at += 1
            if script[at:at + 1] == "\n":
                line += 1
        elif two == "<#":
            mode, since, at = "block comment", line, at + 1
        elif char == "#" and (at == 0 or script[at - 1] in " \t\n({;"):
            mode = "comment"
        elif two in ("@'", '@"') and script[at + 2:].split("\n", 1)[0].strip() == "":
            mode, since, at = ("single here" if two == "@'" else "double here"), line, at + 1
        elif char == "'":
            mode, since = "single", line
        elif char == '"':
            mode, since = "double", line
        elif char in closes:
            opened.append((closes[char], line, False))
        elif char in ")}]":
            if not opened or opened[-1][0] != char:
                return f"a {char} on line {line} which closes nothing"
            if opened.pop()[2]:
                mode = "double"
        at += 1
    if mode not in ("code", "comment"):
        return f"a {mode} string or comment opened on line {since}"
    if opened:
        return f"a bracket opened on line {opened[-1][1]}, to be closed by {opened[-1][0]}"
    return None


def test_the_look_for_what_is_left_open_finds_each_kind():
    assert unclosed("Write-Host 'Nova is here'\nif ($a) { \"$(Join-Path $b 'c') it's\" }  # it's fine\n") is None
    assert unclosed("$text = @'\nit's \"all\" { text\n'@\n$x = 'a''b'\n") is None
    assert unclosed("$pattern = '[^\"''#]*'\nWrite-Host \"a `\"quoted`\" word and a `$(\"\n") is None
    assert unclosed("Write-Host 'Nova's here'\n") == "a single string or comment opened on line 1"
    assert unclosed("if ($a) {\n    Write-Host \"x\"\n") == "a bracket opened on line 1, to be closed by }"
    assert unclosed("Write-Host \"in $(Join-Path $a 'b'\"\n") == "a double string or comment opened on line 1"
    assert unclosed("function A {\n}\n}\n") == "a } on line 3 which closes nothing"
    assert unclosed("$text = @'\nnever ended\n") == "a single here string or comment opened on line 1"


@pytest.mark.parametrize("name", sorted(name for name in os.listdir(WINDOWS) if name.endswith(".ps1")))
def test_every_string_and_bracket_of_a_script_closes(name):
    assert unclosed(read(os.path.join(WINDOWS, name))) is None


def test_the_deploys_own_powershell_closes_too():
    assert unclosed(deploy_powershell()) is None


# The installer a person runs: setup.ps1.

SETUP = os.path.join(WINDOWS, "setup.ps1")


def setup_code() -> str:
    """setup.ps1 without its comments, one statement per line."""
    return "\n".join(statements(read(SETUP)))


def test_setup_is_plain_ascii():
    with open(SETUP, "rb") as file:
        assert all(byte < 128 for byte in file.read())


def test_setup_takes_nothing_on_its_command_line():
    """Whatever is typed on a command line stays in PowerShell's history, and other programs can read it."""
    code = setup_code()
    assert "param(" not in code.replace(" ", "") and "[Parameter" not in code
    assert "$args" not in code and "$PSBoundParameters" not in code
    # It is run from the folder the code is in, and installs that folder.
    assert "$source = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)" in code
    assert os.path.dirname(os.path.dirname(os.path.dirname(SETUP))) == ROOT


def test_setup_installs_with_install_ps1_and_notes_the_commit_only_once_that_ended_well():
    """Without the COMMIT file a PC can never be updated, and install.ps1 by hand never wrote one."""
    code = setup_code()
    install = "& (Join-Path $source 'scripts\\windows\\install.ps1') -Source $source"
    noted = "Set-Content -LiteralPath (Join-Path $app 'COMMIT') -Value $commit -Encoding ASCII"
    # An install, never an update's: the tasks, the logon start and the entry are an install's alone.
    assert install + "\n" in code and "-FromUpdate" not in code
    # Nova is stopped first, by the stop every install uses, from the code being installed.
    before(code, ". (Join-Path $source 'scripts\\windows\\stop_nova.ps1')", "    Stop-Nova\n")
    before(code, "$wasRunning = @(Find-Running).Count -gt 0", "    Stop-Nova\n")
    before(code, "    Stop-Nova\n", install)
    before(code, install, noted)
    # In one try: a failure of any of them writes no commit, and is said in a sentence.
    tried = re.search(r"\ntry \{\n(.*?)\n\}\ncatch \{\n(.*?)\n\}\n", code[code.index("$wasRunning = "):], re.DOTALL)
    assert install in tried.group(1) and noted in tried.group(1)
    failed = tried.group(2)
    # A Nova which was running is started again as it was, never over one still running.
    before(failed, "if ($wasRunning) {", "if (@(Find-Running).Count -eq 0) { Start-ScheduledTask -TaskName 'Nova start' }")
    assert 'Stop-Setup "$why $after Once that is put right, run this again: $again"' in failed
    assert assigned_in(code, "$again") == "$again = 'powershell -ExecutionPolicy Bypass -File scripts\\windows\\setup.ps1'"


def assigned_in(code: str, variable: str) -> str:
    """The one statement in this code which gives the variable its value at the start of a line."""
    found = [line for line in code.splitlines() if line.startswith(f"{variable} = ")]
    assert len(found) == 1, variable
    return found[0]


def test_setup_learns_the_commit_from_the_archives_own_file_or_from_git_before_it_writes_anything():
    code = setup_code()
    shape = "-cmatch '^[0-9a-f]{40}$'"
    read_file = "$written = \"$([System.IO.File]::ReadAllText($stamped))\".Trim()"
    assert "$stamped = Join-Path $source 'RELEASE_COMMIT'" in code and os.path.exists(os.path.join(ROOT, "RELEASE_COMMIT"))
    before(code, read_file, "$commit = Get-GitHead")
    assert f"if ($written {shape}) {{ $commit = $written }}" in code
    # Git is asked only of a clone, and only where there is a git to ask.
    assert ("if (-not $commit -and (Test-Path -LiteralPath (Join-Path $source '.git')) -and "
            "(Get-Command git -ErrorAction SilentlyContinue)) {") in code
    asked = function_body(read(SETUP), "Get-GitHead")
    assert "& git -C $source rev-parse HEAD 2>$null" in asked and f"if ($said {shape}) {{ return $said }}" in asked
    assert "$ErrorActionPreference = 'Continue'" in asked
    # With neither, it stops, saying where the release is - before the first thing is written.
    stopped = re.search(r'if \(-not \$commit\) \{\s*Stop-Setup "([^"]*)"', code)
    assert stopped and "Releases, then Source code (zip)" in stopped.group(1)
    assert stopped.group(1).endswith("Nothing was installed.")
    assert stopped.start() < first_write(code)
    # The file the shape is read from is the one git fills in.
    with open(os.path.join(ROOT, ".gitattributes"), encoding="utf-8") as file:
        assert "RELEASE_COMMIT export-subst\n" in file.read()


def first_write(code: str) -> int:
    """Where setup.ps1 first writes anything on the PC: its settings folder, or the install itself."""
    places = [code.find(text) for text in ("New-Item ", "Unblock-File", "install.ps1') -Source", "WriteAllText(",
                                           "Set-Content ", "Save-Settings $", "Stop-Nova\n")]
    return min(place for place in places if place != -1)


def test_setup_clears_the_mark_of_a_download_from_its_own_folder_alone():
    code = setup_code()
    cleared = code[code.index("$ownGit = "):code.index(". (Join-Path $source 'scripts\\windows\\stop_nova.ps1')")]
    assert "Get-ChildItem -LiteralPath $source -Recurse -File -Force" in cleared
    assert cleared.rstrip().endswith("catch { }") and "Unblock-File -ErrorAction SilentlyContinue" in cleared
    assert code.count("Unblock-File") == 1
    # Before the copy, which would otherwise take the mark along to every file of the install.
    before(code, "Unblock-File", "install.ps1') -Source $source")


def test_setup_starts_nova_and_says_what_is_on_the_pc_now():
    code = setup_code()
    last = code[code.index("Write-Host 'Starting Nova'"):]
    # By the task an update starts it with, or straight from its program where that is refused.
    started = re.search(r"try \{ Start-ScheduledTask -TaskName 'Nova start' \}\ncatch \{\n(.*?)\n\}\n", last, re.DOTALL)
    assert started and "Start-Process -FilePath $program" in started.group(1)
    assert "'venv\\Scripts\\Nova.exe'" in started.group(1) and "'scripts\\windows\\launcher.pyw'" in started.group(1)
    # It waits for the new Nova's own mark, having taken the stopped one's away.
    before(last, "Remove-Item -LiteralPath $mark -Force", "Start-ScheduledTask")
    assert "$mark = Join-Path $data 'running'" in last
    assert "$try -lt 60 -and -not (Test-Path -LiteralPath $mark)" in last
    said = "\n".join(re.findall(r"Write-Host ['\"](.*)['\"]", last))
    for words in ("Nova is installed and running.", "system tray", "behind the arrow", "Ctrl+Alt+N",
                  '"Nova" in the Start menu', '"Start with Windows"', "Update Nova on the settings page, under Updates",
                  "Installed apps", "Uninstall beside Nova"):
        assert words in said, words
    assert code.rstrip().endswith("exit 0")


def test_setup_says_every_failure_in_one_sentence_and_never_as_powershells_own_report():
    code = setup_code()
    stop = function_body(read(SETUP), "Stop-Setup")
    assert "Write-Host $Sentence" in stop and "exit 1" in stop
    trapped = re.search(r"\ntrap \{\n(.*?)\n\}\n", code, re.DOTALL)
    assert trapped and "exit 1" in trapped.group(1)
    assert "Nova's installer stopped: $($_.Exception.Message)" in trapped.group(1) and "$again" in trapped.group(1)
    # Nothing is thrown for the user to read, and nothing asks for an administrator.
    assert not re.search(r"^\s*throw ", code, re.MULTILINE)
    assert "-Verb" not in code and "runas" not in code.lower()
    # Every sentence it stops on says where things stand or what to run.
    for sentence in re.findall(r'Stop-Setup "([^"]*)"', code):
        assert "Nothing was installed" in sentence or "run this again" in sentence, sentence


def test_setups_checks_all_come_before_anything_is_written():
    """A check which fails after the code is copied leaves half an install; each of these fails with nothing written."""
    code = setup_code()
    written = first_write(code)
    for check in ("if ($build -lt 22000 -or $machine -ne 'AMD64') {", "IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)",
                  "if ($smart -eq 1) {", "foreach ($needed in @(", "if (-not $commit) {", "$found = Find-Python"):
        assert check in code and code.index(check) < written, check
    # And nothing is fetched to satisfy one: what is missing is named, with the line which installs it.
    for fetch in ("Invoke-WebRequest", "Invoke-RestMethod", "Start-BitsTransfer", "DownloadFile", "Net.WebClient", "curl", "wget"):
        assert fetch not in code, fetch
    assert not re.search(r"^\s*&? ?winget\b", code, re.MULTILINE)


def test_setup_is_for_windows_11_on_x64():
    code = setup_code()
    assert "$build = [Environment]::OSVersion.Version.Build" in code
    # The machine's own kind, which a 32-bit PowerShell says in the second variable.
    before(code, "$machine = $env:PROCESSOR_ARCHITEW6432", "if (-not $machine) { $machine = $env:PROCESSOR_ARCHITECTURE }")
    stopped = re.search(r"if \(\$build -lt 22000 -or \$machine -ne 'AMD64'\) \{\s*Stop-Setup \"([^\"]*)\"", code)
    assert stopped and "Windows 11 on an x64 PC" in stopped.group(1) and stopped.group(1).endswith("Nothing was installed.")


def test_setup_stops_where_smart_app_control_is_on_and_says_where_it_is_switched_off():
    """With it on Windows runs nothing it doesn't know, so Nova would install and never start."""
    code = setup_code()
    read_state = ("Get-ItemProperty -LiteralPath 'HKLM:\\SYSTEM\\CurrentControlSet\\Control\\CI\\Policy' "
                  "-Name 'VerifiedAndReputablePolicyState').VerifiedAndReputablePolicyState")
    assert read_state in code
    # Only read: nothing of the machine's own is ever written.
    assert code.count("HKLM") == 1
    for writing in ("Set-ItemProperty", "New-ItemProperty", "Remove-ItemProperty"):
        assert writing not in code
    on = re.search(r'if \(\$smart -eq 1\) \{\s*Stop-Setup "([^"]*)"', code)
    assert on
    for words in ("Smart App Control is on", "Nova is not signed", "Windows Security, under App & browser control",
                  "may not let it be switched back on", "Nothing was installed."):
        assert words in on.group(1), words
    # Its evaluation mode blocks nothing yet, so it is said and the install goes on.
    evaluating = re.search(r'if \(\$smart -eq 2\) \{\s*Write-Host "([^"]*)"', code)
    assert evaluating and "evaluation mode" in evaluating.group(1)
    # A PC where the state can't be read is taken for one where it is off.
    assert re.search(r"\$smart = \$null\ntry \{\n[^\n]*VerifiedAndReputablePolicyState\n\}\ncatch \{ \}", code)


def test_setup_asks_for_python_3_13_in_the_words_the_install_uses():
    """Two copies of one check: the installer's, before anything is written, and the install's own."""
    setup, install = read(SETUP), read(INSTALL)
    assert function_body(setup, "Find-Python") == function_body(install, "Find-Python")
    for sentence in ("$noPython", "$python32"):
        assert assigned_in(setup, sentence) == assigned_in(install, sentence)
    code = setup_code()
    assert "if ($found -eq '') { Stop-Setup ($noPython + ' Nothing was installed.') }" in code
    assert "if ($found -ne '64') { Stop-Setup ($python32 + ' Nothing was installed.') }" in code
    # Only ever 3.13, never the newest.
    assert not re.search(r"\bpy -3(?![.\d])", setup)
    calls = re.findall(r"& py [^\n]*", code)
    assert calls and all(call.startswith("& py -3.13 ") for call in calls)


def test_setup_warns_in_an_administrators_powershell_and_stops_unless_told_to_go_on():
    code = setup_code()
    asked = code[code.index("IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)"):code.index("$smart = $null")]
    before(asked, "Write-Host \"This PowerShell window is running as administrator.", "$answer = Read-Host ")
    # Enter alone stops: only a yes installs from there.
    assert "if ($answer -notmatch '^\\s*y(es)?\\s*$') {" in asked
    assert "Stop-Setup \"Nothing was installed. Open an ordinary PowerShell window in this folder and run: $again\"" in asked


def test_setup_stops_in_a_folder_which_isnt_all_of_novas_code():
    code = setup_code()
    needed = re.search(r"foreach \(\$needed in @\(([^)]*)\)\) \{", code).group(1)
    for name in ("satellite.py", "requirements-pc.txt", "scripts\\windows\\install.ps1", "scripts\\windows\\stop_nova.ps1"):
        assert f"'{name}'" in needed
        assert os.path.exists(os.path.join(ROOT, *name.split("\\")))


def setup_shape(name: str) -> str:
    """One of the patterns setup.ps1 holds what is typed to, as its single quotes have it."""
    return re.search(r"^\$" + name + r" = '(.*)'$", read(SETUP), re.MULTILINE).group(1)


def test_the_password_is_asked_for_unseen_written_by_setup_itself_and_never_shown():
    """A password on a command line, in a transcript or echoed to the window is one anybody at the PC can read later."""
    code = setup_code()
    body = "\n".join(statements(function_body(read(SETUP), "Read-AndSavePassword")))
    # Nothing shown as it's typed, turned to text only inside the one function, and the copy Windows made wiped.
    assert "$secure = Read-Host -Prompt $Question -AsSecureString" in body
    assert "[Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)" in body
    assert "finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }" in body
    assert code.count("-AsSecureString") == 1 and code.count("PtrToStringBSTR") == 1
    # Held to the page's own passwords before it is written, so nothing typed can break the file.
    before(body, "if ($typed -cmatch $passwordShape) { break }", "WriteAllText($secrets")
    # Written by the script itself, in place of the old line, every other line kept.
    assert "Where-Object { $_ -cnotmatch '^\\s*NOVA_BACKEND_TOKEN\\s*=' }" in body
    assert "$lines = @($kept) + @('NOVA_BACKEND_TOKEN=' + $typed)" in body
    assert "[System.IO.File]::WriteAllText($secrets, ($lines -join \"`n\") + \"`n\", (New-Object System.Text.UTF8Encoding($false)))" in body
    assert assigned_in(code, "$secrets") == "$secrets = Join-Path $config '.env'"
    assert assigned_in(code, "$config") == "$config = Join-Path $base 'config'"
    # What was typed leaves the function only as one of three words, and is never printed or passed on.
    assert re.findall(r"return (\S+)", body) == ["'kept'", "'skip'", "'saved'"]
    for line in body.splitlines():
        if "$typed" in line or "$secure" in line or "$pointer" in line:
            assert not re.search(r"Write-|Out-|Add-Content|Set-Content|Start-Process|& |\| ", line), line
    # Nowhere else in the script is there a name for it, a transcript, or a way of keeping it.
    outside = code.replace(body, "")
    for name in ("$typed -cmatch $passwordShape", "Start-Transcript", "ConvertFrom-SecureString", "Set-PSDebug",
                 "NOVA_BACKEND_TOKEN=' +", "$env:NOVA_BACKEND_TOKEN"):
        assert name not in outside, name
    # And the password file's contents are never read out: only looked at for a password being there.
    has = function_body(read(SETUP), "Test-HasPassword")
    assert "return $true" in has and "Write-Host" not in has


def test_what_setup_lets_be_typed_is_what_the_brain_and_the_satellite_take():
    from voice_assistant import satellite_link, satellite_passwords
    from voice_assistant.config import ConfigError
    name, password, address = (re.compile(setup_shape(each)) for each in ("nameShape", "passwordShape", "addressShape"))
    # A name: the brain's own rule, which only a case-minding match keeps.
    for text in ("pc", "desktop-ab12cd3", "a", "a1", "x" * 63, "PC", "-pc", "pc-", "my pc", "pc_1", "x" * 64, "", "büro"):
        assert bool(name.search(text)) == bool(satellite_passwords.NAME.fullmatch(text)), text
    code = setup_code()
    assert "if ($typed -cmatch $nameShape) { return $typed }" in code
    assert "-match $nameShape" not in code and "-match $passwordShape" not in code and "-match $addressShape" not in code
    # A password: as the page makes them, and never shorter than the brain accepts.
    assert password.search("A" * satellite_passwords.MIN_PASSWORD) and not password.search("A" * (satellite_passwords.MIN_PASSWORD - 1))
    for text in ("abcDEF123_-abcDEF123", "abcDEF123 abcDEF123x", 'abcDEF123"abcDEF123', "abcDEF123#abcDEF1234", "abcDEF123=abcDEF1234"):
        assert bool(password.search(text)) == (re.fullmatch(r"[A-Za-z0-9_-]{16,}", text) is not None), text
    # An address: everything let through is one the satellite can connect to, and none can break the settings file.
    for text in ("nova:10400", "nova.tail1234.ts.net:10400", "100.64.0.1:10400", "[fd7a:115c:a1e0::1]:10400"):
        assert address.search(text), text
        satellite_link._host_and_port(text)
    for text in ("nova", "nova:", "no va:10400", 'nova":10400', "nova:10400 # x", "nova:ten", "'nova':1", ""):
        assert not address.search(text), text
    with pytest.raises(ConfigError):
        satellite_link._host_and_port("nova")


def test_the_settings_setup_writes_are_ones_nova_accepts_and_the_ones_the_install_would_write(tmp_path):
    from voice_assistant.config import Config
    written = re.search(r"\$text = @'\n(.*?)\n'@", read(SETUP), re.DOTALL).group(1)
    installs = re.search(r"\$text = @'\n(.*?)\n'@", read(INSTALL), re.DOTALL).group(1)
    # The same file, with what was asked in place of what the install writes unasked.
    assert written.replace("{address}", "nova:10400").replace("{name}", "pc") == installs
    assert "$text.Replace('{address}', $Address).Replace('{name}', $Name)" in read(SETUP)
    (tmp_path / "config.yaml").write_text(written.replace("{address}", "brain.example.ts.net:10400")
                                          .replace("{name}", "desktop-ab12cd3") + "\n")
    section = Config(path=str(tmp_path / "config.yaml")).section
    assert section("backend")["address"] == "brain.example.ts.net:10400"
    assert section("backend")["satellite"] == "desktop-ab12cd3"
    assert section("satellite")["trigger"] == "push_to_talk"


def test_setup_keeps_what_was_given_before_and_shows_it_but_never_the_password():
    code = setup_code()
    kept = code[code.index("$hadSettings = Test-Path -LiteralPath $settings"):code.index("New-Item -ItemType Directory -Force -Path $config")]
    assert "$hadPassword = Test-HasPassword" in kept
    assert 'Write-Host "  This PC\'s password for the brain (never shown)"' in kept
    assert "$secrets" not in kept and "ReadAll" not in kept
    # One question, and Enter alone keeps everything: only what is missing is then asked for.
    assert "$anew = $answer -match '^\\s*y(es)?\\s*$'" in kept
    for asked in ("$askAddress = $anew -or -not $address", "$askName = $anew -or -not $name",
                  "$askPassword = $anew -or -not $hadPassword"):
        assert asked in kept, asked
    # The questions say what the brief's stranger didn't know: Tailscale's name, the page, one name per computer.
    said = "\n".join(re.findall(r'Write-Host "([^"]*)"', kept))
    for words in ("its name in Tailscale and its port: nova:10400", "on the settings page, under Satellites",
                  "a name no other computer of yours uses"):
        assert words in said, words
    # The machine's own name, made to fit, is only what Enter gives.
    assert "$name = ($env:COMPUTERNAME.ToLowerInvariant() -creplace '[^a-z0-9]+', '-').Trim('-')" in kept
    # A settings file which is there has only its two lines changed.
    saved = function_body(read(SETUP), "Save-Settings")
    assert "if (-not (Test-Path -LiteralPath $settings)) {" in saved and "$lines.Add($line)" in saved


def test_setup_tries_the_address_and_the_password_with_the_one_command_and_asks_again_for_what_was_wrong():
    from voice_assistant import pairing
    code = setup_code()
    tried = "\n".join(statements(function_body(read(SETUP), "Test-Pairing")))
    # As the command asks to be run: the install's own Python, from its code folder, the settings folder named.
    assert "$said = & $venvPython -m voice_assistant.pairing 2>$null" in tried
    assert assigned_in(code, "$venvPython") == "$venvPython = Join-Path $app 'venv\\Scripts\\python.exe'"
    before(tried, "$env:NOVA_CONFIG = $config", "Push-Location -LiteralPath $app")
    before(tried, "Push-Location -LiteralPath $app", "& $venvPython -m voice_assistant.pairing")
    assert "$ErrorActionPreference = 'Continue'" in tried and "$env:NOVA_CONFIG = $before" in tried
    assert os.path.exists(os.path.join(ROOT, "voice_assistant", "pairing.py"))
    # After the install and the commit, and before Nova is started.
    before(code, "Set-Content -LiteralPath (Join-Path $app 'COMMIT')", "$answer = Test-Pairing")
    before(code, "$answer = Test-Pairing", "Write-Host 'Starting Nova'")
    loop = code[code.index("$answer = Test-Pairing"):code.index("Write-Host 'Starting Nova'")]
    # Its one line is shown as it is, and its status decides what is asked again.
    assert 'if ($answer.Said) { Write-Host "  $($answer.Said)" }' in loop
    assert (pairing.WORKED, pairing.NO_ANSWER, pairing.NOT_NOVA, pairing.UNKNOWN_NAME, pairing.WRONG_PASSWORD) == (0, 4, 5, 6, 7)
    assert "if ($answer.Status -eq 0) { $tried = 'worked'; break }" in loop
    assert "if ($answer.Status -notin @(4, 5, 6, 7)) {" in loop
    before(loop, "if ($answer.Status -in @(4, 5)) {", "$typed = Read-Address $address -OrSkip")
    before(loop, "elseif ($answer.Status -eq 6) {", "$typed = Read-Name $name -OrSkip")
    before(loop, "$typed = Read-Name $name -OrSkip", "$typed = Read-AndSavePassword ")
    # Any other status never stops an install which is done.
    assert "Couldn't try the brain's address and password." in loop and "$tried = 'not tried'" in loop
    assert "Stop-Setup" not in loop
    # And there is a way on for someone whose brain is off just now.
    assert "if ($typed -eq 'skip') { $tried = 'skipped'; break }" in loop
    # A PC with no password yet isn't tried at all, and is told so at the end.
    before(code, "if (Test-HasPassword) {", "$answer = Test-Pairing")
    assert "with no password for the brain yet it can't answer" in code
    # Such a Nova writes no running mark, so none is waited for.
    assert "if ($tried -ne 'no password') {\n    for ($try = 0; $try -lt 60" in code
    # Said before the try: an older brain puts its own release on the PC.
    before(code, "update the brain first (Update Nova, on the settings page)", "$answer = Test-Pairing")


# A PC shut down while the helper replaces the code: the helper's half (the launcher's is in test_launcher.py).

def test_the_helper_marks_when_the_code_is_being_replaced_and_holds_a_lock_while_it_runs():
    """Killed with the PC, the helper left no word that the code folder was part old and part new."""
    code = helper_code()
    assert "$beganFile = Join-Path $folder 'began.json'" in code and "$lockFile = Join-Path $folder 'helper.lock'" in code
    # The lock: open, shared with nobody, from before the job is read to the very end.
    opened = ("$lock = [System.IO.File]::Open($lockFile, [System.IO.FileMode]::OpenOrCreate, "
              "[System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)")
    before(code, opened, "$job = Get-Content")
    assert "if ($lock) { try { $lock.Close() } catch { } }" in code[code.index("finally {"):]
    # The mark: an old one goes before the snapshot is remade, and the new one is written only once the
    # snapshot is whole - and only by a helper which holds the lock, as without it nothing tells a
    # helper which is waiting from one which died.
    gone = "Remove-Item -LiteralPath $beganFile -Force -ErrorAction SilentlyContinue"
    written = "if ($lock) { Write-Atomic 'began.json' (ConvertTo-Json -Compress -InputObject @{ version = $version; previous = $previous }) }"
    before(code, "        Stop-Nova\n", "        " + gone + "\n        Save-Snapshot\n")
    before(code, "        Save-Snapshot\n", written)
    before(code, written, "$touched = $true")
    # It goes when the new code confirmed, and when the helper's own take-back ended well - not when that failed.
    assert code.count(gone) == 3
    confirmed = code[code.index("if (-not (Test-Confirmed)) {\n            $failure"):code.index("    catch {\n        $message")]
    assert "else {" in confirmed and gone in confirmed
    back = code[code.index("                Restore-Snapshot"):code.index("Couldn't take the new code back")]
    assert gone in back and "catch {" in back
    assert gone not in code[code.index("Couldn't take the new code back"):]


def test_the_launcher_and_the_helper_agree_on_the_marks_and_on_what_a_snapshot_holds():
    import importlib.machinery
    import importlib.util
    loader = importlib.machinery.SourceFileLoader("launcher_for_scripts", os.path.join(WINDOWS, "launcher.pyw"))
    launcher = importlib.util.module_from_spec(importlib.util.spec_from_loader("launcher_for_scripts", loader))
    loader.exec_module(launcher)
    code = helper_code()
    assert f"'{launcher.BEGAN_MARK}'" in code and f"'{launcher.HELPER_LOCK}'" in code
    kept = re.search(r"\$venvFiles = @\(([^)]*)\)", code).group(1)
    assert [tuple(name.split("\\")) for name in re.findall(r"'([^']+)'", kept)] == list(launcher.VENV_FILES)
    for folder in ("'previous'", "'app'", "'venv'", "'venv-files'", "'confirmed'"):
        assert folder in code
    # The same words for a take-back which couldn't be made, and the same thing to run - which is
    # what a PC with no update task is told to run too.
    from voice_assistant import update_install
    assert f'"{launcher.COULDNT_TAKE_BACK}"' in code
    needs = re.search(r"\$needsYou = @\{ why = \"([^\"]*)\"; command = '([^']*)' \}", code)
    assert {"why": needs.group(1), "command": needs.group(2)} == launcher.INSTALL_AGAIN
    assert launcher.INSTALL_AGAIN["command"] == update_install.PC_INSTALLER
    assert update_install.PC_INSTALLER in read(SETUP)


def test_an_install_clears_the_mark_of_an_update_which_never_ended():
    """A mark from long ago would have the launcher put an old snapshot over the code just installed."""
    block = task_block()
    assert "Remove-Item -LiteralPath (Join-Path $updateFolder 'began.json') -Force -ErrorAction SilentlyContinue" in block
