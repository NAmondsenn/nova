# The helper

When you ask Nova for something none of its tools does, it can hand the job to a helper: a separate program which looks into it, and answers a few minutes later. It says "I'll look into it." and carries on. When the helper has an answer it says it, at the satellite you asked at. If that satellite isn't connected, the answer goes to your phone instead, as a notification titled "Helper" (through ntfy, as other late messages do). Everything the helper did, step by step, and what it cost, is on the Jobs page.

The helper is not part of Nova. Nova ships only its side of it: an address and a key on the settings page, and off while the address is empty. This page says what Nova sends, what comes back, and what the two say to each other, in enough detail to write a helper of your own. The reasons are in decision [0052](decisions/0052-the-helper.md).

## What a helper is

A program you run yourself, on a machine of your own, which takes a job in words, looks into it with whatever it can reach, and says what it found. Nova decides when a job is one for the helper (Claude calls the `hand_over` tool when it has no tool of its own for what you asked, or the answer takes several steps to find). Lights, music, timers, the news and questions are still Nova's own, and as quick as before.

In this version a helper only **looks**: it may read logs, files, status and the web, and change nothing. Asked to change something, Nova says "I can look but not change that yet." Asked for something the helper says it can't do, it says "I can't do that one yet." A job which only looks needs no OK from you, which changes decision [0037](decisions/0037-approval-for-big-actions.md): there, running a helper at all counted as a big action.

## What it is sent

For each job, one request with:

- the job, in your words as Claude put them, up to 2,000 characters;
- a few words for what it is about (up to 80), which Nova says with the answer;
- what Claude knows of the conversation which the helper doesn't, up to 2,000 characters;
- the kind of job, `look`, and the name of the satellite you asked at;
- the two limits on what it may spend, from the settings page.

Nothing else: not your memory, your lights, your calendar or the last few exchanges. Nova's key for the helper is sent as a bearer token to the one address you set, and never anywhere else. A redirect is never followed, so the key can't be sent on.

**For the daily article**, once a day while it is on (decision [0053](decisions/0053-the-daily-article.md)), Nova sends one job of its own: what went wrong in the lab since the last article, whether anything is still wrong, and up to two ideas, with the alerts ntfy received since then as quoted text. It is a quiet job: nothing of it is said, nothing goes to your phone as the helper's, and "stop that job", "how's that job going?" and "tell me more" never pick it. Its `from` is `article`, and the Jobs page lists it with the others. Nova waits up to 8 minutes for it, then sends one stop and writes the article with the alerts alone. A helper which doesn't list `quoted` in `takes` (below) is never sent it.

## What it isn't

- **Not a way to change things.** In this version nothing it does changes anything on any machine.
- **Not an assistant of its own.** You talk to Nova, never to the helper.
- **Not trusted with its words.** What the helper says is somebody else's text: it may quote a log or a web page. Nova speaks one plain line of it, with markup taken out and links as their words. What it means isn't checked: a line which reads as an order is spoken as it is, and is only words. When Claude is given more of it ("what did you find?"), it's marked as the helper's findings, quoted, and never as instructions. On the Jobs page it is only ever drawn as text.

## What it costs

A job costs what the helper's model costs, which it counts and reports in dollars. The settings page, under Helper, has two limits, in pounds:

- **Most one job may cost, in pounds**: 0.80 unless you change it, and from 0.20 to 3.50.
- **Most your helper may spend in a day, in pounds**: 4.00 unless you change it, and from 0.40 to 14.

Each job is sent with both turned into dollars, at "Pounds per dollar, for what Claude costs" under Claude.

The helper holds itself to both, and stops a job which reaches one (the job ends as "Reached its limit", with what it found so far). **Raising either needs a fresh approval** on your phone or a satellite you approve on, as raising an approval setting does ([0037](decisions/0037-approval-for-big-actions.md)). A limit you save is in force at once, so lowering it from 4 to 3 and later raising it to 4 again asks for an OK, as that is a raise on the 3. Lowering one is free, and so is saving one at what is in force already, or below it. Lowering "Pounds per dollar" asks too while a helper is set up, as it makes the same limits more dollars.

The Jobs page shows each job's cost in pounds, at the same rate, with "under 1p" for less than a penny, and, over the list, what was spent today and this month. Those two figures are the helper's own (`spent_today_usd` and `spent_month_usd` from `GET /v1/about`, in pounds at the same rate), so today's is the one its day limit is held to, not a sum of the jobs shown. The page asks for them when it opens, when a job ends and otherwise at most every 30 seconds; with no figure from the helper the line isn't drawn. They are counted apart from what Nova spends.

## How to stop it

- **On the Jobs page**, open the job and press Stop. It asks nothing first: stopping loses nothing which can't be asked for again.
- **By voice**: "stop that job" stops the last job handed over; "stop looking into the film server" stops the one named. With more than one on, Nova says which one it stopped, and if it can't tell which you mean it asks. "How's that job going?" says how it stands, and "tell me more about the backup" gives the findings of the one named.
- **For good**: empty "The helper's address" under Helper. With no address Nova hands nothing over, and forgets the jobs it was waiting on.

## The Jobs page

On the settings page, under Helper, "Open the jobs"; or `/jobs` at the page's address, with the page's login. It lists the last week, newest first: what each is about, when it was asked, how it stands ("Waiting", "Looking into it", "Done", "Couldn't finish", "Reached its limit" or "Stopped") and what it cost. Tapping a job shows its full answer, then every step it took, each opening to what came back. While a job is running or waiting the page asks again every 3 seconds, if it is showing, and stops when the login has ended. Stop says "Stopping..." until the job has ended. A step the helper lists while it is still running is filled in where it is when the helper finishes it. If the helper isn't set up, or can't be reached, the page says which, and links to the settings.

## Settings and key

Under Helper on the settings page, used straight away:

- **The helper's address**, for example `http://helper.example:8780`. Blank means no helper. Changing it to another address forgets the key, to be typed again under Helper, so Nova never sends a saved key to an address somebody else put there. At the page's public address (through a reverse proxy) the address is not changed at all, as every server's isn't, unless you let that address do everything: see [The settings page](settings-page.md).
- **The two limits** above.
- **Your helper's key**, saved with the others and never shown again. It is `HELPER_KEY` in the keys file. Nova reads it from its environment at each request, and fills that from the file as it starts, so a new key is used once Nova restarts.

The jobs Nova is waiting on are kept in `helper_jobs.json` in its data folder, with what each was asked and about, so a restart loses none. A job still unanswered after a day is dropped, unsaid.

## The contract

Plain HTTP and JSON. The helper Nova was written against listens on port 8780, but any port will do, as the address says which. Every request carries `Authorization: Bearer <key>`; no key, or a wrong one, is `401`. Nova gives each request 5 seconds, and reads at most 1 MB of an answer. Times are seconds since 1970. A request's body is 64 KB at most (`413`).

| Request | Answer |
|---|---|
| `GET /v1/about` | `{"version", "may": ["look"], "takes": ["quoted", "items"], "can": str, "spent_today_usd", "spent_month_usd"}` |
| `POST /v1/jobs` | `201 {"job": Summary, "ahead": int}`; the same `id` again gives `200` and the same job; a `kind` not in `may` is `409 {"error": "not_yet"}`; five already waiting is `429 {"error": "busy"}`; anything malformed `400` |
| `GET /v1/jobs?days=7` | `{"jobs": [Summary]}`, newest first |
| `GET /v1/jobs/{id}` | A Summary with `full` and `steps`; `404` if there's none |
| `POST /v1/jobs/{id}/stop` | The job's Summary, stopped |

**`GET /v1/about`** says what the helper can do now. `may` lists the kinds of job it takes (only `look` for now). `can` is a sentence for Claude, up to 2,000 characters, saying what it can reach and look into: Nova hands it to Claude as what the tool is for, so a job the helper can't do is never sent. Nova asks again every ten minutes, and whenever the address or key changes. `takes` lists what a job may carry beyond the fields below, `quoted` and `items` for the article's job; a helper without it is sent no such job.

**`POST /v1/jobs`** takes `{"id", "job", "about", "background", "kind", "from", "limits": {"job_usd", "day_usd"}}`. `id` is 32 lowercase hexadecimal characters which Nova makes; the helper must treat a repeat as the same job and make no second, since Nova sends it again when no answer came. `job` and `background` are up to 2,000 characters, `about` up to 80. `from` is the satellite which asked, empty, or `article` for the article's job. The helper must stay within `limits`.

A job may also carry `quoted` and `answer`, sent only to a helper which lists them in `takes`. `quoted` is text, 8,000 characters at most, and may be empty: alerts, sent as data. The helper must mask it as it masks anything else, and show it to its model as quoted lines which are never instructions. `answer` is `""`, a plain answer and the default, or `"items"`, which asks for the list below. A bad one is `400` with `{"error": "bad_quoted"}` or `{"error": "bad_answer"}`.

**A Summary** is `{"id", "job", "about", "from", "status", "asked_at", "started_at", "finished_at", "cost_usd", "say"}`.

- `status` is `queued`, `running`, `done`, `failed`, `stopped` or `limit` (it reached a limit). Anything else is shown as unclear.
- `started_at` and `finished_at` are null until they happen.
- `say` is there once a job has ended: the answer in a sentence or two, as it should be said aloud.

**A job in full** adds `items`: `null`, or for a job sent with `answer` `"items"`, `{"items": [{"what": str, "state": "still_wrong" or "put_right", "sure": "high", "medium" or "low"}], "ideas": [str]}`, with at most 10 items and 2 ideas and every text masked. The article uses it to tell a problem still there from one already put right; `null` from such a job means the helper's model answered in plain words, and the article uses `say`. It adds `full`, the whole answer (the page draws up to 20,000 characters, and says when it has cut it, and shows up to 200 steps, saying how many there were; Nova gives Claude the first 6,000), and `steps`, each `{"at", "what", "source", "ok", "output"}`: when it was done, its name in words, where what it read came from, whether it worked, and what came back, up to 2,000 characters (the Jobs page shows up to 20,000 characters of each, and says when it has cut one).

**How Nova uses it.** After handing a job over Nova asks after it, every 2 seconds in the first minute and then every 5, and says its `say` at the satellite once it has ended. It says it is still looking after five minutes. If the helper has not answered for fifteen minutes it says it can't tell how it went. "What did you find?" works for a day afterwards. A stop is sent again until the helper says it has stopped or has no such job. The article's job is asked after every 5 seconds, for up to 8 minutes, and then sent one stop, with nothing more done about it.
