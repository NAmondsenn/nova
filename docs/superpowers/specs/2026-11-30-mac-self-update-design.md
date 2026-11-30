# The Mac updates itself: design

30 November 2026. Asked for in chat; he picked option B (Nova's own signing certificate) and then said "just go for it", so every how below that isn't marked as his is my call.

## Intent

Decision 0040 made "Update Nova" (the page button, or "update yourself" with approval) bring the brain, the Pi and the PC to the brain's commit, each taking itself back if the new code won't reconnect. The Mac was left out: its satellite says it can't be updated (`satellite.py`, `update_format = None if _on_mac()`), the brain lists it in `OWN_DEPLOY`, and the page says "Updated by its own deploy". The only way to update it is `bash scripts/deploy_mac.sh` from CT 109, which is a separate job he has to remember, and the Mac is often asleep when he does. He wants the Mac in the same scheme: one press, and the Mac updates when it next can, with a take-back, as the PC does with `update_pc.ps1`. 0040's spec already said: "The Mac, when it exists, fits the same scheme with only a self-installer of its own."

## Goals

- The Mac takes the brain's offer like the PC: it receives a zip, proves it with the HMAC proof, waits until it is free, hands off to an installer which outlives the satellite, and ends on the brain's commit or back on its old code.
- A Mac that was asleep or away catches up when it reconnects, with no press (0040 already does this for any satellite that says it can update).
- The page shows the Mac like the others: version, state, "Last updated" or "Last tried", needs-you with its command. "Updated by its own deploy" no longer appears for a Mac on the new code.
- Updates never cost him the microphone or Accessibility grants: Nova.app is signed with a stable certificate of Nova's own, so a rebuild or a take-back keeps them (his pick, option B).
- `deploy_mac.sh` stays, for the first install and for mending a Mac whose update needs him.

## Non-goals

- No change to how the brain, the Pi or the PC update, or to the frozen messages (0040 rule 8). "zip" is already a format the protocol knows.
- No Apple Developer ID, notarisation or Gatekeeper trust: the certificate is only for a stable signature.
- No automatic first install, and no self-update of a Mac on code from before this work: the one deploy which installs this is his named job.
- The Mac's own sleep is not prevented during an update (see Constraints for how sleep is handled).

## Anti-goals (a failure even if it works)

All of 0040's, plus:
- An update which leaves Nova on the Mac connected but deaf, because macOS dropped the microphone grant, with nothing on the page saying so.
- A dialog on the Mac (keychain, signing, Allow) while nobody is there, that stalls an update.
- The signing key or its keychain password in the repo, the log or the chat.

## Constraints

- The Mac: macOS 27.0.1, Apple silicon, bash 3.2, python.org 3.13, Command Line Tools present, `/usr/bin/git` present but Nova's install is not a clone. Install layout as `scripts/mac/install.sh` makes it: `~/Library/Application Support/Nova/{app,config,data}`, `~/Applications/Nova.app`, LaunchAgents `uk.amondsen.nova` (logon) and `uk.amondsen.nova.start` (deploy). It is on 1b75006 today.
- Nova runs only in his GUI session (Aqua). An update can only run while he is logged in, which is also the only time the satellite is connected to be offered one.
- launchd kills the processes a job started when the job ends, so the installer cannot be a child of the satellite or the launcher.
- macOS keys TCC grants (microphone, Accessibility, Automation) to the app's designated requirement. An ad-hoc signature's requirement is its cdhash, which changes with every build. A certificate-signed app's requirement is its identifier plus the certificate, which survives rebuilds.
- Sleep: a Mac can sleep mid-install. Timers in the installer count seconds actually waited (a loop of `sleep 1`), as `update_satellite.sh` does, so the 3-minute confirmation and the 10-minute hold don't expire the moment it wakes.
- CT 109 load limits for every test run (memory note ct109-load-limits). The Mac is often asleep: anything needing it is a named job for him.

## Approaches

1. **Copy the PC's setup (chosen).** The brain sends a zip; the satellite unpacks it into the update folder and kickstarts a third LaunchAgent, `uk.amondsen.nova.update`, which runs `scripts/mac/update_mac.sh`: snapshot, stop Nova, run the new code's `install.sh`, start Nova, wait for the confirmation, restore on failure. Reuses the zip, the proof, the hand-off and the page work the PC runs every day, and keeps the Mac's install layout.
2. **Make the Mac a git clone and reuse the Pi's bundle installer.** Changes where Nova lives on the Mac, and the Pi's installer leans on `systemd-run` and `update.sh`, so it would become a fork of it anyway. Rejected.
3. **A detached child of the satellite instead of a dedicated agent.** launchd kills it with the job it is replacing. The PC needed its own task for the same reason. Rejected.

Signing, chosen by him: **B, a certificate of Nova's own**, over A (accept the re-prompt and show a page note). My call on the how: the certificate lives in a keychain file of Nova's own, not his login keychain, so signing never prompts and works over ssh and from the update agent; A's page note stays as the fallback if the certificate can't be used.

## Design

### 1. The signing certificate

- `install.sh` makes it once, if it isn't there: a self-signed RSA 2048 certificate, common name "Nova Code Signing", extended key usage codeSigning, valid 20 years, made with macOS's `/usr/bin/openssl`, imported as a p12 into `data/signing/nova-signing.keychain-db`, a keychain made with `security create-keychain` and a random password in `config/signing-password` (mode 600). The keychain is never added to his search list or default; nothing touches the login keychain or the system trust settings. The private key never leaves that keychain; the temporary PEM and p12 are made in a `mktemp -d` folder and removed.
- `make_bundle` signs with `codesign --force --keychain <file> --sign "Nova Code Signing"` after `security unlock-keychain -p` from the password file (passed on stdin or via a file, never on a command line that `ps` would show; the builder chooses how and says why) and `security set-key-partition-list` so codesign gets the key without a dialog.
- **The certificate is only ever made by a deploy** (`install.sh` run by `deploy_mac.sh`, with him there), never by an update: an update runs `install.sh --from-update`, which never creates a keychain or certificate. (My call: making a keychain unattended is the kind of dialog the anti-goals forbid, and a Mac must never flip between the two signatures.)
- In a deploy, if making or using the certificate fails, Nova.app is signed ad hoc as today, `install.sh` warns, and a mark `data/signing/adhoc` notes it. A later deploy tries the certificate again (he is there to allow the grants).
- In an update (`--from-update`): on a Mac with the certificate, a failure to unlock or sign with it is a **failed install**: `update_mac.sh` takes the code back and reports needs-you "Nova couldn't sign itself on the Mac, so the update was taken back." / `bash scripts/deploy_mac.sh`. It never falls back to ad hoc, which would cost the grants unattended. On a Mac marked `adhoc`, it stays ad hoc and the fallback page note (below) applies when Nova.app was rebuilt.
- Changing from ad hoc to the certificate changes the signature once: that rebuild happens in the bootstrap deploy, while he's at the Mac, and he allows the microphone and Accessibility once more. From then on, rebuilds keep the grants.
- The app mark (`venv/nova-app.sha256`) also covers the signing identity, so the bootstrap deploy rebuilds Nova.app even though the launcher didn't change.
- **Task 0 proves it on the Mac before anything else is built** (his named job): build a throwaway app twice with different code under the certificate, grant it each grant Nova depends on, and show the second build still has every one: the **microphone** (`AVCaptureDevice.authorizationStatus(for: .audio)` is authorized, and a second of audio isn't silent), **Accessibility / Input Monitoring** for the shortcut (`AXIsProcessTrusted()` true, and `CGPreflightListenEventAccess()` true if mac_hotkey uses a listen-only tap), and **Automation of System Events** (an `osascript` to System Events succeeds without a prompt), with no dialog during the second build's run. A stale Accessibility entry stays ticked in System Settings but stops working, so the check is the API's answer, never the tick. Pass only if all three survive; a partial result counts as a fail. On a fail the design drops to A: no certificate, and the page note always applies on a rebuild.

### 2. The hello

- `code_version.update_format()` says "zip" on a Mac with a `COMMIT` file, as on Windows. The `_on_mac()` override in `satellite.py` goes.
- A Mac on old code keeps saying nothing, so the brain keeps showing it as `own_deploy` with "Updated by its own deploy" until the bootstrap deploy. `OWN_DEPLOY` stays for that.

### 3. Receiving and handing off (`voice_assistant/update_install.py`)

- The satellite's dispatch picks the installer by platform as well as format: "zip" on Windows is `install_zip` (the PC's), "zip" on a Mac is a new `install_mac_zip`.
- `install_mac_zip` checks the zip's commit, unpacks it into `<update folder>/new` (the shared `unpack_zip`), copies the running code's `scripts/mac/update_mac.sh` and the shared stop function into the update folder, writes `job.json` `{version, previous, source}`, and runs `launchctl kickstart gui/<uid>/uk.amondsen.nova.update`. If the agent isn't loaded, it refuses with needs-you "The Mac has no update agent yet, so it needs one deploy by hand." / `bash scripts/deploy_mac.sh`. Anything it fails at is cleaned up, as `install_zip` does.
- `installer_running` for the Mac reads `launchctl print gui/<uid>/uk.amondsen.nova.update`: `state = running` is True, a loaded agent in any other state is False, no answer is None. The PC's and Pi's checks are untouched.
- Hold, music hand-over, failed-version memory, retry, the give-up after the installer ended: all 0040's, unchanged.

### 4. The update agent

- `install.sh` writes `~/Library/LaunchAgents/uk.amondsen.nova.update.plist`: Aqua, Interactive, no RunAtLoad, no KeepAlive, `AbandonProcessGroup` true, running `/bin/bash <update folder>/update_mac.sh` (the copy in the update folder, not the app's, so replacing the app can't change it mid-run), stdout and stderr to `<update folder>/update_mac.log`. It is bootstrapped if launchd hasn't it, as the `.start` agent is.
- The PC's equivalent had to run elevated; the Mac's doesn't, as everything it touches is his.

### 5. The installer (`scripts/mac/update_mac.sh`)

Mirrors `update_pc.ps1` step for step, in bash 3.2:

1. Read `job.json` (by `python3 -I` from the venv, with the values as arguments, never in code). Note whether Nova is running.
2. Wait on `hold` every 2 s, up to 600 s of waited seconds, then go ahead.
3. Stop Nova as `deploy_mac.sh` does (SIGTERM to the launchers, 15 s, then to anything of Nova's, 12 s more). That stop moves into one shared file, `scripts/mac/stop_nova.sh`, sourced by both `deploy_mac.sh`'s remote part and `update_mac.sh`, so they can't drift. If Nova won't stop, fail without touching anything and start nothing over it.
4. Snapshot into `<update folder>/previous`: `app` without the venv (rsync), `~/Applications/Nova.app` whole, the venv's two marks, and the whole venv only when `requirements-mac.txt` differs from the venv's mark.
5. From here a failure restores. Run the new code's `scripts/mac/install.sh --source <new>` with stdin from `/dev/null`. Write `app/COMMIT`. Remove a stale `confirmed`.
6. Start Nova with `launchctl kickstart gui/<uid>/uk.amondsen.nova.start` (falling back to `open Nova.app`, as the deploy does), but only if it was running before or, as on the PC, always after an install: the satellite was running to receive the offer, so it was.
7. Wait up to 180 counted seconds for `confirmed` to hold the version. Done: exit, writing nothing (the new code writes its own result).
8. On failure: stop Nova, restore the snapshot (app, Nova.app, marks, venv if kept), write `COMMIT` back, write `failed.json` and `result.json` atomically, as the others do, start Nova. If the restore fails, start whatever is there and say needs-you `bash scripts/deploy_mac.sh`.
9. Traps on HUP, INT and TERM take the code back, as the Pi's does; a log-out or shutdown mid-update is a known limit, as on the PC.
10. Always: remove `new` and the extracted job.

Restoring Nova.app from the snapshot keeps the grants because the snapshot is signed with the same certificate; on the ad hoc fallback it doesn't, which the page note covers.

### 6. The page

- The Mac row behaves like the PC's: version, state, "Last updated"/"Last tried", needs-you command.
- Fallback only (ad hoc signing): when an update rebuilt Nova.app, the result carries a needs-you note "Nova.app was rebuilt, so the Mac needs its permissions again: open Nova on the Mac, allow the microphone, and turn Nova off and on again under Accessibility and Automation in System Settings." with no command, shown until the next result. `install.sh` says whether it rebuilt and how it signed; `update_mac.sh` passes that on in a `notes` file the new code reads, the way the Pi's `NOVA_UPDATE_NOTES` works.
- No new setting.

### 7. Bootstrap (his named jobs, in order)

1. Push main (with this merged), then press Update Nova, so the brain, Pi and PC are on it.
2. `bash scripts/deploy_mac.sh` with him logged in at the Mac: makes the certificate, rebuilds Nova.app signed with it, writes and loads the update agent. He allows the microphone and Accessibility once more.
3. Hand checks.

### 8. Record and checks

- Decision record **0042** "The Mac updates itself", in 0040's shape: what he decided (B), builder's choices, known limits.
- Hand checks numbered from the highest in `docs/release-checklist.md` on main at merge time (192 today; another branch may add its own first). They cover at least: an update with Nova running; a Mac asleep at the press catching up on wake; the take-back (a commit whose satellite won't reconnect, on a throwaway branch, as checks 149 to 152 did); an update that changes `nova_launcher.swift` keeping the microphone, the shortcut (Accessibility) and sleep or shut down (Automation of System Events); a Mac with Nova quit (offline: catches up when opened); a busy Mac holding the restart; the page's Mac row in each state.

## Known limits

- An update needs him logged in at the Mac, as Nova itself does.
- A log-out, shutdown or power loss mid-install has no take-back (as the PC).
- The take-back restores code, Nova.app, marks and the venv when packages changed; not LaunchAgent files, the certificate or `libspeexdsp`. Today's installs write the same ones whatever the commit.
- A Mac asleep in the 3-minute confirmation window is held, not failed, since only waited seconds count; it confirms or takes back after it wakes.
- The certificate is self-signed and untrusted by the system. It is only for a stable signature, not for Gatekeeper.

## Settled after the builder check (my calls)

- The certificate is made only by a deploy; an update never makes one, and with the certificate a signing failure in an update is a take-back with needs-you, never an ad hoc fallback (see 1).
- Task 0 proves the microphone, Accessibility and Automation all survive a rebuild, by the APIs' answers; any one failing drops the design to A (see 1).

## Left to the builder

- How the keychain password reaches `security` without appearing in `ps`.
- Exact `codesign`/`security` flags, proven in Task 0 on the Mac.
- How `stop_nova.sh` is shared without changing `deploy_mac.sh`'s behaviour (its messages and exit codes stay).
- Test layout, mirroring `tests/test_update_install.py` and `tests/test_update_scripts.py` (run `update_mac.sh` under bash with stand-in `launchctl`, `rsync` where possible, on CT 109 or the Pi; the real run is on the Mac).
