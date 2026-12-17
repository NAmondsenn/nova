# Nova's installer for a Windows PC: the front door. Run it in an ordinary PowerShell window,
# as the user who will use Nova, from the folder Nova's code was unpacked or cloned into:
#
#   powershell -ExecutionPolicy Bypass -File scripts\windows\setup.ps1
#
# It checks the PC before it writes anything (Windows 11 on x64, Smart App Control, Python
# 3.13, that the folder is Nova's code and says which commit it is), installs with
# install.ps1, notes the commit an update will need, starts Nova and says what is on the PC
# now. Run again it is a repair: the settings and the password are kept, and Nova is stopped
# for the install and started after. install.ps1 stays what an update runs; this is only
# ever run by a person.
#
# It needs no administrator rights and never asks for them. Everything goes under
# %LOCALAPPDATA%\nova, the user's own, and into the user's own part of the registry.
#
# It takes no parameters: whatever is typed on a command line is kept in PowerShell's
# history, and other programs can read it.
#
# Every failure is one sentence saying what to do, and the checks fail before anything is
# written. The mark Windows puts on files unpacked from a download does nothing to a run
# started as above, and is cleared from this folder alone before the code is copied.
#
# Plain ASCII, and nothing newer than Windows PowerShell 5.1.

$ErrorActionPreference = 'Stop'

# The folder the code is in: this file is scripts\windows\setup.ps1 in it.
$source = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$base = Join-Path $env:LOCALAPPDATA 'nova'
$app = Join-Path $base 'app'
$config = Join-Path $base 'config'
$data = Join-Path $base 'data'
$settings = Join-Path $config 'config.yaml'
$secrets = Join-Path $config '.env'
$venvPython = Join-Path $app 'venv\Scripts\python.exe'
# How this is run, for the sentences which say to run it again.
$again = 'powershell -ExecutionPolicy Bypass -File scripts\windows\setup.ps1'

# Says one sentence and ends the installer.
function Stop-Setup([string]$Sentence) {
    Write-Host ''
    Write-Host $Sentence
    exit 1
}

# Whatever else goes wrong is said in its own words, on one line, never as PowerShell's red
# report of where in this file it happened.
trap {
    Write-Host ''
    Write-Host "Nova's installer stopped: $($_.Exception.Message) Run it again once that is put right: $again"
    exit 1
}

# What `py -3.13` finds: '64' or '32' for the Python's own size, or '' when there is no py
# launcher or no Python 3.13. As install.ps1 asks, in the same words, so the two agree.
$noPython = "Nova needs Python 3.13 (64-bit) with the py launcher, and this PC doesn't have it. Install it with 'winget install -e --id Python.Python.3.13', or from python.org, then open a new PowerShell window and run Nova's installer again."
$python32 = "This PC's Python 3.13 is the 32-bit one, and Nova needs the 64-bit. Install that with 'winget install -e --id Python.Python.3.13', or from python.org, then open a new PowerShell window and run Nova's installer again."
function Find-Python {
    $ErrorActionPreference = 'Continue'
    if (-not (Get-Command py -ErrorAction SilentlyContinue)) { return '' }
    $said = ''
    try { $said = & py -3.13 -c "import struct; print(struct.calcsize('P') * 8)" 2>$null } catch { return '' }
    if ($LASTEXITCODE -ne 0) { return '' }
    return "$said".Trim()
}

# The commit a clone is on, asked of git quietly, or '' if git can't say.
function Get-GitHead {
    $ErrorActionPreference = 'Continue'
    $said = ''
    try { $said = & git -C $source rev-parse HEAD 2>$null } catch { return '' }
    if ($LASTEXITCODE -ne 0) { return '' }
    $said = "$said".Trim()
    if ($said -cmatch '^[0-9a-f]{40}$') { return $said }
    return ''
}

Write-Host "Nova's installer, for the Windows account $env:USERNAME"
Write-Host ''

# --- The checks, each before anything is written ---

# Windows 11 on an x64 PC. A 32-bit PowerShell on such a PC says x86 of itself, and the
# machine's own in the second variable.
$build = [Environment]::OSVersion.Version.Build
$machine = $env:PROCESSOR_ARCHITEW6432
if (-not $machine) { $machine = $env:PROCESSOR_ARCHITECTURE }
if ($build -lt 22000 -or $machine -ne 'AMD64') {
    Stop-Setup "Nova's PC app is for Windows 11 on an x64 PC, and this is Windows build $build on $machine. Nothing was installed."
}

# An administrator's PowerShell works, but is the wrong place: the tasks registered from it
# can only be removed from one again, and Nova goes into the account the window runs as,
# which for someone who typed an administrator's password is not their own.
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
if ((New-Object Security.Principal.WindowsPrincipal($identity)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "This PowerShell window is running as administrator. Nova needs no administrator rights: it installs for one Windows account, the one this window runs as ($($identity.Name)), and tasks registered from here can only be removed from an administrator's PowerShell again."
    $answer = Read-Host 'Press Enter to stop here and use an ordinary PowerShell window, or type y and press Enter to install from this one anyway'
    if ($answer -notmatch '^\s*y(es)?\s*$') {
        Stop-Setup "Nothing was installed. Open an ordinary PowerShell window in this folder and run: $again"
    }
}

# Smart App Control, read from Windows' own code integrity policy: 1 is on, 2 its evaluation
# mode, 0 or no value off. Only read. With it on, Windows runs nothing it doesn't know, and
# Nova.exe is built on this PC and signed by nobody, so Nova would install and never start.
$smart = $null
try {
    $smart = (Get-ItemProperty -LiteralPath 'HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy' -Name 'VerifiedAndReputablePolicyState').VerifiedAndReputablePolicyState
}
catch { }
if ($smart -eq 1) {
    Stop-Setup "Nova can't run on this PC while Smart App Control is on: Windows then blocks every program it doesn't know, and Nova is not signed. It is switched off in Windows Security, under App & browser control, Smart App Control settings, and Windows may not let it be switched back on afterwards. Nothing was installed."
}
if ($smart -eq 2) {
    Write-Host "Smart App Control is in its evaluation mode on this PC. Nova runs while it is, but if Windows switches it on Nova won't start any more, until it is switched off in Windows Security, under App & browser control, Smart App Control settings."
    Write-Host ''
}

# The folder is Nova's code, all of it.
foreach ($needed in @('satellite.py', 'requirements-pc.txt', 'scripts\windows\install.ps1', 'scripts\windows\stop_nova.ps1')) {
    if (-not (Test-Path -LiteralPath (Join-Path $source $needed))) {
        Stop-Setup "$source isn't the whole of Nova's code, as it has no $needed. Download the release again from Nova's own page on GitHub, unpack all of it, and run this from there. Nothing was installed."
    }
}

# Which commit this code is, which an update needs to know (app\COMMIT). A zip of a release,
# or any archive git made, says so itself in RELEASE_COMMIT (see .gitattributes); a clone
# has only the placeholder there, and git is asked. With neither, nothing can say, and a PC
# installed from it could never be updated.
$commit = ''
$stamped = Join-Path $source 'RELEASE_COMMIT'
if (Test-Path -LiteralPath $stamped) {
    $written = "$([System.IO.File]::ReadAllText($stamped))".Trim()
    if ($written -cmatch '^[0-9a-f]{40}$') { $commit = $written }
}
if (-not $commit -and (Test-Path -LiteralPath (Join-Path $source '.git')) -and (Get-Command git -ErrorAction SilentlyContinue)) {
    $commit = Get-GitHead
}
if (-not $commit) {
    Stop-Setup "This folder doesn't say which release of Nova it is, which Nova's updates need to know: it is not a release's zip, and not a git clone that git here can read. Download the release from Nova's own page on GitHub (Releases, then Source code (zip)), unpack it, and run this from there. Nothing was installed."
}

# Python 3.13, the 64-bit one, with the py launcher. Named, never fetched.
$found = Find-Python
if ($found -eq '') { Stop-Setup ($noPython + ' Nothing was installed.') }
if ($found -ne '64') { Stop-Setup ($python32 + ' Nothing was installed.') }

# --- The install ---

# The mark Windows puts on every file Explorer unpacks from a downloaded zip. Nothing run
# here minds it: this script and the ones it calls run under the Bypass policy it was started
# with, Python and the C# compiler read their files without looking for it, and Nova.exe and
# the packages are made on this PC and carry none. But the copy would take it along to every
# file of the install, so it is cleared here first, from this folder alone (a clone's .git
# left as it is). Not being able to is no failure.
try {
    $ownGit = (Join-Path $source '.git') + '\'
    Get-ChildItem -LiteralPath $source -Recurse -File -Force -ErrorAction SilentlyContinue |
        Where-Object { -not $_.FullName.StartsWith($ownGit, [StringComparison]::OrdinalIgnoreCase) } |
        Unblock-File -ErrorAction SilentlyContinue
}
catch { }

# Nova is stopped for the install, as its running program and libraries can't be replaced,
# with the stop every install uses. If the install then fails, a Nova which was running is
# started again as it was.
. (Join-Path $source 'scripts\windows\stop_nova.ps1')
$wasRunning = @(Find-Running).Count -gt 0
try {
    if ($wasRunning) { Write-Host 'Stopping Nova while it is installed' }
    Stop-Nova
    & (Join-Path $source 'scripts\windows\install.ps1') -Source $source
    # Only now, with the install whole: the commit an update compares with the brain's.
    Set-Content -LiteralPath (Join-Path $app 'COMMIT') -Value $commit -Encoding ASCII
}
catch {
    $why = "$($_.Exception.Message)"
    if ($why -like 'Nova is still running*') {
        $why = "Nova is still running and couldn't be stopped. Quit it from its icon in the system tray."
    }
    $after = "Nova isn't running."
    if ($wasRunning) {
        $after = "Nova was running before and couldn't be started again: start it from the Start menu."
        try {
            if (@(Find-Running).Count -eq 0) { Start-ScheduledTask -TaskName 'Nova start' }
            $after = 'Nova was running before, so it is running again as it was.'
        }
        catch { }
    }
    Stop-Setup "$why $after Once that is put right, run this again: $again"
}

# --- Starting Nova, and what is on the PC now ---

# Through the task an update starts it with, or straight from its program where Windows
# won't start the task. The mark a Nova which was stopped left goes first, as the launcher
# would take it away itself, so that the mark seen below is the new Nova's own.
Write-Host ''
Write-Host 'Starting Nova'
$mark = Join-Path $data 'running'
Remove-Item -LiteralPath $mark -Force -ErrorAction SilentlyContinue
try { Start-ScheduledTask -TaskName 'Nova start' }
catch {
    $program = Join-Path $app 'venv\Scripts\pythonw.exe'
    if (Test-Path -LiteralPath (Join-Path $app 'venv\Scripts\Nova.exe')) { $program = Join-Path $app 'venv\Scripts\Nova.exe' }
    Start-Process -FilePath $program -ArgumentList ('"' + (Join-Path $app 'scripts\windows\launcher.pyw') + '"') -WorkingDirectory $app
}
for ($try = 0; $try -lt 60 -and -not (Test-Path -LiteralPath $mark); $try++) { Start-Sleep -Milliseconds 500 }

Write-Host ''
if (Test-Path -LiteralPath $mark) { Write-Host 'Nova is installed and running.' }
else { Write-Host "Nova is installed, but it hasn't said it is running yet. Look for its icon in a minute; if there is none, its log is $(Join-Path $data 'logs\launcher.log')" }
if (-not (Test-Path -LiteralPath $secrets)) {
    Write-Host "It has no password for the brain yet, so it can't answer: put NOVA_BACKEND_TOKEN= and the password the settings page shows for this PC in $secrets, then start Nova again."
}
Write-Host "  Its icon is in the system tray, by the clock. Windows tucks a new icon behind the arrow there until it is dragged out once. Click it for Nova's menu."
Write-Host '  Press Ctrl+Alt+N and speak. The shortcut is changed on the settings page, under Satellites.'
Write-Host '  "Nova" in the Start menu starts it, and opens its settings page while it runs.'
if (Test-Path -LiteralPath (Join-Path $data 'no_logon_start')) { Write-Host '  "Start with Windows" is off in its menu, as you left it, so it starts only when you start it.' }
else { Write-Host '  It starts when you log on to Windows. "Start with Windows" in its menu turns that off.' }
Write-Host '  It is updated with the rest of Nova: Update Nova on the settings page, under Updates. Nothing more is run on this PC.'
Write-Host "  To remove it, open Windows' Settings, Apps, Installed apps, and choose Uninstall beside Nova."
exit 0
