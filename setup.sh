#!/bin/bash
# Installs Nova, from inside a clone of the repository, in one of its two roles - see
# docs/decisions/0006. Safe to run again: anything already set up is left as it is.
#
#   bash setup.sh                 a satellite, on a Raspberry Pi (Raspberry Pi OS or
#                                 Debian): its microphone, speaker and wake word
#   bash setup.sh --brain         the brain, in its container on PVE2 (Debian): Piper,
#                                 Nemotron, Claude and everything else which thinks
#   bash setup.sh --yes           takes what it finds and the defaults, asking nothing
#   bash setup.sh --no-spotify    leaves Spotify out, and has the brain play from Navidrome
#   bash setup.sh --no-service    doesn't start Nova at boot
#   bash setup.sh --new-password  on a satellite already set up: gives it the new
#                                 password the settings page made for it, on its own
#
# The role is kept in ~/.config/nova/role, so running this again without --brain on a
# brain, and update.sh, both know what they're looking after. --satellite changes an
# install back to a satellite.
#
# This install's own settings and keys go in ~/.config/nova, and what it saves in
# ~/.local/share/nova - never in the repository, so updating never conflicts with
# them (see voice_assistant/paths.py). update.sh and uninstall.sh sit beside this,
# and use its steps.

set -euo pipefail

PROJECT_DIRECTORY="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODELS_DIRECTORY="${PROJECT_DIRECTORY}/models"
VENV_DIRECTORY="${PROJECT_DIRECTORY}/venv"
PYTHON="${VENV_DIRECTORY}/bin/python"

# Who Nova runs as, and where their home is. Run by a normal user (the Pi), that's them.
# Run as root (the brain's container, which is set up from outside as root), it's the
# user who owns the clone, so everything Nova keeps - the venv, models, settings, keys
# and the role - is theirs, where an existing install's already are, rather than root's.
# Root itself does only the system steps: packages, the service and systemctl.
if [ "$(id -u)" = 0 ]; then
    SERVICE_USER="$(stat -c %U "$PROJECT_DIRECTORY")"
    SERVICE_HOME="$(getent passwd "$SERVICE_USER" | cut -d: -f6)"
else
    SERVICE_USER="$(id -un)"
    SERVICE_HOME="$HOME"
fi
CONFIG_DIRECTORY="${NOVA_CONFIG:-${SERVICE_HOME}/.config/nova}"
SETTINGS_FILE="${CONFIG_DIRECTORY}/config.yaml"
SECRETS_FILE="${CONFIG_DIRECTORY}/.env"

ROLE_FILE="${CONFIG_DIRECTORY}/role"
# "satellite" or "brain" - worked out by decide_role, once any --brain or --satellite
# on the command line has been read. Steps run as the service user are given it, and
# the choices below, through the environment (see run_steps) - under names of Nova's
# own, so a ROLE someone has exported for something else can't make a Pi a brain.
ROLE="${NOVA_SETUP_ROLE:-}"

# The satellite is a user service, so it shares the audio devices' session. The brain is
# a system service, with no audio of its own to share.
SERVICE_NAME="nova-satellite"
SERVICE_TEMPLATE="${PROJECT_DIRECTORY}/${SERVICE_NAME}.service"
SERVICE_FILE="${HOME}/.config/systemd/user/${SERVICE_NAME}.service"
# The satellite's name before 1.0.0. An install from before has its unit as a file of this
# name, which install_service moves to the new one - and then keeps as a link to it, another
# name for the same unit, as code from before restarts it by this one (see install_service).
OLD_SERVICE_NAME="voice-assistant"
OLD_SERVICE_FILE="${HOME}/.config/systemd/user/${OLD_SERVICE_NAME}.service"
BRAIN_SERVICE_NAME="nova-backend"
BRAIN_SERVICE_TEMPLATE="${PROJECT_DIRECTORY}/${BRAIN_SERVICE_NAME}.service"
BRAIN_SERVICE_FILE="/etc/systemd/system/${BRAIN_SERVICE_NAME}.service"

PIPER_VERSION="2023.11.14-2"
VOICE_MODEL="en_US-hfc_female-medium"
VOICE_URL="https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/hfc_female/medium"

# The brain's speech-to-text: NVIDIA's Nemotron Speech Streaming, through sherpa-onnx,
# from the asr-models release of k2-fsa/sherpa-onnx - see voice_assistant/nemotron.py.
# Its folder is where backend.model in config.yaml points. It's under NVIDIA's Open
# Model License.
NEMOTRON_NAME="sherpa-onnx-nemotron-speech-streaming-en-0.6b-560ms-int8-2026-04-25"
NEMOTRON_URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/${NEMOTRON_NAME}.tar.bz2"
# The most the archive and what's unpacked from it need, in kilobytes. It's 464MB
# packed, and PVE2's storage is nearly full, so better to say so than to fill it.
NEMOTRON_KILOBYTES_NEEDED=1500000
# Its second, small model, asked when Nemotron hears nothing in a lone word - NVIDIA's
# Parakeet TDT 110m, from the same release, about 108MB packed and 136MB unpacked. See
# voice_assistant/parakeet.py. Its folder is where backend.fallback_model points.
PARAKEET_NAME="sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8"
PARAKEET_URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/${PARAKEET_NAME}.tar.bz2"
# As for Nemotron: the archive and what's unpacked from it, with plenty to spare.
PARAKEET_KILOBYTES_NEEDED=400000

# The SHA-256 of everything this script downloads and then runs or trusts - all but
# openWakeWord's own models, which its package fetches itself into venv/ - so a tampered
# release or mirror stops setup rather than being run on the Pi. Taken from the
# files themselves - Piper's on 20 October 2026, when the binary inside the aarch64
# archive matched the one Nova had been using, the voice's on 22 October 2026, when
# the model's matched Hugging Face's own, Nemotron's on 22 October 2026, from the
# release's archive as downloaded that day, and Parakeet's on 29 October 2026, when it
# matched the release's own digest. Changing PIPER_VERSION, VOICE_MODEL, NEMOTRON_NAME
# or PARAKEET_NAME means updating these too.
PIPER_SHA256_AARCH64="fea0fd2d87c54dbc7078d0f878289f404bd4d6eea6e7444a77835d1537ab88eb"
PIPER_SHA256_X86_64="a50cb45f355b7af1f6d758c1b360717877ba0a398cc8cbe6d2a7a3a26e225992"
VOICE_SHA256_MODEL="914c473788fc1fa8b63ace1cdcdb44588f4ae523d3ab37df1536616835a140b7"
VOICE_SHA256_CONFIG="03f1fa0622b80463283592d97aca9f6e89aec345a5c56b7257723e0093c58b6c"
NEMOTRON_SHA256="78e2b79fcf7271553a74402a76b771b09ea40117a39566a79f52235b23db6358"
PARAKEET_SHA256="f628312e9fdf8686374cb01a69425c41732529d540860311f16f37cbc32cfe9b"
RASPOTIFY_KEY_SHA256="36dd5aadd073950d55c404f0e0c6c2e0555259bf38bd8b6448c35591a3cc9cfd"

# What the brain's first check reads of the machine: systemd's own folder, there only while
# systemd runs it, and which system it is.
SYSTEMD_RUNNING="/run/systemd/system"
OS_RELEASE="/etc/os-release"

# The satellite's shared audio, which setup writes, and where the kernel says what each sound
# card takes.
ASOUND_CONF="/etc/asound.conf"
ASOUND_PROC="/proc/asound"
# Where raspotify's packages come from, and the key apt checks them by - both written by setup,
# and removed with raspotify by uninstall.sh.
RASPOTIFY_SOURCE="/etc/apt/sources.list.d/raspotify.list"
RASPOTIFY_KEY="/usr/share/keyrings/raspotify_key.asc"

# These can come from the environment, as steps run as another user (see run_steps) are
# given what was chosen on the command line that way - see ROLE.
ASSUME_YES="${NOVA_SETUP_ASSUME_YES:-false}"
WITH_SPOTIFY="${NOVA_SETUP_WITH_SPOTIFY:-true}"
WITH_SERVICE="${NOVA_SETUP_WITH_SERVICE:-true}"
# True in setup's own run alone, not when update.sh or uninstall.sh borrows its steps - so only
# setup notes that it switched lingering on (see install_service).
SETTING_UP=false

# How each step went, said the same way every time.
done_() { echo "  ✓ $*"; }
skipped() { echo "  – $*"; }
problem() { echo "  ✗ $*" >&2; }
step() { echo ""; echo "$*"; }

# A problem only he can put right: said as a problem, and, when an update is running (see
# scripts/update_satellite.sh), kept in NOVA_UPDATE_NOTES as "why TAB command" for the
# settings page to show beside the one command to run.
needs_you() {
    problem "$1 (To put it right, run: $2)"
    if [ -n "${NOVA_UPDATE_NOTES:-}" ]; then
        printf '%s\t%s\n' "$1" "$2" >> "$NOVA_UPDATE_NOTES"
    fi
}

# Runs a command as root - through sudo, unless that's who's running this already, as
# in the brain's container, which may not have sudo at all.
root_do() {
    if [ "$(id -u)" = 0 ]; then
        "$@"
    else
        sudo "$@"
    fi
}

# Runs a command as the service user, with their home, when this is root's run and they
# aren't root; otherwise just runs it.
as_user() {
    if [ "$(id -u)" = 0 ] && [ "$SERVICE_USER" != "root" ]; then
        # From the project folder, as root's own may be one the service user can't enter.
        (cd "$PROJECT_DIRECTORY" && runuser -u "$SERVICE_USER" -- env HOME="$SERVICE_HOME" "$@")
    else
        "$@"
    fi
}

# Notes in the brain's update folder, as the service user, that root has just installed
# something for the commit now checked out - "units" or "packages" - so the brain, once it
# restarts, can take the matching "needs you" off its settings page (see _rooted in
# voice_assistant/brain_update.py). Only a root run on the brain notes anything here. The
# brain could write the file too, as its sandbox allows this folder, but it already writes
# its own outcome, so a forged note would hide nothing it couldn't hide anyway.
note_rooted() {
    [ "$ROLE" = "brain" ] && [ "$(id -u)" = 0 ] || return 0
    local folder="${NOVA_DATA:-${SERVICE_HOME}/.local/share/nova}/update" commit
    commit="$(as_user git -C "$PROJECT_DIRECTORY" rev-parse HEAD)" || return 0
    as_user mkdir -p -m 700 "$folder"
    # Only this commit's lines are kept, so the file never grows.
    { grep -v -e "^[0-9a-f]* $1\$" "${folder}/rooted" 2> /dev/null | grep "^${commit} " ; echo "${commit} $1"; } \
        | as_user tee "${folder}/rooted.tmp" > /dev/null \
        && as_user mv "${folder}/rooted.tmp" "${folder}/rooted"
}

# Runs the named steps of this file, in order, as the service user - in a shell of their
# own when this is root's run, so every file they make is theirs. Otherwise, in this one.
run_steps() {
    if [ "$(id -u)" = 0 ] && [ "$SERVICE_USER" != "root" ]; then
        as_user env NOVA_SETUP_ROLE="$ROLE" NOVA_SETUP_ASSUME_YES="$ASSUME_YES" \
            NOVA_SETUP_WITH_SPOTIFY="$WITH_SPOTIFY" NOVA_SETUP_WITH_SERVICE="$WITH_SERVICE" \
            bash -c 'source "$1"; shift; for step in "$@"; do "$step"; done' _ "${PROJECT_DIRECTORY}/setup.sh" "$@"
    else
        local step
        for step in "$@"; do
            "$step"
        done
    fi
}

# Works out which role this install has, if the command line didn't say. An install
# from before roles has no role file, so it's looked for by what's there: a brain has
# its system service, installed by hand, and anything else is a Pi, which today's
# installs all are. Guessing "satellite" for a brain would swap its packages and
# service for a satellite's, so the service is checked for first.
decide_role() {
    if [ -z "$ROLE" ]; then
        if [ -f "$ROLE_FILE" ]; then
            ROLE=$(tr -d '[:space:]' < "$ROLE_FILE")
        elif [ -f "$BRAIN_SERVICE_FILE" ]; then
            ROLE="brain"
        else
            ROLE="satellite"
        fi
    fi
    if [ "$ROLE" != "satellite" ] && [ "$ROLE" != "brain" ]; then
        problem "${ROLE_FILE} says '${ROLE}', which isn't a role - it should say satellite or brain."
        exit 1
    fi
    # The brain's service never runs as root, so a clone root owns can't be one.
    if [ "$ROLE" = "brain" ] && [ "$SERVICE_USER" = "root" ] && [ "$(id -u)" = 0 ]; then
        problem "${PROJECT_DIRECTORY} is owned by root, and the brain never runs as root. Clone it as the user it should run as, and run this as root from there."
        exit 1
    fi
}

# Keeps the role where update.sh will find it.
save_role() {
    mkdir -p -m 700 "$CONFIG_DIRECTORY"
    echo "$ROLE" > "$ROLE_FILE"
}

# Stops setup, removing the file, if a download isn't the one its hash was taken from.
check_sha256() {
    local file="$1" expected="$2"
    if ! echo "${expected}  ${file}" | sha256sum -c --status; then
        rm -f "$file"
        problem "$(basename "$file") isn't the file Nova expects - its SHA-256 doesn't match, so it may have been tampered with. Stopping."
        exit 1
    fi
}

# Asks a question, or takes the default without asking under --yes.
ask() {
    local question="$1" default="$2" answer
    if [ "$ASSUME_YES" = true ]; then
        echo "$default"
        return
    fi
    read -rp "  ${question} [${default}]: " answer
    echo "${answer:-$default}"
}

# Asks the brain's setup whose Tailscale login the settings page lets in, which it lets in no
# one until settings_page.allow names. Blank, or under --yes, is no one yet, which the closing
# lines say how to put right. It's written into the settings between double quotes, so an
# answer which could break out of them - a quote, a backslash, a space or anything unprintable,
# none of which a login has - is asked again rather than written. The question goes to the
# screen and only the answer comes back, as with ask.
ask_tailscale_login() {
    local login
    if [ "$ASSUME_YES" = true ]; then
        return
    fi
    {
        echo "  The settings page lets in only the Tailscale logins you name. Yours is what Tailscale's"
        echo "  admin page shows for you, under Users: an email address, or name@github if you sign"
        echo "  in with GitHub. Leave it blank to add it later."
    } >&2
    while true; do
        login=""
        read -rp "  Your Tailscale login: " login || true
        # A paste can bring spaces, or a carriage return, with it.
        login="${login#"${login%%[![:space:]]*}"}"
        login="${login%"${login##*[![:space:]]}"}"
        if [ -z "$login" ]; then
            return
        fi
        if [[ "$login" == *[![:graph:]]* || "$login" == *[\"\'\\]* || "$login" != *?@?* ]]; then
            problem "'${login}' isn't a Tailscale login - it's an email address or name@github, with no spaces or quotes. Type it again, or leave it blank."
            continue
        fi
        echo "$login"
        return
    done
}

# Checks, before anything is installed, that this machine and whoever runs this can take
# Nova. Only setup runs it, never update.sh: the brain's updater runs that as the service
# user, who has no sudo, so who runs it is checked here alone.
check_system() {
    step "Checking this machine"
    # Under sudo, a satellite's packages would go in, then its unit into root's own home,
    # where root has no user session to start it.
    if [ "$ROLE" = "satellite" ] && [ "$(id -u)" = 0 ]; then
        problem "Run it as the satellite's own user, without sudo: it asks for sudo itself where it needs it. For the brain, it's 'bash setup.sh --brain', as root."
        exit 1
    fi
    # The brain installs system packages and a system service. Someone with sudo can do that
    # too, so sudo is asked now - with a password, if it wants one - rather than part way.
    if [ "$ROLE" = "brain" ] && [ "$(id -u)" != 0 ] \
        && ! { command -v sudo > /dev/null && { sudo -n true 2> /dev/null || sudo -v; }; }; then
        problem "Run this as root: the brain's setup installs system packages and a system service."
        exit 1
    fi
    if ! command -v apt-get > /dev/null; then
        problem "This needs Raspberry Pi OS or Debian (apt)."
        exit 1
    fi
    # A bare container may have no Python at all, which everything after this needs.
    if ! command -v python3 > /dev/null; then
        problem "python3 isn't installed. Install it with '$([ "$(id -u)" = 0 ] || echo "sudo ")apt install python3', then run this again."
        exit 1
    fi
    local version machine
    # Blank if it won't run, which both checks below then stop at.
    version=$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])') || version=""
    machine=$(uname -m)
    if [ "$ROLE" = "brain" ]; then
        # The brain installs requirements-backend.txt's exact versions, which are for Python
        # 3.13 - SciPy's needs 3.12 or newer - so an older one would only fail in pip, with
        # the system packages already in.
        if [ "$version" != "3.13" ]; then
            problem "The brain needs Python 3.13, which Debian 13 has; this has $(python3 --version)."
            exit 1
        fi
        # Piper comes ready-made for these two alone, and the brain is only tried on the first.
        case "$machine" in
            x86_64) ;;
            aarch64) problem "The brain is tried on x86-64 machines only, so on aarch64 it's untried - carrying on." ;;
            *) problem "The brain needs an x86-64 machine, and this is ${machine}."; exit 1 ;;
        esac
        # Without systemd - a Docker container - everything would be installed and downloaded
        # before the service's step failed. Run by hand (--no-service), it needs none.
        if [ "$WITH_SERVICE" = true ] && [ ! -d "$SYSTEMD_RUNNING" ]; then
            problem "The brain runs as a systemd service, and systemd isn't running this machine - a Docker container never has it. Use a Debian 13 virtual machine or LXC container, or run this with --no-service and start Nova yourself."
            exit 1
        fi
        if ! grep -qx "ID=debian" "$OS_RELEASE" 2> /dev/null || ! grep -qxE 'VERSION_ID="?13"?' "$OS_RELEASE"; then
            problem "This isn't Debian 13, which the brain is tried on - carrying on, but a step may fail."
        fi
    elif [ "${version%%.*}" != 3 ] || [ "${version#*.}" -lt 11 ]; then
        problem "Python 3.11 or newer is needed; this has $(python3 --version)."
        exit 1
    fi
    done_ "$(python3 --version), ${machine}, as a ${ROLE}"
    # The brain has no speaker or microphone of its own.
    if [ "$ROLE" = "brain" ]; then
        check_time_zone
        return
    fi
    # Named, so what was found can be checked against what's plugged in - the Pi's own HDMI,
    # which every Pi has, isn't counted as a speaker.
    local speakers microphones
    speakers=$(sound_cards aplay | paste -sd, - | sed 's/,/, /g')
    microphones=$(sound_cards arecord | paste -sd, - | sed 's/,/, /g')
    if [ -n "$speakers" ] && [ "$speakers" = "$microphones" ] && [[ "$speakers" != *,* ]]; then
        done_ "Found ${speakers}, which is both a speaker and a microphone"
    elif [ -n "$speakers" ] && [ -n "$microphones" ]; then
        done_ "Found a speaker, ${speakers}, and a microphone, ${microphones}"
    elif [ -n "$microphones" ]; then
        problem "No USB speaker found yet - plug one in before starting Nova ('aplay -l' lists it)."
    elif [ -n "$speakers" ]; then
        problem "No USB microphone found yet - plug one in before starting Nova ('arecord -l' lists it)."
    else
        problem "No speaker or microphone found yet - plug them in before starting Nova (aplay -l, arecord -l)."
    fi
}

# The sound cards aplay or arecord lists, by name, one a line - all but the Pi's own HDMI and
# headphone outputs, which aren't the speaker Nova wants.
sound_cards() {
    "$1" -l 2> /dev/null | grep "^card" | grep -viE "vc4hdmi|bcm2835" \
        | sed -E 's/^card [0-9]+: ([^ ]+) .*/\1/' | sort -u || true
}

# Says the brain's time zone, which every alarm, reminder and spoken time is in. A fresh
# container is often on UTC, so on UTC it's asked whether that's right - on a first install
# only, as there are no settings yet, and not under --yes - and another is set only once
# timedatectl has said it knows it. Any other zone is only said, never changed.
check_time_zone() {
    local zone answer zones sudo=""
    [ "$(id -u)" = 0 ] || sudo="sudo "
    zone=$(timedatectl show -p Timezone --value 2> /dev/null) || zone=""
    if [ -z "$zone" ]; then
        problem "Couldn't tell this machine's time zone, which every alarm and spoken time uses - check it's yours with 'timedatectl'."
        return
    fi
    if [ "$zone" != "UTC" ] && [ "$zone" != "Etc/UTC" ]; then
        done_ "Time zone ${zone}, which every alarm and spoken time uses"
        return
    fi
    if [ "$ASSUME_YES" = true ] || [ -f "$SETTINGS_FILE" ]; then
        problem "This machine's time zone is ${zone}, which every alarm and spoken time uses. If you're elsewhere, set yours with '${sudo}timedatectl set-timezone Europe/London', with your own zone in place of London's."
        return
    fi
    echo "  This machine's time zone is ${zone}, which every alarm and spoken time uses."
    # Read whole, once, rather than piped into grep -q: that leaves at the first match, cutting
    # timedatectl off part way, which pipefail then counts as no match.
    zones=$(timedatectl list-timezones 2> /dev/null) || zones=""
    while true; do
        answer=$(ask "Your time zone, e.g. Europe/London or America/New_York" "$zone")
        if [ "$answer" = "$zone" ]; then
            done_ "Keeping ${zone}"
            return
        fi
        if grep -qxF -- "$answer" <<< "$zones"; then
            break
        fi
        problem "'${answer}' isn't a time zone this machine knows - one is like Europe/London. Type it again, or press Enter to keep ${zone}."
    done
    if root_do timedatectl set-timezone "$answer"; then
        done_ "Time zone ${answer}, which every alarm and spoken time uses"
    else
        problem "Couldn't set the time zone - run '${sudo}timedatectl set-timezone ${answer}' yourself."
    fi
}

install_system_packages() {
    step "System packages"
    root_do apt-get update -qq
    if [ "$ROLE" = "brain" ]; then
        # ffmpeg decodes Navidrome's songs, bzip2 unpacks Nemotron, and with no audio
        # devices there's no PortAudio or ALSA. Apt's recommended extras are left out -
        # compilers and graphics libraries, about 580MB a headless brain never uses, which
        # on top of the rest was more than its container's disk had room for - because
        # every Python package it installs is a ready-made wheel. ca-certificates is named
        # since wget and git only recommend it, and both fetch over HTTPS (wget downloads
        # Piper, git pulls from GitHub), which a fresh container can't do without it.
        # There's no python3-pip: the venv brings its own pip (python3-venv depends on its
        # wheel), and that's the only one install_python_packages runs.
        root_do apt-get install -y -qq --no-install-recommends python3-venv \
            libsndfile1 ffmpeg bzip2 wget curl tar git ca-certificates
    else
        # libspeexdsp1 is the echo canceller's library (see voice_assistant/echo.py). Without
        # it Nova carries on, but "Hey Nova" isn't heard over the music or its own replies.
        root_do apt-get install -y -qq python3-pip python3-venv libportaudio2 libsndfile1 libspeexdsp1 \
            alsa-utils curl tar git
    fi
    done_ "Installed"
}

# Installs the Python packages. The brain's are exactly those requirements-backend.txt
# lists, on Python 3.13, which is what its container has. The satellite's are those
# requirements.lock lists on Python 3.13, which is what the Pi has, or the newest which
# fit requirements.txt otherwise.
install_python_packages() {
    step "Python packages"
    if [ ! -x "$PYTHON" ]; then
        python3 -m venv "$VENV_DIRECTORY"
        "$PYTHON" -m pip install -q --upgrade pip
    fi
    if [ "$ROLE" = "brain" ]; then
        "$PYTHON" -m pip install -q --no-deps -r "${PROJECT_DIRECTORY}/requirements-backend.txt"
        done_ "Installed the versions in requirements-backend.txt"
    elif "$PYTHON" -c 'import sys; sys.exit(sys.version_info[:2] != (3, 13))'; then
        "$PYTHON" -m pip install -q --no-deps -r "${PROJECT_DIRECTORY}/requirements.lock"
        done_ "Installed the versions in requirements.lock"
    else
        "$PYTHON" -m pip install -q -r "${PROJECT_DIRECTORY}/requirements.txt"
        # Without its declared dependencies, since it pins tflite-runtime, which has
        # no wheels for Python 3.12+ - Nova uses its ONNX models instead.
        "$PYTHON" -m pip install -q --no-deps "openwakeword>=0.6.0"
        done_ "Installed from requirements.txt (requirements.lock is for Python 3.13)"
    fi
}

write_settings() {
    if [ -f "$SETTINGS_FILE" ]; then
        skipped "${SETTINGS_FILE} already exists, so it's left as it is"
        return
    fi
    local name wake_word="Hey Nova" speaker address="" login=""
    echo "  The name only changes what Nova calls itself."
    name=$(ask "Assistant name" "Nova")
    # Each satellite's own, which it tells the brain: the brain listens for nothing.
    if [ "$ROLE" = "satellite" ]; then
        wake_word=$(ask_wake_word)
    else
        echo "  Each satellite has a wake word of its own, chosen when it's set up."
    fi
    speaker=$(ask "Spotify Connect speaker name" "Voice-Assistant")
    if [ "$ROLE" = "satellite" ]; then
        address=$(ask "The brain's address, as name:port on your tailnet" "nova:10400")
    else
        login=$(ask_tailscale_login)
    fi

    mkdir -p -m 700 "$CONFIG_DIRECTORY"
    {
        echo "# This install's own settings, on top of the defaults in the repository's"
        echo "# config.yaml - see there for every setting and what it's for."
        if [ "$name" != "Nova" ] || [ "$wake_word" != "Hey Nova" ]; then
            printf 'assistant:\n  name: "%s"\n  wake_word: "%s"\n' "${name//\"/}" "${wake_word//\"/}"
        fi
        if [ "$speaker" != "Voice-Assistant" ]; then
            printf 'spotify:\n  device_name: "%s"\n' "${speaker//\"/}"
        fi
        if [ -n "$address" ]; then
            printf 'backend:\n  address: "%s"\n' "${address//\"/}"
        fi
        # Spotify left out, Navidrome is the brain's player - without this there'd be none until one is chosen.
        if [ "$ROLE" = "brain" ] && [ "$WITH_SPOTIFY" = false ]; then
            printf 'music:\n  player: "navidrome"\n'
        fi
        if [ -n "$login" ]; then
            printf 'settings_page:\n  allow: ["%s"]\n' "$login"
        fi
        # A new install follows releases. config.yaml's own value is every change, which is what
        # an install from before releases, with no such line, goes on doing - and this is only
        # ever written into a settings file which wasn't there (see scripts/update_target.sh).
        printf 'updates:\n  follow: "releases"\n'
    } > "$SETTINGS_FILE"
    chmod 600 "$SETTINGS_FILE"
    done_ "Saved to ${SETTINGS_FILE}"
}

write_secrets() {
    step "Keys"
    if [ -f "$SECRETS_FILE" ]; then
        skipped "${SECRETS_FILE} already exists, so it's left as it is"
        return
    fi
    # The satellite keeps no key but its own password: everything else is on the brain,
    # so a stolen Pi gives up nothing but a way to ask the brain to say things.
    if [ "$ROLE" = "satellite" ]; then
        # The brain knows each satellite by its machine's name - see backend.satellite.
        local password="" name
        name="$(hostname)"
        if [ "$ASSUME_YES" = false ]; then
            echo "  This satellite's password comes from the brain, which knows it by this machine's"
            echo "  name, ${name}. Add it by that name on the settings page, under Satellites - or"
            echo "  on the brain, in its clone, run this as the brain's user (from root, with"
            echo "  'runuser -u nova -- ' in front, nova being the user the brain runs as):"
            echo "      venv/bin/python backend.py add-satellite ${name}"
            echo "  Leave it blank to give it one later, with 'bash setup.sh --new-password'."
            read -rsp "  Password (not shown as it's typed): " password
            echo ""
        fi
        mkdir -p -m 700 "$CONFIG_DIRECTORY"
        (
            umask 077
            echo "NOVA_BACKEND_TOKEN=${password}" > "$SECRETS_FILE"
        )
        if [ -n "$password" ]; then
            done_ "Saved to ${SECRETS_FILE}"
        else
            problem "No password yet, so the satellite won't start until it has one: once you have it, run 'bash ${PROJECT_DIRECTORY}/setup.sh --new-password'."
        fi
        return
    fi
    local anthropic="" spotify_id="" spotify_secret=""
    if [ "$ASSUME_YES" = false ]; then
        echo "  They're kept in ${SECRETS_FILE}, readable only by you. Leave any blank to"
        echo "  add it there by hand later."
        # The key and the secret aren't shown as they're typed, as the satellite's
        # password isn't - they'd otherwise be left on the screen, and in its scrollback.
        read -rsp "  Anthropic API key (not shown as it's typed): " anthropic
        echo ""
        if [ "$WITH_SPOTIFY" = true ]; then
            read -rp "  Spotify client ID: " spotify_id
            read -rsp "  Spotify client secret (not shown as it's typed): " spotify_secret
            echo ""
        fi
    fi
    mkdir -p -m 700 "$CONFIG_DIRECTORY"
    (
        umask 077
        cat > "$SECRETS_FILE" <<EOF
ANTHROPIC_API_KEY=${anthropic}
SPOTIFY_CLIENT_ID=${spotify_id}
SPOTIFY_CLIENT_SECRET=${spotify_secret}
SPOTIFY_REDIRECT_URI=http://127.0.0.1:8888/callback
# For the lights and the rest of what Nova does through Home Assistant - a long-lived token
# from Nova's own Home Assistant user:
# HA_TOKEN=
# For music from Navidrome:
# NAVIDROME_PASSWORD=
# For music fetched by voice, a key made in SoulSync's settings:
# SOULSYNC_API_KEY=
EOF
    )
    # A cross, as a satellite's blank password is: Nova starts, but can't answer much.
    if [ -n "$anthropic" ]; then
        done_ "Saved to ${SECRETS_FILE}"
    else
        problem "No Claude API key yet, so Nova can answer only its built-in commands. Add it on the settings page, under Keys - or after ANTHROPIC_API_KEY= in ${SECRETS_FILE}, then restart Nova."
    fi
}

# Gives a satellite which is already set up the new password the settings page made for
# it - its New password, under Satellites - in place of the old one, and restarts it.
# The password is never shown, nor given to another program, where ps would show it:
# it's written by the shell itself, to a file only this user can read, beside the old.
new_password() {
    decide_role
    if [ "$ROLE" != "satellite" ] || [ ! -f "$SECRETS_FILE" ]; then
        problem "--new-password is for a satellite which is already set up. On the brain, or with no ${SECRETS_FILE} yet, run 'bash setup.sh' instead."
        exit 1
    fi
    # Root's .env would be one the satellite's service can't read, and root has no user
    # service of its own to restart.
    if [ "$(id -u)" = 0 ]; then
        problem "Run it as the satellite's own user, without sudo."
        exit 1
    fi
    # Bytes, rather than whatever letters the locale counts as A to Z, so "é" is refused.
    local LC_ALL=C password=""
    read -rsp "  The new password from the settings page (not shown as it's typed): " password || true
    echo ""
    # A phone's copy can bring spaces, or a carriage return, with it.
    password="${password#"${password%%[![:space:]]*}"}"
    password="${password%"${password##*[![:space:]]}"}"
    # token_urlsafe's letters, which the page makes them from - so a quote can't break
    # the .env, and a copy which lost most of the password is caught here, rather than
    # by the brain turning the satellite away.
    if [ ${#password} -lt 16 ] || [[ "$password" == *[!A-Za-z0-9_-]* ]]; then
        problem "That isn't the whole password - it's at least 16 letters, digits, '-' and '_', as the settings page shows it. Nothing was changed."
        exit 1
    fi
    (
        umask 077
        local temporary="" line written=false
        # Removed however this ends, as it holds the password until it's moved into place.
        trap 'rm -f "$temporary"' EXIT
        trap 'exit 1' HUP INT TERM
        temporary=$(mktemp "${SECRETS_FILE}.XXXXXX")
        while IFS= read -r line || [ -n "$line" ]; do
            if [[ "$line" == NOVA_BACKEND_TOKEN=* ]]; then
                # Only the first, so there's just the one.
                [ "$written" = true ] && continue
                line="NOVA_BACKEND_TOKEN=${password}"
                written=true
            fi
            printf '%s\n' "$line"
        done < "$SECRETS_FILE" > "$temporary"
        if [ "$written" = false ]; then
            printf 'NOVA_BACKEND_TOKEN=%s\n' "$password" >> "$temporary"
        fi
        mv -f "$temporary" "$SECRETS_FILE"
    )
    local service
    service=$(satellite_service)
    if ! systemctl --user restart "$service"; then
        problem "Saved, but the satellite didn't restart - run 'systemctl --user restart ${service}'."
        exit 1
    fi
    done_ "Saved, and the satellite restarted"
}

# openWakeWord's own wake words, one a line, as the satellite knows them - the one list
# of them, in voice_assistant/wake_phrase.py.
stock_wake_words() {
    (cd "$PROJECT_DIRECTORY" && "$PYTHON" -c 'from voice_assistant.wake_phrase import STOCK_WAKE_WORDS; print("\n".join(STOCK_WAKE_WORDS.values()))')
}

# Asks which wake word this satellite listens for: one of openWakeWord's own, which
# need nothing more, or a model of the user's own, by the words it hears. No model
# comes with Nova, so the first stock one is the default, and what --yes takes. The
# choices go to the screen and only the answer comes back, as with ask.
ask_wake_word() {
    local stock=() listed choice number
    if ! listed=$(stock_wake_words) || [ -z "$listed" ]; then
        problem "Couldn't read the stock wake words from Nova's own code - see the error above."
        exit 1
    fi
    mapfile -t stock <<< "$listed"
    if [ "$ASSUME_YES" = true ]; then
        echo "${stock[0]}"
        return
    fi
    {
        echo "  The wake word is what this satellite listens for:"
        for number in "${!stock[@]}"; do
            echo "    $((number + 1))) ${stock[$number]}"
        done
        echo "    $((${#stock[@]} + 1))) A model of your own (see \"The wake word model\" in the README)"
    } >&2
    while true; do
        choice=$(ask "Wake word, by its number" "1")
        if [ "$choice" = "$((${#stock[@]} + 1))" ]; then
            ask "The words your model listens for" "Hey Nova"
            return
        fi
        for number in "${!stock[@]}"; do
            # By its number, or typed out, in any case.
            if [ "$choice" = "$((number + 1))" ] || [ "${choice,,}" = "${stock[$number],,}" ]; then
                echo "${stock[$number]}"
                return
            fi
        done
        problem "'${choice}' isn't one of the choices - give a number from 1 to $((${#stock[@]} + 1))."
    done
}

find_wake_word_model() {
    step "Wake word model"
    local wake_word key stock found=()
    wake_word=$(cd "$PROJECT_DIRECTORY" && "$PYTHON" -c 'from voice_assistant.config import Config; print(Config().section("assistant")["wake_word"])')
    key=$(echo "$wake_word" | tr '[:upper:]' '[:lower:]' | tr -s ' ' '_')
    mkdir -p "$MODELS_DIRECTORY"
    if [ -f "${MODELS_DIRECTORY}/${key}.onnx" ]; then
        skipped "models/${key}.onnx is already there"
        return
    fi
    # One of openWakeWord's own needs no file here: its model came with the others.
    stock=$(cd "$PROJECT_DIRECTORY" && "$PYTHON" -c 'import sys; from voice_assistant.wake_phrase import STOCK_WAKE_WORDS; print(STOCK_WAKE_WORDS.get(sys.argv[1], ""))' "$key")
    if [ -n "$stock" ]; then
        done_ "Listening for openWakeWord's own \"${stock}\", which needs no model of yours"
        return
    fi
    # openWakeWord's own models and Piper's voices are .onnx files too, so they're left out.
    mapfile -t found < <(find "$HOME" /tmp /mnt /media -maxdepth 3 -iname "${key}*.onnx" 2> /dev/null \
        | grep -v "$MODELS_DIRECTORY" || true)
    if [ ${#found[@]} -ge 1 ] && [ "$(ask "Use ${found[0]}? (y/n)" "y")" = "y" ]; then
        cp "${found[0]}" "${MODELS_DIRECTORY}/${key}.onnx"
        done_ "Copied ${found[0]} to models/${key}.onnx"
    else
        problem "No ${key}.onnx found for \"${wake_word}\". Copy it to ${MODELS_DIRECTORY}/ and restart the satellite - until then, Nova listens for 'Hey Jarvis'."
    fi
}

# Downloads Piper and its voice, if they aren't there yet.
download_voice() {
    if [ ! -x "${MODELS_DIRECTORY}/piper/piper" ]; then
        local archive hash
        case "$(uname -m)" in
            aarch64) archive="piper_linux_aarch64.tar.gz"; hash="$PIPER_SHA256_AARCH64" ;;
            x86_64) archive="piper_linux_x86_64.tar.gz"; hash="$PIPER_SHA256_X86_64" ;;
            *) problem "No ready-made Piper for $(uname -m)"; exit 1 ;;
        esac
        if ! wget -q "https://github.com/rhasspy/piper/releases/download/${PIPER_VERSION}/${archive}" \
            -O "${MODELS_DIRECTORY}/${archive}"; then
            rm -f "${MODELS_DIRECTORY}/${archive}"
            problem "Couldn't download Piper - check the internet connection, and run this again."
            exit 1
        fi
        check_sha256 "${MODELS_DIRECTORY}/${archive}" "$hash"
        tar -xzf "${MODELS_DIRECTORY}/${archive}" -C "$MODELS_DIRECTORY"
        rm -f "${MODELS_DIRECTORY}/${archive}"
        done_ "Piper ${PIPER_VERSION}"
    fi
    for file in "${VOICE_MODEL}.onnx" "${VOICE_MODEL}.onnx.json"; do
        if [ ! -f "${MODELS_DIRECTORY}/${file}" ]; then
            local hash="$VOICE_SHA256_MODEL"
            [ "$file" = "${VOICE_MODEL}.onnx.json" ] && hash="$VOICE_SHA256_CONFIG"
            if ! wget -q "${VOICE_URL}/${file}" -O "${MODELS_DIRECTORY}/${file}.part"; then
                rm -f "${MODELS_DIRECTORY}/${file}.part"
                problem "Couldn't download the voice - check the internet connection, and run this again."
                exit 1
            fi
            check_sha256 "${MODELS_DIRECTORY}/${file}.part" "$hash"
            mv "${MODELS_DIRECTORY}/${file}.part" "${MODELS_DIRECTORY}/${file}"
            done_ "${file}"
        fi
    done
}

# Downloads one of the brain's speech models from sherpa-onnx's releases, if it isn't
# there yet: checks there's room, downloads it, checks its SHA-256 and unpacks it. It's
# unpacked to one side and moved into place once whole, so one cut short - a full disk,
# or setup stopped part way - is never taken for there by the next run.
#
#   download_model LABEL NAME URL SHA256 KILOBYTES_NEEDED ROOM REQUIRED
#
# ROOM is KILOBYTES_NEEDED as it's said, e.g. "1.5GB". Without a REQUIRED one (true),
# setup stops; without one which isn't (false), it says so and carries on, so update.sh
# still restarts Nova. A download which isn't the file expected always stops it.
download_model() {
    local label="$1" name="$2" url="$3" sha256="$4" needed="$5" room="$6" required="$7"
    if [ -d "${MODELS_DIRECTORY}/${name}" ]; then
        return
    fi
    local archive="${MODELS_DIRECTORY}/${name}.tar.bz2.part"
    local unpacking="${MODELS_DIRECTORY}/.${name}.unpacking"
    local missing=""
    if [ "$(df -Pk "$MODELS_DIRECTORY" | awk 'NR==2 {print $4}')" -lt "$needed" ]; then
        missing="${label} needs about ${room} free in ${MODELS_DIRECTORY}, and there's less. Free some up - or make models/ a link to somewhere with room - and run this again."
    elif ! wget -q "$url" -O "$archive"; then
        rm -f "$archive"
        missing="Couldn't download ${label} - check the internet connection, and run this again."
    fi
    if [ -n "$missing" ]; then
        problem "$missing"
        if [ "$required" = true ]; then
            exit 1
        fi
        problem "Carrying on without ${label} - Nova works without it, but hears lone words less well."
        return
    fi
    check_sha256 "$archive" "$sha256"
    rm -rf "$unpacking"
    mkdir -p "$unpacking"
    # An optional model's failure must not stop setup, or update.sh would take back the
    # whole update over it - and the half-unpacked folder and archive, about 245MB,
    # would sit on a nearly full disk until the next run.
    if ! tar -xjf "$archive" -C "$unpacking" || ! mv "${unpacking}/${name}" "${MODELS_DIRECTORY}/${name}"; then
        rm -rf "$unpacking" "$archive"
        problem "Couldn't unpack ${label} - the download may be damaged. Run this again."
        if [ "$required" = true ]; then
            exit 1
        fi
        problem "Carrying on without ${label} - Nova works without it, but hears lone words less well."
        return
    fi
    rm -rf "$unpacking" "$archive"
    done_ "${label} (${name})"
}

# Downloads Nemotron, the brain's speech-to-text, which it can't hear without.
download_nemotron() {
    download_model Nemotron "$NEMOTRON_NAME" "$NEMOTRON_URL" "$NEMOTRON_SHA256" "$NEMOTRON_KILOBYTES_NEEDED" 1.5GB true
}

# Downloads Parakeet, the brain's second speech model, which it can do without.
download_parakeet() {
    download_model Parakeet "$PARAKEET_NAME" "$PARAKEET_URL" "$PARAKEET_SHA256" "$PARAKEET_KILOBYTES_NEEDED" 400MB false
}

# Downloads whatever models aren't there yet. The brain needs Piper with its voice,
# Nemotron and Parakeet, and both roles openWakeWord's own - the satellite for the
# wake word, the brain for Silero's voice activity check. Run by update.sh too, for any new ones.
# models/ may be a link to somewhere with more room, which all of this follows.
download_models() {
    step "Models"
    mkdir -p "$MODELS_DIRECTORY"
    if [ "$ROLE" = "brain" ]; then
        download_voice
        download_nemotron
        download_parakeet
    fi
    # Now, rather than left to the first start, which would need the internet.
    (cd "$PROJECT_DIRECTORY" && "$PYTHON" - <<'EOF'
from openwakeword.utils import download_models

download_models()
EOF
    )
    done_ "openWakeWord models are in place"
}

# What a USB sound card takes for playing or recording, as the kernel lists it in the card's
# stream0: "RATE FORMAT CHANNELS", e.g. "48000 S16_LE 2". ALSA's dmix and dsnoop, which the
# shared audio is, open the card with exactly the channels written, so a microphone which only
# offers stereo can't be opened as mono, nor a mono speaker as stereo. Of the settings the card
# offers, the one with the channels wanted (2 to play, 1 to record) comes first, then one with
# 48 kHz, then 16 bits; with no 48 kHz, its highest rate. Nothing, and a failure, where there's
# no stream0 - a card which isn't USB - or nothing in it the shared audio can take.
#
#   card_offer CARD Playback|Capture CHANNELS_WANTED
card_offer() {
    awk -v section="$2:" -v wanted="$3" '
        $0 == section { inside = 1; next }
        /^[A-Za-z].*:$/ { inside = 0 }
        !inside { next }
        $1 == "Altset" && $2 ~ /^[0-9]+$/ { n++ }
        n && $1 == "Format:" { formats[n] = $0 " " }
        n && $1 == "Channels:" { channels[n] = $2 }
        n && $1 == "Rates:" { rates[n] = $0 }
        END {
            split("S16_LE S24_3LE S32_LE S24_LE", known, " ")
            for (i = 1; i <= n; i++) {
                format = ""
                for (k = 1; k <= 4; k++) {
                    if (index(formats[i], " " known[k] " ")) { format = known[k]; break }
                }
                if (format == "" || channels[i] !~ /^[0-9]+$/ || channels[i] < 1) continue
                line = rates[i]
                sub(/^[^:]*:[ \t]*/, "", line)
                rate = 0
                if (line ~ /continuous/) {
                    split(line, ends, /[^0-9]+/)
                    rate = (ends[1] + 0 <= 48000 && ends[2] + 0 >= 48000) ? 48000 : ends[2] + 0
                } else {
                    count = split(line, listed, /[^0-9]+/)
                    for (r = 1; r <= count; r++) {
                        if (listed[r] + 0 == 48000) { rate = 48000; break }
                        if (listed[r] + 0 > rate) rate = listed[r] + 0
                    }
                }
                if (rate == 0) continue
                score = (channels[i] == wanted) * 4 + (rate == 48000) * 2 + (format == "S16_LE")
                if (!found || score > best || (score == best && channels[i] + 0 < chosen_channels + 0)) {
                    found = 1; best = score
                    chosen_rate = rate; chosen_format = format; chosen_channels = channels[i]
                }
            }
            if (!found) exit 1
            print chosen_rate, chosen_format, chosen_channels
        }' "${ASOUND_PROC}/${1}/stream0" 2> /dev/null
}

# How a card's settings are said: "stereo, 48 kHz" for 2 channels at 48000.
sound_words() {
    local channels="$2 channels"
    [ "$2" != 1 ] || channels="mono"
    [ "$2" != 2 ] || channels="stereo"
    awk -v channels="$channels" -v rate="$1" 'BEGIN { printf "%s, %g kHz\n", channels, rate / 1000 }'
}

# Opens the speaker and the microphone for a second each, through the shared audio just
# written - silence out, and what's heard to nowhere - so a card which won't take what was
# written is said now, rather than found when Nova can't speak or hear. Nova's satellite, if
# it's running, holds both open with the settings from before, which the try would only join,
# so it's stopped for that second and started again.
try_shared_audio() {
    local playback="$1" capture="$2" service running=false speaker=true microphone=true
    service=$(satellite_service)
    if systemctl --user is-active -q "$service" 2> /dev/null; then
        running=true
        systemctl --user stop "$service" || true
    fi
    timeout 10 aplay -q -D plug:shared_out -t raw -f S16_LE -r 48000 -c 2 -d 1 /dev/zero 2> /dev/null || speaker=false
    timeout 10 arecord -q -D plug:shared_in -t raw -f S16_LE -r 16000 -c 1 -d 1 /dev/null 2> /dev/null || microphone=false
    if [ "$running" = true ]; then
        systemctl --user start "$service" || true
    fi
    if [ "$speaker" = true ] && [ "$microphone" = true ]; then
        done_ "Both opened, so Nova can use them"
    fi
    if [ "$speaker" = false ]; then
        problem "The speaker, ${playback}, wouldn't open, so Nova can't be heard. Check it's plugged in ('aplay -l' lists it), then run this again - if it still won't, try another speaker."
    fi
    if [ "$microphone" = false ]; then
        problem "The microphone, ${capture}, wouldn't open, so Nova can't hear you. Check it's plugged in ('arecord -l' lists it), then run this again - if it still won't, try another microphone."
    fi
}

# Keeps /etc/asound.conf as it was before Nova's setup first wrote it, once, under a name of
# its own - or, where there was none, a marker saying so - for uninstall.sh to put back. Every
# write after the first finds that, so the file from before is never replaced by one of Nova's.
# A file which is Nova's already is never kept as the one from before: an install from before
# this kept only a dated copy at each write, which uninstall.sh looks through itself. One which
# isn't Nova's, found once the first is kept - written by hand since - gets a dated copy.
# ASOUND_KEPT says where it kept a copy, if it did.
keep_asound_before_nova() {
    local before="${ASOUND_CONF}.before-nova" none="${ASOUND_CONF}.no-file-before-nova"
    ASOUND_KEPT=""
    if [ -f "$before" ] || [ -f "$none" ]; then
        if [ -f "$ASOUND_CONF" ] && ! grep -q "pcm.shared_out" "$ASOUND_CONF"; then
            ASOUND_KEPT="${ASOUND_CONF}.backup.$(date +%Y%m%d%H%M%S)"
            sudo cp -p "$ASOUND_CONF" "$ASOUND_KEPT"
        fi
    elif [ ! -f "$ASOUND_CONF" ]; then
        echo "# There was no ${ASOUND_CONF} before Nova's setup wrote one. uninstall.sh reads this." \
            | sudo tee "$none" > /dev/null
    elif ! grep -q "pcm.shared_out" "$ASOUND_CONF"; then
        ASOUND_KEPT="$before"
        sudo cp -p "$ASOUND_CONF" "$ASOUND_KEPT"
    fi
}

# Lets the assistant and Spotify share the speaker and microphone. Without it, whichever
# opens the sound card first locks the others out - and ALSA's own default output is
# usually HDMI rather than the speaker.
write_asound_conf() {
    step "Shared audio (/etc/asound.conf)"
    local playback capture
    # Each list read whole, then its first taken: "| head -1" would close the pipe on a list
    # still being written, which under pipefail is a failure set-up stops at.
    local speakers microphones
    speakers=$(sound_cards aplay)
    playback="${speakers%%$'\n'*}"
    if [ -z "$playback" ]; then
        problem "Couldn't find a USB speaker - plug one in and run this again."
        return
    fi
    # A microphone of its own comes first - a headset's is on the same card as its speaker, and
    # isn't the room's. Failing that, the speaker's own: one device which is both, such as a
    # speakerphone, works as well, as playing and recording are two streams of the card, which
    # dmix and dsnoop each open alone - ALSA's own default for a USB card is the same pair.
    microphones=$(sound_cards arecord)
    capture=$(grep -vx -- "$playback" <<< "$microphones" || true)
    capture="${capture%%$'\n'*}"
    if [ -z "$capture" ] && grep -qx -- "$playback" <<< "$microphones"; then
        capture="$playback"
        echo "  ${playback} is both a speaker and a microphone, so it's used for both."
    fi
    if [ -z "$capture" ]; then
        problem "Couldn't find a USB microphone - plug one in and run this again."
        return
    fi
    if [ -f "$ASOUND_CONF" ] && grep -q "pcm.shared_out" "$ASOUND_CONF"; then
        # One written before the shorter bursts is worth writing again.
        local again="n" question="/etc/asound.conf is already set up. Write it again? (y/n)"
        if ! grep -q "period_size" "$ASOUND_CONF"; then
            again="y"
            question="/etc/asound.conf is from before Nova's shorter audio bursts. Write it again? (y/n)"
        fi
        if [ "$(ask "$question" "$again")" != "y" ]; then
            skipped "Left as it is"
            return
        fi
    fi
    playback=$(ask "Speaker card" "$playback")
    capture=$(ask "Microphone card" "$capture")
    local speaker microphone out_rate out_format out_channels in_rate in_format in_channels
    if ! speaker=$(card_offer "$playback" Playback 2); then
        speaker="48000 S16_LE 2"
        echo "  Couldn't read what ${playback} takes, so it's set up for 48 kHz stereo, as most speakers take."
    fi
    if ! microphone=$(card_offer "$capture" Capture 1); then
        microphone="48000 S16_LE 1"
        echo "  Couldn't read what ${capture} takes, so it's set up for 48 kHz mono, as most microphones take."
    fi
    read -r out_rate out_format out_channels <<< "$speaker"
    read -r in_rate in_format in_channels <<< "$microphone"
    keep_asound_before_nova
    sudo tee "$ASOUND_CONF" > /dev/null <<EOF
# Lets several programs - Spotify playing music, the assistant speaking - share the
# speaker and microphone at once, rather than whoever opens one first locking the
# others out. ipc_perm 0666 lets the root-owned raspotify service share them too.
#
# Both work in 1024-frame bursts (21ms at 48 kHz). ALSA's own choice was 6000 (125ms),
# which was how late the microphone's audio reached the wake word, and how long a sound
# Nova had stopped carried on playing - measured on the Pi, 130ms and 240ms
# typically, against 50ms and under 200ms with these. The 8192-frame buffer behind
# them is only slack, and adds no delay of its own. Changes here take effect once
# everything using the speaker and microphone - Nova and raspotify - has restarted.
#
# The rate, format and channels of each are what its card said it takes, in
# /proc/asound/<card>/stream0, when setup wrote this: dmix and dsnoop open a card
# with exactly these channels.
pcm.!default {
    type asym
    playback.pcm "plug:shared_out"
    capture.pcm "plug:shared_in"
}

pcm.shared_out {
    type dmix
    ipc_key 2048
    ipc_perm 0666
    slave {
        pcm "hw:CARD=${playback},DEV=0"
        rate ${out_rate}
        format ${out_format}
        channels ${out_channels}
        period_size 1024
        buffer_size 8192
    }
}

pcm.shared_in {
    type dsnoop
    ipc_key 2049
    ipc_perm 0666
    slave {
        pcm "hw:CARD=${capture},DEV=0"
        rate ${in_rate}
        format ${in_format}
        channels ${in_channels}
        period_size 1024
        buffer_size 8192
    }
}

ctl.!default {
    type hw
    card ${playback}
}
EOF
    done_ "Speaker ${playback} ($(sound_words "$out_rate" "$out_channels")), microphone ${capture} ($(sound_words "$in_rate" "$in_channels"))${ASOUND_KEPT:+ - the one before is kept as ${ASOUND_KEPT}}"
    # Restarted before the try, so it opens the cards afresh too when it next plays.
    if systemctl is-active -q raspotify 2> /dev/null; then
        sudo systemctl restart raspotify
    fi
    try_shared_audio "$playback" "$capture"
}

# Sets (or replaces) a key in /etc/raspotify/conf, whether it's currently missing,
# commented out, or set to something else.
set_raspotify_conf() {
    local key="$1" value="$2"
    if sudo grep -qE "^#?${key}=" /etc/raspotify/conf; then
        sudo sed -i "s|^#\?${key}=.*|${key}=${value}|" /etc/raspotify/conf
    else
        echo "${key}=${value}" | sudo tee -a /etc/raspotify/conf > /dev/null
    fi
}

install_raspotify() {
    step "Spotify Connect (raspotify)"
    if [ "$WITH_SPOTIFY" = false ]; then
        skipped "Left out (--no-spotify)"
        return
    fi
    if [ -f /etc/raspotify/conf ]; then
        skipped "Already installed"
        return
    fi
    if [ "$(ask "Install raspotify, so the Pi shows up as a Spotify speaker? Needs Premium (y/n)" "n")" != "y" ]; then
        skipped "Not installed"
        return
    fi
    local speaker
    speaker=$(cd "$PROJECT_DIRECTORY" && "$PYTHON" -c 'from voice_assistant.config import Config; print(Config().section("spotify")["device_name"])')
    # The key apt trusts for raspotify's packages, so it's checked before it's trusted.
    local key
    key=$(mktemp)
    if ! curl -sSfL https://dtcooper.github.io/raspotify/key.asc -o "$key"; then
        rm -f "$key"
        problem "Couldn't download raspotify's key - check the internet connection, and run this again."
        exit 1
    fi
    check_sha256 "$key" "$RASPOTIFY_KEY_SHA256"
    sudo install -m 644 "$key" "$RASPOTIFY_KEY"
    rm -f "$key"
    echo "deb [signed-by=${RASPOTIFY_KEY}] https://dtcooper.github.io/raspotify raspotify main" \
        | sudo tee "$RASPOTIFY_SOURCE" > /dev/null
    sudo apt-get update -qq
    sudo apt-get install -y -qq raspotify

    # The device name must match Nova's settings, or it won't recognise its own speaker.
    set_raspotify_conf "LIBRESPOT_NAME" "\"${speaker}\""
    # librespot's default logarithmic volume curve makes the bottom half of Spotify's
    # volume slider near-silent; linear behaves as expected.
    set_raspotify_conf "LIBRESPOT_VOLUME_CTRL" "\"linear\""
    # Credential caching must stay on, or the device logs out on every restart.
    sudo sed -i 's|^LIBRESPOT_DISABLE_CREDENTIAL_CACHE=|#LIBRESPOT_DISABLE_CREDENTIAL_CACHE=|' /etc/raspotify/conf
    # The shared output above, rather than the hardware directly, which would lock the
    # speaker and leave the assistant unable to speak while music plays.
    set_raspotify_conf "LIBRESPOT_DEVICE" "\"default\""
    # raspotify's packaged service sandbox doesn't grant /var/lib/raspotify, where
    # librespot keeps its Spotify login, so without this it stays logged out.
    sudo mkdir -p /etc/systemd/system/raspotify.service.d
    printf '[Service]\nStateDirectory=raspotify\n' | sudo tee /etc/systemd/system/raspotify.service.d/override.conf > /dev/null
    # librespot's connection can drop without the process exiting, leaving the device
    # silently missing from the account, so it's restarted every night.
    sudo cp "${PROJECT_DIRECTORY}/raspotify-restart.service" "${PROJECT_DIRECTORY}/raspotify-restart.timer" /etc/systemd/system/
    sudo systemctl daemon-reload
    sudo systemctl enable --now raspotify-restart.timer
    sudo systemctl restart raspotify
    done_ "raspotify plays as '${speaker}'"
    echo "  It needs signing in to Spotify once - see 'Spotify on a satellite' in the README."
}

# The satellite's unit as this install has it: the old name while that is still a file of its
# own, as an install from before has it until install_service moves it; the new name after.
satellite_service() {
    if [ -f "$OLD_SERVICE_FILE" ] && [ ! -L "$OLD_SERVICE_FILE" ]; then
        echo "$OLD_SERVICE_NAME"
    else
        echo "$SERVICE_NAME"
    fi
}

# Writes the service from its template, with this install's paths filled in - the
# satellite's as a user service, the brain's as a system one. Run by update.sh too, so
# a changed service file takes effect.
install_service() {
    step "Starting at boot"
    if [ "$ROLE" = "brain" ]; then
        # Root's: a system service, which runs as the service user - the clone's owner,
        # never root. It's passed their home folder too, as the only places it may write
        # besides its own are its settings and data.
        local unit_directory template
        unit_directory="$(dirname "$BRAIN_SERVICE_FILE")"
        # The brain's own unit, and the three that update it and take an update back (see
        # scripts/update_brain.sh), all root's so the brain can't change them.
        for template in "$BRAIN_SERVICE_TEMPLATE" "${PROJECT_DIRECTORY}/nova-update.service" \
            "${PROJECT_DIRECTORY}/nova-update.path" "${PROJECT_DIRECTORY}/nova-takeback.service"; do
            sed -e "s|__PROJECT_DIRECTORY__|${PROJECT_DIRECTORY}|g" -e "s|__USER__|${SERVICE_USER}|g" \
                -e "s|__HOME__|${SERVICE_HOME}|g" "$template" \
                | root_do tee "${unit_directory}/$(basename "$template")" > /dev/null
        done
        # The folders must be there for the service's sandbox to start, and the update
        # folder for the updater's path unit to watch.
        as_user mkdir -p -m 700 "$CONFIG_DIRECTORY" "${NOVA_DATA:-${SERVICE_HOME}/.local/share/nova}"
        as_user mkdir -p -m 700 "${NOVA_DATA:-${SERVICE_HOME}/.local/share/nova}/update"
        root_do systemctl daemon-reload
        root_do systemctl enable -q "$BRAIN_SERVICE_NAME"
        root_do systemctl enable -q --now nova-update.path
        note_rooted units
        done_ "Installed as the ${BRAIN_SERVICE_NAME} service, with its updater"
        return
    fi
    mkdir -p "$(dirname "$SERVICE_FILE")"
    sed -e "s|__PROJECT_DIRECTORY__|${PROJECT_DIRECTORY}|g" -e "s|__PYTHON__|${PYTHON}|g" \
        "$SERVICE_TEMPLATE" > "$SERVICE_FILE"
    # An install from before has its unit as a file of the old name. While that is still a unit
    # of its own it is stopped (update.sh has stopped it already) and loses its boot link, as
    # systemd won't take a running unit as another's second name. Then the file becomes a link
    # to the new one in one step, so there is never a moment with no unit of the old name: code
    # from before - the update script carrying out this very update among it - restarts Nova by
    # that name, whatever fails after this. The link is kept for good; the unit's Alias= has
    # enable keep it.
    if [ "$(satellite_service)" = "$OLD_SERVICE_NAME" ]; then
        systemctl --user disable -q --now "$OLD_SERVICE_NAME" || true
    fi
    ln -sfn "$SERVICE_FILE" "$OLD_SERVICE_FILE"
    systemctl --user daemon-reload
    systemctl --user enable -q "$SERVICE_NAME"
    # Lingering lets a user service start at boot without anyone logging in - the
    # whole point on a headless Pi. Setup notes when it was the one to switch it on, so
    # uninstall.sh switches it off then and only then: it may have been on for something else.
    # An update runs this too, but never notes it - on a Pi set up before the note, lingering
    # is already on, and was setup's or the user's, which nothing can now tell apart.
    if ! loginctl show-user "$USER" -p Linger 2> /dev/null | grep -q "yes"; then
        sudo loginctl enable-linger "$USER"
        if [ "$SETTING_UP" = true ]; then
            mkdir -p -m 700 "$CONFIG_DIRECTORY"
            echo "Nova's setup switched lingering on for ${USER}; uninstall.sh switches it off again." \
                > "${CONFIG_DIRECTORY}/lingering-by-setup"
        fi
    fi
    done_ "Installed as the ${SERVICE_NAME} user service"
}

# Asks whether to stop the brain's service on a machine which was a brain and is a
# satellite now (bash setup.sh --satellite). Its role file is rewritten, but the service
# stays enabled and running, and update.sh never looks at it again - so it would go on
# using the machine, and start at every boot. It's asked, not done, as the brain may be
# wanted again, and the answer starts as no.
offer_to_disable_brain() {
    if [ ! -f "$BRAIN_SERVICE_FILE" ]; then
        return
    fi
    # Left behind by a disable which was done by hand, there's nothing to ask about.
    if ! systemctl is-enabled -q "$BRAIN_SERVICE_NAME" 2> /dev/null && ! systemctl is-active -q "$BRAIN_SERVICE_NAME" 2> /dev/null; then
        return
    fi
    step "The brain's service"
    echo "  This machine was a brain, and ${BRAIN_SERVICE_NAME} is still set to run here beside the"
    echo "  satellite. Its settings and data are kept whichever you choose."
    if [ "$(ask "Stop it and keep it from starting at boot? (y/n)" "n")" = "y" ]; then
        if root_do systemctl disable -q --now "$BRAIN_SERVICE_NAME"; then
            done_ "Stopped, and no longer starting at boot"
        else
            problem "Couldn't stop it - run 'sudo systemctl disable --now ${BRAIN_SERVICE_NAME}' yourself."
        fi
    else
        skipped "Left as it is - to stop it later: sudo systemctl disable --now ${BRAIN_SERVICE_NAME}"
    fi
}

# Says, at the end of the brain's setup, how the tailnet reaches it: the satellites and the
# settings page both come in through Tailscale, and the page lets in only the logins in
# settings_page.allow. The two serve lines are given, never run: each changes what this
# machine offers the network.
say_how_to_reach_the_brain() {
    local sudo="" name=""
    [ "$(id -u)" = 0 ] || sudo="sudo "
    if ! command -v tailscale > /dev/null || ! tailscale status > /dev/null 2>&1; then
        problem "Tailscale isn't set up on this machine yet, so nothing can reach the brain until it is. Install it and sign in (https://tailscale.com/download), then run this again for what's next."
    else
        echo "Let the tailnet reach Nova: run these two, which setup leaves to you (the second needs"
        echo "HTTPS certificates on, in Tailscale's admin page, under DNS):"
        echo "                            ${sudo}tailscale serve --bg --tcp 10400 tcp://localhost:10400"
        echo "                            ${sudo}tailscale serve --bg --https=443 http://127.0.0.1:8765"
        # The machine's full name on the tailnet, which the page's certificate is for - only
        # as Tailscale gives it.
        name=$(tailscale status --json 2> /dev/null \
            | python3 -c 'import json, sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))' 2> /dev/null) || name=""
        if [[ "$name" =~ ^[A-Za-z0-9.-]+$ ]]; then
            echo "The settings page:          https://${name} on any of your devices"
        else
            echo "The settings page:          https:// and this machine's full name on your tailnet - tailscale serve status shows it"
        fi
    fi
    # Asked when the settings were written, but it may have been left blank, or the file was
    # already there.
    if ! "$PYTHON" -I -c 'import sys, yaml; settings = yaml.safe_load(open(sys.argv[1])) or {}; sys.exit(not (settings.get("settings_page") or {}).get("allow"))' \
        "$SETTINGS_FILE" 2> /dev/null; then
        problem "No Tailscale login is let in to the settings page yet. Add yours to settings_page.allow in ${SETTINGS_FILE}, as the brain's user, then restart Nova:"
        echo '                            settings_page:' >&2
        echo '                              allow: ["you@example.com"]' >&2
    fi
}

# What to do next, said at the end of setup, where it's seen.
say_whats_next() {
    # Whoever reads these may be root, whose commands would otherwise write the brain's
    # passwords and tokens under /root, where its service never looks.
    local as_user_hint=""
    if [ "$(id -u)" = 0 ] && [ "$SERVICE_USER" != "root" ]; then
        as_user_hint="runuser -u ${SERVICE_USER} -- "
    fi
    echo ""
    echo "Done. Settings: ${SETTINGS_FILE} · keys: ${SECRETS_FILE}"
    # Said again here, at the end, where it's seen - a satellite with no password
    # restarts every few seconds, and is only ever told it can't reach the brain.
    if [ "$ROLE" = "satellite" ] && ! grep -qE "^NOVA_BACKEND_TOKEN=.+" "$SECRETS_FILE" 2> /dev/null; then
        problem "The satellite won't start until it has its password - see Keys above. Once you have it, run 'bash ${PROJECT_DIRECTORY}/setup.sh --new-password'."
    fi
    # The same for the brain's Claude key, under either of the names Nova reads it by.
    if [ "$ROLE" = "brain" ] && ! grep -qE "^(ANTHROPIC_API_KEY|Claude_API_Key)=.+" "$SECRETS_FILE" 2> /dev/null; then
        problem "Nova can answer only its built-in commands until it has a Claude API key - see Keys above. Add it on the settings page, under Keys - or after ANTHROPIC_API_KEY= in ${SECRETS_FILE}, then restart Nova."
    fi
    if [ "$ROLE" = "brain" ]; then
        say_how_to_reach_the_brain
        echo "Let a satellite in:         on the settings page, under Satellites - or"
        echo "                            cd ${PROJECT_DIRECTORY} && ${as_user_hint}venv/bin/python backend.py add-satellite NAME"
        echo "For Spotify, sign in on the settings page, under Music."
        echo "Watch it working:           journalctl -u ${BRAIN_SERVICE_NAME} -f"
    else
        echo "Watch it working:           journalctl --user-unit ${SERVICE_NAME} -f"
    fi
    # A satellite is updated by its brain, which puts its own version back on one updated
    # by hand - so update.sh is offered on the brain alone.
    if [ "$ROLE" = "brain" ]; then
        echo "Later, to update:           press Update Nova on the settings page, under Updates - or run: $([ "$(id -u)" = 0 ] || echo "sudo ")bash ${PROJECT_DIRECTORY}/update.sh"
    else
        echo "Later, to update:           press Update Nova on the settings page, under Updates - the brain updates each satellite itself"
    fi
}

main() {
    local renewing=false
    SETTING_UP=true
    for argument in "$@"; do
        case "$argument" in
            --new-password) renewing=true ;;
            --yes) ASSUME_YES=true ;;
            --no-spotify) WITH_SPOTIFY=false ;;
            --no-service) WITH_SERVICE=false ;;
            --brain) ROLE="brain" ;;
            --satellite) ROLE="satellite" ;;
            *) echo "Unknown option: ${argument} (see the top of setup.sh)" >&2; exit 1 ;;
        esac
    done
    if [ "$renewing" = true ]; then
        # Alone, as it changes nothing else - "--new-password --brain" would otherwise
        # quietly ignore the --brain.
        if [ $# -ne 1 ]; then
            problem "--new-password is used on its own: bash setup.sh --new-password"
            exit 1
        fi
        new_password
        return
    fi

    decide_role
    echo "Installing Nova's ${ROLE} in ${PROJECT_DIRECTORY}"
    check_system
    install_system_packages
    note_rooted packages
    run_steps install_python_packages save_role write_settings write_secrets download_models
    if [ "$ROLE" = "satellite" ]; then
        offer_to_disable_brain
        find_wake_word_model
        write_asound_conf
        install_raspotify
    fi
    if [ "$WITH_SERVICE" = true ]; then
        install_service
        if [ "$ROLE" = "brain" ]; then
            root_do systemctl restart "$BRAIN_SERVICE_NAME"
        else
            systemctl --user restart "$SERVICE_NAME"
        fi
    else
        step "Starting at boot"
        skipped "Left out (--no-service) - run it by hand with: $([ "$(id -u)" = 0 ] && [ "$SERVICE_USER" != "root" ] && echo "runuser -u ${SERVICE_USER} -- ")${PYTHON} ${PROJECT_DIRECTORY}/$([ "$ROLE" = "brain" ] && echo backend.py || echo satellite.py)"
    fi

    say_whats_next
}

# Run, unless update.sh or uninstall.sh is only borrowing the steps above.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    main "$@"
fi
