#!/bin/bash
# Updates the brain's code when the brain asks, and says how it went. Run by
# nova-update.service (started by nova-update.path when the brain drops update/request in
# its own data folder), as the clone's owner, from the clone:
#
#   bash scripts/update_brain.sh
#
# It fast-forwards the clone to GitHub's main, runs update.sh --no-pull --no-restart (the
# packages, models and settings check, with the take-back when a step fails), and writes
# update/brain.json for the brain to read once it is back up: {state, from, to, error?,
# needs_you?: [{why, command}], at}. State is "checking", then "current", "needs_you",
# "failed" or "ready". It never restarts the brain - the brain restarts itself, by
# exiting, once it sees "ready" - and it leaves update/previous holding the commit it
# moved from, which nova-takeback.service moves the code back to if the new code won't
# start. The clone is never left moved without "ready" (and previous) or a take-back.

set -uo pipefail

data="${NOVA_DATA:-${HOME}/.local/share/nova}"
folder="${data}/update"
# First of all, before anything that can fail, so a failure can't leave the request for
# the path unit to start this again for ever - and a second request made while this runs
# starts the next run.
rm -f -- "${folder}/request"
# The unit runs this from the clone. Code which isn't a clone (a zip, a copied folder) is
# said below, once there is a way to say it.
project="$(git rev-parse --show-toplevel 2> /dev/null)" || project=""
python="${project:-.}/venv/bin/python"
[ -x "$python" ] || python="python3"

mkdir -p -m 700 "$folder"

from=""
if [ -n "$project" ]; then
    from=$(git -C "$project" rev-parse HEAD) || exit 1
fi
to=""

# Writes brain.json atomically (a temporary file moved into place), so the brain never
# reads it half written. The texts are arguments to python, never put in its code, so no
# quote in one can change what runs. Arguments: the state, then optionally an error, then
# any number of a why and a command for something he must do.
write_status() {
    "$python" -I -c '
import datetime, json, os, sys
folder, state, source, target, error = sys.argv[1:6]
result = {"state": state, "from": source, "to": target,
          "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
if error:
    result["error"] = error[:300]
rest = sys.argv[6:]
if rest:
    result["needs_you"] = [{"why": why[:200], "command": command[:300]}
                           for why, command in zip(rest[0::2], rest[1::2])]
path = os.path.join(folder, "brain.json")
with open(path + ".tmp", "w") as file:
    json.dump(result, file)
os.replace(path + ".tmp", path)
' "$folder" "$1" "$from" "$to" "${2:-}" "${@:3}"
}

# Writes update/previous the same way, holding only the commit.
write_previous() {
    "$python" -I -c '
import os, sys
path = os.path.join(sys.argv[1], "previous")
with open(path + ".tmp", "w") as file:
    file.write(sys.argv[2] + "\n")
os.replace(path + ".tmp", path)
' "$folder" "$from"
}

# Said after each why which has a command for him, until the page says where a command runs:
# every one of them is root's, on the brain. Root's without sudo, which a brain set up as root
# needn't have; anyone else puts sudo in front.
ON_THE_BRAIN="Run this on the brain, as root."

# A git command for him to paste, run in the clone as its owner (read from the clone, as
# setup.sh reads it): git refuses root in another user's clone, and would leave root's
# files in it if it didn't. Arguments: git's own.
git_command() {
    echo "runuser -u $(stat -c %U "$project") -- git -C ${project} $*"
}

# The step update.sh says failed: its last line, when that is marked "Failed at: ", else nothing.
marked_step() {
    local last
    last=$(printf '%s\n' "$1" | grep -v '^[[:space:]]*$' | tail -n 1)
    case "$last" in
        "Failed at: "*) echo "${last#Failed at: }" ;;
    esac
}

# Ends a run that changed nothing, because something is for him to put right. Arguments:
# why, then the command.
refuse() {
    local why="$1 ${ON_THE_BRAIN}"
    write_status needs_you "$why" "$why" "$2"
    exit 0
}

if [ -z "$project" ]; then
    write_status failed "Nova's code here isn't a git clone, so it can't update itself. Install it from a git clone, as the README says."
    exit 1
fi

write_status checking

if ! git -C "$project" fetch -q origin refs/heads/main; then
    write_status failed "Couldn't fetch the update from GitHub."
    exit 1
fi
to=$(git -C "$project" rev-parse FETCH_HEAD)

if [ "$to" = "$from" ]; then
    write_status current
    exit 0
fi

branch=$(git -C "$project" rev-parse --abbrev-ref HEAD)
if [ "$branch" != "main" ]; then
    refuse "The brain's code is on ${branch}, not main." "$(git_command checkout main)"
fi
if [ -n "$(git -C "$project" status --porcelain --untracked-files=no)" ]; then
    refuse "The brain's code has local changes, so it wasn't updated." "$(git_command status)"
fi
if ! git -C "$project" merge-base --is-ancestor "$from" "$to"; then
    refuse "The brain's code has gone its own way, so it wasn't updated." "$(git_command log --oneline -3)"
fi

# Puts the code back at where it was, if it has moved, and says so. Keeps local changes
# rather than throwing them away, so a refusal is his to look at. Arguments: what to
# say if it went back.
take_back() {
    # Ignored from here, so a second signal can't cut the reset short.
    trap '' HUP INT TERM
    if [ "$(git -C "$project" rev-parse HEAD)" != "$from" ] \
        && ! git -C "$project" reset -q --keep "$from"; then
        local why="The new code couldn't be taken back. ${ON_THE_BRAIN}"
        write_status needs_you "$why" "$why" "$(git_command reset --keep "$from")"
        exit 1
    fi
    rm -f -- "${folder}/previous"
    write_status failed "$1"
    exit 1
}

# From just before the code moves until "ready" is written, being stopped (the unit
# stopped, a shutdown) takes the code back rather than leaving it moved.
trap 'take_back "The update was stopped part way, so it was taken back."' HUP INT TERM
# Where to go back to is noted before the code moves, so a power cut or a kill from here on
# (which no trap sees) still leaves nova-takeback.service something to go back to if the new
# code won't start. It only ever moves back along the clone's history, so a note written
# early is safe; a kill before the move leaves it naming the commit the clone is on, which
# the brain clears at its next start (see after_start in voice_assistant/brain_update.py).
# take_back removes it.
write_previous || take_back "The update couldn't note where to go back to."
if ! git -C "$project" merge -q --ff-only FETCH_HEAD; then
    take_back "The update couldn't be applied to the brain's code."
fi

# From /dev/null, so a step that wants a password gets none rather than waiting for one.
# update.sh takes the code back by itself when a step fails.
output=$(NOVA_UPDATED_FROM="$from" bash "${project}/update.sh" --no-pull --no-restart 2>&1 < /dev/null)
status=$?
printf '%s\n' "$output"
if [ "$status" != 0 ]; then
    # update.sh says which step failed in a line it marks and prints last, and only that goes on
    # the page: the rest of what it printed stays in this updater's own log.
    what=$(marked_step "$output")
    take_back "The update failed${what:+ at ${what:0:250}}."
fi

# A commit which changes what only root can install still restarts into the new code, and
# says what to run: a unit template, or the system packages setup.sh installs.
needs_units=false
if [ -n "$(git -C "$project" diff --name-only "${from}..HEAD" -- nova-backend.service nova-update.service \
    nova-update.path nova-takeback.service)" ]; then
    needs_units=true
fi
packages() {
    git -C "$project" show "${1}:setup.sh" 2> /dev/null | awk '/^install_system_packages\(\) \{/,/^\}/'
}
needs_packages=false
if [ "$(packages "$from")" != "$(packages HEAD)" ]; then
    needs_packages=true
fi

# update.sh never installs system packages, so they are setup.sh's; the units are
# update.sh's. Ready is written before the trap goes, so a signal in between takes the
# code back rather than leaving it moved with no word said.
notes=()
if [ "$needs_packages" = true ]; then
    notes+=("The update needs system packages installed, which only root can do. ${ON_THE_BRAIN}" \
        "bash ${project}/setup.sh")
fi
if [ "$needs_units" = true ]; then
    notes+=("The update changes the system's own service files, which only root can install. ${ON_THE_BRAIN}" \
        "bash ${project}/update.sh --no-pull")
fi
write_status ready "" "${notes[@]}"
trap - HUP INT TERM
