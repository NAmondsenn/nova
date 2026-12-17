# Installs Nova's satellite on this Windows PC, for the user running it, under
# %LOCALAPPDATA%\nova: app (the code, and its venv), config and data. It is run by setup.ps1,
# the installer a person runs, which asks what this doesn't and starts Nova after; by
# scripts/deploy_pc.sh over ssh; and by an update's helper. By itself it would be:
#
#   powershell -ExecutionPolicy Bypass -File scripts\windows\install.ps1 -Source <folder>
#
# It's safe to run again, which is how an update goes: the code is copied over, the
# packages are installed again only if requirements-pc.txt changed, venv\Scripts\Nova.exe
# is built again only if what it's built from changed, data\lib\speexdsp.dll (the echo
# canceller's library) is fetched again only if it isn't the pinned one, the settings file
# is left alone if there is one, and the Start-menu shortcut is replaced, as the tasks are
# unless this is an update.
# Two tasks run the launcher: "Nova satellite" at logon, and "Nova start", with no trigger,
# for a deploy to start; the shortcut runs it too. All three run it through Nova.exe, so
# Windows names the process Nova, or through pythonw.exe if Nova.exe couldn't be built. It
# never writes .env: setup.ps1 asks for the password the settings page showed and writes it
# to config\.env, as NOVA_BACKEND_TOKEN=<password>. It doesn't start or stop the satellite either.
# A third task, "Nova update", with no trigger, runs data\update\update_pc.ps1, the helper
# which installs an update the brain sent (see voice_assistant/update_install.py). That
# helper runs this script itself with -FromUpdate, and then no task is registered or changed:
# the three are an install's alone. Every one runs at the ordinary level, never with highest
# privileges, so an update needs no administrator rights and gives none away.
#
# Plain ASCII, and nothing newer than Windows PowerShell 5.1. The `python` on this PC's
# PATH is the Microsoft Store stub, so only the `py` launcher is used.

param(
    # The folder holding the code to install: the root of a checkout, or of what
    # `git archive` made.
    [Parameter(Mandatory = $true)]
    [string]$Source,
    # Set by the update helper (update_pc.ps1), which runs inside the task "Nova update":
    # everything is done as usual except the three tasks, which are left exactly as the last
    # install registered them, and the helper's files, as it is running them.
    [switch]$FromUpdate
)

$ErrorActionPreference = 'Stop'

$base = Join-Path $env:LOCALAPPDATA 'nova'
$app = Join-Path $base 'app'
$config = Join-Path $base 'config'
$data = Join-Path $base 'data'
$venv = Join-Path $app 'venv'
$venvPython = Join-Path $venv 'Scripts\python.exe'
$venvPythonw = Join-Path $venv 'Scripts\pythonw.exe'
$novaExe = Join-Path $app 'venv\Scripts\Nova.exe'
$windows = Join-Path $app 'scripts\windows'
$launcher = Join-Path $windows 'launcher.pyw'
$uninstallFolder = Join-Path $base 'uninstall'
$icon = Join-Path $windows 'icons\nova.ico'

if (-not (Test-Path (Join-Path $Source 'satellite.py'))) {
    throw "$Source has no satellite.py, so it isn't Nova's code"
}

foreach ($folder in @($app, $config, $data)) {
    New-Item -ItemType Directory -Force -Path $folder | Out-Null
}

# The code. /MIR drops files which are gone from the source, but not the venv, which
# isn't in it - left out by its path and by its name, as robocopy matches either. A clone's
# own .git is left out too: with one in its code folder Nova would say it takes git bundles
# (voice_assistant/code_version.py), which a PC can't install, and never be updated. A file
# it can't copy is tried twice, two seconds apart, rather than a million times, 30 s
# apart, which would hang the deploy. Exit codes below 8 are robocopy's ways of saying
# it worked.
Write-Host "Copying the code to $app"
robocopy $Source $app /MIR /XD $venv venv (Join-Path $Source '.git') /R:2 /W:2 /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy failed (exit code $LASTEXITCODE)" }

# The uninstaller and the stop it uses, copied beside each other at every install and every
# update, so they are the ones for the code which is installed - and outside the code folder,
# which an update mirrors: an update from a brain whose code is from before there was an
# uninstaller would otherwise take it away, and leave the entry under Installed apps running
# nothing. Where they are can never move in a later release either, as that entry names it.
# Not having them is a warning, never a failed install or update.
try {
    New-Item -ItemType Directory -Force -Path $uninstallFolder | Out-Null
    foreach ($name in @('uninstall.ps1', 'stop_nova.ps1')) {
        Copy-Item -LiteralPath (Join-Path $windows $name) -Destination (Join-Path $uninstallFolder $name) -Force
    }
}
catch {
    Write-Warning "Couldn't put Nova's uninstaller in its folder, $uninstallFolder, so Nova is removed by running scripts\windows\uninstall.ps1 from its code instead: $($_.Exception.Message)"
}

# The environment, made once, from Python 3.13, which every package in requirements-pc.txt was
# chosen for: the newest Python on the PC may have no ready-made build of one of them. Only the
# `py` launcher is asked, and only ever for 3.13. What is said when it has none is said by
# setup.ps1 too, in the same words, before anything is written.
$noPython = "Nova needs Python 3.13 (64-bit) with the py launcher, and this PC doesn't have it. Install it with 'winget install -e --id Python.Python.3.13', or from python.org, then open a new PowerShell window and run Nova's installer again."
$python32 = "This PC's Python 3.13 is the 32-bit one, and Nova needs the 64-bit. Install that with 'winget install -e --id Python.Python.3.13', or from python.org, then open a new PowerShell window and run Nova's installer again."

# What `py -3.13` finds: '64' or '32' for the Python's own size, or '' when there is no py
# launcher or no Python 3.13. The launcher's complaints are kept off the screen, and so that
# their being caught doesn't count as a failure of this script, errors only carry on in here.
function Find-Python {
    $ErrorActionPreference = 'Continue'
    if (-not (Get-Command py -ErrorAction SilentlyContinue)) { return '' }
    $said = ''
    try { $said = & py -3.13 -c "import struct; print(struct.calcsize('P') * 8)" 2>$null } catch { return '' }
    if ($LASTEXITCODE -ne 0) { return '' }
    return "$said".Trim()
}

# Whether the environment which is there can be used: its own Python runs, is 3.13 and has pip.
# Quietly, as Find-Python is: what it lacks is said by whoever asked.
function Test-Venv {
    $ErrorActionPreference = 'Continue'
    $said = ''
    try { $said = & $venvPython -c "import pip, sys; print('%d.%d' % sys.version_info[:2])" 2>$null } catch { return $false }
    return (($LASTEXITCODE -eq 0) -and ("$said".Trim() -eq '3.13'))
}

# Makes the environment, emptying the folder first, so that what a making which was cut short
# left there is never taken for packages already installed.
function New-Venv {
    $found = Find-Python
    if ($found -eq '') { throw $noPython }
    if ($found -ne '64') { throw $python32 }
    Write-Host 'Making the Python environment, from Python 3.13'
    & py -3.13 -m venv --clear $venv
    if ($LASTEXITCODE -ne 0) { throw "Python 3.13 couldn't make Nova's environment in $venv (exit code $LASTEXITCODE). If Nova is running, quit it from its icon in the system tray, then run Nova's installer again." }
}

# An environment which is there is used as it is by an update (-FromUpdate), whatever it was
# made from: only an install, with the user there, makes one again - when the one it finds
# can't run (the Python it was made from has been removed, say), isn't Python 3.13 or has no
# pip - as installing again is what Nova tells the user puts those right.
$remake = (Test-Path -LiteralPath $venvPython) -and -not $FromUpdate -and -not (Test-Venv)
if ($remake) { Write-Host "The Python environment in $venv can't be used as it is, so it is made again" }
if ($remake -or -not (Test-Path -LiteralPath $venvPython)) { New-Venv }

# The packages, only when the list changed since they were last installed. The mark
# is kept in the venv, so a new venv has none.
$requirements = Join-Path $app 'requirements-pc.txt'
$mark = Join-Path $venv 'requirements-pc.sha256'
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $requirements).Hash
$installed = ''
if (Test-Path $mark) { $installed = (Get-Content -LiteralPath $mark -Raw).Trim() }
if ($hash -ne $installed) {
    Write-Host 'Installing the packages'
    # Ready-made packages only: one built from source needs a compiler this PC won't have, and
    # fails after minutes with pages of the compiler's own words. Every pin has one for 3.13.
    & $venvPython -m pip install --disable-pip-version-check --no-deps '--only-binary=:all:' -r $requirements
    if ($LASTEXITCODE -ne 0) { throw "The packages Nova needs couldn't be installed (pip stopped with exit code $LASTEXITCODE). Check this PC is online, then run Nova's installer again." }
    Set-Content -LiteralPath $mark -Value $hash -Encoding ASCII
}
else {
    Write-Host 'The packages are as requirements-pc.txt says'
}

# The echo canceller's library, speexdsp.dll, which Windows has no package for: conda-forge's
# speexdsp 1.2.1 (build h5112557_1) for win-64, an MSVC build of xiph/speexdsp. It imports
# kernel32.dll, the Universal C Runtime's api-ms-win-crt-*.dll (Windows' own) and
# vcruntime140.dll, which the satellite's Python has already loaded - python313.dll needs it
# too, and the loader gives a library a module of the name which is loaded already - so
# nothing is shipped with it. Nothing is taken out of the package until its SHA-256 is the
# one written here. A .conda file is a zip holding a zstd-compressed tar, which neither
# PowerShell 5.1 nor Python 3.13 can read by themselves, so unpack_library.py does it with
# the venv's zstandard (requirements-pc.txt), writing only the one DLL, which is checked as
# well, into data\lib, where voice_assistant/echo.py looks for it. It is fetched only when
# the DLL there isn't the pinned one. A failure is a warning, never a failed install:
# without the library the satellite runs with no echo canceller, as it did before there was
# one to load.
$speexUrl = 'https://conda.anaconda.org/conda-forge/win-64/speexdsp-1.2.1-h5112557_1.conda'
$speexPackageHash = '21b24675b22c7863cf9cadbb6eb0f1f8092df8e23f78bd58a0ab8439f2ac5839'
$speexMember = 'Library/bin/speexdsp.dll'
$speexHash = '8d8f90acb6a191f087ec07f80f67b82f296a6e4afad4612f2a4a75e99c6ba21b'
$speexDll = Join-Path $data 'lib\speexdsp.dll'
$speexTemp = Join-Path $env:LOCALAPPDATA 'Temp\nova-speexdsp'
try {
    $speexHave = ''
    if (Test-Path -LiteralPath $speexDll) { $speexHave = (Get-FileHash -Algorithm SHA256 -LiteralPath $speexDll).Hash }
    if ($speexHave -eq $speexHash) {
        Write-Host 'speexdsp.dll is the one pinned'
    }
    else {
        Write-Host 'Fetching speexdsp.dll, for the echo canceller'
        if (Test-Path -LiteralPath $speexTemp) { Remove-Item -LiteralPath $speexTemp -Recurse -Force }
        New-Item -ItemType Directory -Path $speexTemp | Out-Null
        $package = Join-Path $speexTemp 'speexdsp.conda'
        # Windows PowerShell 5.1 offers older TLS than the server takes unless it is told, and
        # draws a progress bar which makes the download many times slower.
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $progress = $ProgressPreference
        $ProgressPreference = 'SilentlyContinue'
        try { Invoke-WebRequest -UseBasicParsing -Uri $speexUrl -OutFile $package }
        finally { $ProgressPreference = $progress }
        $got = (Get-FileHash -Algorithm SHA256 -LiteralPath $package).Hash
        if ($got -ne $speexPackageHash) { throw "the download's SHA-256 is $got, not the pinned $speexPackageHash" }
        & $venvPython -I (Join-Path $windows 'unpack_library.py') $package $speexMember $speexTemp | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "unpack_library.py failed (exit code $LASTEXITCODE)" }
        $got = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $speexTemp 'speexdsp.dll')).Hash
        if ($got -ne $speexHash) { throw "the DLL's SHA-256 is $got, not the pinned $speexHash" }
        # Written beside it and then moved into place, so a failure part way leaves the old
        # DLL whole, as for Nova.exe.
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $speexDll) | Out-Null
        $speexStaged = $speexDll + '.new'
        Copy-Item -LiteralPath (Join-Path $speexTemp 'speexdsp.dll') -Destination $speexStaged -Force
        Move-Item -LiteralPath $speexStaged -Destination $speexDll -Force
        Write-Host "Installed $speexDll"
    }
}
catch {
    Write-Warning "Couldn't fetch speexdsp.dll, so the satellite has no echo canceller: $($_.Exception.Message)"
}
if (Test-Path -LiteralPath $speexTemp) { Remove-Item -LiteralPath $speexTemp -Recurse -Force -ErrorAction SilentlyContinue }

# This install's own settings, only if there are none: what differs from config.yaml,
# which is the brain's address and name for this satellite, and a key press instead of a
# wake word. (The echo canceller is left on, as config.yaml has it: it does nothing until a
# conversation holds the speaker and microphone open.)
$settings = Join-Path $config 'config.yaml'
if (-not (Test-Path $settings)) {
    Write-Host "Writing $settings"
    $text = @'
backend:
  address: "nova:10400"
  satellite: "pc"
satellite:
  trigger: "push_to_talk"
'@
    [System.IO.File]::WriteAllText($settings, $text + "`n", (New-Object System.Text.UTF8Encoding($false)))
}
else {
    # An install from before conversations wrote the echo canceller off, which a conversation
    # needs. Only those two lines as it wrote them are taken out, which leaves config.yaml's
    # setting, on; a file with anything else under audio is left alone, as every file is.
    # (The last part of the pattern is that the next line which isn't blank isn't indented,
    # or there is none: anything indented would then be under the section before.)
    $oldEcho = '(?m)^audio:\r?\n  echo_cancellation: false[ \t]*(?:\r?\n|(?![\s\S]))(?=(?:[ \t]*\r?\n)*(?:[^ \t\r\n]|(?![\s\S])))'
    $text = [System.IO.File]::ReadAllText($settings)
    if ([regex]::IsMatch($text, $oldEcho)) {
        Write-Host "Turning the echo canceller on in $settings"
        [System.IO.File]::WriteAllText($settings, [regex]::Replace($text, $oldEcho, ''), (New-Object System.Text.UTF8Encoding($false)))
    }
    else {
        Write-Host "Leaving $settings as it is"
    }
}

# A program's machine, subsystem (2 windowed, 3 console) and stack reserve, from its PE headers.
function Get-PeInfo([string]$Path) {
    $bytes = [System.IO.File]::ReadAllBytes($Path)
    $pe = [BitConverter]::ToInt32($bytes, 0x3C)
    if ($bytes[$pe] -ne 0x50 -or $bytes[$pe + 1] -ne 0x45) { throw "$Path isn't a PE file" }
    $optional = $pe + 24
    $magic = [BitConverter]::ToUInt16($bytes, $optional)
    if ($magic -eq 0x20B) { $stack = [BitConverter]::ToUInt64($bytes, $optional + 72) }
    else { $stack = [BitConverter]::ToUInt32($bytes, $optional + 72) }
    New-Object PSObject -Property @{
        Machine = ('0x{0:X4}' -f [BitConverter]::ToUInt16($bytes, $pe + 4))
        Subsystem = [BitConverter]::ToUInt16($bytes, $optional + 68)
        StackReserve = $stack
        Is64 = ($magic -eq 0x20B)
    }
}

# Copies a 64-bit program, giving it the stack reserve asked for. csc has no /stack
# option, and python.exe and pythonw.exe are linked with a bigger stack than csc's 1 MB,
# so Python's main thread would otherwise have less room than under pythonw.
function Copy-WithStack([string]$From, [string]$To, [UInt64]$Reserve) {
    $bytes = [System.IO.File]::ReadAllBytes($From)
    $optional = [BitConverter]::ToInt32($bytes, 0x3C) + 24
    if ([BitConverter]::ToUInt16($bytes, $optional) -ne 0x20B) { throw "$From isn't a 64-bit program" }
    $new = [BitConverter]::GetBytes([UInt64]$Reserve)
    [Array]::Copy($new, 0, $bytes, $optional + 72, 8)
    [System.IO.File]::WriteAllBytes($To, $bytes)
}

# Compiles $Code (nova_exe.cs) into the program $Built with Windows' own C# compiler, as
# Add-Type runs it, or as csc.exe itself if Add-Type fails, and says which built it.
# /target:winexe makes a windowed program (csc takes the last /target, after the /t:exe
# Add-Type adds for GenerateExecutable); /platform:x64 makes it 64-bit only, which it must
# be to load a 64-bit python3NN.dll. Every option is in the CompilerParameters, as
# PowerShell 5.1 refuses some parameters alongside -CompilerParameters.
function Build-NovaExe([string]$Code, [string]$Icon, [string]$Manifest, [string]$Built) {
    $options = '/target:winexe /platform:x64 /optimize+ /win32icon:"' + $Icon + '" /win32manifest:"' + $Manifest + '"'
    try {
        $parameters = New-Object System.CodeDom.Compiler.CompilerParameters
        $parameters.GenerateExecutable = $true
        $parameters.GenerateInMemory = $false
        $parameters.IncludeDebugInformation = $false
        $parameters.OutputAssembly = $Built
        $parameters.CompilerOptions = $options
        Add-Type -TypeDefinition ([System.IO.File]::ReadAllText($Code)) -CompilerParameters $parameters
    }
    catch {
        Write-Warning "Add-Type: $($_.Exception.Message)"
    }
    # Whether the program was written, rather than whether Add-Type complained, says
    # whether it was built: Add-Type can complain after writing it.
    if (Test-Path -LiteralPath $Built) { return 'Add-Type' }
    $csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    Write-Host "Trying $csc directly"
    $output = & $csc /nologo /target:winexe /platform:x64 /optimize+ "/win32icon:$Icon" "/win32manifest:$Manifest" "/out:$Built" $Code
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $Built)) {
        throw "csc.exe failed (exit code $LASTEXITCODE): $($output -join ' ')"
    }
    return 'csc.exe'
}

# Nova.exe, which runs Python inside a process Windows names Nova, with Nova's icon (see
# nova_exe.cs). Built only when nova_exe.cs, the icon or nova.manifest changed since it was
# last built, by the mark kept in the venv, as the packages' is, so a new venv has none.
# A build which fails either way is a warning, never a failed install: the tasks and the
# shortcut then run pythonw.exe, as before there was Nova.exe.
$exeMark = Join-Path $venv 'nova-exe.sha256'
try {
    $exeSources = @((Join-Path $windows 'nova_exe.cs'), $icon, (Join-Path $windows 'nova.manifest'))
    $exeHash = ($exeSources | ForEach-Object { (Get-FileHash -Algorithm SHA256 -LiteralPath $_).Hash }) -join ' '
    $exeBuiltFrom = ''
    if (Test-Path -LiteralPath $exeMark) { $exeBuiltFrom = "$(Get-Content -LiteralPath $exeMark -Raw)".Trim() }
    # A running program's file can't be replaced, so a Nova.exe still running (an install
    # run by hand, as a deploy stops Nova first) is left until the next install.
    $exeRunning = @(Get-CimInstance Win32_Process -Filter "Name = 'Nova.exe'" | Where-Object {
        $_.ExecutablePath -and [string]::Equals($_.ExecutablePath, $novaExe, [StringComparison]::OrdinalIgnoreCase) })
    if ($exeHash -eq $exeBuiltFrom -and (Test-Path -LiteralPath $novaExe)) {
        Write-Host 'Nova.exe is as nova_exe.cs, its icon and nova.manifest say'
    }
    elseif ($exeRunning.Count -gt 0) {
        Write-Host "Nova is running from $novaExe, so it can't be replaced: it is left as it is, and built again at the next install with Nova stopped"
    }
    else {
        # Compiled into a build folder outside the venv, then copied in with the stack set:
        # Add-Type may load what it built into this PowerShell, which keeps that file from
        # being written again until it ends.
        Write-Host 'Building Nova.exe'
        $build = Join-Path $env:LOCALAPPDATA 'Temp\nova-exe-build'
        if (Test-Path -LiteralPath $build) { Remove-Item -LiteralPath $build -Recurse -Force }
        New-Item -ItemType Directory -Path $build | Out-Null
        $built = Join-Path $build 'Nova.exe'
        $compiler = Build-NovaExe (Join-Path $windows 'nova_exe.cs') $icon (Join-Path $windows 'nova.manifest') $built
        # The base install's pythonw.exe gives the stack reserve, found from pyvenv.cfg's
        # "home = <dir>" as Nova.exe finds it.
        $reserve = (Get-PeInfo $built).StackReserve
        $pythonHome = $null
        foreach ($line in [System.IO.File]::ReadAllLines((Join-Path $venv 'pyvenv.cfg'))) {
            $parts = $line.Split([char[]]@('='), 2)
            if ($parts.Count -eq 2 -and $parts[0].Trim() -eq 'home') { $pythonHome = $parts[1].Trim(); break }
        }
        $basePythonw = $null
        if ($pythonHome) { $basePythonw = Join-Path $pythonHome 'pythonw.exe' }
        if ($basePythonw -and (Test-Path -LiteralPath $basePythonw)) {
            $reserve = (Get-PeInfo $basePythonw).StackReserve
        }
        else {
            Write-Warning "There's no base pythonw.exe to take the stack size from, so Nova.exe keeps the compiler's"
        }
        # Written beside it and then moved into place, so a failure part way leaves the old
        # Nova.exe whole rather than a broken one every start would then run. A .new left by
        # such a failure goes first.
        $staged = $novaExe + '.new'
        if (Test-Path -LiteralPath $staged) { Remove-Item -LiteralPath $staged -Force }
        Copy-WithStack $built $staged $reserve
        Move-Item -LiteralPath $staged -Destination $novaExe -Force
        Set-Content -LiteralPath $exeMark -Value $exeHash -Encoding ASCII
        Write-Host "Built $novaExe with $compiler (stack reserve $reserve)"
        Remove-Item -LiteralPath $build -Recurse -Force -ErrorAction SilentlyContinue
    }
}
catch {
    Write-Warning "Couldn't build Nova.exe, so an earlier Nova.exe, or else pythonw.exe, runs Nova: $($_.Exception.Message)"
}

# What the tasks and the shortcut run the launcher with.
$program = $venvPythonw
if (Test-Path -LiteralPath $novaExe) { $program = $novaExe }

# The three tasks, which only an install registers, never an update (-FromUpdate). An update
# runs from the user's ordinary token. Windows doesn't let that token register over tasks an
# administrator's session made ("Access is denied"), and a task given highest privileges so
# that it could would let any program on this PC run as administrator through it, as every
# file an update runs is the user's to write. So nothing an update does needs a task
# registered, and what the tasks run stays as the last install set it: if an update is the
# first to build Nova.exe, the shortcut below moves to it at once and the tasks at the next
# install.
#
# So what the tasks, the Run entry and the shortcut name can never move in a later release:
# $program (venv\Scripts\Nova.exe, or venv\Scripts\pythonw.exe where Nova.exe couldn't be
# built) and $launcher (app\scripts\windows\launcher.pyw). A release which moved either would
# leave every PC installed before it starting nothing, at logon or after an update.
#
# Started in his own session, so it has his microphone and speakers; the launcher runs
# the satellite and starts it again whenever it exits. "Nova satellite" starts it at his
# logon, with --logon so the launcher can tell that start from the others; "Nova start"
# has no trigger and is there for a deploy to start, so a deploy's start is never taken
# for a logon. One copy only, no time limit, and at normal priority (5) rather than the
# below-normal 7 a task is given, so a game doesn't break up its sound.
#
# None of it needs an administrator, and an install never asks for one. An ordinary session
# may register tasks of its own which run as its user at the ordinary level; it may be refused
# one with a logon trigger, and then Nova is started at logon from the user's own Run key in
# the registry instead, with the same --logon.
if (-not $FromUpdate) {
    # The account as Windows knows it. Over ssh USERDOMAIN reads WORKGROUP, which names no
    # account, so it's taken from the process's own identity rather than the environment.
    $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
    $logonAction = New-ScheduledTaskAction -Execute $program -Argument ('"' + $launcher + '" --logon') -WorkingDirectory $app
    $startAction = New-ScheduledTaskAction -Execute $program -Argument ('"' + $launcher + '"') -WorkingDirectory $app
    # The one principal all three tasks are given: the user, at the ordinary level.
    $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
    $taskSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -Priority 5

    # The task "Nova update" runs the helper from the update folder, where voice_assistant/
    # update_install.py puts it for each update. It has no trigger, and the same settings and
    # principal as "Nova start": it is only ever started by the satellite, on his word, and
    # nothing the helper does needs more than the ordinary level (see update_pc.ps1). The
    # helper's files are put there too, so the task works the first time too.
    $updateFolder = Join-Path $data 'update'
    New-Item -ItemType Directory -Force -Path $updateFolder | Out-Null
    foreach ($name in @('update_pc.ps1', 'stop_nova.ps1')) {
        Copy-Item -LiteralPath (Join-Path $windows $name) -Destination (Join-Path $updateFolder $name) -Force
    }
    # The mark of an update whose helper never finished (see update_pc.ps1) goes too: what it
    # would have the launcher put back is from before this install.
    Remove-Item -LiteralPath (Join-Path $updateFolder 'began.json') -Force -ErrorAction SilentlyContinue
    $updateAction = New-ScheduledTaskAction -Execute 'powershell.exe' -WorkingDirectory $updateFolder `
        -Argument ('-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + (Join-Path $updateFolder 'update_pc.ps1') + '"')

    # The two tasks with no trigger come first, as an ordinary session may always register
    # those - unless tasks of these names are there already from an administrator's session,
    # which an earlier install's were. Windows then refuses, and its own words say nothing of
    # what to do, so the refusal is said with the one line which removes them. Whether there
    # were any is looked at first, as that is what tells the two refusals apart.
    #
    # An earlier install also registered "Nova update" with highest privileges. Registering it
    # again with -Force replaces it whole, which only an administrator's session can do, so this
    # is where such a task is put right. The level is read back rather than taken on trust, and
    # an install which leaves the task any higher fails. ('0' is Limited read as a number.)
    $ordinary = @('Limited', '0')
    $startBefore = Get-ScheduledTask -TaskName 'Nova start' -ErrorAction SilentlyContinue
    $before = Get-ScheduledTask -TaskName 'Nova update' -ErrorAction SilentlyContinue
    $wasHigher = $before -and ("$($before.Principal.RunLevel)" -notin $ordinary)
    Write-Host "Registering the tasks 'Nova start' and 'Nova update' for $user, running $program"
    try {
        Register-ScheduledTask -TaskName 'Nova start' -Action $startAction -Principal $principal `
            -Settings $taskSettings -Description "Nova's satellite, started by a deploy" -Force | Out-Null
        Register-ScheduledTask -TaskName 'Nova update' -Action $updateAction -Principal $principal `
            -Settings $taskSettings -Description "Installs the update Nova's brain sent" -Force | Out-Null
    }
    catch {
        $why = "$($_.Exception.Message)".Trim().TrimEnd('.')
        if ($before -or $startBefore) {
            throw "Windows didn't let this PowerShell replace Nova's tasks ($why). An earlier install registered them from an administrator's PowerShell, and only one can remove them. Run this line in an administrator's PowerShell, then run Nova's installer again: Unregister-ScheduledTask -TaskName 'Nova satellite', 'Nova start', 'Nova update' -Confirm:`$false"
        }
        throw "Windows didn't let this account register a scheduled task ($why), and Nova is started and updated through two of them. Nova can't be installed for this account until Windows allows it one."
    }
    $after = Get-ScheduledTask -TaskName 'Nova update' -ErrorAction SilentlyContinue
    if ("$($after.Principal.RunLevel)" -notin $ordinary) {
        throw "The task 'Nova update' is registered at the level '$($after.Principal.RunLevel)', not Limited, so any program on this PC could run as administrator through it. Remove it in an administrator's PowerShell, then install again: Unregister-ScheduledTask 'Nova update' -Confirm:`$false"
    }
    if ($wasHigher) {
        Write-Host "The task 'Nova update' ran with highest privileges, from an earlier install: it is replaced by one at the ordinary level"
    }

    # Starting at logon. The task is tried, and never trusted: Windows may refuse an ordinary
    # session a task with a logon trigger, so a refusal is kept rather than thrown, and the
    # task is read back - it is the logon start only if it is there with its trigger.
    # Otherwise the user's own Run key starts the launcher at logon, the same way. One or the
    # other, and which is said: the task's way takes away an entry an earlier install wrote,
    # and the entry's way a task which is there. (Were both ever there, the launcher lets
    # only one of itself run.) "Start with Windows" in the tray's menu works either way, as
    # it is the launcher's own look at --logon and the user's choice, not the task's.
    $runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    $logonCommand = '"' + $program + '" "' + $launcher + '" --logon'
    $refused = ''
    try {
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
        Register-ScheduledTask -TaskName 'Nova satellite' -Action $logonAction -Trigger $trigger -Principal $principal `
            -Settings $taskSettings -Description "Nova's satellite, started at logon" -Force | Out-Null
    }
    catch { $refused = "$($_.Exception.Message)".Trim().TrimEnd('.') }
    $logonTask = Get-ScheduledTask -TaskName 'Nova satellite' -ErrorAction SilentlyContinue
    if (-not $refused -and $logonTask -and @($logonTask.Triggers).Count -gt 0) {
        Remove-ItemProperty -LiteralPath $runKey -Name 'Nova satellite' -ErrorAction SilentlyContinue
        Write-Host "Nova starts when $user logs on, from the task 'Nova satellite'"
    }
    else {
        if (-not $refused) { $refused = 'the task was not there afterwards' }
        if ($logonTask) {
            try { Unregister-ScheduledTask -TaskName 'Nova satellite' -Confirm:$false } catch { }
        }
        if (-not (Test-Path -LiteralPath $runKey)) { New-Item -Path $runKey -Force | Out-Null }
        New-ItemProperty -LiteralPath $runKey -Name 'Nova satellite' -Value $logonCommand -PropertyType String -Force | Out-Null
        Write-Host "Windows didn't let a task start Nova at logon ($refused), so Nova starts when $user logs on from this account's own Run entry in the registry instead"
    }

    # An entry under Windows' Installed apps, in the user's own part of the registry, whose
    # Uninstall runs the uninstaller's copy in a window which stays open to be read (-Pause).
    # It names no release: an update never comes here, so a number written now would be wrong
    # after the first one, and the settings page is where the release is shown. Not being
    # listed is a warning, never a failed install: Nova is then removed by running
    # uninstall.ps1 by hand.
    $installedKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Nova.Satellite'
    $uninstallCommand = '"' + (Join-Path $env:WINDIR 'System32\WindowsPowerShell\v1.0\powershell.exe') + '" -NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $uninstallFolder 'uninstall.ps1') + '" -Pause'
    try {
        if (-not (Test-Path -LiteralPath $installedKey)) { New-Item -Path $installedKey -Force | Out-Null }
        New-ItemProperty -LiteralPath $installedKey -Name 'DisplayName' -Value 'Nova' -PropertyType String -Force | Out-Null
        New-ItemProperty -LiteralPath $installedKey -Name 'UninstallString' -Value $uninstallCommand -PropertyType String -Force | Out-Null
        New-ItemProperty -LiteralPath $installedKey -Name 'DisplayIcon' -Value $icon -PropertyType String -Force | Out-Null
        New-ItemProperty -LiteralPath $installedKey -Name 'InstallLocation' -Value $base -PropertyType String -Force | Out-Null
        New-ItemProperty -LiteralPath $installedKey -Name 'NoModify' -Value 1 -PropertyType DWord -Force | Out-Null
        New-ItemProperty -LiteralPath $installedKey -Name 'NoRepair' -Value 1 -PropertyType DWord -Force | Out-Null
        Write-Host "Nova is listed under Windows' Installed apps, where Uninstall removes it"
    }
    catch {
        Write-Warning "Couldn't list Nova under Windows' Installed apps, so it is removed by running $(Join-Path $uninstallFolder 'uninstall.ps1') instead: $($_.Exception.Message)"
    }
}
else {
    Write-Host 'An update registers no tasks: the three are left as the last install made them'
}

# A Start-menu shortcut "Nova", which Windows names the satellite's music after in its
# media controls (docs/decisions/0031): the satellite says it is Nova.Satellite, and
# Windows looks for the shortcut with that AppUserModelID. It runs the launcher as the
# tasks do, with --open, so that while Nova runs it opens Nova's settings page instead,
# and it has Nova's icon. Made again each time, and a shortcut which can't be made only
# leaves the music named after the program, so that is a warning, never a failed install.
try {
    $shortcut = Join-Path ([Environment]::GetFolderPath('Programs')) 'Nova.lnk'
    if (-not ('NovaInstall.AppUserModel' -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

namespace NovaInstall {
    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    public struct PropertyKey {
        public Guid FormatId;
        public uint PropertyId;
    }

    // A PROPVARIANT holding a string: its type, then a pointer to the text. 24 bytes on
    // 64-bit Windows, as the real one is.
    [StructLayout(LayoutKind.Explicit)]
    public struct PropVariant {
        [FieldOffset(0)] public ushort Type;
        [FieldOffset(8)] public IntPtr Pointer;
        [FieldOffset(16)] public IntPtr Spare;
    }

    [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IPropertyStore {
        [PreserveSig] int GetCount(out uint count);
        [PreserveSig] int GetAt(uint index, out PropertyKey key);
        [PreserveSig] int GetValue(ref PropertyKey key, out PropVariant value);
        [PreserveSig] int SetValue(ref PropertyKey key, ref PropVariant value);
        [PreserveSig] int Commit();
    }

    public static class AppUserModel {
        [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
        private static extern void SHGetPropertyStoreFromParsingName(string path, IntPtr bindContext, int flags,
            ref Guid interfaceId, [MarshalAs(UnmanagedType.Interface)] out IPropertyStore store);

        // Gives a shortcut file an AppUserModelID (PKEY_AppUserModel_ID).
        public static void SetId(string path, string id) {
            Guid interfaceId = typeof(IPropertyStore).GUID;
            IPropertyStore store;
            // GPS_READWRITE
            SHGetPropertyStoreFromParsingName(path, IntPtr.Zero, 2, ref interfaceId, out store);
            try {
                PropertyKey key = new PropertyKey();
                key.FormatId = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3");
                key.PropertyId = 5;
                PropVariant value = new PropVariant();
                value.Type = 31; // VT_LPWSTR
                value.Pointer = Marshal.StringToCoTaskMemUni(id);
                try {
                    Marshal.ThrowExceptionForHR(store.SetValue(ref key, ref value));
                    Marshal.ThrowExceptionForHR(store.Commit());
                }
                finally {
                    Marshal.FreeCoTaskMem(value.Pointer);
                }
            }
            finally {
                Marshal.ReleaseComObject(store);
            }
        }
    }
}
'@
    }
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut)
    $link.TargetPath = $program
    $link.Arguments = '"' + $launcher + '" --open'
    $link.WorkingDirectory = $app
    $link.Description = "Nova's satellite"
    if ($program -eq $novaExe) { $link.IconLocation = $novaExe + ',0' }
    else { $link.IconLocation = $icon + ',0' }
    $link.Save()
    [NovaInstall.AppUserModel]::SetId($shortcut, 'Nova.Satellite')
    Write-Host "Made the Start-menu shortcut $shortcut, so Windows' media controls say Nova"
}
catch {
    Write-Warning "Couldn't make the Start-menu shortcut, so Windows' media controls will say $(Split-Path -Leaf $program): $($_.Exception.Message)"
}

if (-not (Test-Path (Join-Path $config '.env'))) {
    Write-Host "No password for the brain yet: Nova's installer, scripts\windows\setup.ps1, asks for it"
}
Write-Host 'Installed'
