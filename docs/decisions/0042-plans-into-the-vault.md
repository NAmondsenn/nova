# 0042: Plans into the vault

28 November 2026 · Status: In use · Asked for by the user in chat, the design approved ("yes go for it")

**Context.** Piece 1 of conversation mode (decision 0039) lets him talk a plan through by voice with his hands busy, and hands what was said to an `ended` step which did nothing, so the plan was let go when the conversation ended. He wants the plan written up as a note in his work vault (his vault's private repository, an Obsidian vault edited from his PC and from CT 109), and somewhere he can see his plans from anywhere. The last Nova feature before the polish pass and v1.

**What he decided.**

1. **Nova offers once, and writes on a yes or his own word** (the second of three: his word only, Nova offers, or every planning conversation). Once a plan has taken shape Nova offers once, in its own words (something like "Want me to write that up?"), as the conversation prompt asks it to rather than with a fixed sentence; after a no it doesn't ask again, but "write that up" still works.
2. **Written as it goes, after each turn, by the bigger model.** My proposal was to write at the end; he changed it so that a cut-off loses nothing. The note is rewritten whole after each turn Nova answers, on the conversation's bigger model (Sonnet 5.5 by default).
3. **One commit per plan, pushed at the end of the conversation.**
4. **A failed push tells his phone at once, and again when it lands** (the first of two). Spoken words at the end were dropped: they would have waited 15 to 75 s for the last rewrite and the push.
5. **A `/plans` page with a "Your plans" button on the Nova view in Home Assistant** (my pick, his OK). A card in the view itself was dropped because Home Assistant stops recording a sensor's attribute past 16 KB; Obsidian alone was dropped because his phone has no copy of the vault.
6. **"What plans do I have?" reads the titles** (his yes).
7. **What may go in.** What he asks Nova to write up goes in, personal things included ("if I'm saying it to Claude, it should be writing it down to my things"). Secrets never do. The vault's CLAUDE.md gets a line saying `plans/` may hold personal things, so sessions open a plan only when it's relevant and don't copy from it.

**What I decided for him** (the spec's calls, and the rulings made during the build, for him to overturn).

1. The note: `plans/<date>-<slug>.md`, front matter `updated`, `status`, `from`, then Goal, Decided, Steps and Open, with empty sections left out. The name is fixed at the first write; later titles change only the heading. (Since 25 December 2026 the file is named afresh from the last title as the plan ends: written up from the asking on, a plan's first title may only be "New plan".)
2. The brain holds its own clone of the vault with its own deploy key (`plans.key_file`), and a holding folder for a plan written before the clone can be made. The clone is pulled every 10 minutes.
3. Every `.md` in `plans/` is listed on the page and read out, his hand-made ones included.
4. A small Markdown drawer of our own on the page, with no library; nothing from a note is ever put in as HTML.
5. Five settings in a Plans section: `enabled`, `repository`, `key_file`, `folder` and `read_out` (3). No vault address goes in the repo.
6. **Structured outputs, not a forced tool.** The write-up asks for a title and body by a response schema: Sonnet 5.5 and Opus 5.5 refuse a forced tool choice.
7. **"I couldn't write up the plan from that conversation, so nothing was saved."** is said (to his phone) once when a marked conversation ends with no note ever written. My wording; he can reword it at deploy.
8. When the end brings nothing new, the last rewrite is skipped: the note already covers every exchange.
9. A write-up has 300 s and no retries (the next turn tries again). One cached block per exchange, so the conversation part is read back from the prompt cache.
10. The list sentence reads "Garage shelving, from today, and Revision timetable, from the 24th October": an ordinal with a month for a date in another month, and ", and" before the last. On a follow-up turn in a conversation, "what plans do I have" stays local and isn't sent to Claude.
11. Symlinks in `plans/` are refused, listed nowhere and read by nothing, so a link can't carry the page outside the folder.
12. Ticked boxes are drawn in the green accent (and not ticked from the page).
13. A plan left ahead of the vault by a crash is pushed by name when the brain starts, and "reached the vault late" is told once, never picking his own tracked files.

**What was built.**

- **`plan_notes.py`** names and lays out notes. A title is hostile text (it came from speech, through Claude), so `slug` makes a plain lowercase name of letters, digits and hyphens up to 60 characters, `free_name` adds `-2`, `-3` when taken, and `render` writes the front matter and heading on one line each. `list_plans` and `read_plan` list the folders (the clone's and the holding folder's) and read one note back only by a name the listing gave, with the date from the front matter, else the file name, else the file's time.
- **`vault.py`** is the clone and git. It runs the system `git` with the brain's own key (`IdentitiesOnly=yes`, and GitHub's published host keys shipped in `voice_assistant/github_known_hosts` with strict checking, never trusted on first use), pulls, stages a file by name, commits as Nova ("Add plan: <title>"), pushes, never forces and never adds anything but a plan. It never raises: a failure is a False and a short `last_error`. A rebase conflict moves the plan to the next free name; a plan with no clone yet is parked and moved in once there is one; `ahead_names` finds plans committed and not pushed.
- **`plan_writing.py`** is the one request: the whole conversation and the previous note in, a title and body out, on the bigger model, with the instructions (a plan not a transcript, British spelling, secrets and chit-chat left out). It never raises.
- **`plans.py`** is the writer. One thread, "plans", does every write-up, file and Vault call; the hooks and `mark()` only set state and wake it, so no turn and no end waits. Rewrites asked for while one runs collapse into one with the newest exchanges. At the end it does the last rewrite, then pull, commit, push; a failed push is tried again every 10 minutes and told by `ntfy` ("is saved on Nova but not in the vault yet: <reason>", then "is in the vault now"), each message once per plan.
- **The hooks.** `OpenConversation` gains `answered` (each turn, with the exchanges so far, outside its lock) beside `ended`; every end path goes through `end()`. The brain makes `Plans` before its conversation, starts it with the brain and stops it at the end.
- **Settings.** The Plans section, all used at once, with a row saying whether the vault is reachable and what is waiting, and a usage kind "Plans" so the write-ups show in the AI view and count to the daily alert.
- **The tool and phrases.** `write_up_plan` is offered only in a conversation, with plans on and set up, and answers "I'll write it up as we go." or "I'm already writing it up."; the conversation prompt says to offer once. "Write that up", "write it up", "save this as a plan", "save that as a plan" and "make a note of this plan" do the same without Claude; outside a conversation they go to Claude as before. The list phrases answer locally; not set up says "Plans aren't set up yet."
- **The page.** `/plans`, `/plans.js` and `/plans.css` behind the page's own sign-in, `/api/plans` and `/api/plans/<name>` read the brain's clone, checking each name against the list. The look matches the other pages.

**Found since.**

- Found 30 Nov in his live test, fixed with his OK: "let's make a plan" started a conversation, Claude never offered to write it up, and nothing was written. A conversation started by a plan phrase ("make a plan", "let's plan" and the rest, decision 0039) is now marked from the start, as if he'd said "write that up", and Nova says "Go ahead. I'll write it up as we go." (the local-only tool `start_plan`). With plans off or not set up it starts anyway and says only "Go ahead.". Started any other way ("let's talk", Claude's `start_conversation`, the Home Assistant switch), nothing changes.
- Found 30 Nov in the same test: his first real turn, "I want to make a bridge", was swallowed, as Claude called `start_conversation` again in the conversation already on and said only "Okay.". The tool is no longer offered to Claude while a conversation is on at that satellite; "let's talk" said in one still says "Go ahead." again.
- Found 30 Nov in review: with a conversation marked (by a plan phrase or his "write that up") Claude was still offered `write_up_plan` and, told to offer once, would ask "Want me to write that up?", a yes getting only "I'm already writing it up.". The tool is no longer offered while that conversation is being written (`Plans.writing`); said by him it still answers.
- Found 25 December on his phone: "I wanna make a plan" and "can we make a plan, I need to ..." in a conversation already on were only talked about, so nothing was written until he asked whether it was. A plan phrase alone, and telling Claude that wanting one is asking for it, weren't enough: tried the same day, "Oh, I just wanna make a plan" was only talked about again. Asking for a plan is now known in any words (`wants_a_plan`), and the conversation marked by Nova itself, with Claude told so and left to answer what was said. A conversation Claude starts for a plan is marked from the start too.
- Found the same day: asked what it had so far while the plan was being written, Claude said nothing was saved and saved the plan again as a note on the PC. It is now told, while a conversation is being written up (`PLAN_BEING_WRITTEN`), that it is.

## Hand checks

The checks this was built against, each with what is on record of it. What every release repeats is in the [release checklist](../release-checklist.md), under the name given here.

- A plan talked through, offered, written up as it goes and pushed when it ends; "no" to the offer; "let's make a plan": failed twice on 30 November 2026, mended, and passed the same day; ending it failed, and was mended; the "no" and a made-up password said aloud are not on record. Kept in the release checklist as T6.
- The brain restarted mid-plan: the note reaches the vault late, and your phone is told once: not on record.
- The vault's key path set wrong: your phone is told once, and again once it's put right: not on record.
- The plans page on a phone: newest first, drawn with headings and lists, and Back to the list: passed 30 November 2026. Kept in the release checklist as P3.
- "What plans do I have?" reads the latest three: passed 30 November 2026.
- "Write that up" outside a conversation writes nothing: not on record.
