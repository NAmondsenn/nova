#!/bin/bash
# Takes Nova off this machine. A satellite: the service, and lingering if setup switched it
# on, then, if you say so, the Python packages, the models, its settings and saved data,
# raspotify and the shared audio setup. A brain, as root: its service, its updater and the
# take-back, then, if you say so, the Python packages, the models, and its settings, keys
# and saved data - never the music folder. Asks before each, and before anything which
# can't be got back. Run again, it finds what's gone and says so.
#
#   bash uninstall.sh          asks as it goes
#   bash uninstall.sh --yes    removes the services (switching lingering off, if setup
#                              switched it on) and the Python packages, and keeps
#                              everything else
#
# The repository folder itself is left, and on a brain the user it ran as; delete them
# yourself once this has run.

source "$(dirname "${BASH_SOURCE[0]}")/setup.sh"

for argument in "$@"; do
    case "$argument" in
        --yes) ASSUME_YES=true ;;
        *) echo "Unknown option: ${argument} (see the top of uninstall.sh)" >&2; exit 1 ;;
    esac
done

decide_role
# A brain's services are the system's, so only root can take them away - and run as root,
# setup.sh's steps find the brain's files in its service user's home, not root's. Someone
# whose sudo works has this run again through it; anyone else is told so before anything is
# touched.
if [ "$ROLE" = "brain" ] && [ "$(id -u)" != 0 ]; then
    if command -v sudo > /dev/null && { sudo -n true 2> /dev/null || sudo -v; }; then
        exec sudo bash "${PROJECT_DIRECTORY}/uninstall.sh" "$@"
    fi
    problem "Run this as root: taking the brain off removes its system services."
    exit 1
fi
# A satellite is its own user's: its unit is in their home, which under sudo is root's, so
# it would be "Not installed" and left running while its venv went. Refused as setup.sh
# refuses it - unless nothing of a satellite is left to find (a brain wholly taken off, run
# again, which has lost the role file and the units it was known by), when the steps below
# only say so.
if [ "$ROLE" = "satellite" ] && [ "$(id -u)" = 0 ] && { [ -f "$ROLE_FILE" ] \
    || [ -e "${SERVICE_HOME}/.config/systemd/user/${SERVICE_NAME}.service" ] \
    || [ -e "${SERVICE_HOME}/.config/systemd/user/${OLD_SERVICE_NAME}.service" ]; }; then
    problem "Run it as the satellite's own user, without sudo: it asks for sudo itself where it needs it."
    exit 1
fi

DATA_DIRECTORY="${NOVA_DATA:-${SERVICE_HOME}/.local/share/nova}"

remove_python_packages() {
    step "Python packages"
    if [ ! -d "$VENV_DIRECTORY" ]; then
        skipped "Not there"
    elif [ "$(ask "Remove ${VENV_DIRECTORY}? (y/n)" "y")" = "y" ]; then
        rm -rf "$VENV_DIRECTORY"
        done_ "Removed"
    else
        skipped "Kept"
    fi
}

# models/ may be a link to somewhere with more room (see download_models in setup.sh): then
# only the link goes, as what else is there isn't known.
remove_models() {
    step "Models"
    if [ ! -e "$MODELS_DIRECTORY" ]; then
        skipped "Not there"
    elif [ "$(ask "$1" "n")" != "y" ]; then
        skipped "Kept"
    elif [ -L "$MODELS_DIRECTORY" ]; then
        local target
        target=$(readlink -f "$MODELS_DIRECTORY")
        rm -f "$MODELS_DIRECTORY"
        done_ "Removed the link - the models themselves are in ${target}, left as they are"
    else
        rm -rf "$MODELS_DIRECTORY"
        done_ "Removed"
    fi
}

# Asked with "yes" typed out, as nothing here can be got back. The lines say what they hold.
remove_settings() {
    step "Settings, keys and saved data"
    if [ ! -d "$CONFIG_DIRECTORY" ] && [ ! -d "$DATA_DIRECTORY" ]; then
        skipped "Not there"
        return
    fi
    printf '  %s\n' "$@"
    if [ "$(ask "Delete them? (yes/n)" "n")" = "yes" ]; then
        rm -rf "$CONFIG_DIRECTORY" "$DATA_DIRECTORY"
        done_ "Deleted"
    else
        skipped "Kept - a reinstall picks them up again"
    fi
}

if [ "$ROLE" = "brain" ]; then
    # Where the brain sets songs aside, read now, while its Python and settings are still here.
    music_folder=""
    if [ -x "$PYTHON" ]; then
        music_folder=$(as_user "$PYTHON" -c 'from voice_assistant.config import Config; print(Config().section("clean_check")["music_folder"])' 2> /dev/null) || music_folder=""
        [[ "$music_folder" =~ ^/[[:print:]]*$ ]] || music_folder=""
    fi

    echo "Removing Nova's brain from ${PROJECT_DIRECTORY}"

    step "Services"
    # The brain's own, and the three that update it and take an update back (see install_service
    # in setup.sh) - the watcher first, so it can't start an update as the others go. A drop-in
    # folder, from "systemctl edit", goes with its unit, and a boot link left by a removal by
    # hand goes too.
    unit_directory="$(dirname "$BRAIN_SERVICE_FILE")"
    units=(nova-update.path "${BRAIN_SERVICE_NAME}.service" nova-update.service nova-takeback.service)
    removed=false
    for unit in "${units[@]}"; do
        # Asked of systemd as well: a unit whose file was deleted by hand still runs until it's
        # stopped, holding Nova's ports and its user.
        runs=$(systemctl is-active "$unit" 2> /dev/null) || true
        case "$runs" in active | activating | reloading | deactivating) removed=true ;; *) runs="" ;; esac
        if [ -n "$runs" ] || [ -e "${unit_directory}/${unit}" ]; then
            systemctl disable -q --now "$unit" 2> /dev/null || systemctl stop "$unit" 2> /dev/null || true
        fi
    done
    for unit in "${units[@]}"; do
        for file in "${unit_directory}/${unit}" "${unit_directory}/${unit}.d" "${unit_directory}"/*.wants/"${unit}"; do
            if [ -e "$file" ] || [ -L "$file" ]; then
                rm -rf "$file"
                removed=true
            fi
        done
    done
    # Also after a run cut short, which removed the files and never got this far.
    systemctl daemon-reload
    if [ "$removed" = true ]; then
        done_ "Stopped and removed: ${BRAIN_SERVICE_NAME}, its updater and its take-back"
    else
        skipped "Not there"
    fi

    step "Tailscale"
    echo "  Setup left the lines which let the tailnet reach Nova to you, so they're yours to"
    echo "  undo, if you ran them (only an older setup gave the first):"
    echo "      tailscale serve --tcp=10400 off"
    echo "      tailscale serve --https=443 off"

    remove_python_packages
    remove_models "Remove the models - Piper and its voice, and the speech models? (y/n)"
    remove_settings "${CONFIG_DIRECTORY} and ${DATA_DIRECTORY} hold Nova's settings and keys," \
        "the satellites' passwords, timers, alarms, its memory, the Spotify and Google sign-ins" \
        "and the logs. They can't be got back."

    step "Music"
    echo "  Songs Nova set aside are in .nova-held in ${music_folder:-the music folder}. They're your own,"
    echo "  so they're left where they are."

    echo ""
    echo "Done. The code is still in ${PROJECT_DIRECTORY} - delete it with: rm -rf ${PROJECT_DIRECTORY}"
    echo "The user Nova ran as, ${SERVICE_USER}, is still there - remove it with: userdel ${SERVICE_USER}"
    exit 0
fi

echo "Removing Nova from ${PROJECT_DIRECTORY}"

step "Service"
# The unit by either name - an install from before has it as voice-assistant, a newer one as
# nova-satellite with the old name a link to it, which needs only removing.
removed=false
for name in "$SERVICE_NAME" "$OLD_SERVICE_NAME"; do
    file="$(dirname "$SERVICE_FILE")/${name}.service"
    if [ -f "$file" ] && [ ! -L "$file" ]; then
        systemctl --user disable -q --now "$name" || true
    fi
    if [ -e "$file" ] || [ -L "$file" ]; then
        rm -f "$file"
        removed=true
    fi
done
if [ "$removed" = true ]; then
    systemctl --user daemon-reload
    done_ "Stopped and removed"
else
    skipped "Not installed"
fi

step "Starting at boot without a login (lingering)"
# Setup switched it on for Nova if it was off, and noted so; switched off only then, as it may
# have been on for something else - and not while another service of this user's is still set
# to start through it.
lingering_note="${CONFIG_DIRECTORY}/lingering-by-setup"
others=$(find "${SERVICE_HOME}/.config/systemd/user" -mindepth 2 -maxdepth 2 -path "*.wants/*" 2> /dev/null || true)
# Read whole, then looked at: piped into grep -q, which leaves at the match, loginctl could be
# ended writing the rest, and under pipefail "on" would read as off.
lingers=$(loginctl show-user "$SERVICE_USER" -p Linger 2> /dev/null) || lingers=""
if ! grep -qx "Linger=yes" <<< "$lingers"; then
    rm -f "$lingering_note"
    skipped "Not on"
elif [ ! -f "$lingering_note" ]; then
    skipped "Left on - Nova's setup didn't note switching it on, so it may be for something else. To switch it off: sudo loginctl disable-linger ${SERVICE_USER}"
elif [ -n "$others" ]; then
    skipped "Left on, as other services of yours start at boot through it. To switch it off: sudo loginctl disable-linger ${SERVICE_USER}"
else
    root_do loginctl disable-linger "$SERVICE_USER"
    rm -f "$lingering_note"
    done_ "Switched off, as Nova's setup switched it on"
fi

remove_python_packages
remove_models "Remove the models, including your wake word model? (y/n)"
remove_settings "${CONFIG_DIRECTORY} and ${DATA_DIRECTORY} hold your settings and keys, timers," \
    "alarms, volumes, the Spotify sign-in and the logs. They can't be got back."

step "Spotify Connect (raspotify)"
if [ ! -f /etc/raspotify/conf ]; then
    skipped "Not there"
elif [ "$(ask "Remove raspotify and its nightly restart? (y/n)" "n")" = "y" ]; then
    root_do systemctl disable -q --now raspotify-restart.timer || true
    root_do rm -f /etc/systemd/system/raspotify-restart.service /etc/systemd/system/raspotify-restart.timer
    root_do rm -rf /etc/systemd/system/raspotify.service.d
    # Purged, as removing leaves /etc/raspotify/conf behind, and setup.sh takes a conf it
    # finds for raspotify already being set up.
    root_do apt-get purge -y -qq raspotify
    # And where its packages came from, or every apt update after this still asks that site.
    root_do rm -f "$RASPOTIFY_SOURCE" "$RASPOTIFY_KEY"
    root_do systemctl daemon-reload
    done_ "Removed"
else
    skipped "Kept"
fi

step "Shared audio (/etc/asound.conf)"
# Put back as it was before Nova, or Nova's taken away - and only while Nova's own is there:
# one changed since isn't Nova's to touch. Setup keeps the one from before under a name of its
# own, or a marker where there was none (see keep_asound_before_nova in setup.sh).
before="${ASOUND_CONF}.before-nova"
none="${ASOUND_CONF}.no-file-before-nova"
if ! grep -qs "pcm.shared_out" "$ASOUND_CONF"; then
    if [ -f "$before" ]; then
        skipped "Left as it is, as it isn't Nova's now - the one from before Nova is still in ${before}"
    else
        root_do rm -f "$none"
        skipped "Not there"
    fi
elif [ -f "$before" ]; then
    if [ "$(ask "Put back ${ASOUND_CONF} as it was before Nova? (y/n)" "n")" = "y" ]; then
        root_do cp -p "$before" "$ASOUND_CONF"
        root_do rm -f "$before" "$none"
        done_ "Put back as it was before Nova"
    else
        skipped "Kept"
    fi
elif [ -f "$none" ]; then
    if [ "$(ask "There was no ${ASOUND_CONF} before Nova. Remove Nova's? (y/n)" "n")" = "y" ]; then
        root_do rm -f "$ASOUND_CONF" "$none"
        done_ "Removed"
    else
        skipped "Kept"
    fi
else
    # Set up before setup kept the one from before: it kept a dated copy at every write
    # instead, so the newest is Nova's own, and the oldest the one from before Nova - unless
    # that is Nova's too, when there was none.
    oldest=$(ls -1d "${ASOUND_CONF}".backup.* 2> /dev/null | sort) || oldest=""
    oldest="${oldest%%$'\n'*}"
    if [ -n "$oldest" ] && ! grep -q "pcm.shared_out" "$oldest"; then
        stamp="${oldest##*.backup.}" when=""
        if [[ "$stamp" =~ ^([0-9]{4})([0-9]{2})([0-9]{2})[0-9]{6}$ ]]; then
            when=$(date -d "${BASH_REMATCH[1]}-${BASH_REMATCH[2]}-${BASH_REMATCH[3]}" "+%-d %B %Y" 2> /dev/null) || when=""
        fi
        echo "  The oldest copy setup kept, ${oldest}${when:+, from ${when}}, isn't Nova's own, so it's"
        echo "  likely the one from before Nova."
        if [ "$(ask "Put it back? (y/n)" "n")" = "y" ]; then
            root_do cp -p "$oldest" "$ASOUND_CONF"
            done_ "Put back"
        else
            skipped "Kept"
        fi
    else
        echo "  No copy from before Nova was kept, so there likely was none."
        if [ "$(ask "Remove Nova's ${ASOUND_CONF}? (y/n)" "n")" = "y" ]; then
            root_do rm -f "$ASOUND_CONF"
            done_ "Removed"
        else
            skipped "Kept"
        fi
    fi
fi

echo ""
echo "Done. The code is still in ${PROJECT_DIRECTORY} - delete it with: rm -rf ${PROJECT_DIRECTORY}"
