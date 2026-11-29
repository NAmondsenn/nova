# Plans into the vault

Status: built on the branch plans-into-vault, 28 November 2026; his key, settings, named deploy and hand checks to come. Decision: [0041](../../decisions/0041-plans-into-the-vault.md).

28 November 2026. Piece 2 of conversation mode (piece 1: [the spec](2026-11-21-conversation-mode-design.md), decision 0039). The last Nova feature before the polish pass and v1.

## Why

He uses conversation mode to talk a plan through by voice, hands busy. Today what was said is let go when the conversation ends (piece 1 hands it to an `ended` step which does nothing). He wants the plan written up as a note in his work vault (his vault's private repository, an Obsidian vault edited from his PC and from CT 109), and somewhere he can see his plans from anywhere.

## What changes for him

- In a conversation, once a plan has taken shape, Nova offers once, in its own words (something like "Want me to write that up?"). A yes, or his own "write that up" / "save this as a plan" at any point, starts the note.
- From then on the note is rewritten after each turn Nova answers, so it always covers the conversation so far. Nova says "I'll write it up as we go." when it starts.
- When the conversation ends the note is pushed to the vault. If that fails, his phone is told at once, Nova keeps trying, and the phone is told again when it lands.
- The plans are on a page of Nova's, `/plans`, reached from a "Your plans" button on the Nova view in Home Assistant.
- "Hey Nova, what plans do I have?" reads out the latest few titles.

## Goals

1. A plan is written only when he says yes to Nova's offer or asks himself. Nova offers at most once per conversation; after a no it doesn't ask again, but his own word still works.
2. Once started, the note on the brain's disk is never more than one answered turn behind, so a crash or a cut-off loses at most the last turn.
3. One commit per plan in the vault's history, pushed when the conversation ends; anything left unpushed (brain down, GitHub unreachable) is pushed later, and he is told.
4. The brain writes only new files in the vault's `plans/` folder, never anything else, and never forces anything.
5. The plans can be read from the phone, the PC or anywhere Nova's pages already open, with nothing new to install.
6. Everything he might change is on the settings page.

## Non-goals

- Adding to existing notes (his call, 21 Nov: later). A plan's own note is rewritten during its conversation; once that conversation ends the note is never touched by Nova again.
- Editing or deleting plans from the page or by voice. Editing is Obsidian's.
- Reading a whole plan aloud. Titles only.
- Plans outside conversation mode.
- The vault as Nova's memory (waits for the AI machine, his call 6 Nov).

## Anti-goals

- Anything written to the vault he didn't agree to.
- Any file outside `plans/` changed, or a push that rewrites anyone else's history.
- Secrets in a plan: passwords, keys, codes and the like are left out even if said.
- Plan content in the public Nova repo or in the brain's log. The log names a plan's file only; tests use made-up plans.
- A failed or slow save holding up the conversation, its end, the microphone or the next reply.
- A plan lost silently.

## What may go in (his call, 28 Nov)

What he asked Nova to write up goes in, whatever it's about, personal included: "if I'm saying it to Claude, it should be writing it down to my things". Only secrets stay out. The rest of the vault stays work-only; `plans/` is the exception, and the vault's CLAUDE.md gets a line saying so (below), so it isn't loaded into every session and isn't copied into other notes.

## Approaches

One sensible way: a new brain module, `plans.py`, fed by the two hooks piece 1 left (`OpenConversation.answered`, each turn, and `ended`), writing into the brain's own clone of the vault with the system `git` (already installed on the brain). Dropped:

- Handing plans to CT 109, which already has the vault, to write: against his 21 Nov call (the brain holds its own copy with its own key) and ties Nova to this machine.
- A Python git library (dulwich, GitPython): a new dependency for nothing `git` doesn't do.
- Writing on the satellite: satellites stay thin, and the conversation lives on the brain.
- A list card inside the Nova view (his choice of the page instead): Home Assistant would hold the plan text in a sensor, which it stops recording past 16 KB.
- Obsidian alone: his phone has no copy of the vault.

## How it works

### Asking for a plan (llm.py, intents.py, actions.py)

- `CONVERSATION_PROMPT` gains a line: once a plan has taken shape and none is being written, offer once to write it up; don't offer again after a no; call `write_up_plan` on a yes.
- A new tool, `write_up_plan`, offered only in a conversation, only while `plans.enabled` is on and the vault is set up. It marks the conversation as one to write up. Its reply: "I'll write it up as we go." Called again while one is already being written: "I'm already writing it up."
- Fixed phrases, as the whole of what he said, do the same without Claude: "write that up", "write it up", "save this as a plan", "save that as a plan", "make a note of this plan". Outside a conversation they are left to Claude as now (no plan to write).
- Not set up (no vault address) or `plans.enabled` off: the tool isn't offered, and the phrases answer "Plans aren't set up yet." So nothing claims to save what can't be.
- Whether Nova has already offered is up to Claude, from the conversation it can see; no state is kept for it. Good enough: the whole conversation is in its history.

### Writing as it goes (plans.py)

- `Plans` holds at most one plan in progress: the conversation's exchanges as `OpenConversation` keeps them, the file name once chosen, and whether it has been written since the last turn.
- Marked by the tool or a phrase, it writes at once, from the exchanges so far. After that, `OpenConversation.answered` (which gains an `answered` hook alongside `ended`, called outside its lock with the exchanges so far) has it rewrite after each turn Nova answers.
- One writer thread. A rewrite asked for while one runs waits; several waiting collapse into one with the newest exchanges. Nothing here is on the session's thread, so no reply waits for a write.
- Each rewrite is one request to the conversation's bigger model (`conversation.bigger_model`, Sonnet 5.5 by default) with the whole conversation and the previous note, asking for the whole note again (not appended bits, so changed decisions stay tidy). Prompt caching covers the conversation part. About 0.5p to 1p a turn on Sonnet; usage is logged as other calls are, so it shows in the AI view and counts toward the daily alert.
- The write-up's instructions: a plan, not a transcript; British spelling, no em dashes, no emojis, terse, the why kept; nothing put in quote marks as his; secrets (passwords, keys, codes, account numbers) left out; the conversation's own chit-chat and commands (timers, music) left out.
- The model answers with a title and the note's body (a tool with a fixed schema, so there's nothing to parse). The file is written whole to a temporary name and renamed into place, so a crash never leaves half a note.
- If a rewrite fails (Claude unreachable, bad answer), the last good note stays, it's logged by type, and the next turn tries again. At the end one last rewrite is tried before the push.

### The note

```
plans/2026-11-28-garage-shelving.md
---
updated: 2026-11-28
status: plan
from: Nova conversation, 14:05-14:31
---
# Garage shelving

## Goal
One or two lines.

## Decided
- what, and why

## Steps
- [ ] first thing

## Open
- questions left
```

- Name: the conversation's date and a slug of the first title, lowercase and hyphenated, as the vault's rules ask, at most 60 characters; `-2`, `-3` and so on if taken (checked against the clone after a pull and on disk). The name is fixed at the first write; later titles change the heading only.
- The slug is made from Claude's title as hostile text, as notes.py does: letters, digits and hyphens only, so a file can only land in `plans/`.
- Sections with nothing in them are left out. `from` is the conversation's first and latest turn times.

### The vault copy and git (plans.py)

- A clone of the vault in the brain's data folder (`~/.local/share/nova/vault`, so `paths.DATA_DIR`), made on first use from `plans.repository` with the key `plans.key_file`. `GIT_SSH_COMMAND` gives the key with `IdentitiesOnly=yes` and GitHub's published host keys, shipped in the repository as `voice_assistant/github_known_hosts`, as its only known_hosts with `StrictHostKeyChecking=yes`, so even the first connection is checked and nothing of the nova user's other SSH settings is used. If GitHub changes its keys, that file is updated from its published list. If `plans.repository` is changed later, the clone's origin is pointed at the new address before its next pull or push.
- Set up means the address and key path are saved; whether the clone exists yet is a separate matter (my call). If the clone can't be made yet (key not on GitHub, GitHub unreachable), the plan is still offered and written, to a holding folder beside the clone (`~/.local/share/nova/vault-waiting`), and the retry below makes the clone and moves the file in, choosing a free name then. The settings page says "waiting to reach the vault".
- The clone is pulled every 10 minutes while no plan is being written, and before a plan's first write, so the page and the read-out follow what he edits, renames or deletes in Obsidian (my call).
- Writes during a conversation go to the clone's working tree only. At the end: `git pull --rebase` (fast, only `plans/` is ever changed here), the file staged by name, one commit authored "Nova" with "Add plan: <title>", `git push`. Never a force, never `add -A`.
- A failed pull or push leaves the file and any local commit as they are. Pushing is retried every 10 minutes by the writer thread; when the brain starts it does the same for anything unpushed (a commit ahead of origin, or a plan file not yet committed).
- A rebase conflict can only come from someone else adding the same file name in `plans/`, which nobody else does; if it happens anyway, the rebase is aborted, the plan is moved to the next free name and committed again.
- Git runs with a timeout (60 s, or 300 s for the first clone). Nothing git prints is logged, as it can quote a commit's subject: only the command and a short reason.

### Telling him (his call, 28 Nov: the phone, option 1 of two)

- The end of a conversation is never held up by a plan: the `ended` step only hands the exchanges to the writer thread and returns, so "Okay.", the closing sound and the session's lock are as today. The writer then does the last rewrite and the push.
- If that push fails, a phone notification goes at once through ntfy's phone topic, as the Wrapped's does: "Plan 'Garage shelving' is saved on Nova but not in the vault yet: <reason>. I'll keep trying." When it later lands: "Plan 'Garage shelving' is in the vault now." This covers every kind of end, the silent ones (switch, mute, satellite gone) included. Spoken words at the end were dropped: they would have waited 15 to 75 s for the rewrite and push.
- When the brain starts and pushes a plan left from before it went down: "Plan 'Garage shelving' reached the vault late (the brain was down)."
- Each message once per plan.

### The plans page (settings_page.py, web/)

- `/plans`, `/plans.js`, `/plans.css`, served as `/wrapped` is, behind the page's own sign-in. `/api/plans` gives the list (title, date, file name), newest first; `/api/plans/<file name>` gives one note's text, the name checked against the list so nothing outside `plans/` can be read.
- It reads the brain's clone (and the holding folder), so a plan still being written shows. Read only.
- Every `.md` in `plans/` is listed, his own included (my call): the title is the first `# ` heading, else the file name; the date is the front matter's `updated`, else the date at the start of the name, else the file's modified time.
- Markdown drawn on the page: headings, lists, checkboxes (not ticked from the page), bold, links as text. No raw HTML from a note is ever put into the page.
- The look matches Nova's other pages (dark, the green accent). Screenshots go to him before anything goes live (page-preview on the Pi).
- Home Assistant: a "Your plans" button on the Nova view in ha-dashboard, the same bubble-card as "Your Wrapped", opening `https://nova.home.amondsen.uk/plans`. In both config.yaml and phone.yaml if the Nova view is in both.

### "What plans do I have?" (intents.py)

- Fixed phrases ("what plans do I have", "what are my plans", "list my plans", "read me my plans") answer locally: "Your latest plans are Garage shelving, from today, and Revision timetable, from the 24th." Up to `plans.read_out` (3), newest first. None: "You haven't got any plans yet." Not set up: "Plans aren't set up yet."
- Anything looser goes to Claude as now; no tool for it.

### Settings (a new section, "Plans")

| Setting | Meaning | Default |
|---|---|---|
| `plans.enabled` | Whether plans can be written | on |
| `plans.repository` | The vault's git address | empty (not set up) |
| `plans.key_file` | Path of the brain's key for it | empty |
| `plans.folder` | The vault's folder for plans | `plans` |
| `plans.read_out` | How many titles "what plans do I have" reads | 3 (1 to 10) |

No vault address or path goes in the repo's `config.yaml`. On the settings page the section says whether the vault is reachable (last pull or push, and any plan waiting to be pushed).

## His steps

- The key: a new deploy key on his vault's private repository with write access. Made on the brain as the `nova` user (a key of the brain's own, kept in its home folder), private half never leaving it; either he makes it, or I make it and show only the public half, his choice. He adds the public half on GitHub.
- The address and key path saved on the settings page.

## The vault's side

One line added to the vault's CLAUDE.md, under Layout or Rules: "`plans/`: written by Nova from conversations, and may hold personal things he chose to say. Sessions open a plan only when it's relevant to the task and don't copy from it into other notes." Done by me from CT 109 with the vault's own rules (pull first, named file, push).

## Shaped by hardware

Nothing: the write-up is a cloud call, and the brain's disk and processor are barely touched.

## Testing

- plans.py against a real local bare repo in a temp folder (no network): first write, rewrites, the name taken, a crash between write and commit, a failed push then retried, a rebase with someone else's commit in another folder, a conflict on the same name, nothing outside `plans/` ever staged.
- The writer collapsing rewrites, the bigger model faked.
- The tool and phrases offered and answered only when they should be; Claude told it may offer.
- The page's API refusing a name not in the list; the markdown drawing never letting HTML through (JS tests).
- Brain start pushing leftovers and notifying once.
- Hand checks, added to the release checklist: a real conversation saved and pushed; the brain restarted mid-plan; the push failing (key path wrong); the page on the phone; "what plans do I have".

## Left to the builder

- Exact wording of the write-up's instructions and the offer line, within the rules above.
- How `answered` hands the exchanges (the hook may hand the list as `ended` does).
- The Markdown drawing on the page: a small renderer of our own for the handful of things above, rather than a library.
- The page's layout, within the sketch and the existing pages' look.
