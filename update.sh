#!/bin/bash
# Updates Nova to the latest code - the newest release, or, for an install which follows
# every change (updates.follow in its settings), the latest on the branch it's on - and
# restarts it, from inside the clone: on a satellite, as the user it runs as, and on the
# brain, as root, which does all but the system's own steps as the brain's user (see
# run_steps in setup.sh):
#
#   bash update.sh              fetches the latest code first
#   bash update.sh --no-pull    uses the code as it is, e.g. after switching branch
#   bash update.sh --no-restart goes through every step and the settings check, but leaves
#                               Nova running as it is, for it to restart into the new
#                               code itself (the brain's updater, scripts/update_brain.sh)
#
# Only the code, its Python packages, any new models and the service file change.
# This install's settings, keys and saved data, in ~/.config/nova and
# ~/.local/share/nova, are never touched. To go back, check out the version before
# and run this again.
#
# It looks after whichever role setup.sh installed - the satellite or the brain - which
# it reads from ~/.config/nova/role (see decide_role in setup.sh).

source "$(dirname "${BASH_SOURCE[0]}")/setup.sh"

PULL=true
NO_RESTART=false
for argument in "$@"; do
    case "$argument" in
        --no-pull) PULL=false ;;
        --no-restart) NO_RESTART=true ;;
        *) echo "Unknown option: ${argument} (see the top of update.sh)" >&2; exit 1 ;;
    esac
done

# Nova goes on running the code it started with until it restarts, so code just pulled
# that doesn't get through the steps after the pull and the settings check - a package
# install failing, or the phone's session dropping mid-step - is taken back out, and a
# reboot starts what's running now.
# BEGIN take back
# The step the update is at, for the line which says where it failed.
stage="the start"

# Says which step failed, in one plain line marked for whoever ran this: scripts/update_brain.sh
# and scripts/update_satellite.sh put what follows "Failed at: " on the settings page, and
# nothing else this printed, which can end with a warning or the satellite's own log. Said
# last of all, so the callers from before, which put the last line there, show it too.
failed_at() {
    echo "Failed at: $1" >&2
}

take_back() {
    local why="$1"
    # The reset comes before any message, so a session that's gone loses only that.
    if [ -z "${NOVA_UPDATED_FROM:-}" ]; then
        # Run with --no-pull, on code checked out by hand, so there's nothing to go back to.
        problem "${why} The code checked out is in place, but Nova is still running the code it started with until it next restarts."
    elif as_user git -C "$PROJECT_DIRECTORY" reset -q --keep "$NOVA_UPDATED_FROM"; then
        # --keep refuses, rather than throws away, local changes to the files it would move.
        problem "${why} The new code has been taken back out, so Nova goes on running the code it had before, even once it restarts."
    else
        problem "${why} The new code couldn't be taken back out, so check out ${NOVA_UPDATED_FROM} before Nova next restarts."
    fi
}

# After a take-back, puts back the Python packages the code before pinned, so it isn't left to
# start with the new ones - on the brain, a crash loop the take-back couldn't end. Only the
# pinned lists, the brain's and a satellite's on Python 3.13 (on another Python a satellite
# takes the newest which fit, so there is nothing to go back to), read from git at that
# commit, and only once the code is back there. Not after a hangup, a Ctrl+C or the updater's
# unit stopping it, which leave no time for it. Says how it went; a list which couldn't be put
# back is added to the step said to have failed. Argument: how the update ended.
put_back_packages() {
    local list=""
    if [ "${ROLE:-}" = "brain" ]; then
        list="requirements-backend.txt"
    elif [ "${ROLE:-}" = "satellite" ] \
        && as_user "$PYTHON" -c 'import sys; sys.exit(sys.version_info[:2] != (3, 13))' 2> /dev/null; then
        list="requirements.lock"
    fi
    case "$1" in
        129|130|143) list="" ;;
    esac
    if [ -n "$list" ] && [ "$(as_user git -C "$PROJECT_DIRECTORY" rev-parse HEAD 2> /dev/null)" = "$NOVA_UPDATED_FROM" ]; then
        if as_user bash -c 'pinned=$(mktemp) && trap "rm -f -- \"\$pinned\"" EXIT \
            && git -C "$1" show "$2" > "$pinned" && "$3" -m pip install -q --no-deps -r "$pinned"' \
            _ "$PROJECT_DIRECTORY" "${NOVA_UPDATED_FROM}:${list}" "$PYTHON"; then
            done_ "Put back the Python packages from before, so the old code starts as it did."
            # Said, as a bare return in a trap gives back the status from before it.
            return 0
        fi
        stage="${stage}, and the Python packages from before couldn't be put back - update again soon, as the code before may not start with the new ones"
    fi
    problem "Python packages it installed stay installed, so put right what failed and run this again soon - until then the old code may not start with them."
}

watch_steps() {
    steps_done=false
    packages_started=false
    trap failed_after_pull EXIT
    # With no trap of their own, a dropped session's hangup or a Ctrl+C would end bash
    # with the EXIT trap seeing $? at 0, as if the steps had all gone through.
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM
}

steps_finished() {
    steps_done=true
    trap - EXIT HUP INT TERM
}

failed_after_pull() {
    local status=$?
    if [ "$steps_done" = true ]; then
        return
    fi
    # Ignored, by git too, so a second Ctrl+C can't cut the reset short half-way.
    trap '' HUP INT TERM
    # Only an update that fetched new code has new code to take back, or old code its
    # packages might not suit.
    if [ -n "${NOVA_UPDATED_FROM:-}" ]; then
        take_back "A step after fetching the new code failed - Nova is still running the code it had before."
        # Only once they have started: a failure before that, such as a role file that can't
        # be read, has installed nothing.
        if [ "$packages_started" = true ]; then
            put_back_packages "$status"
        fi
    else
        take_back "A step of the update failed - put right what failed, then run this again."
    fi
    failed_at "$stage"
    exit $(( status == 0 ? 1 : status ))
}
# END take back

# A release can need a system package the code before didn't: setup.sh's
# install_system_packages lists them, and none of this script's own steps installs them. So
# that function is compared at the commit updated from and the one checked out (from git, so
# a tree changed by hand doesn't count), on every update that moved the code. Root on the
# brain installs them here; anyone else is told to run setup, through needs_you, which an
# update's caller puts on the settings page. Only this role's packages count: the brain's
# would otherwise send every satellite to run setup, and the satellite's the brain.
# BEGIN system packages
system_packages() {
    as_user git -C "$PROJECT_DIRECTORY" show "${1}:setup.sh" 2> /dev/null | awk -v role="$ROLE" '
        /^install_system_packages\(\) \{/ { inside = 1 }
        inside && /^    if \[ "\$ROLE" = "brain" \]; then$/ { branch = "brain"; print; next }
        inside && branch && /^    else$/ { branch = "satellite"; print; next }
        inside && branch && /^    fi$/ { branch = "" }
        inside && (branch == "" || branch == role) { print }
        inside && /^\}/ { inside = 0 }' || true
}

compare_system_packages() {
    [ -n "${NOVA_UPDATED_FROM:-}" ] || return 0
    [ "$(system_packages "$NOVA_UPDATED_FROM")" != "$(system_packages HEAD)" ] || return 0
    if [ "$ROLE" = "brain" ] && [ "$(id -u)" = 0 ]; then
        install_system_packages
        note_rooted packages
    elif [ "$ROLE" = "brain" ]; then
        needs_you "The update needs system packages installed, which only root can do. Run this on the brain, as root." \
            "bash ${PROJECT_DIRECTORY}/setup.sh"
    else
        needs_you "The update needs system packages installed, which setup does. Run this on the satellite, as its own user." \
            "bash ${PROJECT_DIRECTORY}/setup.sh"
    fi
}
# END system packages

# The brain's own service files change only when root runs install_service, which this does
# when it restarts Nova, but not for the brain's updater, which asks for no restart and isn't
# root. So what install_service installs for the brain is compared the same way: the brain's
# part of the function, and every unit template that part names, with its text - a unit or a
# drop-in added, a unit renamed or what is enabled changed is seen whatever it's called, by
# the new code's copy of this. The satellite's unit and raspotify's, beside them at the top
# of the clone, aren't the brain's, so a change to them isn't counted.
# BEGIN service files
brain_units() {
    local part name
    part=$(as_user git -C "$PROJECT_DIRECTORY" show "${1}:setup.sh" 2> /dev/null \
        | awk '/^install_service\(\) \{/,/^\}/' \
        | awk '/"\$ROLE" = "brain"/ { inside = 1 } inside { print } inside && /^[[:space:]]*return$/ { exit }') || true
    printf '%s\n' "$part"
    for name in "${BRAIN_SERVICE_NAME}.service" \
        $(printf '%s\n' "$part" | grep -o '{PROJECT_DIRECTORY}/[A-Za-z0-9_.@-]*' | sed 's|.*/||'); do
        echo "${name}:"
        as_user git -C "$PROJECT_DIRECTORY" show "${1}:${name}" 2> /dev/null || true
    done
}

compare_brain_units() {
    [ -n "${NOVA_UPDATED_FROM:-}" ] && [ "$ROLE" = "brain" ] && [ "$NO_RESTART" = true ] || return 0
    [ "$(brain_units "$NOVA_UPDATED_FROM")" != "$(brain_units HEAD)" ] || return 0
    needs_you "The update changes the system's own service files, which only root can install. Run this on the brain, as root." \
        "bash ${PROJECT_DIRECTORY}/update.sh --no-pull"
}
# END service files

# An install which follows releases (updates.follow in its settings) is moved to the newest
# release, by the rule Update Nova uses - scripts/update_target.sh, sourced where this is
# called - and not to the head of its branch. What it refuses, it refuses before anything has
# moved, with the sentence the settings page would show. Arguments: the commit the clone is on.
# BEGIN newest release
move_to_newest_release() {
    local from="$1" whose="The brain's" branch as_owner=""
    [ "$ROLE" = "brain" ] || whose="This satellite's"
    # A git command for whoever reads this to paste: root's is run as the clone's owner.
    if [ "$(id -u)" = 0 ] && [ "$SERVICE_USER" != "root" ]; then
        as_owner="runuser -u ${SERVICE_USER} -- "
    fi
    if ! clone_is_whole; then
        needs_you "$(said_shallow "$whose")" "${as_owner}git -C ${PROJECT_DIRECTORY} fetch --unshallow"
        exit 1
    fi
    if ! fetch_releases || ! release_target "$from"; then
        problem "Couldn't fetch the newest release from origin."
        exit 1
    fi
    case "$TARGET_STATE" in
        none) skipped "No release to update to yet, so the code is left as it is" ;;
        current) done_ "Already on the newest release" ;;
        *)
            # On no branch is how a clone made at a release's tag is; a branch with a name is
            # somebody trying something, which --no-pull is for.
            branch=$(as_user git -C "$PROJECT_DIRECTORY" rev-parse --abbrev-ref HEAD)
            if [ "$branch" != "main" ] && as_user git -C "$PROJECT_DIRECTORY" symbolic-ref -q HEAD > /dev/null; then
                # With no main of its own, "checkout main" would make one at origin's newest commit,
                # moving the code past the release; "-b" names the commit it is on, and moves nothing.
                local to_main="checkout -b main"
                if as_user git -C "$PROJECT_DIRECTORY" show-ref --verify -q refs/heads/main; then
                    to_main="checkout main"
                fi
                needs_you "${whose} code is on ${branch}, not main." "${as_owner}git -C ${PROJECT_DIRECTORY} ${to_main}"
                exit 1
            fi
            if ! as_user git -C "$PROJECT_DIRECTORY" merge-base --is-ancestor "$from" "$TARGET_COMMIT"; then
                needs_you "${whose} code has gone its own way, so it wasn't updated." \
                    "${as_owner}git -C ${PROJECT_DIRECTORY} log --oneline -3"
                exit 1
            fi
            echo "  Moving to Nova ${TARGET_NUMBER}"
            as_user git -C "$PROJECT_DIRECTORY" merge -q --ff-only "$TARGET_COMMIT"
            ;;
    esac
}
# END newest release

# The run started again on the new code is watched from here, so even a role file it
# can't read leaves the code it fetched for nothing. The run before can't be - exec drops
# traps - and any other run has fetched nothing yet, so is watched from its steps.
if [ "$PULL" = false ] && [ -n "${NOVA_UPDATED_FROM:-}" ]; then
    watch_steps
fi

decide_role
echo "Updating Nova's ${ROLE} in ${PROJECT_DIRECTORY}"
step "Code"
if [ "$PULL" = true ]; then
    # A satellite follows its brain, which offers its own commit at every connection and moves a
    # satellite ahead of it back, so code fetched here is undone within seconds, with everything
    # installed twice. Said rather than refused, as a script may be what runs this.
    if [ "$ROLE" = "satellite" ]; then
        problem "This satellite follows its brain, which puts its own version back once it reconnects. Update the brain instead: press Update Nova on the settings page, under Updates."
    fi
    # As the service user, so the files it brings are theirs, and git doesn't object to
    # a clone it doesn't think root should touch.
    before=$(as_user git -C "$PROJECT_DIRECTORY" rev-parse HEAD)
    # What this install follows says what the latest code is: the newest release, or every
    # change on its branch. Sourced here, where code is fetched, so a run with --no-pull - which
    # every caller's is - reads nothing the code before didn't have.
    source "${PROJECT_DIRECTORY}/scripts/update_target.sh"
    TARGET_GIT=(as_user git -C "$PROJECT_DIRECTORY")
    TARGET_PYTHON=(as_user "$PYTHON")
    if ! follow=$(update_follow "$SETTINGS_FILE"); then
        problem "$CANT_READ_FOLLOW"
        exit 1
    fi
    if [ "$follow" = "releases" ]; then
        move_to_newest_release "$before"
    else
        as_user git -C "$PROJECT_DIRECTORY" pull --ff-only
    fi
    # This script and setup.sh's steps were read before the pull, so any new steps
    # the update brings - a new model to fetch, say - would be missed. So once there's
    # new code, it starts again on that.
    # And with where it was before, to go back to if the new code is refused.
    if [ "$(as_user git -C "$PROJECT_DIRECTORY" rev-parse HEAD)" != "$before" ]; then
        export NOVA_UPDATED_FROM="$before"
        # Still not restarting, if it was asked not to.
        exec bash "${PROJECT_DIRECTORY}/update.sh" --no-pull $([ "$NO_RESTART" = true ] && echo --no-restart)
    fi
fi
done_ "On $(as_user git -C "$PROJECT_DIRECTORY" rev-parse --abbrev-ref HEAD) at $(as_user git -C "$PROJECT_DIRECTORY" log -1 --format='%h %s')"

watch_steps

# An install from before roles has none saved yet, so what decide_role worked out is.
run_steps save_role
stage="the system packages"
compare_system_packages
compare_brain_units
# From here a failure may leave packages installed, which failed_after_pull says.
packages_started=true
stage="the Python packages"
run_steps install_python_packages
stage="the models"
run_steps download_models

# /etc/asound.conf is only ever written by setup.sh, so one written before the
# shorter audio bursts is pointed out rather than changed behind the user's back. Only
# a satellite has one.
if [ "$ROLE" = "satellite" ] && grep -q "pcm.shared_out" /etc/asound.conf 2> /dev/null && ! grep -q "period_size" /etc/asound.conf; then
    needs_you "/etc/asound.conf is from before Nova's shorter audio bursts - run 'bash setup.sh' and let it write it again, for quicker stopping and wake word." "bash ${PROJECT_DIRECTORY}/setup.sh"
fi

# Stopped before its files are moved, so the old version can't write to where they
# used to be in the meantime. The satellite is a user service, the brain a system one.
if [ "$ROLE" = "brain" ]; then
    stop_service() { root_do systemctl stop "$BRAIN_SERVICE_NAME" || true; }
    start_service() { root_do systemctl start "$BRAIN_SERVICE_NAME"; }
    service_is_active() { systemctl is-active -q "$BRAIN_SERVICE_NAME"; }
    show_log() { root_do journalctl -u "$BRAIN_SERVICE_NAME" -n "$1" --no-pager -o cat; }
else
    # By the name installed: an install from before has its unit under the old one until
    # install_service, just after this, moves it.
    stop_service() { systemctl --user stop "$(satellite_service)" || true; }
    start_service() { systemctl --user start "$SERVICE_NAME"; }
    service_is_active() { systemctl --user is-active -q "$SERVICE_NAME"; }
    show_log() { journalctl --user-unit "$SERVICE_NAME" -n "$1" --no-pager -o cat; }
fi

# The new code reads the settings as it starts, so a setting it refuses is found out
# here, while the old version is still running, rather than after it has been stopped.
# Exit 1 from the check is the settings, 2 is the code itself (a missing package, say).
# Code just pulled is then taken back out, so whatever restarts Nova next - the page's
# Restart now, the watchdog, a power cut - starts the code it's running now, not the
# code refused.
# BEGIN settings check
settings_check() {
    local output status=0 why said
    output=$(cd "$PROJECT_DIRECTORY" && as_user "$PYTHON" -c '
import re, sys
try:
    from voice_assistant.config import Config, ConfigError
except Exception as e:
    print(f"{type(e).__name__}: {e}")
    sys.exit(2)
try:
    Config()
except ConfigError as e:
    print(e)
    # Said again last, as all that may go on the settings page: the sentence Nova itself gives
    # for the setting, cut to its first line, with no path of the owner (the settings file is
    # named so), no quoted value long enough to be a key pasted in the wrong place, nothing
    # unprintable, and at most 160 characters. (No apostrophe in here: this is in quotes.)
    lines = str(e).strip().splitlines()
    said = lines[0] if lines else ""
    said = re.sub(r"^[~/]\S*?:\s", "", said)
    said = re.sub(r"^[~/]\S*", "The settings file", said)
    said = re.sub(r"(?<![^\s\x27\x22(])[~/][^\s\x27\x22]*", "...", said)
    said = re.sub(r"\x27[^\x27]{40,}\x27|\x22[^\x22]{40,}\x22", "\x27...\x27", said)
    said = "".join(c for c in said if c.isprintable()).strip()[:160].rstrip(".")
    print("Setting: " + said)
    sys.exit(1)
except Exception as e:
    print(f"{type(e).__name__}: {e}")
    sys.exit(2)
' 2>&1) || status=$?
    if [ "$status" = 0 ]; then
        return 0
    fi
    if [ "$status" = 1 ]; then
        why="Nova's settings won't start the new code - put them right, then run this again."
        # The check's own last line says which setting, and what it should be.
        said=$(printf '%s\n' "$output" | tail -n 1)
        case "$said" in
            "Setting: "?*) stage="the settings check: ${said#Setting: }" ;;
            *) stage="the settings check, as Nova's settings won't start the new code" ;;
        esac
    else
        why="The new code won't start on this machine, whatever the settings - fix that, then run this again."
        stage="the settings check, as the new code won't start on this machine"
    fi
    # This takes the code back and says so itself, so the watch over the steps stands
    # down first rather than doing both a second time - with a hangup or Ctrl+C ignored,
    # by git too, as the watch's own take-back has, so neither cuts the reset short.
    # They're ignored before the watch's traps go, not after as with steps_finished,
    # which would leave a moment when a hangup ends the run with nothing taken back.
    trap '' HUP INT TERM
    steps_done=true
    trap - EXIT
    take_back "$why"
    printf '%s\n' "$output" | grep -v '^Setting: ' | tail -n 5 >&2
    # The packages are in by now, unless this is a run of the check alone.
    if [ "${packages_started:-false}" = true ] && [ -n "${NOVA_UPDATED_FROM:-}" ]; then
        put_back_packages 1
    fi
    failed_at "$stage"
    return 1
}
# END settings check
settings_check || exit 1
steps_finished
# Stopping, installing the service and starting Nova end with the same line when they fail.
trap '[ $? = 0 ] || failed_at "$stage"' EXIT

# Nothing after this is the code's to take back: it is in place and checked, and whoever
# asked for no restart (the brain restarts itself, by exiting) starts it from here.
if [ "$NO_RESTART" = true ]; then
    done_ "Ready, for Nova to restart into"
    exit 0
fi

# A satellite updated by its brain (scripts/update_satellite.sh says where) keeps this file
# while it is busy - a reply, a ringing alarm - so it isn't stopped part way through. It is
# waited for at most 10 minutes, then Nova is stopped anyway.
# BEGIN update hold
wait_for_hold() {
    local waited=0
    [ -n "${NOVA_UPDATE_HOLD:-}" ] || return 0
    while [ -e "$NOVA_UPDATE_HOLD" ]; do
        if [ "$waited" -ge 600 ]; then
            echo "Nova was still busy after ${waited} seconds, so it is stopped anyway." >&2
            return 0
        fi
        sleep 2
        waited=$((waited + 2))
    done
}
# END update hold

step "Restarting"
stage="stopping Nova"
wait_for_hold
stop_service
stage="installing Nova's service"
install_service
stage="starting Nova"
start_service
# It says it's ready once its models are loaded (see voice_assistant/watchdog.py), so
# "active" means it really has started.
for _ in $(seq 1 90); do
    if service_is_active; then
        break
    fi
    sleep 1
done
if service_is_active; then
    done_ "Running"
    show_log 12
else
    problem "It didn't start - here's why:"
    show_log 30
    exit 1
fi
