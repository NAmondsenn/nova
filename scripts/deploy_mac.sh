#!/bin/bash
# The author's own deploy, from his workshop machine: installs, or updates, Nova's
# satellite on his Mac over ssh. It stays only until his machines are on the installers;
# a Mac is installed with scripts/mac/setup.sh.
#
#   bash scripts/deploy_mac.sh
#
# What it sends is the commit the brain is running (the brain's own checkout), never work in
# progress here, so the protocol always matches the brain's. It reads that commit, refuses
# unless this repository has it, and stops at once, saying so, if the Mac can't be reached,
# as it is often asleep or away. Then it makes an archive of the commit and copies it to the
# Mac. There it notes whether Nova is running (Nova.app's executable, or Python running the
# launcher or the satellite, as when Nova.app is a script) and whether this is a
# first install, sends the launchers SIGTERM, which gives the satellite its clean-up, waits up
# to 15 s for every Nova process to end, and runs scripts/mac/install.sh. Then it starts the
# deploy's LaunchAgent (the id Nova.app goes by, then .start) with the new code only if Nova
# was running or this is a first install, and there is a password for it to use: Nova which
# was quit stays quit, with the new code ready for its next start. The Mac's password for
# the brain (config/.env) is never touched, and nothing is sent to the Mac but the code.
#
# This is now for the first install, and for mending a Mac whose update needs it (the page
# says so, with this command); Update Nova on the settings page does the rest.
#
# Each run is the user's own named job: it replaces the code on the Mac and restarts the
# satellite there if it was running.

set -euo pipefail

repo=$(git -C "$(dirname "$0")/.." rev-parse --show-toplevel)

commit=$(ssh nova 'sudo -n -u nova git -C /home/nova/Home-Assistant rev-parse HEAD' | tr -d '\r\n')
if ! [[ "$commit" =~ ^[0-9a-f]{40}$ ]]; then
    echo "The brain's commit wasn't a commit id: '${commit}'" >&2
    exit 1
fi
if ! git -C "$repo" cat-file -e "${commit}^{commit}" 2>/dev/null; then
    echo "The brain runs ${commit}, which this repository doesn't have: fetch it first (it is not here, so it isn't sent)." >&2
    exit 1
fi

if ! ssh -o BatchMode=yes -o ConnectTimeout=5 mac true; then
    echo "The Mac can't be reached (asleep, or off Tailscale), so nothing was deployed." >&2
    exit 1
fi
echo "Deploying the brain's commit ${commit:0:10} to the Mac"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git -C "$repo" archive --format=tar -o "$work/nova.tar" "$commit"
scp -q "$work/nova.tar" mac:/tmp/nova-deploy.tar

# Run on the Mac by its own bash, 3.2, with the commit as its one argument. The code is
# unpacked first, so the stop is scripts/mac/stop_nova.sh from the code being installed, the
# one update_mac.sh uses too. Everything running is stopped before installing, so pip doesn't
# replace packages a running satellite has loaded: the launchers are sent SIGTERM, which they
# pass to the satellite and then end with 0, so launchd doesn't start them again; anything of
# Nova's still there after 15 s (a satellite whose launcher was gone) is sent SIGTERM too and
# given 12 s more, and if even that stays, the deploy stops before installing. An install
# which fails says whether Nova was stopped for it. Whether anything was running, and whether
# satellite.py was there yet, is noted before anything is stopped. Then it installs, and
# starts the deploy's LaunchAgent (never the logon one, whose start the launcher takes for a
# login) as above.
ssh mac bash -s -- "$commit" <<'MAC'
set -euo pipefail
commit="$1"
base="$HOME/Library/Application Support/Nova"
app="$base/app"
src=/tmp/nova-deploy
rm -rf "$src"
mkdir "$src"
tar -xf /tmp/nova-deploy.tar -C "$src"
if [ ! -f "$src/scripts/mac/stop_nova.sh" ]; then
    echo "The brain's commit is too old for this deploy_mac.sh (it has no scripts/mac/stop_nova.sh), so nothing was deployed." >&2
    exit 1
fi
# nova_running and stop_nova.
. "$src/scripts/mac/stop_nova.sh"
first_install=no
if [ ! -f "$app/satellite.py" ]; then first_install=yes; fi
was_running=no
if nova_running; then was_running=yes; fi

if [ "$was_running" = yes ]; then
    if ! stop_nova; then
        echo "Nova is still running, so nothing was installed" >&2
        exit 1
    fi
fi

if ! bash "$src/scripts/mac/install.sh" --source "$src"; then
    if [ "$was_running" = yes ]; then
        echo "The install failed, and Nova was stopped for it, so Nova is stopped now: fix it and deploy again, or open Nova.app" >&2
    else
        echo "The install failed; Nova wasn't running, so nothing was stopped" >&2
    fi
    exit 1
fi
printf '%s\n' "$commit" > "$app/COMMIT"
if [ "$was_running" = yes ] || [ "$first_install" = yes ]; then
    if [ -f "$base/config/.env" ]; then
        echo "Starting Nova"
        if ! start_nova_checked "$HOME/Applications/Nova.app"; then
            echo "Nova didn't start: the code is installed, so open Nova.app by hand"
        fi
    else
        echo "No config/.env yet, so Nova is not started: add NOVA_BACKEND_TOKEN, then open Nova.app"
    fi
else
    echo "Nova wasn't running, so it is left stopped"
fi
rm -f /tmp/nova-deploy.tar
rm -rf "$src"
echo "Done"
MAC

echo "Deployed ${commit:0:10}."
