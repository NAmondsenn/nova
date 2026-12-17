# Removes Nova's satellite from this Windows PC, for the user running it. Run by Uninstall
# beside Nova under Windows' Installed apps, or by hand, from the folder Nova's code is in:
#
#   powershell -ExecutionPolicy Bypass -File scripts\windows\uninstall.ps1
#
# It removes what install.ps1 put on the PC, each thing by its own name and nothing found by
# looking: Nova is asked to quit (and ended if it doesn't), the three tasks "Nova satellite",
# "Nova start" and "Nova update", the entry which starts Nova at logon under the user's own Run
# key, the Start-menu shortcut, the entry under Installed apps, and %LOCALAPPDATA%\nova with
# the code, its Python environment and what Nova kept there. It asks before the settings, the
# password for the brain and the logs go, and leaves them if the answer isn't yes. Python is
# left: Nova didn't install it. An install which stopped half way is removed the same way:
# what is there goes, and what isn't is said.
#
# Nova is asked to end for good, which is the user's own Quit: if Nova had muted the
# microphone it turns it back on as it goes (see stop_nova.ps1, which sits beside this file
# wherever it is run from). Where it couldn't, that is said, as nothing else will.
#
# It needs no administrator rights and never asks for them. A task which an administrator's
# session registered can't be removed from an ordinary one: it is named at the end, with the
# one line which removes it there.
#
# Plain ASCII, and nothing newer than Windows PowerShell 5.1.

param(
    # Set by the entry under Installed apps, which opens a window of its own for this: the
    # window is then kept open at the end until Enter is pressed, so what was said can be read.
    [switch]$Pause
)

$ErrorActionPreference = 'Stop'

# What install.ps1 makes, by the names it makes them under (a test holds the two together).
$base = Join-Path $env:LOCALAPPDATA 'nova'
$app = Join-Path $base 'app'
$config = Join-Path $base 'config'
$data = Join-Path $base 'data'
$uninstallFolder = Join-Path $base 'uninstall'
$tasks = @('Nova satellite', 'Nova start', 'Nova update')
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$installedKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Nova.Satellite'
$shortcut = Join-Path ([Environment]::GetFolderPath('Programs')) 'Nova.lnk'
# What an install or a deploy which was cut short leaves in the user's Temp folder.
$temp = Join-Path $env:LOCALAPPDATA 'Temp'
$leftovers = @('nova-speexdsp', 'nova-exe-build', 'nova-deploy', 'nova-deploy.zip')

# Ends the script, first waiting for Enter where the window would otherwise close at once.
function Finish([int]$Code) {
    if ($Pause) { Read-Host 'Press Enter to close this window' | Out-Null }
    exit $Code
}

# Removes a file or a folder with all that is in it, trying a few times, as Windows can still
# be letting go of a file it has just closed. True if it is gone at the end.
function Remove-Whole([string]$Path) {
    for ($try = 0; $try -lt 3 -and (Test-Path -LiteralPath $Path); $try++) {
        try { Remove-Item -LiteralPath $Path -Recurse -Force }
        catch { Start-Sleep -Milliseconds 500 }
    }
    return (-not (Test-Path -LiteralPath $Path))
}

try {
    # Never from inside a folder which is about to go: Windows won't remove the folder a
    # program is standing in.
    Set-Location -LiteralPath $env:USERPROFILE
    [Environment]::CurrentDirectory = $env:USERPROFILE

    $registered = @(Get-ScheduledTask -TaskName $tasks -ErrorAction SilentlyContinue)
    if (-not ((Test-Path -LiteralPath $base) -or (Test-Path -LiteralPath $shortcut) -or
            (Test-Path -LiteralPath $installedKey) -or ($registered.Count -gt 0))) {
        Write-Host "Nova isn't installed for this Windows account, so there is nothing to remove."
        Finish 0
    }

    Write-Host "This removes Nova from this Windows account: its code and Python environment in $base, its tasks, its start at logon, its Start-menu shortcut and its entry under Installed apps."
    $answer = Read-Host 'Remove Nova from this PC? Type y and press Enter to go on, or just Enter to leave it'
    if ($answer -notmatch '^\s*y(es)?\s*$') {
        Write-Host 'Nothing was removed.'
        Finish 0
    }
    Write-Host "Nova's settings and this PC's password for the brain are in $config, and its logs in $(Join-Path $data 'logs'). Kept, they are used again if Nova is installed again."
    $answer = Read-Host 'Remove the settings, the password and the logs too? Type y and press Enter to remove them, or just Enter to keep them'
    $everything = $answer -match '^\s*y(es)?\s*$'

    # The name the brain knows this PC by, for the last line, read before the settings go.
    $name = ''
    try {
        foreach ($line in [System.IO.File]::ReadAllLines((Join-Path $config 'config.yaml'))) {
            if ($line -cmatch '^\s+satellite:\s*"?([a-z0-9-]+)"?\s*$') { $name = $Matches[1]; break }
        }
    }
    catch { }

    # Nova is asked to end for good, and given longer than an update gives it, as a Quit
    # turns the microphone back on and plays its sound before it goes. Then the stop every
    # install uses, which ends by force whatever is left and stops if even that fails.
    $stop = Join-Path $PSScriptRoot 'stop_nova.ps1'
    if (-not (Test-Path -LiteralPath $stop)) {
        Write-Host "stop_nova.ps1 isn't beside this script, in $PSScriptRoot, so Nova can't be ended safely. Run uninstall.ps1 from the folder Nova's code is in. Nothing was removed."
        Finish 1
    }
    . $stop
    if (@(Find-Running).Count -gt 0) {
        Write-Host 'Asking Nova to quit'
        if (Request-NovaEnd -ForGood) {
            for ($try = 0; $try -lt 30 -and @(Find-Running).Count -gt 0; $try++) { Start-Sleep -Milliseconds 500 }
        }
    }
    try { Stop-Nova }
    catch {
        Write-Host "Nova is still running and couldn't be ended. Quit it from its icon in the system tray, then run this again. Nothing was removed."
        Finish 1
    }
    # Nova keeps this file for as long as a microphone it muted is still to be turned back on.
    $micLeftMuted = Test-Path -LiteralPath (Join-Path $data 'mic_muted_until.json')

    # What couldn't be removed, said together at the end.
    $refusedTasks = @()
    $left = @()

    foreach ($task in $tasks) {
        if (-not (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue)) {
            Write-Host "The task '$task' wasn't there"
            continue
        }
        try {
            Unregister-ScheduledTask -TaskName $task -Confirm:$false
            Write-Host "Removed the task '$task'"
        }
        catch { $refusedTasks += $task }
    }

    # The entry which starts Nova at logon where Windows allowed no task for it. Only if it
    # runs something of this install: another program may have an entry of the same name.
    $entry = $null
    try { $entry = Get-ItemProperty -LiteralPath $runKey -Name 'Nova satellite' } catch { }
    if (-not $entry) { Write-Host "Nova's entry under this account's Run key wasn't there" }
    elseif ("$($entry.'Nova satellite')".IndexOf($base + '\', [StringComparison]::OrdinalIgnoreCase) -ge 0) {
        Remove-ItemProperty -LiteralPath $runKey -Name 'Nova satellite'
        Write-Host "Removed Nova's entry under this account's Run key"
    }
    else { Write-Host "The entry 'Nova satellite' under this account's Run key doesn't start this install of Nova, so it is left" }

    # The shortcut, on the same condition.
    if (-not (Test-Path -LiteralPath $shortcut)) { Write-Host "The Start-menu shortcut wasn't there" }
    else {
        $target = ''
        try { $target = (New-Object -ComObject WScript.Shell).CreateShortcut($shortcut).TargetPath } catch { }
        if ("$target".StartsWith($base + '\', [StringComparison]::OrdinalIgnoreCase)) {
            if (Remove-Whole $shortcut) { Write-Host 'Removed the Start-menu shortcut' } else { $left += $shortcut }
        }
        else { Write-Host "The Start-menu shortcut $shortcut doesn't open this install of Nova, so it is left" }
    }

    if (-not (Test-Path -LiteralPath $installedKey)) { Write-Host "Nova's entry under Installed apps wasn't there" }
    elseif (Remove-Whole $installedKey) { Write-Host "Removed Nova's entry under Installed apps" }
    else { $left += "Nova's entry under Installed apps" }

    # The folders. With the settings kept, the config folder and the logs stay and all else
    # goes; the uninstaller's own copy goes either way, as an install puts it back.
    $going = @($app, $uninstallFolder)
    if ($everything) { $going += @($config, $data) }
    elseif (Test-Path -LiteralPath $data) {
        $going += @(Get-ChildItem -LiteralPath $data -Force | Where-Object { $_.Name -ne 'logs' } | ForEach-Object { $_.FullName })
    }
    foreach ($leftover in $leftovers) { $going += (Join-Path $temp $leftover) }
    foreach ($path in $going) {
        if (-not (Test-Path -LiteralPath $path)) { continue }
        if (Remove-Whole $path) { Write-Host "Removed $path" } else { $left += $path }
    }
    if (-not (Test-Path -LiteralPath $app)) { Write-Host "Nova's code and its Python environment are gone from $base" }
    # The folder itself, once nothing is left in it.
    if ((Test-Path -LiteralPath $base) -and @(Get-ChildItem -LiteralPath $base -Force).Count -eq 0) {
        Remove-Whole $base | Out-Null
    }
    if (-not $everything -and (Test-Path -LiteralPath $base)) {
        Write-Host "Kept, as you chose: the settings and the password in $config, and the logs"
    }

    Write-Host ''
    Write-Host "Python is left as it is: Nova didn't install it, and other programs may use it."
    if ($micLeftMuted) {
        Write-Host "Nova had muted this PC's microphone and couldn't turn it back on as it went. Turn it back on yourself: in Windows' Settings, under System, then Sound, choose the microphone and unmute it."
    }
    if ($left.Count -gt 0) {
        Write-Host "These couldn't be removed, most likely because another program has one of their files open. Close it, then delete them by hand or run this again: $($left -join ', ')"
    }
    if ($refusedTasks.Count -gt 0) {
        $named = ($refusedTasks | ForEach-Object { "'" + $_ + "'" }) -join ', '
        Write-Host "Windows didn't let this PowerShell remove Nova's tasks, which an administrator's PowerShell registered, and none should be left behind. Run this line in an administrator's PowerShell: Unregister-ScheduledTask -TaskName $named -Confirm:`$false"
    }
    $beside = "this PC's name"
    if ($name) { $beside = $name }
    if ($left.Count -eq 0 -and $refusedTasks.Count -eq 0) { Write-Host 'Nova is removed from this PC.' }
    else { Write-Host 'Nova is removed from this PC, but for what is named above.' }
    Write-Host "The brain still lets this PC in: press Remove beside $beside on the settings page, under Satellites."
    if ($left.Count -gt 0 -or $refusedTasks.Count -gt 0) { Finish 1 }
    Finish 0
}
catch {
    Write-Host "Nova's removal stopped part way: $($_.Exception.Message) Run it again to remove what is left."
    Finish 1
}
