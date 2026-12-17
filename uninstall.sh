#!/bin/bash
# Takes a satellite off this machine - the service, and lingering if setup switched it on,
# then, if you say so, the Python packages, the models, its settings and saved data,
# raspotify and the shared audio setup. Asks before each, and before anything which can't
# be got back. It doesn't do a brain, and says so. Run again, it finds what's gone and
# says so.
#
#   bash uninstall.sh          asks as it goes
#   bash uninstall.sh --yes    removes the service (switching lingering off, if setup
#                              switched it on) and the Python packages, and keeps
#                              everything else
#
# The repository folder itself is left; delete it yourself once this has run.

source "$(dirname "${BASH_SOURCE[0]}")/setup.sh"

for argument in "$@"; do
    case "$argument" in
        --yes) ASSUME_YES=true ;;
        *) echo "Unknown option: ${argument} (see the top of uninstall.sh)" >&2; exit 1 ;;
    esac
done

# A brain has a system service, a user of its own and its files in that user's home, none
# of which the steps below look at - they would leave nova-backend enabled and look in
# root's home, so it's stopped here before anything is touched.
decide_role
if [ "$ROLE" = "brain" ]; then
    problem "This is a brain, and uninstall.sh only takes a satellite off a machine."
    problem "To take the brain off by hand: systemctl disable --now ${BRAIN_SERVICE_NAME}, delete ${BRAIN_SERVICE_FILE}, then delete the clone and, if you want them gone, ${CONFIG_DIRECTORY} and ${NOVA_DATA:-${SERVICE_HOME}/.local/share/nova}."
    exit 1
fi

DATA_DIRECTORY="${NOVA_DATA:-${SERVICE_HOME}/.local/share/nova}"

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
if ! loginctl show-user "$SERVICE_USER" -p Linger 2> /dev/null | grep -q "yes"; then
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

step "Python packages"
if [ ! -d "$VENV_DIRECTORY" ]; then
    skipped "Not there"
elif [ "$(ask "Remove ${VENV_DIRECTORY}? (y/n)" "y")" = "y" ]; then
    rm -rf "$VENV_DIRECTORY"
    done_ "Removed"
else
    skipped "Kept"
fi

step "Models"
if [ ! -d "$MODELS_DIRECTORY" ]; then
    skipped "Not there"
elif [ "$(ask "Remove the models, including your wake word model? (y/n)" "n")" = "y" ]; then
    rm -rf "$MODELS_DIRECTORY"
    done_ "Removed"
else
    skipped "Kept"
fi

step "Settings, keys and saved data"
if [ ! -d "$CONFIG_DIRECTORY" ] && [ ! -d "$DATA_DIRECTORY" ]; then
    skipped "Not there"
else
    echo "  ${CONFIG_DIRECTORY} and ${DATA_DIRECTORY} hold your settings and keys, timers,"
    echo "  alarms, volumes, the Spotify sign-in and the logs. They can't be got back."
    if [ "$(ask "Delete them? (yes/n)" "n")" = "yes" ]; then
        rm -rf "$CONFIG_DIRECTORY" "$DATA_DIRECTORY"
        done_ "Deleted"
    else
        skipped "Kept - a reinstall picks them up again"
    fi
fi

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
    oldest=$(ls -1d "${ASOUND_CONF}".backup.* 2> /dev/null | sort | head -1 || true)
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
