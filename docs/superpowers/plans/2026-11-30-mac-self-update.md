# The Mac updates itself: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Update Nova brings the Mac to the brain's commit, with a take-back, like the PC; Nova.app is signed with a certificate of Nova's own so updates keep macOS's grants.

**Architecture:** The Mac says "zip" in its hello. The satellite unpacks the brain's zip into its update folder and kickstarts a third LaunchAgent, `uk.amondsen.nova.update`, which runs `scripts/mac/update_mac.sh`, a bash 3.2 twin of `scripts/windows/update_pc.ps1`. `install.sh` gains signing with a keychain of Nova's own (made only by a deploy) and a `--from-update` mode.

**Tech Stack:** Python 3.11+ (satellite), bash 3.2 (Mac scripts), launchd, `security`/`codesign`/`openssl` on macOS, pytest, node tests for the page.

**Spec:** `docs/superpowers/specs/2026-11-30-mac-self-update-design.md`. Background: `docs/decisions/0040-update-once-everything-updates.md`, `docs/decisions/0041-nova-on-the-mac-as-an-app.md`.

## Global Constraints

- Frozen messages unchanged (0040 rule 8); "zip" is an existing `UPDATE_FORMATS` value.
- Mac scripts: plain ASCII, bash 3.2 (`tests/test_mac_scripts.py::test_install_is_bash_3_2` covers every Mac script, add new ones to its list), no `grep -q` under pipefail.
- Waits count seconds actually waited (`sleep 1` / `sleep 2` loops), never wall-clock deadlines: confirm 180 s, hold 600 s looking every 2 s.
- Every result file written to a `.tmp` name and moved into place; `failed.json` and `result.json` both written on failure, same shape as `update_satellite.sh`'s `write_failure` (`version`, `ok: false`, `error` cut to 300, optional `needs_you` `[{why, command}]` each cut to 200).
- Never log or print the keychain password, a proof, a password or a nonce. The password never appears on a command line (`ps` shows those).
- The certificate and keychain are made only when `install.sh` runs without `--from-update`.
- Labels and names: `uk.amondsen.nova.update`, certificate common name `Nova Code Signing`, keychain `data/signing/nova-signing.keychain-db`, password file `config/signing-password` (mode 600), ad hoc mark `data/signing/adhoc`.
- Exact texts: needs-you no agent: why "The Mac has no update agent yet, so it needs one deploy by hand.", command `bash scripts/deploy_mac.sh`. Signing failed in an update: error and why "Nova couldn't sign itself on the Mac, so the update was taken back.", command `bash scripts/deploy_mac.sh`. Ad hoc rebuild note: why "Nova.app was rebuilt, so the Mac needs its permissions again: open Nova on the Mac, allow the microphone, and turn Nova off and on again under Accessibility and Automation in System Settings.", command empty. Take-back texts as `update_pc.ps1`'s ("The new code didn't reconnect to the brain within 3 minutes, so it was taken back.", "The install failed: {message}", "The new code couldn't be taken back." with command `bash scripts/deploy_mac.sh`).
- CT 109 load limits for every run: check `/proc/loadavg`, `nice -n 19 timeout 600`, one suite at a time, single worker, no repeat runs. Tests run on the Pi per `CLAUDE.md` (`pi_test.sh`), again with `TZ_OVERRIDE=UTC` for the whole suite.
- Anything run on the Mac is his named job. One commit per task, each with a test that fails on the old code.

## Review Focus

1. **The Mac sleeps mid-install** (lid shut during the 3-minute wait): expect no take-back on waking just because time passed; the counted-seconds loop pins it (Task 4 test `test_the_confirm_wait_counts_seconds_waited`).
2. **Nova won't stop** (a hung satellite ignoring SIGTERM): expect nothing installed, nothing started over it, a failed result (Task 4 `test_nova_which_wont_stop_changes_nothing`).
3. **The keychain can't be unlocked in an update** (password file gone or changed): expect take-back with the signing needs-you, never an ad hoc Nova.app (Task 3 `test_from_update_never_falls_back_to_ad_hoc`, Task 4 `test_a_signing_failure_takes_back_with_its_own_note`).
4. **The update agent isn't loaded** (Mac on this code but never deployed since, or launchd lost it): expect a refusal carrying the deploy command, nothing left in the folder (Task 2 `test_no_update_agent_needs_a_deploy_by_hand`).
5. **A `job.json` with a quote or space in a path** (Application Support has a space): expect it read as data and paths quoted throughout (Task 4 `test_paths_with_spaces_install_and_confirm`).

---

### Task 0: Prove the certificate keeps the grants (on the Mac, his named job)

Throwaway, nothing committed but a note in the ledger. Needs his sentence, for example "run the Mac signing test", and him at the Mac to allow the prompts once.

**Files:** scratch only: `<ledger>/spike/signing/` with `make_cert.sh`, `probe.swift`, `run.sh`.

- [ ] **Step 1:** Write `make_cert.sh`: makes a keychain `~/nova-spike/spike.keychain-db` with a random password in `~/nova-spike/password` (mode 600), a self-signed RSA 2048 cert CN "Nova Spike Signing", EKU codeSigning, 20 years, by `/usr/bin/openssl`, imported as p12 with `-T /usr/bin/codesign`, then `security set-key-partition-list -S apple-tool:,apple:,codesign: -k <password>`. The password reaches `security` without appearing in `ps`: try `security unlock-keychain` reading it from stdin when given no `-p`; record which form works with no dialog.
- [ ] **Step 2:** Write `probe.swift`, a minimal app (bundle id `uk.amondsen.nova.spike`, `NSMicrophoneUsageDescription` set) that prints: `AVCaptureDevice.authorizationStatus(for: .audio)`, the RMS of one second of input, `AXIsProcessTrusted()`, and the exit status of `osascript -e 'tell application "System Events" to get name of first process'`. A build constant `BUILD` (1 or 2) is printed too, so the two builds differ in code.
- [ ] **Step 3:** `run.sh build 1`: compile, bundle, sign with the cert, open it; he allows the microphone, Accessibility (add it in System Settings) and Automation. Expected: authorized, RMS > 0, AX true, osascript 0.
- [ ] **Step 4:** `run.sh build 2` (different code, re-signed with the same cert, moved over the first), open it from the ssh session with no one touching the Mac. Expected: same four answers, no dialog. Record `codesign -d -r- ` output (the designated requirement) for both builds; they must match.
- [ ] **Step 5:** `run.sh cleanup`: removes the spike app, keychain and folder, and `tccutil reset All uk.amondsen.nova.spike`.
- [ ] **Step 6:** Record in the ledger: pass or fail per grant, the exact `security`/`codesign` flags that worked, the unlock form. **Any grant lost = the design drops to A**: stop and tell him before Task 3 (Task 3 then skips the certificate and always uses the ad hoc note).

### Task 1: The Mac says it takes a zip

**Files:**
- Modify: `voice_assistant/code_version.py` (`update_format`)
- Modify: `satellite.py:631` (drop the `_on_mac()` override)
- Test: `tests/test_code_version.py` (create if absent, else add), `tests/test_satellite.py`

**Interfaces:**
- Produces: `code_version.update_format(project) -> Optional[str]` is `"zip"` when `sys.platform` is `"win32"` or `"darwin"` and `<project>/COMMIT` exists; `"bundle"` for a git checkout first; else None.

- [ ] **Step 1: Failing tests:** `test_a_mac_install_with_a_commit_file_takes_a_zip` (monkeypatch `sys.platform` to `"darwin"`, tmp folder with `COMMIT` → `"zip"`); `test_a_mac_without_a_commit_file_takes_nothing` (→ None); in `test_satellite.py`, `test_the_mac_satellite_says_its_update_format` (with `_on_mac` True and `code_version.update_format` stubbed to `"zip"`, `Satellite(...).update_format == "zip"`).
- [ ] **Step 2:** Run them; expect the first and third to FAIL.
- [ ] **Step 3:** Implement: the platform test in `update_format`, and `self.update_format = code_version.update_format()` in `satellite.py`. Update the docstring.
- [ ] **Step 4:** Run `tests/test_code_version.py tests/test_satellite.py -k "update_format or zip"`; PASS.
- [ ] **Step 5:** Commit "The Mac says it takes a zip".

### Task 2: The satellite hands a Mac zip to the update agent

**Files:**
- Modify: `voice_assistant/update_install.py`
- Modify: `satellite.py` (the dispatch at the `install_zip` call, and the `installer_running` call in `_hold_while_busy`)
- Test: `tests/test_update_install.py`, `tests/test_satellite.py`

**Interfaces:**
- Consumes: `unpack_zip`, `zip_commit` (update_archive), `InstallRefused`, `_clean` pattern.
- Produces:
  - `MAC_SCRIPTS` (the running code's `scripts/mac`), `MAC_HELPER_FILES = ("update_mac.sh", "stop_nova.sh")`, `UPDATE_AGENT = "uk.amondsen.nova.update"`.
  - `install_mac_zip(project: str, folder: str, version: str, previous: Optional[str], archive: bytes, run: Callable = subprocess.run, uid: Optional[int] = None) -> None`: same steps and cleaning as `install_zip`, helper files from `MAC_SCRIPTS`, `job.json` `{version, previous, source}`, then `launchctl kickstart gui/<uid>/uk.amondsen.nova.update` (`uid` defaults to `os.getuid()`). A non-zero exit (agent not loaded) or an OSError raises `InstallRefused("The update agent couldn't be started.", {why: "The Mac has no update agent yet, so it needs one deploy by hand.", command: "bash scripts/deploy_mac.sh"})`.
  - `installer_running(update_format, version, run=subprocess.run, system: str = sys.platform)`: for `"zip"` with `system == "darwin"`, `_agent_running(run)` runs `launchctl print gui/<uid>/uk.amondsen.nova.update`: exit 0 and a line `state = running` → True; exit 0 otherwise → False; non-zero or no output → None. Pi and PC paths unchanged.
- Satellite: `install_mac_zip if _on_mac() else install_zip` for format "zip".

- [ ] **Step 1: Failing tests** in `tests/test_update_install.py`, mirroring the PC ones: `test_a_mac_zip_of_the_right_commit_is_unpacked_and_the_agent_kicked` (asserts `new/` holds the files, `job.json` equals `{"version": v, "previous": p, "source": <folder>/new}`, `update_mac.sh` and `stop_nova.sh` copied, the run stub saw `["launchctl", "kickstart", "gui/501/uk.amondsen.nova.update"]` with `uid=501`); `test_a_mac_zip_of_another_commit_is_refused_and_runs_nothing`; `test_no_update_agent_needs_a_deploy_by_hand` (stub exits 113; `refused.needs_you["command"] == "bash scripts/deploy_mac.sh"`; folder has no `new`, `job.json` or helpers); `test_the_mac_installer_runs_while_its_agent_is_running` parametrised over (`"state = running"`, 0) → True, (`"state = not running"`, 0) → False, ("", 113) → None. In `tests/test_satellite.py`: `test_a_mac_installs_a_zip_through_its_agent` (with `_on_mac` True, `install_mac_zip` is called and `install_zip` isn't).
- [ ] **Step 2:** Run; expect FAIL (no `install_mac_zip`).
- [ ] **Step 3:** Implement as the Interfaces say. Share the unpack-and-write steps with `install_zip` through one private helper rather than copying them; `_clean` takes the helper file names.
- [ ] **Step 4:** Run `tests/test_update_install.py tests/test_satellite.py -k "zip or installer or agent"`; PASS. Run all of `tests/test_update_install.py` too, to see the PC's tests unchanged.
- [ ] **Step 5:** Commit "A Mac's update goes to its update agent".

### Task 3: install.sh signs with Nova's own certificate, and has an update mode

**Files:**
- Modify: `scripts/mac/install.sh`
- Test: `tests/test_mac_scripts.py`

**Interfaces:**
- Produces: `install.sh --source <folder> [--from-update]`. Exit 0 installed; exit 3 = "couldn't sign with Nova's certificate" (only in `--from-update`, only when the keychain exists). On a rebuild of Nova.app it prints the line `Nova.app rebuilt, signed: certificate` or `Nova.app rebuilt, signed: adhoc` (Task 4 reads it). Writes and loads the update agent (see below).

- [ ] **Step 1: Failing tests** (text and function-level, as the file's others are, running functions under bash with stub `security`, `codesign`, `openssl`, `launchctl` on PATH where behaviour matters):
  - `test_the_certificate_is_made_only_without_from_update`: the function that makes it is only reached when `from_update` is no.
  - `test_the_keychain_password_never_reaches_a_command_line`: no `-p "$` or `-p $` with the password variable on any `security` line; the password is read from `config/signing-password` and given on stdin or by the form Task 0 recorded.
  - `test_the_password_file_is_made_600`.
  - `test_from_update_never_falls_back_to_ad_hoc`: with a keychain present and `codesign` stub failing, `--from-update` exits 3 and no `codesign --sign -` runs.
  - `test_a_deploy_falls_back_to_ad_hoc_and_marks_it`: same failure without `--from-update` signs ad hoc, writes `data/signing/adhoc`, exits 0; a later successful certificate signing removes the mark.
  - `test_the_app_mark_covers_the_signing_identity`: changing from ad hoc to certificate changes `app_hash`.
  - `test_the_update_agent_is_written_and_loaded`: plist label `uk.amondsen.nova.update`, `ProgramArguments` `/bin/bash` and `<data>/update/update_mac.sh`, `AbandonProcessGroup` true, no `RunAtLoad`, no `KeepAlive`, `StandardOutPath` and `StandardErrorPath` `<data>/update/update_mac.log`, `LimitLoadToSessionType` Aqua; bootstrapped when `launchctl print` fails, as `.start` is.
  - `test_a_rebuild_says_how_it_was_signed`.
  - Replace `test_install_signs_the_app_ad_hoc` with the above.
- [ ] **Step 2:** Run `tests/test_mac_scripts.py`; expect the new ones FAIL.
- [ ] **Step 3:** Implement with Task 0's recorded flags: `make_signing` (keychain plus certificate, temp PEM and p12 in `mktemp -d`, removed by trap), `sign_bundle` (unlock, `codesign --force --keychain <file> --sign "Nova Code Signing"`, else the rules above), the app mark includes the identity (`certificate` or `adhoc`), `--from-update` parsing, the update agent written by `write_agent` with a `write_update_plist`. If Task 0 dropped the design to A, `sign_bundle` is ad hoc only and the certificate functions aren't written.
- [ ] **Step 4:** Run `tests/test_mac_scripts.py`; PASS.
- [ ] **Step 5:** Commit "install.sh signs Nova.app with Nova's own certificate".

### Task 4: update_mac.sh, and one stop shared with the deploy

**Files:**
- Create: `scripts/mac/update_mac.sh`, `scripts/mac/stop_nova.sh`
- Modify: `scripts/deploy_mac.sh` (its remote part sources `stop_nova.sh` from the unpacked tar; messages and exit codes unchanged)
- Test: `tests/test_update_mac.py` (create), `tests/test_mac_scripts.py` (bash 3.2 list, deploy tests still pass)

**Interfaces:**
- Consumes: `install.sh --from-update` (exit 3, the "Nova.app rebuilt, signed:" line), `job.json`, `hold`, `confirmed`, `notes` in the update folder.
- Produces: `stop_nova.sh` defines `nova_running` and `stop_nova` (returns 1 if anything of Nova's still runs after 15 s plus 12 s), using `$HOME`-based `nova` and `app` paths and the same patterns as today's deploy. `update_mac.sh`, no arguments, run from the update folder (its own directory), environment overrides for tests only: `NOVA_CONFIRM_WAIT` (180), `NOVA_HOLD_MOST` (600), `NOVA_MAC_BASE` (`~/Library/Application Support/Nova`), `NOVA_MAC_APP_BUNDLE` (`~/Applications/Nova.app`).

Steps the script takes, in order (spec section 5): read `job.json` with the venv's `python3 -I` printing the three values NUL-separated; note running; wait on `hold`; `stop_nova` (failure: write failure "The install failed: Nova didn't stop", start nothing); snapshot `app` minus venv (rsync `--exclude venv`), Nova.app whole (`ditto`, which keeps the signature), the venv's `requirements-mac.sha256` and `nova-app.sha256`, and the whole venv when `requirements-mac.txt`'s hash differs; touched=yes; run `bash <source>/scripts/mac/install.sh --source <source> --from-update < /dev/null`; on "rebuilt, signed: adhoc" append the ad hoc note to `notes` (tab, empty command); write `app/COMMIT`; remove `confirmed`; `launchctl kickstart gui/<uid>/uk.amondsen.nova.start` else `open` the bundle; counted wait for `confirmed`; on failure restore, write `COMMIT` back, write failure, start Nova; traps on HUP INT TERM take back; always remove `new` and `job.json`.

- [ ] **Step 1: Failing tests** in `tests/test_update_mac.py`, running the script under bash with stubs on PATH (`launchctl`, `open`, `pgrep`, `pkill` logging their arguments; a stub `install.sh` inside the `new` folder whose behaviour each test sets; a fake venv `bin/python3` that is the real python) and a tmp `NOVA_MAC_BASE`/`NOVA_MAC_APP_BUNDLE`:
  - `test_an_install_that_confirms_writes_no_result` (the stub kickstart writes `confirmed`; no `result.json`, `COMMIT` is the new version, `.start` kicked once).
  - `test_no_confirmation_takes_everything_back` (`NOVA_CONFIRM_WAIT=2`: app files, Nova.app and `COMMIT` are the old ones, `result.json` and `failed.json` both hold the 3-minute text, Nova started again).
  - `test_a_failed_install_is_taken_back_with_its_last_line`.
  - `test_a_signing_failure_takes_back_with_its_own_note` (stub install exits 3: error and needs-you as Global Constraints).
  - `test_an_ad_hoc_rebuild_leaves_its_note` (stub prints the adhoc line: `notes` holds the note and a tab).
  - `test_the_venv_is_kept_only_when_the_packages_change`.
  - `test_nova_which_wont_stop_changes_nothing` (pgrep always finds: nothing replaced, nothing started, failed result).
  - `test_the_confirm_wait_counts_seconds_waited` (text test: no `date` arithmetic in the wait loops; loops count `sleep` iterations).
  - `test_a_hold_is_waited_on_then_gone_ahead_with` (`NOVA_HOLD_MOST=4`, hold present throughout: goes ahead after it).
  - `test_being_stopped_part_way_takes_it_back` (send TERM during the confirm wait).
  - `test_a_stale_confirmed_does_not_confirm`.
  - `test_paths_with_spaces_install_and_confirm` (base under a folder named `Application Support`).
  - `test_the_deploy_and_the_update_stop_nova_the_same_way` (both source `stop_nova.sh`; deploy's text no longer holds its own `pkill` patterns).
  - Add `update_mac.sh` and `stop_nova.sh` to `test_install_is_bash_3_2`.
- [ ] **Step 2:** Run `tests/test_update_mac.py`; FAIL (no script).
- [ ] **Step 3:** Write `stop_nova.sh` from `deploy_mac.sh`'s functions, then `update_mac.sh` in the order above, with a header comment in `update_pc.ps1`'s style; change `deploy_mac.sh` to unpack before stopping and source the shared stop.
- [ ] **Step 4:** Run `tests/test_update_mac.py tests/test_mac_scripts.py`; PASS.
- [ ] **Step 5:** Commit "update_mac.sh installs the brain's zip on the Mac and takes it back".

### Task 5: The page shows a Mac note with no command

**Files:**
- Modify (only if a test fails): `voice_assistant/updates.py`, `voice_assistant/web/settings.js`
- Test: `tests/test_updates.py`, `tests/web/settings_updates.test.mjs`

- [ ] **Step 1: Failing tests:** `test_a_needs_you_without_a_command_shows_its_why` (a satellite result with `needs_you [{why: <ad hoc note>, command: ""}]` gives state `needs_you`, reason the note, command None or empty); page test `a Mac needs-you with no command shows the why and no command line`; `test_a_mac_on_new_code_is_not_own_deploy` (hello with `updates: true`, `update_format: "zip"`, machine mac → state `current`/`behind`, never `own_deploy`).
- [ ] **Step 2:** Run; note which fail.
- [ ] **Step 3:** Fix only what fails; keep `OWN_DEPLOY` for a Mac on old code.
- [ ] **Step 4:** Run `tests/test_updates.py` and `node --test tests/web/settings_updates.test.mjs`; PASS.
- [ ] **Step 5:** Commit "The page shows a needs-you with no command" (or, if nothing failed, commit the tests alone as "Pin the Mac's row on the page").

### Task 6: Record 0042, the checks, the whole suite

**Files:**
- Create: `docs/decisions/0042-the-mac-updates-itself.md` (0040's shape: context, his decision B, builder's choices with Task 0's result, known limits from the spec, anti-goals, setting it up)
- Modify: `docs/release-checklist.md` (checks numbered from the highest on main, 193 today), `docs/roadmap.md` (0042), 0040's choice 5 line "the Mac says none until it has an installer" gets "(until 0042)", `scripts/deploy_mac.sh` header (first install and mending only)

- [ ] **Step 1:** Write the record and the checks: an update with Nova running; the Mac asleep at the press catching up on wake; a take-back with a throwaway commit whose satellite won't reconnect; an update changing `nova_launcher.swift` keeping the microphone and "close this" (Automation, which only shut down and restart use, is never said as a check); Nova quit (catches up when opened); a busy Mac holding the restart; the Mac row in each state; the bootstrap deploy asking for the grants once.
- [ ] **Step 2:** Whole suite on the Pi, London then `TZ_OVERRIDE=UTC`, under the load limits; ruff; `node --test tests/web/`. Expected: all pass, same skips as main.
- [ ] **Step 3:** Commit "0042: the Mac updates itself".

### After the build (his named jobs, in order)

1. Push main with this merged; he presses Update Nova (brain, Pi, PC onto it; the Mac still says own deploy).
2. `bash scripts/deploy_mac.sh` with him at the Mac: certificate made, Nova.app rebuilt with it, update agent loaded; he allows the microphone, Accessibility and Automation once.
3. The hand checks from Task 6.
