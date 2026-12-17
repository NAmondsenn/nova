#!/bin/bash
# Installs the update its brain sent, on a satellite, and takes it back if it doesn't
# reconnect. Run detached by voice_assistant/update_install.py (systemd-run --user), so
# it carries on while the satellite is stopped and restarted underneath it:
#
#   bash update_satellite.sh <project> <version> <bundle> <folder>
#
# project is the clone Nova runs from, version the commit the brain's bundle should hold,
# bundle the git bundle file, folder the update folder (result.json, notes and confirmed
# are kept there; see voice_assistant/update_state.py). Nothing is written to result.json
# when it goes well - the new code writes that itself once it has reconnected.
#
# Every machine ends on the brain's commit: a clone behind is moved forward, one ahead is
# moved back, one that has gone its own way is left alone and says what to run.

set -uo pipefail

project="${1:?project}"
version="${2:?version}"
bundle="${3:?bundle}"
folder="${4:?folder}"
# How long the new code has to reconnect, in seconds awake in one stretch.
CONFIRM_WAIT="${NOVA_CONFIRM_WAIT:-180}"
# How long a wait of one second may take by the clock before the machine is taken to have
# slept through it, in seconds: the same ten seconds the satellite's link takes for a sleep.
SLEPT_AT_LEAST=10
# The satellite's unit, and its name before 1.0.0, which an install keeps as another name for
# it (see install_service in setup.sh) - and which is all a clone whose code was moved on by hand,
# without update.sh, has yet.
SERVICE_NAME="nova-satellite"
OLD_SERVICE_NAME="voice-assistant"

# The bundle is the brain's to send once, so it goes whatever happens.
trap 'rm -f -- "$bundle"' EXIT

# Writes result.json for the brain, and failed.json the same way voice_assistant/
# update_state.py keeps a failure, so the brain's next offer of this version is known to
# have failed rather than tried again for ever. The texts are arguments to python, never
# put in its code, so no quote in one can change what runs. Arguments: the error, then
# optionally a why and a command for something he must do. Each file is written to a
# temporary name and moved into place, so neither is ever seen half written.
write_failure() {
    python3 -I -c '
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

# Starts the satellite again, by its old name if systemd has no unit of the new one: only then
# (systemctl's 5), as a unit which fails to start would only fail again under its other name.
restart_satellite() {
    systemctl --user restart "$SERVICE_NAME" 2> /dev/null
    [ $? -ne 5 ] || systemctl --user restart "$OLD_SERVICE_NAME"
}

# Ends a run that changed nothing: says why, and restarts the satellite, which waited
# to be free before this began, so the old code reconnects and sends the result at once.
refuse() {
    write_failure "$@"
    restart_satellite
    exit 1
}

# Ends a run which moved the code and can't keep it. Moves the code back to where it
# was, if it is still on the new version, and starts it, as Nova may be stopped - a
# running satellite beats a stopped one, so it is started even if the code couldn't be
# moved back. The result is written before the restart, so it is there when the old code
# connects. Arguments: what to say if the code went back, what to say if there was
# nothing to go back to.
fail_back() {
    # Ignored from here, so a second signal can't cut the take-back short.
    trap '' HUP INT TERM
    local error="$2"
    if [ "$previous" != "$version" ]; then
        error="$1"
        if [ "$(git -C "$project" rev-parse HEAD)" = "$version" ] \
            && ! git -C "$project" reset -q --keep "$previous"; then
            write_failure "The new code couldn't be taken back." "The new code couldn't be taken back." \
                "cd ${project} && git reset --keep ${previous}"
            restart_satellite
            exit 1
        fi
    fi
    # With the first thing update.sh noted for him (see needs_you in setup.sh), which can be why
    # the new code didn't reconnect - a system package only setup installs, say.
    local why="" command=""
    IFS=$'\t' read -r why command 2> /dev/null < "${folder}/notes"
    if [ -n "$why" ]; then
        write_failure "$error" "$why" "$command"
    else
        write_failure "$error"
    fi
    restart_satellite
    exit 1
}

if [ -n "$(git -C "$project" status --porcelain --untracked-files=no)" ]; then
    why="The Pi's code has local changes, so it wasn't updated."
    refuse "$why" "$why" "cd ${project} && git status"
fi

if ! git -C "$project" fetch -q "$bundle" HEAD \
    || [ "$(git -C "$project" rev-parse FETCH_HEAD)" != "$version" ]; then
    refuse "The update's code isn't the commit it said."
fi

# A brain gone back to code from before the satellite's unit was nova-satellite isn't followed
# back: that code's update.sh would stop the satellite and then be refused by systemd as it
# installed the unit under its old name, which is now only another name for the new one (see
# install_service in setup.sh). The satellite stays on its own code, started again, until the
# brain is updated again. Only a satellite running this code checks, and only before anything
# moves, so an update forward, and a take-back to the code before, go on as ever.
if ! git -C "$project" cat-file -e "${version}:nova-satellite.service" 2> /dev/null; then
    refuse "The brain's code is from before the Pi's satellite was renamed, so the Pi stays on its own code until the brain is updated again."
fi

previous=$(git -C "$project" rev-parse HEAD)
# From the moment the code moves until the new code is confirmed, being stopped (the
# unit stopped, a shutdown) takes the code back rather than leaving it unconfirmed.
trap 'fail_back "The update was stopped part way, so it was taken back." "The update was stopped part way."' HUP INT TERM
if [ "$previous" != "$version" ]; then
    if git -C "$project" merge-base --is-ancestor "$previous" "$version"; then
        git -C "$project" merge -q --ff-only "$version" || refuse "The update couldn't be applied to the Pi's code."
    elif git -C "$project" merge-base --is-ancestor "$version" "$previous"; then
        # The Pi is ahead of the brain, and no machine is ever ahead of it.
        git -C "$project" reset -q --keep "$version" || refuse "The update couldn't be applied to the Pi's code."
    else
        why="The Pi's code has gone its own way, so it wasn't updated."
        refuse "$why" "$why" "cd ${project} && git log --oneline -3"
    fi
fi

# An old one - from an update before this, which holds this very version, say - would
# be taken for the new code's own say-so; old notes, for this update's.
rm -f -- "${folder}/confirmed" "${folder}/notes"
# From /dev/null, so a step that wants a password gets none rather than waiting for one
# nobody can type, and fails - which update.sh takes the code back from itself.
# NOVA_UPDATE_HOLD is where the satellite says it is busy, which update.sh waits on before
# stopping it.
output=$(NOVA_UPDATED_FROM="$previous" NOVA_UPDATE_NOTES="${folder}/notes" NOVA_UPDATE_HOLD="${folder}/hold" \
    bash "${project}/update.sh" --no-pull 2>&1 < /dev/null)
status=$?
# Kept in this job's own log, and only here: it can end with the satellite's own journal.
printf '%s\n' "$output"
if [ "$status" != 0 ]; then
    # update.sh says which step failed in a line it marks and prints last, and only that goes on
    # the page. It takes the code back by itself when a step fails; fail_back only moves it if
    # that didn't get as far.
    last=$(printf '%s\n' "$output" | grep -v '^[[:space:]]*$' | tail -n 1)
    case "$last" in
        "Failed at: "*)
            what="${last#Failed at: }"
            case "$what" in
                # Ended already, as the settings check's own sentence can be.
                *[.?!]) fail_back "The update failed at ${what:0:200} It was taken back." \
                    "The update failed at ${what:0:200}" ;;
                *) fail_back "The update failed at ${what:0:200}, and was taken back." "The update failed at ${what:0:200}." ;;
            esac ;;
        *) fail_back "The update failed and was taken back." "The update failed." ;;
    esac
fi

confirmed() { [ "$(cat "${folder}/confirmed" 2> /dev/null)" = "$version" ]; }
# The 3 minutes are counted in waits of a second, and start again whenever one took far longer
# by the clock, as the Mac's and the PC's do: there it means the computer slept, and wakes too
# short for the new code to reach the brain mustn't add up to a verdict. A Pi doesn't sleep, so
# here it is only a clock put forward, which costs the wait a few minutes more. A clock put back
# counts as a second.
waited=0
slept=no
while [ "$waited" -lt "$CONFIRM_WAIT" ]; do
    if confirmed; then
        trap - HUP INT TERM
        exit 0
    fi
    before=$(date +%s)
    sleep 1
    if [ $(( $(date +%s) - before )) -ge "$SLEPT_AT_LEAST" ]; then
        if [ "$slept" = no ]; then echo "The clock jumped during the wait, so the 3 minutes start again"; fi
        slept=yes
        waited=0
    else
        waited=$((waited + 1))
    fi
done
if confirmed; then
    trap - HUP INT TERM
    exit 0
fi

fail_back "The new code didn't reconnect to the brain within 3 minutes, so it was taken back." \
    "The new code didn't reconnect to the brain within 3 minutes."
