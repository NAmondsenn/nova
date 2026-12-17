# Stops Nova's satellite on this PC, for the two scripts which replace its code: deploy_pc.sh's
# (over ssh) and update_pc.ps1 (the helper the update task runs). Dot-source it, then call
# Stop-Nova:
#
#   . .\stop_nova.ps1
#
# Everything running is stopped, since the running satellite holds numpy's and the sound
# libraries' files open and pip can't replace them, nor can Nova.exe be replaced while it
# runs, and stopping the satellite alone isn't enough, as the launcher starts it again within
# seconds. So both tasks are stopped first (either may not be there yet), then the processes:
# Nova.exe processes run from the install's venv\Scripts, and, for an install from before
# Nova.exe, the venv's pythonw running app\launcher.pyw or app\satellite.py, found by its
# command line. Any other Python on the PC is left alone. Windows has no SIGTERM, so ending
# the satellite is a hard stop, which the launcher's next start forgives. The task "Nova
# update" is never stopped here: it is the helper's own.
#
# Before all that the running Nova is asked to end, over its press port, and given a few
# seconds to: a process ended by force leaves its icon in the tray, dead, until the pointer
# passes over it. The ask carries the key that run of Nova wrote in its running mark, in this
# account's own data folder, which no other account can read; Nova refuses it without. It ends
# Nova and its launcher as Quit does, but keeps a mute of the microphone, as a restart does.
# Only Nova's removal (uninstall.ps1) asks with -ForGood, which says Nova isn't coming back:
# Nova then ends as for the user's own Quit, turning back on a microphone it had muted.
#
# Plain ASCII, and nothing newer than Windows PowerShell 5.1.

$base = Join-Path $env:LOCALAPPDATA 'nova'
$app = Join-Path $base 'app'
$scripts = (Join-Path $app 'venv\Scripts') + '\'

# The processes which are Nova's: both the new Nova.exe and the old pythonw.
function Find-Running {
    Get-CimInstance Win32_Process -Filter "Name = 'Nova.exe'" | Where-Object {
        $_.ExecutablePath -and $_.ExecutablePath.StartsWith($scripts, [StringComparison]::OrdinalIgnoreCase) }
    Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe'" | Where-Object {
        $_.CommandLine -and ($_.CommandLine.IndexOf((Join-Path $app 'satellite.py'), [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
            $_.CommandLine.IndexOf((Join-Path $app 'scripts\windows\launcher.pyw'), [StringComparison]::OrdinalIgnoreCase) -ge 0) }
}

# Asks the running Nova to end, as above. True if it said yes; false, having done nothing else,
# for a Nova with no key in its mark (one from before this, or not on a PC), one not running,
# or one which didn't answer within five seconds. Never throws, and never shows the key.
function Request-NovaEnd([switch]$ForGood) {
    try {
        $mark = Get-Content -LiteralPath (Join-Path $base 'data\running') -Raw | ConvertFrom-Json
        $port = [int]$mark.press_port
        $key = [string]$mark.quit_key
        if (-not $key -or $port -lt 1 -or $port -gt 65535) { return $false }
        $request = [System.Net.HttpWebRequest]::Create("http://127.0.0.1:$port/quit")
        $request.Method = 'POST'
        # Straight to this computer, whatever the system's proxy settings say.
        $request.Proxy = $null
        $request.Timeout = 5000
        $request.ContentLength = 0
        $request.ServicePoint.Expect100Continue = $false
        $request.Headers.Add('X-Nova-Press', '1')
        $request.Headers.Add('X-Nova-Quit', $key)
        if ($ForGood) { $request.Headers.Add('X-Nova-For-Good', '1') }
        $request.GetResponse().Close()
        return $true
    }
    catch { return $false }
}

# Asks Nova to end and waits up to five seconds for it to, then stops both tasks and the
# processes, up to 20 tries half a second apart, and throws if Nova is still running, so an
# install never goes on over a running satellite.
function Stop-Nova {
    if (Request-NovaEnd) {
        for ($try = 0; $try -lt 10 -and @(Find-Running).Count -gt 0; $try++) { Start-Sleep -Milliseconds 500 }
    }
    foreach ($task in @('Nova satellite', 'Nova start')) {
        try { Stop-ScheduledTask -TaskName $task -ErrorAction Stop } catch { }
    }
    for ($try = 0; $try -lt 20 -and @(Find-Running).Count -gt 0; $try++) {
        foreach ($process in @(Find-Running)) {
            Write-Host "Ending process $($process.ProcessId)"
            Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
        }
        Start-Sleep -Milliseconds 500
    }
    if (@(Find-Running).Count -gt 0) { throw 'Nova is still running, so the install would fail partway' }
}
