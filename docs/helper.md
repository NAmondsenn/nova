# The helper

When you ask Nova for something none of its tools does, it can hand the job to a helper: a separate program which looks into it, or changes what you want changed, and says how it went. Nova says "I'll look into it." or "I'll work on it." and carries on. What the helper found is said at the satellite you asked at, minutes later. A change can take hours, asks you what it needs to know, and goes live only once you have said yes to it. A helper may also put something small right on a server without asking, such as starting again what has crashed. Everything the helper did, step by step, and what it cost, is on the Jobs page.

The helper is not part of Nova. Nova ships only its side of it: an address and a key on the settings page, and off while the address is empty. This page says what Nova sends, what comes back, and what the two say to each other, in enough detail to write a helper of your own. The reasons are in decisions [0052](decisions/0052-the-helper.md) and, for changes, [0055](decisions/0055-the-helper-makes-changes.md).

## What a helper is

A program you run yourself, on a machine of your own, which takes a job in words and works on it with whatever it can reach. Nova decides when a job is one for the helper (Claude calls the `hand_over` tool when it has no tool of its own for what you asked, or it takes several steps). Lights, music, timers, the news and questions are still Nova's own, and as quick as before.

There are two kinds of job:

- **A look** finds something out: it may read logs, files, status and the web, and changes nothing. It takes a minute or more, and needs no OK from you, which changes decision [0037](decisions/0037-approval-for-big-actions.md): there, running a helper at all counted as a big action. Its answer is said at any hour, as you have just asked, or goes to your phone if the satellite you asked at isn't connected, as a notification titled "Helper" (through ntfy, as other late messages do).
- **A change** makes, fixes or changes something: a program of yours, a setting on a server, or Nova herself. The helper says whether it makes changes at all, and a helper may do nothing but look.

It can be any job. Nova has no list of what it may be about: the helper says in a sentence what it can reach, Claude goes by that, and a job the helper can't do is for the helper to turn down. Asked for a change while the helper only looks, Nova says "I can look but not change that yet." and sends nothing.

## How a change goes

1. **You ask.** "The clock on the wall goes dark at six, it should be ten." Nova first says back what it understood, in one short sentence, and then "I'll work on it." If Claude gave no such sentence, Nova names what the job is about instead: "About the clock's light: I'll work on it." If you only say "fix that", and nothing said before tells what's wrong, it asks "What's wrong with it?" first.
2. **The helper works on it**: it looks into it, plans it, builds it and tries it out, apart from what you use. Nova says nothing meanwhile, as that can be hours. "How's that job going?" says where it is, and the Jobs page when it's likely to be ready, once a change to the same project has been through its tests before. The job's own page shows each step with its time, how long the one under way has taken, and the newest thing done in it.
3. **It may have a question.** Your phone gets "A question about the clock's light", and the satellite you asked at says "I've a question about the clock's light. It's on your phone." You answer on the Jobs page.
4. **It's ready.** Your phone gets "Ready: the clock's light", and the satellite says "The change for the clock's light is ready. It's on your phone." On the Jobs page is a card: what there was and what there will be, how it was tested, what else changes, and pictures if there are any. **Nothing is live yet.** The card leads to the helper's own page, where you put it live. You can also say what isn't right, and it's built again with another card, or drop it.
5. **It goes live, and Nova says how that went**, once.

**A change to Nova herself** needs one more step, which she takes by herself: once you have put it live and it's on GitHub, she updates as [Update Nova](updating-and-removing.md#updating) would. She waits until she's free, however long that takes, says "Updating. I'll be back in a minute." where you asked, restarts, and says "I'm updated." The satellites follow as ever. Once the new code has run for a minute she tells the helper, and says how the change went as for any other. If the update fails, or the new code doesn't start, she is back on the code she had, and the helper takes the change off GitHub again. No second update is tried for the same change. In the quiet hours she updates all the same and says nothing of it, but what needs you goes to your phone, without a sound. Following "Releases", she doesn't update for a change, as no release has it yet, and tells the helper so. She does this only for a change she handed over, put back, or answered for you.

While that update waits for her to be free, Update Nova says "I'm already updating.", as one is under way. If she was stopped while the updater was at work and systemd doesn't answer her when she starts, she can wait up to 30 minutes for the updater before she says how the update went.

Each question and each card is told once, whatever restarts, and has been told only once your phone has it: what's said may be said to an empty room. If your phone can't be reached, the satellite says it all the same, ending with "It's on the Jobs page.", and Nova goes on trying your phone every ten minutes, without saying it again, for as long as the job waits for that. A tap on the notification opens the job. In the quiet hours (the ones under Notifications) nothing is said, and the notification makes no sound. How a change ended is said at the satellite, or goes to your phone in the quiet hours or if the satellite isn't connected. If how it ended can't be told either way, that is tried again every ten minutes too. With no phone topic set, a question or a card is only said, and that is enough.

If your Claude plan's limit is reached, the change waits for it to reset and goes on by itself. That is only said on the Jobs page.

A change waits for you for a week, and the helper then stops it and says so. Nova follows it until eight days have gone by with nothing new.

Two more things can be done on the Jobs page. **Continue in Claude** stops the job and gives you a line to say to Claude, to carry on there yourself. A change which couldn't be finished, or reached its limit, gives you that line too, as its work so far is kept. **Put it back**, on a change which is live, or which went wrong and of which some may still be there, starts a new job which takes that back, with a card of its own.

Voice only ever hands a change over, stops it, or tells how it stands. Nova can't put one live, answer its question or drop it, whoever asks: saying yes is done on the helper's page, by you.

## Jobs for websites

Some things only a website can say, at the moment you ask: whether a five-a-side pitch is free tonight, whether a shop near you has something in stock, what a ticket costs. Nova's own web search finds facts and news, not those. A helper with a browser of its own can say that it takes such jobs, and Claude then hands them over: a look like any other, of which Nova says "I'll look into it." and later what was found. It only looks: a look never books, buys or signs in. What else Claude knows of the conversation isn't sent with it, nor is Nova's log, as a web page could coax either out of the helper. So Claude is told to put everything you said about it into the job itself.

Many websites ask where you are, so Nova sends the helper a town with such a job, and with no other:

- **Asked at your phone, the town the phone is in**, which Nova asks the phone for at that moment, if you allow the app location. If the phone can't say, or its app is too old to, no town is sent. It is never the town you live in instead, as you may be anywhere. If that is because location is switched off or not allowed, Nova tells you so, once a day at most.
- **Asked at a computer which is away from home, no town.** A Mac says whether it is on your home network. For one which doesn't say but [travels with you](calendar-and-journeys.md#travels-with-me), Nova goes by whether Home Assistant has you at home.
- **Asked anywhere else, "Your town"**, under Journeys on the settings page.
- **The first half of your postcode**, if you gave it under Helper, but only while that town is the one under "Your town", spelt the same.

Never the street or the point your phone is at. Neither the town nor the postcode is in Nova's log, and Claude isn't told them. What the helper found does go to Claude when you ask about it, and may name the place. What the helper gives a website is its own business. "Use websites", under Helper, switches all of it off: Claude hands over no such jobs, and with every look Nova tells a helper which can use websites not to ask them anything. To a helper which doesn't take jobs for websites such a question goes as any other look, with no town.

Some websites refuse a browser like the helper's. Nova then says so, and "I've sent a link to your devices.": a notification through ntfy's phone topic, which names the website and opens the page as you tap it. It makes no sound in the quiet hours. With no phone topic, or if it couldn't be sent, Nova says that the link is on the Jobs page, where it always is as well.

## What it is sent

For each job, one request with:

- the job, in your own words, up to 2,000 characters;
- a few words for what it is about (up to 80), which Nova says with the answer;
- what Claude knows of the conversation which the helper doesn't, up to 2,000 characters, but not with a job for websites;
- the kind of job, `look` or `change`, and the name of the satellite you asked at;
- the two limits on what it may spend by looking, from the settings page.

With a change, to a helper which takes it:

- who pays for the code work, your plan or your key, and the most it may cost;
- which version of Nova's code is running, if Nova knows, so that a change to Nova is made from what you have.

With a job about Nova herself, to a helper which makes changes: **the last ten minutes of Nova's own log**, up to 8,000 characters, the newest kept. So "you just said that twice" can be looked into. With "Keep what's said in the logs" on, what was said in those minutes is in it. With it off the log still names songs, rooms and devices, has errors, and says which login did what on the settings page. The helper is to mask keys and the like before it keeps or shows any of it. The log is sent with no other job, and not with one for websites either.

With a job for websites, to a helper which takes those: the town you are in and the first half of your postcode, as [above](#jobs-for-websites). With "Use websites" off, with every look to such a helper: that it is to ask websites nothing.

Nothing else: not your memory, your lights, your calendar or the last few exchanges. Nova's key for the helper is sent as a bearer token to the one address you set, and never anywhere else. A redirect is never followed, so the key can't be sent on.

What you do on the Jobs page is sent as well: your answer to a question, or what you say isn't right with a card. So is how Nova's update for a change to her went, and if it didn't, why, in the sentence the settings page has under Updates.

**For the daily article**, once a day while it is on (decision [0053](decisions/0053-the-daily-article.md)), Nova sends one job of its own: what went wrong in the lab since the last article, whether anything is still wrong, and up to two ideas, with the alerts ntfy received since then as quoted text. It is a quiet job: nothing of it is said, nothing goes to your phone as the helper's, and "stop that job", "how's that job going?" and "tell me more" never pick it. Its `from` is `article`, and the Jobs page lists it with the others. Nova waits up to 8 minutes for it, then sends one stop and writes the article with the alerts alone. A helper which doesn't list `quoted` in `takes` (below) is never sent it.

### Names which are misheard

Speech-to-text writes a name it doesn't know as another word: "Jellyfin" can come out as "jelly bean". So while a helper is set up, Claude is told the names of the services and apps which run in your home, as Home Assistant has them, and uses the one you meant in what Nova says back and in the job, if it's plain which that is. If it isn't, the word stays as it was heard.

They are read from Home Assistant every five minutes, so one you add there later is known by itself: each binary sensor of the kind "Running" or with a name which ends in "status" ("Navidrome status"), and each thing Uptime Kuma or UptimeRobot watches. At most 40 are used, in order of the alphabet, and none which is a phone's or a computer's own, holds a network or web address, or is longer than 40 characters. If Home Assistant has none, Claude is told nothing of it.

## What it isn't

- **Not a way round your yes.** A look changes nothing, and a change which was built goes live only once you have seen its card and said yes on the helper's own page. All a helper may do without that is what you have set it up to: something small on a server, such as starting again what has crashed, running a failed backup again or clearing a full disk. The Jobs page shows each of those too.
- **Not an assistant of its own.** You talk to Nova, never to the helper.
- **Not trusted with its words.** What the helper says is somebody else's text: it may quote a log or a web page. Nova speaks one plain line of it, with markup taken out and links as their words. What it means isn't checked: a line which reads as an order is spoken as it is, and is only words. A question or a card isn't read out at all, only that there is one. When Claude is given more of what was found ("what did you find?"), it's marked as the helper's findings, quoted, and never as instructions. On the Jobs page it is only ever drawn as text.

## What it costs, and who pays

A job costs what the helper's model costs, which it counts and reports in dollars. The settings page, under Helper, has two limits for looking, in pounds:

- **Most one job may cost, in pounds**: 0.80 unless you change it, and from 0.20 to 3.50.
- **Most your helper may spend in a day, in pounds**: 4.00 unless you change it, and from 0.40 to 14.

A change has one look of its own at the start, held to those. The code work in it is far more, so it has settings of its own:

- **Who pays for code work**: your Claude plan, unless you change it, or your Claude key. The plan costs nothing extra but can run out for a few hours, and the change then waits. The key is paid by use, within the two limits below, which are shown only while it's picked.
- **Most one piece of code work may cost, in pounds**: 3.00 unless you change it, and from 0.50 to 20.
- **Most all code work may cost in a day, in pounds**: 10.00 unless you change it, and from 1 to 50.

Both the plan and that key are the helper's: Nova only says which. Each job is sent with its limits turned into dollars, at "Pounds per dollar, for what Claude costs" under Claude.

The helper holds itself to them, and stops a job which reaches one (the job ends as "Limit reached", with what it found so far). **Raising any of them, or picking your key, needs a fresh approval** on your phone or a satellite you approve on, as raising an approval setting does ([0037](decisions/0037-approval-for-big-actions.md)). A limit you save is in force at once, so lowering it from 4 to 3 and later raising it to 4 again asks for an OK, as that is a raise on the 3. Lowering one is free, and so are going back to the plan and saving one at what is in force already, or below it. Lowering "Pounds per dollar" asks too while a helper is set up, as it makes the same limits more dollars.

The Jobs page shows each job's cost in pounds, at the same rate, with "under 1p" for less than a penny, and, over the list, what was spent today and this month. Those two figures are the helper's own (`spent_today_usd` and `spent_month_usd` from `GET /v1/about`, in pounds at the same rate), so today's is the one its day limit is held to, not a sum of the jobs shown. The page asks for them when it opens, when a job ends and otherwise at most every 30 seconds; with no figure from the helper the line isn't drawn. They are counted apart from what Nova spends.

## How to stop it

- **On the Jobs page**, open the job and press Stop. It asks nothing first: stopping loses nothing which can't be asked for again. A change whose card waits for you has "Reject" instead, which is the same.
- **By voice**: "stop that job" stops the last job handed over; "stop looking into the film server" stops the one named. With more than one on, or for a change, Nova says which one it stopped, and if it can't tell which you mean it asks. "How's that job going?" says how it stands, and "tell me more about the backup" gives the findings of the one named.
- **For good**: empty "The helper's address" under Helper. With no address Nova hands nothing over, and forgets the jobs it was waiting on. The helper may go on with what it has, so stop that first.

A change which is going live can't be stopped any more. Nova then says "It's too late to stop that one: it's going live." and tells you how it went. The Jobs page can put it back.

## The Jobs page

On the settings page, under Helper, "Open the jobs"; or `/jobs` at the page's address, with the page's login. It lists the last week, newest first: what each is about, when it was asked, how it stands ("Queued", "In progress", "Completed", "Failed", "Limit reached" or "Stopped") and what it cost. Tapping a job shows its full answer, then every step it took, each opening to what came back. Between them, for an answer from a website, is a picture of the page the answer came from, which opens large. An address in an answer is only text, and never a link. While a job is running or waiting the page asks again every 3 seconds, if it is showing, and stops when the login has ended. Stop says "Stopping..." until the job has ended. A step the helper lists while it is still running is filled in where it is when the helper finishes it. If the helper isn't set up, or can't be reached, the page says which, and links to the settings.

With a helper which makes changes there is more. Jobs which wait for you stand at the top, under "Waiting for you", with what for: "Question for you", or "Ready for your approval" for a card. The Helper line on the settings page counts them too. A running change says what it's at ("Investigating", "Planning", "Building", "Reviewing", "Going live", or "Fixing" while something small is put right on a server, which waits for no approval), and one which waits for your Claude plan says "Paused for your Claude plan", with when it carries on if that's known.

- **A question** has its answers as buttons, and a box for your own words.
- **A card** starts with a line which says "Careful" if the change is to the helper's own safety rules or to how Nova asks for your OK. Then come the project, what was, what is now, how the tests went, anything else which goes live with it, and the pictures, each of which opens large.
  - **Put it live** opens the helper's own page, named under the button, where you approve it. Nova can't give it.
  - **Request changes** asks what to change, and it's built again, with a new card.
  - **Reject** asks once, and nothing goes live. Only the card you saw is rejected: if another has come since, you are shown that one.
- **Continue in Claude** is there until a change goes live, and asks once, as Nova stops working on it. The line it gives you is there again whenever you open the job. It's also there on a change which ended as "Failed" or "Limit reached". It asks nothing then, as nothing is left to stop, and gives you the line each time you press it.
- **Put it back** is on a change your helper says can be put back: one which is live, or one which couldn't be finished and of which some may still be there, and then the page says so. It isn't there while another job puts that back, nor once it has, nor while something newer of the same project is there, which has to be put back first. It asks once, and changes nothing by itself: you see a card first.
- What was asked, the plan, what changed in the code and the steps it took are folded at the bottom.

After each of them the page says what became of it, for as long as the job stands as it did then. If no answer came back it says that it can't tell, and not that it didn't work: the job itself shows a moment later. Once a change has been told to stop, on any page or by voice, it says "Stopping..." until the job has ended, or until Nova knows that the stop came too late.

At the page's public address (through a reverse proxy) a change can be read, with its card and its pictures, but not answered, stopped or put back, unless you let that address do everything: see [The settings page](settings-page.md). A look can be stopped there.

## Settings and key

Under Helper on the settings page, used straight away:

- **The helper's address**, for example `http://helper.example:8780`. Blank means no helper. Changing it to another address forgets the key, to be typed again under Helper, so Nova never sends a saved key to an address somebody else put there. At the page's public address (through a reverse proxy) the address is not changed at all, as every server's isn't, unless you let that address do everything: see [The settings page](settings-page.md).
- **Who pays for code work, and the four limits** above.
- **Use websites**, on unless you change it, and **First half of your postcode**, blank unless you give it: see [Jobs for websites](#jobs-for-websites). A whole postcode isn't taken.
- **Your helper's key**, saved with the others and never shown again. It is `HELPER_KEY` in the keys file. Nova reads it from its environment at each request, and fills that from the file as it starts, so a new key is used once Nova restarts.

A notification opens the Jobs page at the settings page's own address: the one set there, or the one Nova worked out itself. With neither, it opens nothing.

The jobs Nova is waiting on are kept in `helper_jobs.json` in its data folder, with what each was asked and about, what you have been told of it, and whether Nova has updated for it and how that went, so a restart loses none, tells you nothing twice and starts no second update. The town which goes with a job for websites is kept there only until the helper has the job, for sending the same again. A look still unanswered after a day is dropped, unsaid, and a change after eight days with nothing new.

## The contract

Plain HTTP and JSON. The helper Nova was written against listens on port 8780, but any port will do, as the address says which. Every request carries `Authorization: Bearer <key>`; no key, or a wrong one, is `401`. Nova reads at most 1 MB of an answer, or 5 MB of a picture, and gives each request 5 seconds, but 20 to stop, build again, drop or take over a change, as those may wait until something has ended. Times are seconds since 1970. A request's body is 64 KB at most (`413`). An error is `{"error": word}`, and a fault of the helper's own is `500`.

### Every helper

| Request | Answer |
|---|---|
| `GET /v1/about` | `{"version", "may": ["look"], "takes": ["quoted", "items"], "can": str, "spent_today_usd", "spent_month_usd"}`, and while `takes` has `web` also `"can_web": str` |
| `POST /v1/jobs` | `201 {"job": Summary, "ahead": int}`; the same `id` again gives `200` and the same job; a `kind` not in `may` is `409 {"error": "not_yet"}`; five of its kind already waiting is `429 {"error": "busy"}`; anything malformed `400` |
| `GET /v1/jobs?days=7` | `{"jobs": [Summary]}`, newest first: those asked in the last so many days, 1 to 31, and every change which hasn't ended |
| `GET /v1/jobs/{id}` | A Summary with `full`, `items` and `steps`, for a look sent with `web` also `pictures`, and for a change `plan`, `diff` and `can_put_back`; `404 {"error": "not_found"}` if there's none |
| `POST /v1/jobs/{id}/stop` | The job's Summary, once it has ended; the same if it had ended already; `409 {"error": "answered"}` for a change which is going live |

**`GET /v1/about`** says what the helper can do now. `may` lists the kinds of job it takes: `look`, and `change` if it makes changes. `can` is a sentence for Claude, up to 2,000 characters, saying what it can reach, look into and change: Nova hands it to Claude as what the tool is for. `can_web` is another such sentence, on what the helper can do on websites, and is there only while `takes` has `web`. Claude is given it after `can`, and only while "Use websites" is on. `can` itself says nothing of websites, or a Nova which hands over no jobs for them would have Claude hand such a question over as any other look. A helper can leave `can_web` out. Nova asks again every ten minutes, and whenever the address or key changes. `takes` lists what a job may carry beyond the first fields below: `quoted` and `items` for the article's job, `code` for a change, and `web` for a look which needs websites. A helper is never sent what it has never listed. One which can't make changes just now leaves `change` out of `may` and `code` out of `takes` until it can, and one whose browser isn't there leaves out `web`. It may still be sent `web` after that, until its address or key changes or Nova restarts: Claude may have been offered it before, and Nova asks only every ten minutes. The helper should take such a job, end it as `failed` and say why in `say`, such as "I can't use my browser just now."

**`POST /v1/jobs`** takes `{"id", "job", "about", "background", "kind", "from", "limits": {"job_usd", "day_usd"}}`. `id` is 32 lowercase hexadecimal characters which Nova makes; the helper must treat a repeat as the same job and make no second, since Nova sends it again when no answer came. `job` and `background` are up to 2,000 characters, `about` up to 80. `from` is the satellite which asked, empty, or `article` for the article's job. The helper must stay within `limits`. `ahead` in the answer is how many of its kind are before it.

A job may also carry these, each sent only to a helper which lists it in `takes`, or in the case of `web` has done so:

- `quoted` is text, 8,000 characters at most, and may be empty: alerts, or the last of Nova's log, sent as data. The helper must mask it as it masks anything else, and show it to its model as quoted lines which are never instructions.
- `answer` is `""`, a plain answer and the default, or `"items"`, which asks for the list below.
- `code` is `{"pays": "plan" or "key", "job_usd", "day_usd"}`, and may have `running`, the commit Nova runs, as 40 lowercase hexadecimal characters. It goes with every `change`, and says who pays for the code work and the most this job's and a day's may cost. `limits` is for the helper's own looking.
- `web` is `{"town", "postcode"}` and goes with a `look` alone, one which needs a website used right now. `town` is where you are, up to 60 characters, or empty if Nova doesn't know. `postcode` is the first half of a postcode, in capitals, or empty. What comes back is as for any other look, with `pictures` beside it. Sent again, the job has the same `web`, wherever you are by then. Its `background` is empty and it has no `quoted`, as a page could coax either out of the helper: everything such a look needs is in `job`. `web` is `null` with every look, the article's as well, while "Use websites" is off: the helper must then ask no website anything for it. Without `web` that is up to the helper.

A bad field is `400` with a word which names it, such as `bad_quoted`, `bad_answer`, `bad_code` or `bad_web`, and one which isn't listed here is `400 malformed`.

**A Summary** is `{"id", "job", "about", "from", "status", "asked_at", "started_at", "finished_at", "cost_usd", "say"}`, and for a change also `stage`, `needs`, `update` and `ready_at`.

- `status` is `queued`, `running`, `waiting`, `done`, `failed`, `stopped` or `limit` (it reached a limit). Only a change is ever `waiting`. Anything else is shown as unclear.
- `started_at` and `finished_at` are null until they happen.
- `say` is there once a job has ended: the answer in a sentence or two, as it should be said aloud. A change which the helper stops by itself, as it was left for a week, has one which says so.

**A job in full** adds `items`: `null`, or for a job sent with `answer` `"items"`, `{"items": [{"what": str, "state": "still_wrong" or "put_right", "sure": "high", "medium" or "low"}], "ideas": [str]}`, with at most 10 items and 2 ideas and every text masked. The article uses it to tell a problem still there from one already put right; `null` from such a job means the helper's model answered in plain words, and the article uses `say`. It adds `full`, the whole answer (the page draws up to 20,000 characters, and says when it has cut it, and shows up to 200 steps, saying how many there were; Nova gives Claude the first 6,000), and `steps`, each `{"at", "what", "source", "ok", "output"}`: when it was done, its name in words, where what it read came from, whether it worked, and what came back, up to 2,000 characters (the Jobs page shows up to 20,000 characters of each, and says when it has cut one). For a change they are the steps of its look and of the work on it, by their time. A step of the work has the `source` `workshop`, a `what` in plain words, and `"going"`: `true` for the one under way. While that goes on, each line of its `output` is a time, `HH:MM`, and what is being done, the newest last. The page shows the newest eight under "Where it is" while the change is worked on. A helper can leave them out, and the page then says only that it's working on it. For a look sent with `web` it adds `pictures`, the names of up to 10 pictures of the page the answer came from, or an empty list. They are named and fetched as a card's are (below), and the page shows each whole, in a space with the shape of 1280 by 900. The helper keeps them for 31 days after the job has ended, which is as far back as `days` goes. A helper can leave them out too. For a change it adds `plan`, up to 20,000 characters, and `diff`, up to 100,000, each `null` until there is one, and `can_put_back`: `true` when `put_back` would start a job now. That is so of a change which is live, and of one which ended as `failed` with some of it still there: left half way, on GitHub though Nova couldn't update herself with it, or live though the helper couldn't tell how it ended. The page can't tell these apart, and says only that some of it may still be there. It isn't so once another job has put it back, while one is at it, or while something newer of the same project is there, which has to be put back first. If the job which puts it back is dropped, or comes to nothing, it's `true` again. The page has Put it back only while it's `true`, whatever the `status`.

For a job sent with `web` it also has `link`: the address of the page of a website which refused the helper, if that is what the job came to, or `""`. `say` then ends with "The link is on the Jobs page.", in these words. Nova sends the link to the phone topic and says "I've sent a link to your devices." in place of that sentence. It sends nothing but the `http` or `https` address of a website, of 2,000 characters at most, with no name or password in it and nothing at home, and the website it opens stands in the message. A helper which leaves `link` out is heard as it was.

**How Nova uses it.** After handing a look over Nova asks after it, every 2 seconds in the first minute and then every 5, and says its `say` at the satellite once it has ended. It says it is still looking after five minutes. If the helper has not answered for fifteen minutes it says it can't tell how it went. "What did you find?" works for a day afterwards. A stop is sent again until the helper says it has stopped or has no such job. The article's job is asked after every 5 seconds, for up to 8 minutes, and then sent one stop, with nothing more done about it.

### A helper which makes changes

`stage` is where a change is: `looking`, `planning`, `building`, `checking`, `going_live` or `fixing` (something small is being put right on a server, such as a crash restarted, a failed backup run again or a full disk cleared, without anybody being asked), and empty while it's queued and once it has ended. A change which was looked into and waits its turn is given as `queued` again until it goes on. `update` is `true` when the change is to Nova's own code, is on its GitHub's `main`, and waits for Nova to be updated.

`ready_at` is when a running change is likely to have its card, or to be live once its `stage` is `going_live`: seconds since 1970, or `null` while nobody can tell. It is a guess, which the helper makes by how long the last changes took, and the Jobs page says it to the next five minutes, or "any minute". A helper can leave it out.

`needs` is `null` unless the change is `waiting`, and then says for what, by its `kind`:

| `kind` | With it | What it waits for |
|---|---|---|
| `question` | `n`, `text`, `options` (up to 4 to pick from) | An answer: one of the options, or your own words |
| `card` | `n`, `project`, `was`, `now`, `tests`, `also` (a list), `flags` (`rules`, `approvals`), `link`, `pictures` (names) | You, to put it live at `link`, which is the helper's own page, or to say it isn't right, or drop it |
| `limit` | `n`, `until` (a time, or `null`) | Claude's limit to reset. It goes on by itself |

`n` counts up over the life of a job, whatever the kind, and an answer names the one it's for, so a second tap or an old page changes nothing. Texts are up to 2,000 characters, `project` and each option and line of `also` up to 200. A card has up to 50 lines in `also` and 10 pictures, each name up to 40 small letters, digits and hyphens, then `.png`. `link` is an `https` address of up to 500 characters with a host by name or by its four numbers, and no user name in it: the Jobs page makes a button of no other, and says that the link doesn't look right. Its `flags` say what to take care with: `rules` is a change to the helper itself, and `approvals` one to Nova. All of it is masked by the helper, and so is what you write, before either is kept.

A question or a card left for a week ends the job as `stopped`, with a `say` which tells you.

| Request | Answer | The same sent again |
|---|---|---|
| `POST /v1/jobs/{id}/answer` `{"n", "answer"}` | Summary: the question is answered and the job goes on | `409 answered` |
| `POST /v1/jobs/{id}/again` `{"n", "why"}` | Summary: the card isn't right, and it's built again | `409 answered` |
| `POST /v1/jobs/{id}/drop` | Summary: the card which waits isn't wanted, and the job has ended as `stopped` | `409 answered` |
| `POST /v1/jobs/{id}/take_over` | `{"line": str}`, what to say to Claude to carry the job on, a look's too; it has ended as `stopped`. A change which had ended as `failed` or `limit` gives its line too, and stays as it ended. `409 ended` if it had ended in another way, or if nothing of it is kept any more | `200` and the same line |
| `POST /v1/jobs/{id}/put_back` | `201 {"job": Summary, "ahead": int}`: a new job, whose `id` the helper makes, which takes back what this one put live, or what there is of it. `409 nothing_live` if `can_put_back` is `false`, unless a job is putting it back already; `429 busy` | `200` and the same new job while it goes on |
| `GET /v1/jobs/{id}/pictures/{name}` | A PNG of up to 5 MB, which Nova passes on to the page after checking that it is one; `404` if the job has none by that name | How it stands then |
| `POST /v1/jobs/{id}/updated` `{"ok", "why"}` | Summary: how Nova's update went, for a job whose `update` is `true` | `409 answered` |

`answer` and `why` are 1 to 2,000 characters. The `why` of `updated` is empty when `ok` is `true`.

- **`409 answered`** means that what it was for doesn't wait any more: it was answered before, or the change is going live. From the moment it's put live none of `stop`, `again`, `drop` and `take_over` stops it.
- **`503 no_door`** means the page where a change is put live couldn't be asked, which those four do first, as you may have said yes there a moment before. **`503 not_now`** means what was said couldn't be kept safely. After either the job is as it was, and the same can be sent again. A card's `link` may lead nowhere until then, or until the next card.
- A helper which isn't set up to make changes answers `404` to all seven.

**How Nova uses it.** It asks after a change every 10 seconds, and every 30 while it waits or once the helper has been out of reach for fifteen minutes, which it doesn't tell you of. It tells you of each new `n` once, for a question and a card. An answer of yours is sent once. If its own answer is lost, Nova reads the job once: still waiting with the same `n`, it can be sent again; gone on, it got there, unless Nova knew of a higher `n` before it was sent. Two are sent once more instead, as the table says they give the same again: `put_back`, and `take_over` once the job is read as `stopped`, `failed` or `limit`. As `drop` names no card, Nova reads the job before it too, and sends it only if the card which waits has the `n` you saw. A stop is sent until it's delivered, and one which finds the change going live is taken back, and you hear how it went. A job from `put_back` is followed like one you asked for by voice. What you dropped, took over or stopped yourself isn't told to you again.

`update` starts one update of Nova, ever, for that job. Jobs which have it by the time she asks her updater share that one, and one which gets it later waits for the next. She sends `updated` once she knows how it went: `ok` is `true` only if she runs a version which has everything that was on `main` as she updated, and has for a minute. After a `false` the helper should take the change off `main` again, or the next update brings it. What `update` says after that changes nothing. If she was stopped on the way she takes the update up where it was, and if she can't tell how it went she says so, as `false`. New code which is in place, but which she couldn't restart into, is neither: she sends nothing until she has restarted. `updated` is sent until the helper has answered it, with the same waits as a look, for two days at most. Any answer but `200` and `409 answered` is followed by a look, so a `404` for it alone isn't taken for a lost job. A helper should end the job by itself if nothing comes, and say that it can't tell.
