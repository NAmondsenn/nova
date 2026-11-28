# Plans into the vault Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A plan talked through in a conversation is written up as a note in the vault's `plans/` folder by the brain, rewritten after each turn, pushed at the end, and readable on a `/plans` page and by "what plans do I have?".

**Architecture:** Three small pure modules (`plan_notes.py` names and notes, `vault.py` git on the brain's clone, `plan_writing.py` the one Claude request) under one coordinator, `plans.py`, which owns the writer thread and is fed by `OpenConversation`'s `answered` (new) and `ended` hooks. A tool and fixed phrases mark a conversation; the settings page serves the list.

**Tech Stack:** Python 3.13, the system `git` through `subprocess`, the `anthropic` SDK as llm.py uses it, plain JS for the page, pytest on the Pi, node tests for the page.

**Spec:** `docs/superpowers/specs/2026-11-28-plans-into-the-vault-design.md` (read it first; every task argues from it).

## Global Constraints

- British spelling everywhere, code included. No em dashes, no emojis in any text Nova writes or says.
- Comments: short, the why, one line above. Docstrings in the style of the file being changed (Args/Returns as open_conversation.py has them).
- No new dependencies. Git only through `subprocess.run([...], timeout=60)`, never `shell=True`.
- Nothing about his vault in the repo: `config.yaml` has `plans.repository: ""` and `plans.key_file: ""`. Tests use made-up plans and a local bare repo in `tmp_path`; nothing touches the network.
- The brain's log names a plan's file only, never its text or title body; git output is logged without file content.
- Never `git add -A`, never a force push, never a file outside `plans.folder` staged.
- A plan never holds up a conversation, its end, the session's lock or the next reply: every Claude call and git call runs on the plans writer thread.
- The write-up model is `conversation.bigger_model` (default `claude-sonnet-5-5`), effort `medium` (llm.py's `BIGGER_EFFORT`), `max_tokens` 8000. Forced `tool_choice` returns a 400 on Sonnet 5.5 and Opus 5.5, so the answer's shape comes from structured outputs: `output_config={"effort": "medium", "format": {"type": "json_schema", "schema": ...}}`, never `tool_choice`.
- Load limits on CT 109 for every test run, yours and subagents': check `/proc/loadavg` first (wait if the first figure is over 4), `nice -n 19 timeout 600`, one suite at a time, no repeat runs. Never `ps` on the Pi; no `git stash`.
- Tests: `NOVA_TREE=/home/nathaniel/work/Home-Assistant-plans NOVA_CHECK=plans nice -n 19 timeout 600 bash /home/nathaniel/work/Home-Assistant/.superpowers/tools/pi_test.sh <pytest args>`; the whole suite again with `TZ_OVERRIDE=UTC` at the end only. Ruff: copy as pi_test.sh does, then `ssh -o BatchMode=yes pi 'cd /tmp/nova-check/plans && /tmp/nova-check-pytest/bin/ruff check .'`.
- Page JS tests: `~/tools/node/bin/node --max-old-space-size=768 --test --test-concurrency=1 tests/web/plans.test.mjs` and `node --check` on each script.
- One commit per task at least, short plain message, ending `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Local only: no push.

## Review Focus

1. A second conversation marked while the first one's last rewrite and push are still running: each plan is finished with its own exchanges and its own file; neither is lost or mixed. (Task 5 test `test_second_conversation_while_first_still_saving`.)
2. Claude's title hostile or useless (`"../../etc/passwd"`, `""`, only punctuation, 300 characters, accented letters): the file still lands in `plans/` with a sane name; `plan` is the fallback slug. (Task 1 tests.)
3. The brain dying between writing the file and committing it: at start the untracked plan file in the clone's `plans/` is committed and pushed; his own files, already tracked, are never re-committed. (Task 2 `test_leftovers_untracked_only`, Task 5 `test_start_pushes_leftover_and_tells_once`.)
4. GitHub unreachable for hours: one phone message at the failure, one when it lands, not one per retry; the log notes the failure once per change, not every 10 minutes. (Task 5 `test_push_fails_then_lands_tells_twice`.)
5. A rewrite that fails or comes back broken (refusal, `max_tokens`, bad JSON, empty title): the last good note stays on disk, unchanged, and the next turn tries again. (Task 4 and Task 5 tests.)

---

### Task 1: Plan names and notes (`plan_notes.py`)

**Files:**
- Create: `voice_assistant/plan_notes.py`
- Test: `tests/test_plan_notes.py`

**Interfaces:**
- Produces:
  - `MOST_SLUG = 60`
  - `slug(title: str) -> str`: lowercase ASCII letters, digits and single hyphens only, no leading or trailing hyphen, at most `MOST_SLUG` characters cut at a hyphen where possible; accents folded (`unicodedata` NFKD); `"plan"` if nothing is left.
  - `free_name(folders: Sequence[str], day: date, title: str) -> str`: `f"{day.isoformat()}-{slug(title)}.md"`, else `-2`, `-3` ... before `.md`, the first not present in any of `folders`.
  - `render(title: str, body: str, day: date, first: datetime, latest: datetime) -> str`: front matter `updated: <day>`, `status: plan`, `from: Nova conversation, HH:MM-HH:MM`, then `# <title>`, a blank line, then `body` as given, ending in one newline.
  - `@dataclass PlanEntry(name: str, title: str, day: date)`
  - `list_plans(folders: Sequence[str]) -> List[PlanEntry]`: every `*.md` directly in each folder (no subfolders), newest first by `day` then name; title = first `# ` heading line, else the file name without `.md`; day = front matter `updated:`, else a `YYYY-MM-DD` at the start of the name, else the file's modified date. Unreadable files are skipped. A name in two folders is listed once, the first folder's.
  - `read_plan(folders: Sequence[str], name: str) -> Optional[str]`: the text only if `name` is the name of an entry `list_plans` gives (so no path ever reaches `open`), else None.

- [ ] **Step 1: Write the failing tests**

```python
def test_slug_folds_and_cuts():
    assert slug("Garage shelving") == "garage-shelving"
    assert slug("Café: plans & ideas!") == "cafe-plans-ideas"
    assert slug("../../etc/passwd") == "etc-passwd"
    assert slug("!!!") == "plan"
    assert slug("") == "plan"
    long = slug("word " * 100)
    assert len(long) <= MOST_SLUG and not long.endswith("-")

def test_free_name_counts_up(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"; a.mkdir(); b.mkdir()
    (a / "2026-11-28-garage.md").write_text("x")
    (b / "2026-11-28-garage-2.md").write_text("x")
    assert free_name([str(a), str(b)], date(2026, 11, 28), "Garage") == "2026-11-28-garage-3.md"

def test_render_shape():
    text = render("Garage shelving", "## Goal\nShelves.\n", date(2026, 11, 28),
                  datetime(2026, 11, 28, 14, 5), datetime(2026, 11, 28, 14, 31))
    assert text.startswith("---\nupdated: 2026-11-28\nstatus: plan\nfrom: Nova conversation, 14:05-14:31\n---\n# Garage shelving\n\n## Goal")
    assert text.endswith("Shelves.\n")

def test_list_plans_titles_and_dates(tmp_path):
    (tmp_path / "2026-11-24-revision.md").write_text("# Revision timetable\n")
    (tmp_path / "mine.md").write_text("no heading")
    (tmp_path / "x.md").write_text("---\nupdated: 2026-11-28\n---\n# Garage\n")
    (tmp_path / "sub").mkdir(); (tmp_path / "sub" / "deep.md").write_text("# Deep")
    names = [(p.name, p.title) for p in list_plans([str(tmp_path)])]
    assert names[0] == ("x.md", "Garage")
    assert ("2026-11-24-revision.md", "Revision timetable") in names
    assert ("mine.md", "mine") in names
    assert all(n != "deep.md" for n, _ in names)

def test_read_plan_refuses_anything_not_listed(tmp_path):
    (tmp_path / "a.md").write_text("# A")
    (tmp_path.parent / "secret.md").write_text("no")
    assert read_plan([str(tmp_path)], "a.md") == "# A"
    for bad in ("../secret.md", "/etc/passwd", "a", "", "sub/a.md"):
        assert read_plan([str(tmp_path)], bad) is None
```

- [ ] **Step 2: Run them to see them fail** (`tests/test_plan_notes.py`): import error.
- [ ] **Step 3: Implement `plan_notes.py`** with the signatures above. File written by others may be any encoding: read with `errors="replace"`.
- [ ] **Step 4: Run them to see them pass.**
- [ ] **Step 5: Commit** "Add plan names and notes".

### Task 2: The brain's vault clone (`vault.py`)

**Files:**
- Create: `voice_assistant/vault.py`
- Test: `tests/test_vault.py`

**Interfaces:**
- Produces `class Vault`:
  - `__init__(self, folder: str, settings: Callable[[], Dict], run: Callable[..., subprocess.CompletedProcess] = subprocess.run)`; `settings()` gives the `plans` section (`repository`, `key_file`, `folder`).
  - `set_up` property: `repository` and `key_file` both non-empty.
  - `plans_folder` property: `os.path.join(folder, settings()["folder"])`, the folder name checked to be one plain name (no `/`, not `..`), else `"plans"`.
  - `ensure_clone() -> bool`: clones `repository` into `folder` if `folder/.git` is missing (removing a half-made folder first); True if a clone is there afterwards.
  - `pull() -> bool`: `git pull --rebase --quiet`; on a failed rebase, `git rebase --abort` and False.
  - `save(name: str, message: str) -> bool`: `git add -- <plans_folder>/<name>` (the name checked plain), `git commit -m message --author "Nova <nova@localhost>"` (a commit with nothing to commit counts as done), pull, `git push`. On a push refused because the remote moved: one more pull and push. Returns whether origin has the commit.
  - `leftovers() -> List[str]`: names of untracked `*.md` directly in `plans_folder` (`git ls-files --others --exclude-standard -- <folder>`), plus whether the branch is ahead of origin as a separate `ahead() -> bool`.
  - `rename_on_conflict(name: str) -> str`: used by `save` when the rebase conflicts on that file: abort, move the file to `plan_notes.free_name([plans_folder], ...)` keeping its day and slug, return the new name (save then retries once with it).
  - `last_error: str` (short reason, no file content: "couldn't reach GitHub", "key refused", "pull conflict") and `last_ok: Optional[datetime]`.
- Every git call: `run(["git", "-C", folder, ...], timeout=60, capture_output=True, text=True, env=...)` with `GIT_SSH_COMMAND=f"ssh -i {key_file} -o IdentitiesOnly=yes -o UserKnownHostsFile={folder}-known_hosts -o StrictHostKeyChecking=accept-new -o BatchMode=yes"` and `GIT_TERMINAL_PROMPT=0`. A timeout or non-zero exit is a False result with `last_error` set, never an exception out of Vault.
- Consumes: `plan_notes.free_name`.

- [ ] **Step 1: Write the failing tests**, each with a real bare repo `origin.git` in `tmp_path` holding one commit with `plans/old.md` and `notes/other.md`, `repository` set to its path and `key_file` to any path:

```python
def test_clone_then_save_pushes_only_the_plan(vault, origin):
    assert vault.ensure_clone()
    write(vault.plans_folder, "2026-11-28-garage.md", "# Garage")
    write(vault.folder, "notes/other.md", "changed")   # must never be committed
    assert vault.save("2026-11-28-garage.md", "Add plan: Garage")
    assert files_in(origin, "plans") == {"old.md", "2026-11-28-garage.md"}
    assert read_in(origin, "notes/other.md") != "changed"
    assert author_of_last(origin) == "Nova"

def test_save_rebases_over_his_commit(vault, origin, other_clone): ...   # his commit to notes/ lands first; ours on top, no merge commit
def test_conflict_on_same_name_moves_to_next(vault, origin, other_clone): ...  # he adds plans/2026-11-28-garage.md; ours lands as -2
def test_push_fails_keeps_commit_and_reports(vault, origin): ...   # origin made unwritable: False, last_error set, vault.ahead() True; restored: save() True
def test_leftovers_untracked_only(vault): ...   # untracked plans/new.md listed; tracked plans/old.md edited is not
def test_not_set_up_does_nothing(tmp_path): ...  # repository "": set_up False, ensure_clone False, run never called
def test_folder_setting_cannot_escape(vault_settings): ...  # folder "../x" -> plans_folder ends in "/plans"
def test_git_timeout_is_a_failure(fake_run_raising_timeout): ...  # False, last_error "git took too long"
```

- [ ] **Step 2: Run to see them fail.**
- [ ] **Step 3: Implement `vault.py`.** `git` on the Pi and the brain is 2.39+; set `user.name`/`user.email` per call with `-c` so no global config is needed.
- [ ] **Step 4: Run to see them pass.**
- [ ] **Step 5: Commit** "Keep the brain's own copy of the vault".

### Task 3: The `answered` hook (`open_conversation.py`)

**Files:**
- Modify: `voice_assistant/open_conversation.py` (`__init__`, `answered`)
- Test: `tests/test_open_conversation.py`

**Interfaces:**
- Produces: `OpenConversation.__init__(..., answered: Optional[Callable[[List[Dict]], None]] = None)`. `answered()` calls it, outside the lock, after appending, with a copy of the exchanges so far (the same dicts `ended` gets); a failure in it is logged by type and swallowed, as `ended`'s is. Not called when the turn is left out (none on, or another satellite's).

- [ ] **Step 1: Failing tests:** `test_answered_hook_gets_exchanges_so_far` (two turns: second call has two exchanges with `user`, `assistant`, `at`, `model`); `test_answered_hook_failure_does_not_stop_the_turn` (hook raises; exchange still kept, `idle_in()` reset); `test_answered_hook_not_called_for_another_satellite`.
- [ ] **Step 2: Run to fail. Step 3: Implement. Step 4: Run to pass, with the whole `tests/test_open_conversation.py`.**
- [ ] **Step 5: Commit** "Tell a step each turn of a conversation".

### Task 4: The write-up request (`plan_writing.py`)

**Files:**
- Create: `voice_assistant/plan_writing.py`
- Test: `tests/test_plan_writing.py`

**Interfaces:**
- Produces:
  - `INSTRUCTIONS: str`: the write-up's instructions, from the spec's "Writing as it goes": a plan, not a transcript; sections `## Goal`, `## Decided` (what, and why), `## Steps` (`- [ ]` items), `## Open`, empty ones left out; British spelling, no em dashes, no emojis, terse, the why kept; nothing in quote marks as his; secrets (passwords, keys, codes, account numbers) never written even if said; chit-chat and commands (timers, music, lights) left out; whatever he asked to be written up goes in, personal included; the title a few words, no date.
  - `SCHEMA`: `{"type": "object", "properties": {"title": {"type": "string"}, "body": {"type": "string"}}, "required": ["title", "body"], "additionalProperties": False}`
  - `write_up(client, model: str, exchanges: List[Dict], previous: Optional[str], record: Callable[[object, str], None]) -> Optional[Tuple[str, str]]`: one `client.messages.create(model=model, max_tokens=8000, system=[{"type": "text", "text": INSTRUCTIONS, "cache_control": {"type": "ephemeral"}}], messages=[...], output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}})`. Messages: one user message whose first block is the conversation as plain lines (`He said: ...` / `Nova said: ...`, oldest first), marked `cache_control` so the growing conversation caches turn to turn, and a second block with the previous note (or "There is no note yet.") and "Write the whole note again." Calls `record(response, model)` for usage. Returns `(title.strip(), body.strip())`, or None on any API error, `stop_reason` in (`max_tokens`, `refusal`), unparsable JSON, or an empty title or body. Never raises.

- [ ] **Step 1: Failing tests** with a fake client recording kwargs and returning a canned response: `test_request_shape` (model passed through, `output_config` has effort medium and the schema, no `tool_choice`, `temperature` absent, system cached, the conversation block cached, previous note included); `test_returns_title_and_body`; `test_none_on_refusal_max_tokens_bad_json_empty` (parametrised); `test_none_on_api_error` (fake raises `anthropic.APIConnectionError`); `test_usage_recorded`.
- [ ] **Step 2: Fail. Step 3: Implement. Step 4: Pass.**
- [ ] **Step 5: Commit** "Write a plan up with the bigger model".

### Task 5: The coordinator (`plans.py`)

**Files:**
- Create: `voice_assistant/plans.py`
- Test: `tests/test_plans.py`

**Interfaces:**
- Consumes: Tasks 1, 2, 4. `ntfy.send_soon(topic, message, title=...)`, `ntfy.phone`.
- Produces `class Plans`:
  - `__init__(self, vault: Vault, waiting: str, write_up: Callable[[List[Dict], Optional[str]], Optional[Tuple[str, str]]], settings: Callable[[], Dict], tell: Callable[[str], None], now: Callable[[], datetime] = datetime.now, clock: Callable[[], float] = time.monotonic)`. `write_up` is `plan_writing.write_up` with client, model and record bound by the brain; `tell(message)` sends to the phone; `waiting` is the holding folder.
  - `ready` property: `settings()["enabled"]` and `vault.set_up`.
  - `mark(satellite: str) -> str`: "started", "already" or "off" (not ready). Marks the plan in progress for the conversation now on; the write follows the next `answered`.
  - `answered(exchanges: List[Dict]) -> None`, `ended(exchanges: List[Dict]) -> None`: the OpenConversation hooks. Both only hand work to the writer queue and return at once. `ended` with no mark does nothing.
  - `start() -> None`: starts the writer thread (daemon, name `plans`), whose first job is the leftovers below; `stop() -> None`.
  - `latest(count: int) -> List[PlanEntry]`: `list_plans([vault.plans_folder, waiting])[:count]`.
  - `folders() -> List[str]`: the same two folders, for the page.
  - `status() -> Dict`: `{"set_up": bool, "last_ok": iso str or None, "last_error": str, "waiting": [names not yet in the vault]}` for the settings page.
- Writer behaviour (the algorithm the tests pin):
  - A plan in progress is `{"name": Optional[str], "exchanges": [...], "note": Optional[str], "first": datetime, "ended": bool}`. Jobs for one plan collapse: only the newest exchanges are written. A plan that has ended is finished (last rewrite, then save) before the next plan's first write, each with its own name.
  - Rewrite: `write_up(exchanges, note)`; None leaves the file as it was. On the first success the name is chosen with `free_name([plans_folder, waiting], first.date(), title)` after `ensure_clone()` and `pull()` (either may fail: then the file goes to `waiting`). File written to `name + ".tmp"` in the same folder, then `os.replace`. Logged as `f"Plan written: {name}"`.
  - End: one last rewrite, then if in `waiting` try `ensure_clone()` and move it in (a free name again if taken), then `vault.save(name, f"Add plan: {title}")`. On failure: `tell(f"Plan '{title}' is saved on Nova but not in the vault yet: {vault.last_error}. I'll keep trying.")` once; keep it in a retry list.
  - Every 10 minutes (and at once when a plan ends): retry the list; on success `tell(f"Plan '{title}' is in the vault now.")` once. While nothing is being written: `vault.pull()`. A failure is logged when the error changes, not on each try.
  - On `start()`: leftovers = files in `waiting` plus `vault.leftovers()` plus `vault.ahead()`; each saved; a success tells `f"Plan '{title}' reached the vault late (the brain was down)."` once per plan; a failure joins the retry list (and tells as above). Titles of leftovers come from `list_plans`.
  - Everything in the thread is caught and logged by type; the thread never dies.

- [ ] **Step 1: Failing tests** (fake Vault and fake `write_up`, the clock moved by hand; real temp folders):
  - `test_mark_then_turn_writes_file`, `test_no_mark_writes_nothing_and_end_does_nothing`
  - `test_rewrites_collapse_to_newest` (three `answered` while `write_up` is blocked: two calls in all, the second with three exchanges)
  - `test_name_fixed_at_first_write` (second title differs; same file, new heading)
  - `test_failed_rewrite_keeps_last_note`
  - `test_end_saves_once_with_message` (`save` called with the name and `"Add plan: Garage shelving"`)
  - `test_push_fails_then_lands_tells_twice` (two messages in all over three failed retries and one success)
  - `test_not_reachable_goes_to_waiting_then_moves_in`
  - `test_second_conversation_while_first_still_saving` (Review Focus 1)
  - `test_start_pushes_leftover_and_tells_once` (Review Focus 3)
  - `test_hooks_return_at_once` (`answered`/`ended` return while `write_up` is blocked)
  - `test_mark_off_when_not_ready`
- [ ] **Step 2: Fail. Step 3: Implement. Step 4: Pass.**
- [ ] **Step 5: Commit** "Write plans as a conversation goes".

### Task 6: Settings and the brain's wiring

**Files:**
- Modify: `config.yaml` (new `plans:` section after `conversation:`), `voice_assistant/config.py` (limit), `voice_assistant/settings_page.py` (`EDITABLE` rows, status in the state it already sends), `voice_assistant/web/settings_list.js` (a "Plans" section), `voice_assistant/brain.py` (make and start `Plans`, hand hooks to `OpenConversation`, stop on shutdown)
- Test: `tests/test_config.py`, `tests/test_settings_page.py`, `tests/test_brain.py`, `tests/web/settings_list.test.mjs`

**Interfaces:**
- `config.yaml`:
  ```yaml
  plans:
    # Whether a plan talked through in a conversation can be written up into the vault ("write that up").
    enabled: true
    # The vault's git address, and the brain's own key for it. Empty: plans aren't set up.
    repository: ""
    key_file: ""
    # The vault's folder Nova writes plans in. Nothing else in the vault is changed.
    folder: plans
    # How many titles "what plans do I have" reads out.
    read_out: 3
  ```
- `config.py`: `("plans", "read_out"): Limit("number", 1, 10, True)`, `("plans", "key_file"): Limit("path")`.
- `EDITABLE`: `("plans", "enabled", "Write up plans from conversations when you ask", "now")`, `("plans", "repository", "The vault's git address", "now")`, `("plans", "key_file", "The brain's key for the vault", "now")`, `("plans", "folder", "The vault's folder for plans", "now")`, `("plans", "read_out", "How many plans \"what plans do I have\" reads out", "now")`.
- `settings_list.js`: `{ id: "plans", name: "Plans", group: "nova", icon: "i-note", starts: ["plans."] }` after the Conversation section, its line from `status()`: "Not set up", "Working, last sent <time>", or "<n> waiting to reach the vault: <last_error>". Use an existing icon if `i-note` isn't one.
- `brain.py`: `self.plans = Plans(Vault(os.path.join(paths.DATA_DIR, "vault"), plans_settings), os.path.join(paths.DATA_DIR, "vault-waiting"), write_up=..., settings=plans_settings, tell=lambda m: self.ntfy.send_soon(self.ntfy.phone, m, title="Nova plans", waits=(60, 300)))`, made before `open_conversation`, which gains `answered=self.plans.answered, ended=self.plans.ended`; `write_up` binds a client made as LLMHandler makes its own (same API key), `model=self.config.section("conversation").get("bigger_model", "claude-sonnet-5-5")` read at each call, and `record=lambda r, m: self.usage.record_later(r, m, kind="plan")`. `self.plans.start()` with the brain's other threads; `stop()` with theirs.

- [ ] **Step 1: Failing tests:** config defaults load and `read_out` 11 is refused; settings page lists the five rows and includes `plans` status; `Brain` wires the hooks (a fake `answered` call reaches `brain.plans`); `settings_list` puts `plans.` keys in the Plans section.
- [ ] **Step 2: Fail. Step 3: Implement. Step 4: Pass**, plus `node --check`.
- [ ] **Step 5: Commit** "Add the Plans settings and start plans with the brain".

### Task 7: Asking for a plan, and asking what plans there are

**Files:**
- Modify: `voice_assistant/actions.py` (two tools, `_set_up`, `UNAVAILABLE`, constructor `plans=None`), `voice_assistant/session.py` (pass `plans=brain.plans` to the executor), `voice_assistant/intents.py` (two rules), `voice_assistant/conversation.py` (`CONVERSATION_TOOLS` gains `"write_up_plan"`), `voice_assistant/llm.py` (`CONVERSATION_PROMPT`)
- Test: `tests/test_actions.py`, `tests/test_intents.py`, `tests/test_llm.py`, `tests/test_conversation.py`

**Interfaces:**
- `actions.py`:
  - `UNAVAILABLE["plans"] = "Plans aren't set up yet."`
  - `_set_up("plans")`: `self.plans is not None and self.plans.ready and self.conversation is not None and self.conversation.on_at(self.satellite)`.
  - `@tool("Write up the plan being talked through in this conversation as a note in the user's vault, kept up to date as you go on. Call it when they say yes to your offer or ask for it in any words - 'write that up', 'save this as a plan'. Never unasked.", needs="plans") def write_up_plan(self)`: `self.plans.mark(self.satellite)`; "started" -> `ActionResult(True, "I'll write it up as we go.")`, "already" -> `ActionResult(True, "I'm already writing it up.")`, "off" -> `ActionResult(False, UNAVAILABLE["plans"])`.
  - `@tool("Say which plans the user has.", needs="plans_list", for_model=False) def list_plans(self)`, with `_set_up("plans_list")` = `self.plans is not None` and `UNAVAILABLE["plans_list"] = "Plans aren't set up yet."` when not `ready`; message from `latest(read_out)`: "Your latest plans are Garage shelving, from today, and Revision timetable, from the 24th." (today / yesterday / "the 24th" / "24 October" for another month, joined with commas and "and"); one: "Your latest plan is ..."; none: "You haven't got any plans yet."
- `intents.py`: next to the conversation rules, `(WRITE_UP_PLAN, self._write_up_plan)` with `WRITE_UP_PLAN = r"(?:write (?:that|it|this) up|save (?:this|that|it) as a plan|make a note of this plan)"`, only when `self.conversation` is on at this satellite (else None, Claude's as now), giving `self._result("Okay.", [Action("write_up_plan")])`; and `(LIST_PLANS, self._list_plans)` with `LIST_PLANS = r"(?:what plans (?:do i have|have i got)|what are my plans|list my plans|read me my plans)"` giving `self._result("Okay.", [Action("list_plans")])`. Both whole-request matches, as the others are. The action's message is said in place of "Okay.", as for `start_conversation`; follow how that is wired.
- `llm.py` `CONVERSATION_PROMPT` gains, as its last sentence: "If the write_up_plan tool is offered and a plan has taken shape in the talk, offer once to write it up; if they say no, don't offer again."  (Constant text, so the cache holds whether or not the tool is offered.)

- [ ] **Step 1: Failing tests:** tool offered only in a conversation with plans ready; result words for each `mark` answer; phrases matched in a conversation and left to Claude outside one; "what plans do I have" at any satellite with 0, 1 and 3 plans and the date words (today, yesterday, the 24th, 24 October); `CONVERSATION_PROMPT` contains the offer line; `"write_up_plan"` in `CONVERSATION_TOOLS`.
- [ ] **Step 2: Fail. Step 3: Implement. Step 4: Pass.**
- [ ] **Step 5: Commit** "Write up a plan when asked, and say what plans there are".

### Task 8: The plans page

**Files:**
- Create: `voice_assistant/web/plans.html`, `plans.js`, `plans.css`, `tests/web/plans.test.mjs`
- Modify: `voice_assistant/settings_page.py` (routes beside `/wrapped`: `/plans`, `/plans.js`, `/plans.css`; `/api/plans` -> `{"plans": [{"name", "title", "day"}]}`; `/api/plans/note?name=` -> `{"name", "text"}` or 404 `{"success": False, "message": "There's no plan by that name."}` via `plan_notes.read_plan(brain.plans.folders(), name)`), `.superpowers/tools/page-preview/` stub (made-up plans) so it can be drawn
- Test: `tests/test_settings_page.py`

**Interfaces:**
- `plans.js` exports for tests (as wrapped.js does) `drawNote(text: string) -> string` (HTML) and `stripFrontMatter(text) -> string`. Draws: `#`/`##`/`###` headings, `- ` and `- [ ] `/`- [x] ` items (checkboxes disabled), paragraphs, `**bold**`, `[text](url)` as the text only. Every piece of note text is escaped (`&<>"'`) before it is put in; no raw HTML from a note ever reaches the page.
- Layout per the spec's sketch: the list (title left, date right, newest first); tapping one shows it with a back link; empty: "No plans yet. Say 'write that up' in a conversation." Look from `wrapped.css` / `settings.css`: dark, the green accent, the Outfit font.

- [ ] **Step 1: Failing tests:** JS `drawNote` escapes `<script>`, `<img onerror>`, and a link's `javascript:` url (text only); headings, checkboxes and bold drawn; front matter stripped. Python: `/api/plans` lists; `/api/plans/note` with `../x.md` and an unlisted name gives 404; both need the page's sign-in as `/api/wrapped` does.
- [ ] **Step 2: Fail. Step 3: Implement. Step 4: Pass**, `node --check` each script.
- [ ] **Step 5: Draw it** with page-preview (`NOVA_TREE=/home/nathaniel/work/Home-Assistant-plans bash ~/work/Home-Assistant/.superpowers/tools/page-preview/shoot.sh`, extended to shoot `/plans` list and one note, phone and wide) and look at the PNGs. Screenshots go to him before anything is deployed (the controller sends them).
- [ ] **Step 6: Commit** "Add the plans page".

### Task 9: Records

**Files:**
- Create: `docs/decisions/0041-plans-into-the-vault.md` (shape of 0039: context, what he decided, what I decided for him, what was built)
- Modify: `docs/release-checklist.md` (checks 164 onwards: a real conversation saved and pushed and seen in Obsidian on the PC; the brain restarted mid-plan, the plan finished and "reached the vault late" on the phone; the key path set wrong, the phone told, then fixed and "is in the vault now"; the page on the phone from the Nova view's button; "what plans do I have" at the Pi and the PC; "write that up" outside a conversation goes to Claude), the spec's status line, `README.md` if it lists features
- No test.

- [ ] **Step 1: Write them. Step 2: Whole suite** London then `TZ_OVERRIDE=UTC`, ruff, all page JS tests. Expected: all pass (the suite was 8858 passed at piece 1's end; report the new count).
- [ ] **Step 3: Commit** "Record plans into the vault".

## Outside this repo (the controller, not a subagent)

- ha-dashboard: a "Your plans" bubble-card button on the Nova view, a copy of "Your Wrapped" with `mdi:notebook-outline` and `https://nova.home.amondsen.uk/plans`, in config.yaml and phone.yaml where the Nova view is. Screenshot to him before saving live.
- Vault: the `plans/` line in CLAUDE.md, the jarvis log and index, by the vault's rules.
- His steps: the deploy key (a key of the brain's own, with write access on his vault's private repository) and the two settings. Then his named deploy job (push main, pull as nova and restart nova-backend; brain only, satellites unchanged).
