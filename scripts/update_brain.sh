#!/bin/bash
# Updates the brain's code when the brain asks, and says how it went. Run by
# nova-update.service (started by nova-update.path when the brain drops update/request in
# its own data folder), as the clone's owner, from the clone:
#
#   bash scripts/update_brain.sh
#
# It fast-forwards the clone to what this install follows - the newest release on GitHub's
# main, or main's head (scripts/update_target.sh has the rule, which update.sh shares for an
# update by hand) - runs update.sh --no-pull --no-restart (the packages, models and settings
# check, with the take-back when a step fails), and writes
# update/brain.json for the brain to read once it is back up: {state, from, to, error?,
# needs_you?: [{why, command}], at, follow?, newest?}. State is "checking", then "current",
# "needs_you", "failed" or "ready"; follow is "releases" for an install which follows them,
# with newest the newest release's number if there is one. It never restarts the brain - the brain restarts itself, by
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
# Said in brain.json once known: "releases" if this install follows them, and the newest
# release's number - see below.
following=""
newest=""

# Writes brain.json atomically (a temporary file moved into place), so the brain never
# reads it half written. The texts are arguments to python, never put in its code, so no
# quote in one can change what runs. Arguments: the state, then optionally an error, then
# any number of a why and a command for something he must do. What it follows and the newest
# release go through the environment, so the arguments stay as the brain's code before knew them.
write_status() {
    NOVA_FOLLOWING="$following" NOVA_NEWEST="$newest" "$python" -I -c '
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
for key, name in (("follow", "NOVA_FOLLOWING"), ("newest", "NOVA_NEWEST")):
    if os.environ.get(name):
        result[key] = os.environ[name]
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

# The rule for which code to move to, shared with update.sh. This copy is the clone's own, read
# whole before the code moves.
source "$(dirname "${BASH_SOURCE[0]}")/update_target.sh"
TARGET_GIT=(git -C "$project")
TARGET_PYTHON=("$python")

write_status checking

# Releases or every change, as this install's own settings say. Settings which can't be read
# stop the update here: taking either for granted could bring code nobody chose.
if ! follow=$(update_follow "${NOVA_CONFIG:-${HOME}/.config/nova}/config.yaml"); then
    write_status failed "$CANT_READ_FOLLOW"
    exit 1
fi

if [ "$follow" = "releases" ]; then
    following="releases"
    if ! clone_is_whole; then
        refuse "$(said_shallow "The brain's")" "$(git_command fetch --unshallow)"
    fi
    if ! fetch_releases || ! release_target "$from"; then
        write_status failed "Couldn't fetch the update from GitHub."
        exit 1
    fi
    newest="$TARGET_NUMBER"
    if [ "$TARGET_STATE" != "newer" ]; then
        # No release yet - which the brain says, from there being no newest - or the brain is on
        # the newest, or past it with work not yet released: there is nothing to move to.
        to="$from"
        write_status current
        exit 0
    fi
    to="$TARGET_COMMIT"
else
    # Every change: the head of main, by these lines as they were before releases.
    if ! git -C "$project" fetch -q origin refs/heads/main; then
        write_status failed "Couldn't fetch the update from GitHub."
        exit 1
    fi
    to=$(git -C "$project" rev-parse FETCH_HEAD)

    if [ "$to" = "$from" ]; then
        write_status current
        exit 0
    fi
fi

branch=$(git -C "$project" rev-parse --abbrev-ref HEAD)
# A clone made at a release's tag is on no branch, which is how a release is installed, and
# so is a commit checked out by hand. Either is moved along as it is, whatever is followed:
# the test below this only lets code through which leads to where the update goes, and the
# move is the whole update, with where it came from noted. It is never refused with a command
# to paste, as "checkout main" on a clone with no main of its own makes one at origin's newest
# commit: the code moved by hand, with nothing installed for it and nowhere to go back to.
# On a branch with a name, somebody is trying something, whatever is followed.
if [ "$branch" != "main" ] && git -C "$project" symbolic-ref -q HEAD > /dev/null; then
    if git -C "$project" show-ref --verify -q refs/heads/main; then
        refuse "The brain's code is on ${branch}, not main." "$(git_command checkout main)"
    fi
    # With no main to go to, for the same reason: this names the commit it is on as main, and
    # moves nothing, for the next press to update as any other.
    refuse "The brain's code is on ${branch}, not main." "$(git_command checkout -b main)"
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
    rm -f -- "${folder}/previous" "${folder}/notes"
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
if ! git -C "$project" merge -q --ff-only "$to"; then
    take_back "The update couldn't be applied to the brain's code."
fi

# From /dev/null, so a step that wants a password gets none rather than waiting for one.
# update.sh takes the code back by itself when a step fails, and notes in the notes file what
# only root can do (see needs_you in setup.sh), as "why TAB command" a line.
rm -f -- "${folder}/notes"
output=$(NOVA_UPDATED_FROM="$from" NOVA_UPDATE_NOTES="${folder}/notes" \
    bash "${project}/update.sh" --no-pull --no-restart 2>&1 < /dev/null)
status=$?
printf '%s\n' "$output"
if [ "$status" != 0 ]; then
    # update.sh says which step failed in a line it marks and prints last, and only that goes on
    # the page: the rest of what it printed stays in this updater's own log.
    what=$(marked_step "$output")
    case "$what" in
        "") take_back "The update failed." ;;
        # Ended already, as the settings check's own sentence can be.
        *[.?!]) take_back "The update failed at ${what:0:250}" ;;
        *) take_back "The update failed at ${what:0:250}." ;;
    esac
fi

# A commit which changes what only root can install still restarts into the new code, and
# says what to run: the system packages setup.sh installs, or the units it installs, which
# update.sh noted - judged by the new code's copy of it, not by this copy of the code before.
# Ready is written before the trap goes, so a signal in between takes the code back rather
# than leaving it moved with no word said.
notes=()
while IFS=$'\t' read -r why command; do
    [ -z "$why" ] || notes+=("$why" "$command")
done < <(cat -- "${folder}/notes" 2> /dev/null)
rm -f -- "${folder}/notes"
write_status ready "" "${notes[@]}"
trap - HUP INT TERM
