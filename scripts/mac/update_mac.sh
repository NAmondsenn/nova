#!/bin/bash
# Installs the update its brain sent, on this Mac, and takes it back if the new code doesn't
# reconnect. Run by the update LaunchAgent, <id>.update for the id this Mac's Nova goes by
# (which voice_assistant/update_install.py starts), with no arguments, from the update folder,
# ~/Library/Application Support/Nova/data/update, where it sits beside:
#
#   job.json      {version, previous, source}: the commit to install, the one running now,
#                 and the folder holding the new code (the folder's own `new`)
#   stop_nova.sh  the stop and the checked start shared with deploy_mac.sh
#
# It is an agent of its own, with no relation to the ones which run Nova, because it stops
# Nova and a child of Nova's would be stopped with it; launchd runs it from /, so it finds the
# folder from its own path. It waits while the satellite says it is busy (the file `hold`),
# stops Nova, snapshots what it is about to replace (previous/app, Nova.app whole, the two
# marks which say how the venv and Nova.app were built, and the whole venv only if the
# packages are about to change), runs the new code's install.sh --from-update, notes the
# commit, starts the deploy's LaunchAgent (<id>.start) and waits up to 3 minutes, awake, for the file
# `confirmed` to hold the version: the new code writes it itself once it has reconnected to the brain
# (voice_assistant/update_state.py). Nothing is written to result.json when it goes well, as
# the new code writes that too. When install.sh rebuilt Nova.app ad hoc, a line in `notes`
# tells him the Mac needs its permissions again, and how to give Accessibility again.
#
# Whatever goes wrong, Nova is left running, though never started over one still running: a
# failure restores the snapshot, writes the failed result (result.json for the brain,
# failed.json so the same commit isn't offered again for ever), and starts the old code. If
# even the restore fails, whatever is there is started, with a result which says to run Nova's
# installer again.
# Being stopped part way (HUP, INT, TERM) takes it back the same way; a log-out or shutdown
# part way may not leave it time to. Every result is written to a temporary name moved into
# place, so nothing is read half written.
#
# NOVA_CONFIRM_WAIT, NOVA_HOLD_MOST, NOVA_MAC_BASE and NOVA_MAC_APP_BUNDLE are for tests only.
# Plain ASCII, and nothing newer than the bash 3.2 macOS ships.

set -uo pipefail

# How long the new code has to reconnect, in seconds the Mac is awake in one stretch.
CONFIRM_WAIT="${NOVA_CONFIRM_WAIT:-180}"
# How long a wait of one second may take by the clock before the Mac is taken to have slept
# through it, in seconds: the same ten seconds the satellite's link takes for a sleep.
SLEPT_AT_LEAST=10
# How long to wait while the satellite says it is busy, in seconds, before stopping it anyway.
HOLD_MOST="${NOVA_HOLD_MOST:-600}"

folder=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
base="${NOVA_MAC_BASE:-$HOME/Library/Application Support/Nova}"
app="$base/app"
venv="$app/venv"
bundle="${NOVA_MAC_APP_BUNDLE:-$HOME/Applications/Nova.app}"
snapshot="$folder/previous"
confirmed_file="$folder/confirmed"
# Kept by the satellite while it is busy - a reply, a ringing alarm - so it isn't stopped part way through.
hold_file="$folder/hold"

# The marks in the venv which say how the packages and Nova.app were built.
marks="requirements-mac.sha256 nova-app.sha256"
# What he has to do after a rebuild signed ad hoc. The Accessibility entry from before stays
# switched on in System Settings while macOS no longer honours it, and switching it off and on
# doesn't mend it: removing it and adding Nova again does (decision 0043 met this on the real
# Mac), which the command beside the note does for him. Under 200 characters, the most the
# page is given of a why.
adhoc_note="Nova.app was rebuilt, so the Mac needs its permissions again. Open Nova there and allow the microphone. Under Accessibility, remove Nova with the minus button and add it with +, or run this there."
# What mends a Mac whose update couldn't be signed or taken back: Nova's installer, run again
# on that Mac, with the command for it, as voice_assistant/update_install.py has them.
installer="bash scripts/mac/setup.sh"
run_again="Run Nova's installer again on that Mac, from the folder Nova's code is in."
# The line install.sh says when it couldn't sign with the certificate in an update, the one
# time it means its exit 3: any other command under its set -e could end it with 3 as well.
signing_stop="Nova.app couldn't be signed with Nova's certificate, so the Nova.app before is left in place and the install stops here (exit 3)"

version=""
previous=""
source=""
was_running=no
touched=no
noted=no

# The unpacked code and its job are only wanted for this run, whatever happens, as are the
# install's output and the notes as they were before it. Never the source job.json names:
# only the folder's own.
trap 'rm -rf -- "$folder/new" "$folder/job.json" "$folder/install.out" "$folder/notes.before"' EXIT

# The venv's Python, or python.org's, which made it, if the venv has none.
pick_python() {
    if [ -x "$venv/bin/python3" ]; then
        printf '%s' "$venv/bin/python3"
    else
        printf '%s' /Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13
    fi
}

# job.json's version, previous and source, each ended by a NUL, so no character in one can
# run into the next. The file's path is an argument, never put in Python's code.
read_job() {
    "$(pick_python)" -I -c '
import json, sys
with open(sys.argv[1], encoding="utf-8") as file:
    job = json.load(file)
for key in ("version", "previous", "source"):
    sys.stdout.write(str(job.get(key) or "") + "\0")
' "$folder/job.json"
}

# Writes result.json for the brain, and failed.json the same way voice_assistant/
# update_state.py keeps a failure, so the brain's next offer of this version is known to
# have failed rather than tried again for ever. The texts are arguments to python, never
# put in its code, so no quote in one can change what runs. Arguments: the error, then
# optionally a why and a command for something he must do. Each file is written to a
# temporary name and moved into place, so neither is ever seen half written.
write_failure() {
    "$(pick_python)" -I -c '
import json, os, sys
version, folder, error = sys.argv[1:4]
result = {"version": version, "ok": False, "error": error[:300]}
if len(sys.argv) > 5:
    result["needs_you"] = [{"why": sys.argv[4][:200], "command": sys.argv[5][:200]}]
for name in ("failed.json", "result.json"):
    tmp = os.path.join(folder, name + ".tmp")
    with open(tmp, "w") as file:
        json.dump(result, file)
    os.replace(tmp, os.path.join(folder, name))
' "$version" "$folder" "$@"
}

# The SHA-256 of a file, as hex, as install.sh makes its marks.
hash_of() {
    shasum -a 256 "$1" | cut -d ' ' -f 1
}

save_snapshot() {
    local mark wanted
    echo "Keeping the code before"
    rm -rf "$snapshot" && mkdir -p "$snapshot/marks" || return 1
    # The venv is left out by its name, as install.sh does, so neither copy touches it.
    rsync -a --delete --exclude venv "$app/" "$snapshot/app/" || return 1
    # ditto keeps the bundle as it is, signature and all, so macOS knows it again when it is
    # put back.
    if [ -d "$bundle" ]; then ditto "$bundle" "$snapshot/Nova.app" || return 1; fi
    for mark in $marks; do
        if [ -f "$venv/$mark" ]; then cp "$venv/$mark" "$snapshot/marks/$mark" || return 1; fi
    done
    # The packages are about to change if the new list isn't the one the venv was built from,
    # and then the whole venv is kept, as pip can leave it in a state nothing else mends.
    wanted=$(hash_of "$source/requirements-mac.txt")
    if [ "$wanted" != "$(cat "$venv/requirements-mac.sha256" 2> /dev/null)" ]; then
        echo "The packages are about to change, so the whole venv is kept"
        rsync -a --delete "$venv/" "$snapshot/venv/" || return 1
    fi
}

restore_snapshot() {
    local mark
    # By contents, not size and time, as a file the new code changed could have both the same;
    # the venv too.
    rsync -a --checksum --delete --exclude venv "$snapshot/app/" "$app/" || return 1
    if [ -d "$snapshot/Nova.app" ]; then
        rm -rf "$bundle" && ditto "$snapshot/Nova.app" "$bundle" || return 1
    fi
    if [ -d "$snapshot/venv" ]; then rsync -a --checksum --delete "$snapshot/venv/" "$venv/" || return 1; fi
    # A mark there wasn't before goes, so the next install builds what it marks again.
    for mark in $marks; do
        if [ -f "$snapshot/marks/$mark" ]; then
            cp "$snapshot/marks/$mark" "$venv/$mark" || return 1
        else
            rm -f "$venv/$mark" || return 1
        fi
    done
}

# Starts Nova through the deploy's LaunchAgent, or opens Nova.app if launchd won't or keeps
# failing to spawn it, as deploy_mac.sh does (start_nova_checked, in stop_nova.sh). If Nova
# never runs, the confirm wait still decides the update.
start_nova() {
    echo "Starting Nova"
    start_nova_checked "$bundle" || true
}

# Puts notes back as it was before this run added the ad hoc note, once the Nova.app it was
# about is gone again: the copy kept then, or no notes if there were none.
drop_note() {
    if [ -f "$folder/notes.before" ]; then
        mv -f "$folder/notes.before" "$folder/notes"
    else
        rm -f "$folder/notes"
    fi
}

# Ends a run that failed before anything was stopped: says why in the log and the result.
refuse() {
    echo "$1"
    write_failure "$1" || echo "Couldn't write the result"
    exit 1
}

# Ends a run that failed. If the code was touched, stops Nova and restores the snapshot;
# then writes the result, before the old code starts, so the result is there when it
# reconnects; then starts Nova if it was touched or was stopped, but never over one still
# running. Arguments: the error, then optionally a why and a command for him.
fail() {
    # Ignored from here, so a second signal can't cut the take-back short.
    trap '' HUP INT TERM
    echo "$1"
    if [ "$touched" = yes ]; then
        if stop_nova && restore_snapshot \
            && { [ -z "$previous" ] || printf '%s\n' "$previous" > "$app/COMMIT"; }; then
            if [ "$noted" = yes ]; then drop_note; fi
        else
            echo "Couldn't take the new code back"
            set -- "The new code couldn't be taken back." "The new code couldn't be taken back. $run_again" "$installer"
        fi
    fi
    write_failure "$@" || echo "Couldn't write the result"
    if { [ "$touched" = yes ] || [ "$was_running" = yes ]; } && ! nova_running; then start_nova; fi
    exit 1
}

# launchd appends every run to one log, so each begins with when it ran.
echo "== $(date '+%Y-%m-%d %H:%M:%S %z') An update begins"
if [ ! -x "$(pick_python)" ]; then
    # Nothing can read the job or write a result, so the log is all there is.
    echo "There's no Python at $(pick_python) to read job.json with, so nothing was installed"
    exit 1
fi
if [ -f "$folder/job.json" ]; then
    { IFS= read -r -d '' version; IFS= read -r -d '' previous; IFS= read -r -d '' source; } < <(read_job)
fi
if [ -z "$version" ] || [ -z "$source" ]; then
    refuse "The install failed: job.json has no version or source"
fi
# nova_running and stop_nova.
if ! . "$folder/stop_nova.sh"; then
    refuse "The install failed: there's no stop_nova.sh beside update_mac.sh"
fi
if nova_running; then was_running=yes; fi
trap 'fail "The update was stopped part way."' HUP INT TERM

waited=0
held=no
if [ -e "$hold_file" ]; then echo "Waiting while Nova is busy"; held=yes; fi
while [ -e "$hold_file" ] && [ "$waited" -lt "$HOLD_MOST" ]; do sleep 2; waited=$((waited + 2)); done
if [ -e "$hold_file" ]; then echo "Nova was still busy after $HOLD_MOST seconds, so it is stopped anyway"; fi
# For the log, as he reads it after a busy Mac's update.
if [ "$held" = yes ]; then echo "Held $waited seconds"; fi

stop_nova || fail "The install failed: Nova didn't stop"
save_snapshot || fail "The install failed: the code before couldn't be kept"

# From here the code on the Mac is being replaced, so a failure, or being stopped, restores it.
touched=yes
trap 'fail "The update was stopped part way, so it was taken back."' HUP INT TERM
echo "Installing $version"
# From /dev/null, so a step that wants an answer gets none rather than waiting for one
# nobody can type. Its output goes to the log as it comes, and to install.out, to be read
# once it ends.
bash "$source/scripts/mac/install.sh" --source "$source" --from-update < /dev/null 2>&1 | tee "$folder/install.out"
status=${PIPESTATUS[0]}
output=$(cat "$folder/install.out" 2> /dev/null)
if [ "$status" = 3 ] && printf '%s\n' "$output" | grep -x -F "$signing_stop" > /dev/null; then
    why="Nova couldn't sign itself on the Mac, so the update was taken back."
    fail "$why" "$why $run_again" "$installer"
elif [ "$status" != 0 ]; then
    last=$(printf '%s\n' "$output" | grep -v '^[[:space:]]*$' | tail -n 1)
    fail "The install failed: ${last:0:200}"
fi
# Signed ad hoc, the new Nova.app is a stranger to macOS, which asks for its permissions again.
if printf '%s\n' "$output" | grep -x -F "Nova.app rebuilt, signed: adhoc" > /dev/null; then
    # A copy of notes as it was, for a take-back to put back.
    rm -f "$folder/notes.before"
    if [ -f "$folder/notes" ]; then cp "$folder/notes" "$folder/notes.before"; fi
    # The command names the id the Nova.app here goes by, read from it: this helper is the
    # running code's copy, and the id is the Mac's own, whatever any code would give a new one.
    adhoc_command=""
    if adhoc_id=$(id_of_app "$bundle"); then adhoc_command="tccutil reset Accessibility $adhoc_id"; fi
    printf '%s\t%s\n' "$adhoc_note" "$adhoc_command" >> "$folder/notes" && noted=yes
fi
printf '%s\n' "$version" > "$app/COMMIT" || fail "The install failed: COMMIT couldn't be written"
# An old one would be taken for the new code's own say-so.
rm -f -- "$confirmed_file"
start_nova

confirmed() { [ "$(cat "$confirmed_file" 2> /dev/null)" = "$version" ]; }
# The 3 minutes are counted in waits of a second, and start again whenever one took far longer
# by the clock: the Mac slept through it. A Mac which sleeps just after the hand-over (a shut
# lid, its own idle sleep) wakes by itself now and then for a second or two, too briefly for
# the new code to start and reach the brain, and those wakes mustn't add up to a verdict. So the
# update waits, unjudged, until the Mac is next properly awake. A clock put back counts as a
# second.
waited=0
slept=no
while ! confirmed && [ "$waited" -lt "$CONFIRM_WAIT" ]; do
    before=$(date +%s)
    sleep 1
    if [ $(( $(date +%s) - before )) -ge "$SLEPT_AT_LEAST" ]; then
        if [ "$slept" = no ]; then echo "The Mac slept, so the 3 minutes start again each time it wakes"; fi
        slept=yes
        waited=0
    else
        waited=$((waited + 1))
    fi
done
if confirmed; then
    trap - HUP INT TERM
    echo "The new code reconnected"
    exit 0
fi
fail "The new code didn't reconnect to the brain within 3 minutes, so it was taken back."
