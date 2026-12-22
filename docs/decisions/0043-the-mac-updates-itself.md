# 0043: The Mac updates itself

30 November 2026 · Status: In use · Asked for by the user in chat (0040's one press left the Mac out, and it still needed updating by hand)

**Context.** Decision 0040 made "Update Nova" bring the brain, the Pi and the PC to the brain's commit, each taking itself back if the new code won't reconnect. The Mac was left out: its satellite said it couldn't be updated, the brain listed it as "own deploy", and the page said "Updated by its own deploy". The only way to update it was the deploy script, a separate job to remember, run while the Mac is often asleep. He wanted the Mac in the same scheme: one press, and the Mac updates when it next can. One thing stood in the way. macOS ties the microphone, Accessibility and Automation grants to the app's signature, and an ad hoc signature changes with every build, so every update which rebuilt Nova.app would have cost him the grants.

**What he decided.** He picked B, a signing certificate of Nova's own, over A (accept the grants being asked again and show a note on the page). Then, asked about the rest: "i just want the update button to work, and for this to be done properly. just go for it". So every how below is the builder's choice, and the spec lists them.

1. **The Mac updates like the PC.** The brain sends a zip, the satellite proves it, waits until it is free, and hands off to an installer which outlives it. The hold, the music hand-over, the failed-version memory, the retry and the give-up are 0040's, unchanged. The frozen messages are untouched ("zip" was already a format).
2. **Nova.app is signed with a certificate of Nova's own**, so a rebuild or a take-back keeps the microphone, Accessibility and Automation grants.
3. **He is there for the first time only.** The certificate is made by a deploy, with him at the Mac, never by an update.
4. **`deploy_mac.sh` stays,** for the first install and for mending a Mac whose update needs him.

**What was built.** One commit per task (the first lines are the commits' own).

- **Task 0, the proof the certificate works.** On the real Mac, over ssh, with no dialog: two differently-coded builds under one certificate have the same designated requirement, and the second satisfies the first's, which is what macOS checks for a grant. The flags which worked are in the ledger. Whether the real grants survive is a hand check (see "Setting it up").
- **Task 1, "The Mac says it takes a zip".** `update_format()` says "zip" on a Mac with a `COMMIT` file; the override in `satellite.py` goes. A Mac on old code still says nothing, so the page keeps saying "Updated by its own deploy" until the bootstrap deploy.
- **Task 2, "A Mac's update goes to its update agent".** `install_mac_zip` unpacks the zip, copies the running `update_mac.sh` and `stop_nova.sh` into the update folder, writes `job.json` and kickstarts the LaunchAgent `<id>.update` (`<id>` being the bundle id in use). With no agent it refuses with needs-you and `bash scripts/deploy_mac.sh`. `installer_running` reads the agent's state from `launchctl print`.
- **Task 3, "install.sh signs Nova.app with Nova's own certificate".** `install.sh` makes the certificate and its keychain on a deploy, signs with it, writes and loads the update agent, and takes `--from-update`. The app mark covers the signing identity, and which certificate it is (its SHA-1), so a deploy which made a new one rebuilds Nova.app then, with him there, not in a later update. A fix after review: an update on a Mac which lost half its keychain exits 3 rather than re-signing.
- **Task 4, "update_mac.sh installs the brain's zip on the Mac and takes it back".** The installer: hold, stop, snapshot, install, start, wait for the confirmation, and restore on failure. The stop moves into `scripts/mac/stop_nova.sh`, shared with the deploy. A fix after review ("Tidy update_mac.sh's edges after review") made the notes go back exactly as they were, the install's output reach the log as it runs, the deploy refuse a commit with no `stop_nova.sh`, and a missing Python say so.
- **Task 5, "Pin the Mac's row on the page".** Tests only: a needs-you with no command shows its why, and a Mac on new code is never "own deploy".
- **Task 6, this record,** the hand checks (199 to 211), 0040's choice 5 marked, the roadmap and the deploy script's header.

**Builder's choices** (each with why; the cost is the price of being wrong).

1. **The certificate lives in a keychain file of Nova's own** (`data/signing/nova-signing.keychain-db`), never his login keychain, with a random password in `config/signing-password` (mode 600). Why: signing never prompts, and works over ssh and from an unattended agent; nothing touches his keychain or the system's trust. Cost: the certificate is self-signed and untrusted by macOS, so it gives a stable signature and nothing else (no Gatekeeper, no notarisation); `find-identity` lists it as not trusted, and codesign signs with it by name anyway.
2. **The password never reaches a command line.** Every `security` command which takes it (create, import, set-key-partition-list, unlock) is fed on `security -i`'s standard input; `openssl` reads its export password from a file in a 700 folder. Why: `ps` shows command lines. Cost: Task 0 had to prove the quoting and the exit codes of `security -i` on the real Mac (paths with spaces work; a failing command returns non-zero).
3. **Only a deploy makes the certificate; an update never does.** Why: making a keychain unattended is the kind of dialog the anti-goals forbid, and a Mac must never flip between the two signatures by itself. Cost: a Mac whose deploy failed to make it stays ad hoc until the next deploy.
4. **A signing failure in an update is a take-back, never an ad hoc fallback.** The result is needs-you "Nova couldn't sign itself on the Mac, so the update was taken back." with `bash scripts/deploy_mac.sh`. Why: an ad hoc build would drop his grants with nobody there. Cost: a broken keychain stops updates until he runs the deploy. Every `codesign` runs under a 120 second limit, so a dialog can't stall an update for ever.
5. **A Mac marked ad hoc stays ad hoc in an update** (the `data/signing/adhoc` mark), even if a keychain exists. Why: the spec says never flip unattended, and moving it would lose the grants unannounced. Cost: such a Mac gets the page note "Nova.app was rebuilt, so the Mac needs its permissions again..." on each rebuilding update until a deploy moves it. The mark is written for the identity actually used, so a deploy which fell back to ad hoc tries the certificate next time.
6. **A half-lost keychain (the keychain without the password file, or the other way round) is never remade silently.** A deploy warns and goes ad hoc; an update keeps the certificate identity and, if a rebuild is needed, fails and takes back (exit 3), so nothing flips. With the keychain file itself gone, its certificate can't be read, so every update rebuilds and is taken back until the deploy, with the deploy named on the page. Cost: he runs the deploy to mend it, and no update reaches the Mac until he does. (Reading the certificate's SHA-1 from Nova's keychain, locked and off the search list, with no password, was checked on the Mac on 30 November.)
7. **The installer is a copy in the update folder, run by a third LaunchAgent,** `<id>.update` (Aqua, no run at load, no keep-alive, `AbandonProcessGroup`). Why: launchd kills what a job started when the job ends, so the installer can't be a child of the satellite, and replacing the app can't change a running script. The Mac's agent doesn't need to be elevated as the PC's does: everything it touches is his. Cost: one more LaunchAgent for macOS to list under Login Items.
8. **Timers count seconds actually waited** (loops of `sleep 1` or `sleep 2`), not the clock: the 10 minute hold and the 3 minute confirmation. Why: a Mac can sleep mid-install, and a clock would expire the moment it wakes. Cost: a Mac asleep through the window is held, not failed, and confirms or takes back after it wakes.
9. **The stop is shared.** `stop_nova.sh` is sourced by the deploy's remote part and by `update_mac.sh`, with the same patterns, waits (15 seconds, then 12 more) and messages the deploy had, so the two can't drift. If Nova won't stop, nothing is touched and nothing is started over it. The deploy now unpacks first, and refuses a commit which has no `stop_nova.sh`. Cost: an old deploy script run against a new commit, or the other way round, is refused with its reason.
10. **The take-back.** The snapshot (`previous`) holds `app` without the venv (rsync), Nova.app whole (ditto), the two marks and the notes as they were, and the whole venv only when `requirements-mac.txt` changed. Restoring uses `rsync --checksum`, as a restored file of the same size and second as the new one is skipped by the quick check; it reads every file of the venv, but only on a take-back after a package change. A failed take-back starts whatever is there and says needs-you with the deploy command. The snapshot is kept after the run, as the PC keeps its own, and the next update replaces it.
11. **The ad hoc note is added and taken back with the code.** `update_mac.sh` adds the "permissions again" note to the notes the new code reads only when `install.sh` printed `Nova.app rebuilt, signed: adhoc`, and drops it again on a take-back (the old Nova.app macOS knows is back). A certificate rebuild adds no note.
12. **Early failures are said in the log first** and then written as a result. `update_mac.sh` also traps HUP, INT and TERM before it touches anything, so a stop during the hold restarts a Nova it had stopped.
13. **`install.sh`'s output reaches `update_mac.log` as it runs** (through `tee`), with the exit code taken from the pipe, so a stuck install can be watched.

**Known limits** (none is worse than the deploy by hand).

- An update needs him logged in at the Mac, as Nova itself does.
- A log-out, shutdown or power loss mid-install has no take-back, as on the PC. A signal which arrives while `install.sh` runs is handled only when it finishes.
- The take-back restores code, Nova.app, the marks and the venv when its packages changed; not LaunchAgent files, the certificate or `libspeexdsp`. Today's installs write the same ones whatever the commit.
- A Mac asleep in the 3 minute window is held, not failed (choice 8).
- The certificate is self-signed and untrusted by the system: a stable signature only.
- A Mac which falls back to ad hoc signing loses its grants on each rebuild, and the page says so (choice 5).
- The first take-back restores a Nova.app which macOS must still honour the grants for; the designated requirement is the same, so it should, but only the hand checks prove it on a real Mac.
- A restore leaves behind a Nova.app which the failed install created where none existed; an update always follows a deploy, so this doesn't happen.
- The Mac isn't kept awake during an update.
- Not proved without the real Mac (hand checks 199 to 211): a LaunchAgent signing with no dialog (Task 0 proved it over ssh, not from an Aqua agent); `launchctl kickstart` of `<id>.start` from inside the update agent; `ditto` keeping the signature and the grants on a take-back; the grants themselves surviving a rebuild; macOS's `pgrep -f` and its openrsync with these arguments in a real take-back.

**On the real Mac (30 November and 1 December 2026).** Proved: the update agent signs with no dialog ("Nova.app rebuilt, signed: certificate" from an unattended update); `kickstart` from the agent; a signing failure taken back with its note and no ad hoc (check 208); no password in any process list or log (209); real updates, a take-back and a catch-up on reconnect. The grants survive a rebuild: a copy of Nova.app with a different fingerprint and the same designated requirement kept the microphone, Accessibility and Automation, asked by Nova's own process without a prompt. What check 203 first met was the move from ad hoc to the certificate, which costs each grant once, as foreseen, but shows only when Nova next uses it, and leaves Accessibility switched on in System Settings while no longer honoured: a stale entry. `tccutil reset Accessibility <id>`, then adding Nova again with + (not switching it off and on), mended it. Anyone moving a Mac from ad hoc to the certificate should do the same. Seen once: launchd's first start of the newly certificate-signed Nova.app failed (`OS_REASON_CODESIGNING`) though `kickstart` returned 0; the start is now checked and tried again (`start_nova_checked`).

**Hand checks (1 December 2026): all passed.** 199, 200, 201, 202, 203 (by a re-signed copy of Nova.app, asked as Nova itself), 205, 206 (the brain held the whole update for the conversation, so the Mac's own hold wasn't needed), 207, 208, 209, 210 and 211; 204 doesn't apply, as the Mac never fell back to ad hoc.

**Anti-goals** (a failure even if it works). All of 0040's, and: Nova on the Mac left connected but deaf because macOS dropped the microphone grant, with nothing on the page saying so; a dialog on the Mac (keychain, signing, Allow) while nobody is there, stalling an update; the signing key or its keychain password in the repo, the log, a command line or the chat; a Mac which flips between the certificate and an ad hoc signature without him there.

**How it went live.** On 1 December 2026, by Update Nova on the other machines and then by one last deploy to the Mac, which made its certificate; the microphone, Accessibility and Automation were allowed once more, and the updates tried that day, once mended, asked for none of them again.

**Since** (22 December 2026, before 1.0.0). The id in the agents' names is the one the installed Nova.app goes by, `io.github.namondsenn.nova` on a new install ([0041](0041-nova-on-the-mac-as-an-app.md)), and an update keeps it. `bash scripts/mac/setup.sh`, run on the Mac, has taken the deploy's place: it makes the certificate, and run again it mends a Mac whose certificate or agent has gone. When Nova.app was rebuilt without the certificate, the page now says what mends it: open Nova and allow the microphone, and under Accessibility remove Nova with the minus button and add it with +, or run the command it gives.

## Hand checks

The checks this was built against, each with what is on record of it. What every release repeats is in the [release checklist](../release-checklist.md), under the name given here.

- The deploy that set the Mac up to update itself: passed 1 December 2026; run once at the build, and the installer has replaced it.
- An update with Nova running on the Mac, asking nothing: passed 1 December 2026.
- The Mac asleep at the press updates itself when it wakes: passed 1 December 2026. Kept in the release checklist as U3.
- The note for a Mac that has to be allowed its permissions again: never needed, as the Mac never fell back to it.
- Nova quit at the press updates once it is opened again: passed 1 December 2026.
- A conversation at the Mac holds its update: passed 1 December 2026 by the brain's hold; the Mac's own marker wasn't seen.
- The Mac's row in each of its states: passed 1 December 2026.
- No secret in the Mac's update log, the brain's log or the Mac's list of processes: passed 1 December 2026.
- A deploy afterwards, which rebuilds nothing and asks nothing: passed 1 December 2026; the installer has replaced the deploy.
- A deploy after a take-back: passed 1 December 2026; the installer has replaced the deploy.

**Before changing the updater.** Each of these breaks an update on purpose, on a throwaway branch, so run them on a Mac you can spare, not in every release:

- An update that stops the Mac reconnecting: it takes its code back within about four minutes, says why, and the microphone and "close this" still work with no prompt: passed 1 December 2026.
- An update that rebuilds Nova.app keeps the microphone and Accessibility with no prompt: failed at first, then passed 1 December 2026 with a copy signed again.
- Signing from the update agent with nobody at the Mac, and with signing broken on purpose the update taken back with no unsigned copy: passed 1 December 2026.
