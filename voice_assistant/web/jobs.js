// The Jobs page - see voice_assistant/helper.py, which hands jobs to Nova's helper, and
// settings_page.py, which serves this and answers for the helper.
//
// The list comes from /api/jobs, newest first, a week of them; tapping one opens it (its id goes in
// the address after a #, so back and reload work) from /api/jobs/job: its answer, then every step it
// took, each opening to what came back. A running job has Stop, and while one is running or waiting
// the page asks again every 3 seconds, so long as it is showing.
//
// A job which changes something (a change) also has what it waits for him to say: a question, or a card with
// what it was, what it will be and its pictures. Those jobs stand at the top of the list. What he says goes to
// Nova, which passes it on - all but Put it live, which is only a link to the helper's own page, where he gives
// his OK: Nova can't, and nor can this page. Each answer comes back as one word for what became of it, and the
// page has a sentence for each, which never says more than is known: an answer which was never heard may have
// got there. One thing is asked at a time, and while something is on its way nothing else can be pressed.
//
// How it stays true to what is shown: there is one timer, set only when an ask has ended and cleared when
// the next goes out; one ask at a time, each with a time limit; and a newer view (a tap, Back, a stop)
// ends the ask which is out. What an answer changes is decided when it comes, by what is shown then:
// an answer for a view which has gone changes nothing.
//
// Everything the helper wrote - what a job was about, its answer, each step's name and output, a question, a
// card, a plan, a code change - is somebody else's text. It reaches the page only as text (textContent), or its
// answer and its plan through note.js's drawNote, which escapes it, draws a link as its words alone and is
// parsed by DOMParser, which runs no script. Nothing here sets markup.
//
// Through NPM, /api/jobs needs the settings page's login, which this page hasn't a form for: refused,
// it says so and links to the settings page to log in there.

"use strict";

(() => {
  const { drawNote } = globalThis.NovaNote;
  const { money } = globalThis.NovaPounds;

  // Where the list and one job are asked for, where a stop is sent, and what he says about a change.
  const LIST = "/api/jobs";
  const JOB = "/api/jobs/job";
  const STOP = "/api/jobs/stop";
  const SAY = "/api/jobs/";
  const CLAUDE = "https://claude.ai/code";

  // The settings page, at its Helper section: where the helper is set up.
  const SETTINGS = "/#helper";

  // Milliseconds between asks while a job is running or waiting; the most one ask is given, as the settings
  // page gives its own; and the longest the helper's own figure for what it spent goes unasked for.
  const EVERY = 3000;
  const LOOK_WITHIN = 8000;
  const SPENT_EVERY = 30000;

  // The most each thing he says about a change is given, in milliseconds. Each is longer than Nova itself may
  // take over it (see helper.py): given up sooner, the page would say it can't tell where Nova soon could.
  const SAY_WITHIN = { answer: 30000, again: 45000, drop: 50000, "take-over": 70000, "put-back": 25000 };
  const STOP_CHANGE_WITHIN = 30000;

  // How long a yes or an answer has to have been there before it can be pressed: a tap which was meant as one can
  // come as two, or be on its way as a question comes, and land on what wasn't there yet.
  const SEEN_AFTER = 600;

  // The most characters of an answer, a plan or a step's output the page is sent, and of a code change: what is
  // cut says so.
  const MOST_TEXT = 20000;
  const MOST_CODE = 100000;

  // How each status of a job is said.
  const STATUS_WORDS = {
    queued: "Waiting", running: "Looking into it", done: "Done", failed: "Couldn't finish",
    limit: "Reached its limit", stopped: "Stopped",
  };
  const OPEN_STATUSES = ["queued", "running", "waiting"];
  // How a change ends which came to nothing by itself. Its work so far is kept, so it can be carried on in Claude.
  const NOTHING_CAME = ["failed", "limit"];

  // What a running change is at.
  const STAGE_WORDS = {
    looking: "Looking into it", planning: "Planning", building: "Building", checking: "Checking", going_live: "Going live",
  };
  const GOING_LIVE = "going_live";
  // Whose steps are the work on a change, and not what was read to look into it.
  const WORKED = "workshop";
  // What a job at the top of the list waits for him with.
  const NEED_WORDS = { question: "A question", card: "Ready" };

  const NOT_SET_UP = "Your helper isn't set up. Add its address and key on the settings page, under Helper.";
  // A key the helper doesn't accept looks the same from here as a helper which is off.
  const OUT_OF_REACH = "Can't reach your helper right now, or it doesn't accept its key. Check it's on, and its address and key on the settings page, under Helper.";
  const STALE = "Can't reach your helper, or it doesn't accept its key, so what's shown may be out of date.";
  const NO_JOBS = "No jobs in the last week. When Nova hands your helper one, it shows here.";
  const NO_OTHER_JOBS = "No other jobs in the last week.";
  const NO_SUCH_JOB = "There's no such job.";
  const OPENING = "Opening...";
  const LOOKED_INTO = "Looking into what you said";
  const IN_TRAIL = 8;  // the newest steps, which fit a phone
  const STILL_LOOKING = "It's still looking. Nothing to show yet.";
  const NOTHING_FOUND = "It said nothing.";
  const STILL_RUNNING = "Still running.";
  const NOTHING_BACK = "It sent nothing back.";
  const NOTHING_MORE = "There's no more to it.";
  const ANSWER_CUT = `The answer was longer than the page shows: this is its first ${MOST_TEXT.toLocaleString("en-GB")} characters.`;
  const OUTPUT_CUT = `It sent more than the page shows: this is the first ${MOST_TEXT.toLocaleString("en-GB")} characters.`;
  const STOP_UNHEARD = "Didn't hear back, so it may or may not have stopped.";
  const STOP_FAILED = "Couldn't stop it.";

  // A change, as it goes on.
  const NOTHING_LIVE_YET = "Nothing goes live until you say yes.";
  const WORKING = `It's working on it. ${NOTHING_LIVE_YET}`;
  const ITS_TURN = `It's waiting its turn. ${NOTHING_LIVE_YET}`;
  const LIVE_NOW = "It's going live now, so it can't be stopped any more.";
  const FOR_THE_PLAN = "Waiting for your Claude plan. It carries on by itself";
  const FOR_SOMETHING = "It's waiting, but this page can't tell what for.";
  const ELSEWHERE = "You can read this here. To do something about it, open Nova's page at its Tailscale address.";
  const CARD_ELSEWHERE = "To say it isn't right, or to drop it, open Nova's page at its Tailscale address.";
  const PLAN_CUT = `The plan is longer than the page shows: this is its first ${MOST_TEXT.toLocaleString("en-GB")} characters.`;
  const CODE_CUT = `More changed than the page shows: this is the first ${MOST_CODE.toLocaleString("en-GB")} characters.`;

  // A question and a card.
  const NO_QUESTION = "Your helper sent no words with it.";
  const NO_CHANGE_SAID = "Your helper didn't say what changes.";
  const NO_TESTS_SAID = "Your helper didn't say how they went.";
  const CAREFUL = {
    rules: "This changes your helper's own safety rules.", approvals: "This changes how Nova asks for your OK.",
    other: "Your helper says to take care with this one.",
  };
  const BAD_LINK = "The link to put it live doesn't look right.";

  // What is asked once before it is done, and its two buttons.
  const SURE = {
    drop: ["Drop it? Nothing goes live.", "Drop it", "Keep it"],
    "put-back": ["Put it back to how it was? You see a card first, and nothing changes until you say yes.", "Put it back", "Leave it"],
    "take-over": ["Nova stops working on this, and you carry on in Claude.", "Yes, continue", "Not now"],
  };

  // The button each of them, and the box for what isn't right, is opened with.
  const ASKED_BY = { why: "not-right", drop: "drop", "put-back": "put-back", "take-over": "claude-ask" };

  // What is said while each is on its way.
  const SENDING = {
    answer: "Sending your answer...", again: "Sending it...", drop: "Dropping it...",
    "take-over": "Stopping Nova's work on it. This can take a minute...", "put-back": "Asking for it to be put back...",
    "take-over ended": "Getting your line...",
  };

  const LINE_LATER = "Your line can't be had just now. Press Continue in Claude to try again.";

  // What became of each, by the word Nova sent back for it (see helper_changes.py): what is so, in every way that word
  // can come, and what he can do next if there's anything. "all" is for those which have no words of their own, and
  // "take-over ended" is for a job which had come to nothing by itself before he pressed.
  const CAME = {
    answered: {
      answer: "This question isn't waiting any more. The job has gone on, or it has ended.",
      "take-over": "It was going live already, so it couldn't be carried on in Claude.",
      "put-back": "This can't be put back just now.",
      all: "This card isn't waiting any more. The job has gone on, or it has ended.",
    },
    ended: {
      all: "This job had ended already, so there was nothing to do.",
      "take-over": "This job had ended already, so there's nothing to carry on.",
      "take-over ended": "Your helper has nothing of this job any more, so it can't be carried on in Claude.",
    },
    // The page can't tell why: it has been, something newer of that project is there, or it put another back itself.
    nothing_live: { all: "This can't be put back now. It may be back already, or something newer has to be put back first." },
    busy: { all: "Too many jobs are waiting their turn. Try again when one has finished." },
    stopping: { all: "It's been told to stop, so this wasn't sent." },
    // Never that it failed: one he pressed before this may still get there.
    try_again: {
      answer: "The question is still waiting for you. Send your answer again.",
      again: "The card is still waiting for you. Send this again: until you do, Put it live may not work.",
      drop: "The card is still waiting for you. Press Drop it again: until you do, Put it live may not work.",
      "take-over": "It's still with Nova. Press Continue in Claude again.",
      "take-over card": "It's still with Nova. Press Continue in Claude again: until you do, Put it live may not work.",
      "take-over ended": LINE_LATER,
      all: "Your helper couldn't take that just now. Press Put it back again.",
    },
    no_answer: {
      answer: "No answer came back, so it may have got there or not. If the question is still here in a moment, send it again.",
      again: "No answer came back, so it may have got there or not. If the card is still here in a moment, send it again.",
      drop: "No answer came back, so it may have been dropped or not. If the card is still here in a moment, press it again.",
      "take-over": "No answer came back, so it may have stopped or not. Press it again to get your line.",
      "take-over ended": LINE_LATER,
      "put-back": "No answer came back, so it may have started or not. Press it again: it's never put back twice.",
    },
    unreachable: {
      all: "Your helper can't be reached right now, or it doesn't accept its key, so this wasn't taken. "
        + "Try again, or check it on the settings page, under Helper.",
    },
    no_such_job: { all: "Your helper can't do that just now, or it doesn't have this job any more." },
    refused: {
      answer: "Your helper couldn't take that answer. Other words may do.",
      again: "Your helper couldn't take that. Other words may do.",
      all: "Your helper wouldn't do that.",
    },
  };
  const DONE = {
    again: "Sent. You get a new card once it's been built again.", drop: "Dropped. Nothing goes live.",
    "put-back": "A job of its own puts it back, and is in the list.",
  };
  // The words after which there's nothing left to press for what it was about.
  const SETTLED = ["done", "answered", "ended", "nothing_live", "stopping"];
  // The words after which the same can be pressed again.
  const PRESS_AGAIN = ["no_answer", "try_again", "busy", "unreachable"];
  // The words after which there may be a line to carry a job on with all the same, once it has ended.
  const LINE_OWED = ["no_answer", "try_again", "ended"];
  const REACHED_SINCE = "Your helper couldn't be reached just then, so this wasn't taken. Try again.";
  const PUTS_BACK = "This is the job which puts it back.";
  // For one which wasn't heard from, once the button has gone: it started all the same, by that press or by one on
  // another screen, or the helper has no more to put back.
  const BACK_STARTED = "It has started, or it can't be put back now. The list of jobs shows which.";
  // For one which didn't end well. It may be there half way, be on GitHub only, or be live with nobody able to tell.
  const MAY_BE_THERE = "Some of this change may still be there. You can put it back to how it was. Nothing changes until " +
    "you say yes with your fingerprint.";
  const OLDER = "That was for an older one. This one is new.";
  const NOT_LET_THROUGH = "That press wasn't let through, so it sent nothing.";
  const LINE_UNHEARD = "If you carried this on in Claude, its line can't be had just now. Open the job again to try once more.";
  const NOT_COPIED = "Couldn't copy it, so it's selected. Copy it from there.";

  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  const has = (words, name) => Object.prototype.hasOwnProperty.call(words, name);

  // How a job stands, in words: the status the helper sent, or "Unclear" for one this page doesn't know.
  function statusWords(status) {
    return has(STATUS_WORDS, status) ? STATUS_WORDS[status] : "Unclear";
  }

  // Whether a job is still going, waiting its turn, or waiting for something else.
  function isOpen(job) {
    return Boolean(job) && OPEN_STATUSES.includes(job.status);
  }

  // What a change waits for him to say: "question", "card", or "" for one which waits for nothing of his.
  function needsHim(job) {
    const kind = job.status === "waiting" && job.needs ? job.needs.kind : "";
    return has(NEED_WORDS, kind) ? kind : "";
  }

  // When a change is likely to be ready for him, or live, to say behind what it is at: "" while the helper can't tell.
  // It is a guess, so it is said to the next five minutes.
  function readyBy(job) {
    if (typeof job.ready_at !== "number" || !Number.isFinite(job.ready_at)) return "";
    const what = job.stage === GOING_LIVE ? "live" : "ready";
    if (job.ready_at - Date.now() / 1000 < 120) return `, ${what} any minute`;
    return `, ${what} about ${when(Math.ceil(job.ready_at / 300) * 300)}`;
  }

  // How a job stands, in words. A change which runs says what it is at and when that's likely to be done, and one
  // which waits what for.
  function standsAs(job) {
    if (job.change !== true) return statusWords(job.status);
    if (needsHim(job)) return "Needs you";
    if (job.status === "waiting") return job.needs && job.needs.kind === "limit" ? "Waiting for your plan" : "Waiting";
    if (job.status === "running") return (has(STAGE_WORDS, job.stage) ? STAGE_WORDS[job.stage] : "Working on it") + readyBy(job);
    return statusWords(job.status);
  }

  const cameToNothing = (job) => NOTHING_CAME.includes(job.status);

  // Which of its waits a job is at: what he is asked, and what he sends, is about that one and not about the next.
  function waitOf(job) {
    return `${job.stage === GOING_LIVE ? "live" : isOpen(job) ? "open" : "ended"} ${job.needs ? job.needs.n : ""}`;
  }

  // How a job stands, to the letter: what became of something he did is said only while that is as it was then.
  const standing = (job) => `${job.status} ${job.stage} ${job.needs ? job.needs.n : ""}`;

  const clockOf = (date) => `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;

  // When a job which waits for his plan carries on: "at 14:00.", with the day if it isn't today's, or when it can
  // for one with no time, or with one which has gone by.
  function carriesOn(until, now = new Date()) {
    if (typeof until !== "number" || !Number.isFinite(until) || until * 1000 <= now.getTime()) return "when it can.";
    const date = new Date(until * 1000);
    const today = date.toDateString() === now.toDateString();
    return `${today ? "" : `on ${date.getDate()} ${MONTHS[date.getMonth()]} `}at ${clockOf(date)}.`;
  }

  // The address a card's Put it live goes to, or null for one which is no plain https address. Nova has looked at
  // it too: this is the page's own look, as it is the one thing here from the helper which can be pressed.
  function liveLink(link) {
    let url = null;
    try {
      url = new URL(link);
    } catch {
      return null;
    }
    return url.protocol === "https:" && url.host && !url.username && !url.password ? url : null;
  }

  // What a picture is of, from its name: "after-2.png" is "After 2".
  function pictureWords(name) {
    const words = name.replace(/\.png$/, "").replace(/-+/g, " ").trim();
    return words ? words[0].toUpperCase() + words.slice(1) : "A picture";
  }

  // A moment as the other pages write one: the time of day alone if it is today, else with the day,
  // and the year if it isn't this one. `now` is a Date.
  function when(seconds, now = new Date()) {
    if (typeof seconds !== "number" || !Number.isFinite(seconds)) return "";
    const date = new Date(seconds * 1000);
    const clock = clockOf(date);
    if (date.toDateString() === now.toDateString()) return clock;
    const day = `${date.getDate()} ${MONTHS[date.getMonth()]}`;
    return date.getFullYear() === now.getFullYear() ? `${day}, ${clock}` : `${day} ${date.getFullYear()}, ${clock}`;
  }

  // What a job is called: what it is about, or the start of what was asked.
  function nameOf(job) {
    const about = String(job.about || "").trim();
    if (about) return about;
    const asked = String(job.job || "").trim();
    return asked ? (asked.length > 80 ? `${asked.slice(0, 80)}...` : asked) : "A job";
  }

  // A node with a class and some text, which is only ever text.
  function make(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // Sets a node's text only if it differs, so a refresh leaves what is selected alone.
  function setText(node, text) {
    if (node.textContent !== text) node.textContent = text;
  }


  const byId = (id) => document.getElementById(id);

  // What is out, what is shown, and what is known. Everything the page decides is decided from these.
  //
  // The number of the latest round of asks: an answer to an earlier one is thrown away. And what is out, to end.
  let round = 0;
  let out = null;
  // The one timer, which is only ever set when no ask is out.
  let timer = null;
  // The newest list the page has had, and whether a job is going or waiting in it, or in the one opened.
  let jobs = [];
  let listGoing = false;
  let jobGoing = false;
  // The ids of the jobs the last list had going, and whether any of them has ended in the newest.
  let goingIds = new Set();
  let someEnded = false;
  // The login has ended: the page asks nothing more, as the plans page doesn't.
  let loggedOut = false;
  // The job drawn now, and what its parts last showed, so a refresh only draws what changed.
  let drawnJob = null;
  let drawnFound = null;
  let stepsDrawn = [];
  // The jobs being stopped, each with whether the stop is still on its way to Nova: until one is seen to have ended,
  // or Nova says of a change that it isn't being stopped, its button says so and stays off.
  const stopping = new Map();
  // How the change which is drawn stood as it was read after a stop which came to nothing: null until it has been.
  let stopSaidOf = null;
  // The job drawn, as it last came, if it is a change: what follows is drawn over from it as he presses things.
  let changed = null;
  let drawnNeed = null;
  // When what he can say yes to, or answer with, was last put there.
  let putAt = 0;
  let drawnPlan = null;
  let drawnTrail = null;
  // What he is being asked before it is done, or what isn't right: {id, what, at}, with `at` the wait it is about.
  let asking = null;
  // What he last did about each change, by the job's id: {what, came, at, of, text}. `came` is "sending" until an
  // answer to it is in, `at` the wait it was sent for, and `of` how the job stood as it was read after that answer,
  // which is what the text is said of: null until it has been read. And the line to carry each on with, for those he
  // has taken over.
  const told = new Map();
  const lines = new Map();
  // What he has typed but not sent, by the job's id and the number of what it answers.
  const drafts = new Map();
  // The helper's own figures for what it spent, and when they were asked for.
  let spent = null;
  let spentAt = -Infinity;
  let spentNow = false;

  // The id the address asks for, or "" for the list.
  function wanted() {
    let id = "";
    try {
      id = decodeURIComponent(window.location.hash.slice(1));
    } catch {
      id = "";
    }
    return /^[0-9a-f]{32}$/.test(id) ? id : "";
  }

  function showing() {
    return typeof document === "undefined" || document.visibilityState !== "hidden";
  }

  // Says why there's nothing to show, with a link onwards if there's somewhere to go.
  function say(text, link, linkText) {
    byId("layout").hidden = true;
    const message = byId("message");
    message.textContent = text;
    message.hidden = false;
    const onwards = byId("message-link");
    onwards.hidden = !link;
    if (link) {
      onwards.href = link;
      onwards.textContent = linkText;
    }
  }

  function showLayout() {
    byId("message").hidden = true;
    byId("message-link").hidden = true;
    byId("layout").hidden = false;
  }

  // Asking

  // One ask, within its time: what the helper's answer is as JSON, or what went wrong - never anything thrown.
  async function look(address, controller, options = {}) {
    const limit = setTimeout(() => controller.abort(), LOOK_WITHIN);
    try {
      const response = await fetch(address, { cache: "no-store", credentials: "same-origin", signal: controller.signal, ...options });
      if (response.status === 401 || response.status === 403 || response.status === 404) return { status: response.status };
      if (!response.ok) return { failed: true };
      return { json: await response.json() };
    } catch {
      return { failed: true };
    } finally {
      clearTimeout(limit);
    }
  }

  function clearTimer() {
    if (timer !== null) clearTimeout(timer);
    timer = null;
  }

  // Whether the helper's own figure for what it spent is to be asked for now: it is, the first time, 30 seconds
  // after the last, and after a job has ended - and, once one has, in every ask until one is answered.
  const spentDue = () => spentNow || Date.now() - spentAt >= SPENT_EVERY;

  // The one place which asks: the list, and the job if the address names one, together. The ask which is out
  // ends, as nobody is waiting for it now; the timer for the next goes, and is set again only when this ends.
  async function ask() {
    clearTimer();
    if (out) out.abort();
    round += 1;
    const mine = round;
    const controller = new AbortController();
    out = controller;
    const id = wanted();
    const withSpent = spentDue();
    const [listed, one] = await Promise.all([
      look(withSpent ? `${LIST}?spent=1` : LIST, controller),
      id ? look(`${JOB}?id=${encodeURIComponent(id)}`, controller) : null,
    ]);
    // A newer view has been asked for, or the page was hidden: what came says nothing now.
    if (mine !== round || id !== wanted()) return null;
    out = null;
    const ended = take(listed, one, id, withSpent);
    if (ended) {
      // A job has just ended, so what it cost is asked for now. If that ask isn't answered, `spentNow` stays
      // and again() goes on asking, as for a job which is running.
      spentNow = true;
      return ask();
    }
    return again();
  }

  // Asks again in a moment if a job is going or waiting, or what one cost is still owed, and the page is
  // showing - and not otherwise: a page nobody is looking at, with nothing running, or with its login ended,
  // asks nothing.
  function again() {
    clearTimer();
    if (loggedOut || !(listGoing || jobGoing || spentNow) || !showing()) return null;
    timer = setTimeout(() => {
      timer = null;
      return ask();
    }, EVERY);
    return null;
  }

  // The answers, taken in together: this is where it is decided what is shown. Returns whether a job which was
  // going has now ended.
  function take(listed, one, id, withSpent) {
    const wasGoing = listGoing || jobGoing;
    for (const answer of [listed, one]) {
      if (answer && answer.status === 401) {
        loggedOut = true;
        say("Log in first, then open your jobs again.", "/", "Log in");
        return false;
      }
      if (answer && answer.status === 403) {
        loggedOut = true;
        say("This Tailscale login isn't let in. The settings page says what to change.", "/", "Open the settings page");
        return false;
      }
    }
    // An answer has come through: whatever ended the login is over.
    if (!listed.failed) loggedOut = false;
    someEnded = false;
    if (withSpent) takeSpent(listed);
    if (takeList(listed, id)) takeJob(one, id);
    return someEnded || (wasGoing && !(listGoing || jobGoing));
  }

  // The helper's own figures, or none: then the line isn't drawn. An ask which didn't get through to the helper
  // asks nothing of the 30 seconds nor of what is owed: the next which does asks for them.
  function takeSpent(listed) {
    const found = listed.json;
    if (!found || typeof found !== "object") return;
    if (found.reachable === false && found.set_up !== false) return;
    spentAt = Date.now();
    spentNow = false;
    spent = Number.isFinite(found.spent_today) && Number.isFinite(found.spent_month)
      ? { today: found.spent_today, month: found.spent_month } : null;
  }

  // The list

  function rowOf(job) {
    const item = make("li");
    const link = make("a");
    link.append(make("span", "title"), make("span", "detail"));
    item.append(link);
    item.dataset.id = job.id;
    return item;
  }

  // The parts of a job's line - how it stands, when and what it cost - drawn into the node holding them.
  function fillDetail(detail, job, words) {
    if (!detail.children.length) detail.append(make("span", "state"), make("span", "when"), make("span", "cost"));
    const [state, at, cost] = detail.children;
    setText(state, words);
    state.dataset.status = needsHim(job) ? "needs" : has(STATUS_WORDS, job.status) || job.status === "waiting" ? job.status : "unknown";
    return { at, cost };
  }

  function fillRow(item, job, shown) {
    const link = item.children[0];
    const [title, detail] = link.children;
    const href = `#${job.id}`;
    if (link.getAttribute("href") !== href) link.setAttribute("href", href);
    setText(title, nameOf(job));
    item.className = shown ? "shown" : "";
    // Under "Needs you" a row says what for.
    const { at, cost } = fillDetail(detail, job, needsHim(job) ? NEED_WORDS[needsHim(job)] : standsAs(job));
    setText(at, when(job.asked_at));
    setText(cost, money(job.cost_pounds));
  }

  // The rows, each kept where it is while it is still there: a row drawn again under a thumb loses the tap.
  function syncRows(list, listed, shown) {
    const have = new Map(Array.from(list.children, (item) => [item.dataset.id, item]));
    listed.forEach((job, index) => {
      const item = have.get(job.id) || rowOf(job);
      have.delete(job.id);
      fillRow(item, job, job.id === shown);
      if (list.children[index] !== item) list.insertBefore(item, list.children[index] || null);
    });
    for (const gone of have.values()) gone.remove();
  }

  // The jobs, with those which need him over the rest, and over what was spent; with none of those the list is
  // one list, as it always was.
  function syncList(listed, shown) {
    const needing = listed.filter(needsHim);
    const others = listed.filter((job) => !needsHim(job));
    syncRows(byId("needs"), needing, shown);
    syncRows(byId("list"), others, shown);
    if (needing.length && byId("needs-part").hidden) byId("list-pane").insertBefore(byId("spent"), byId("others-title"));
    if (!needing.length && !byId("needs-part").hidden) byId("list-pane").insertBefore(byId("spent"), byId("notice"));
    byId("needs-part").hidden = !needing.length;
    byId("others-title").hidden = !needing.length || !others.length;
  }

  // What was spent, in the helper's own figure, over the list; none drawn when it hasn't given one.
  function drawSpent() {
    const line = byId("spent");
    line.hidden = !spent;
    if (!spent) return;
    line.replaceChildren(make("span", "", "Spent today "), make("strong", "", money(spent.today)),
      make("span", "", " · this month "), make("strong", "", money(spent.month)));
  }

  function notice(node, text) {
    setText(node, text || "");
    node.hidden = !text;
  }

  // Draws the list from an answer. Returns whether there is a page to show - a job's, or a list's.
  function takeList(listed, id) {
    const found = listed.json;
    const unreachable = listed.failed || !found || typeof found !== "object" || found.reachable === false;
    if (found && found.set_up === false) {
      say(NOT_SET_UP, SETTINGS, "Open the settings page");
      return false;
    }
    if (unreachable) {
      // What was drawn stays, with a line over it saying it may be old; with none drawn, the page says why not.
      if (!jobs.length && drawnJob !== id) {
        say(OUT_OF_REACH, SETTINGS, "Open the settings page");
        return false;
      }
      showLayout();
      notice(byId("notice"), STALE);
      if (id && drawnJob === id) notice(byId("job-notice"), STALE);
      return true;
    }
    jobs = Array.isArray(found.jobs) ? found.jobs.filter((job) => job && typeof job.id === "string") : [];
    listGoing = jobs.some(isOpen);
    const nowGoing = new Set(jobs.filter(isOpen).map((job) => job.id));
    someEnded = Array.from(goingIds).some((id) => !nowGoing.has(id));
    goingIds = nowGoing;
    if (!jobs.length && !id) {
      say(NO_JOBS);
      return false;
    }
    showLayout();
    notice(byId("notice"), jobs.length ? "" : NO_OTHER_JOBS);
    drawSpent();
    syncList(jobs, id);
    return true;
  }

  // One job

  // The helper's own text with headings and lists, as the page draws it: parsed, not set as markup. With `cut`,
  // what is said under it, for one the page was sent no more of.
  function drawText(box, text, cut) {
    const parsed = new DOMParser().parseFromString(drawNote(text), "text/html");
    const parts = Array.from(parsed.body.childNodes, (node) => document.importNode(node, true));
    if (cut) parts.push(make("p", "cut", cut));
    box.replaceChildren(...parts);
  }

  // The answer, into the box it has: a change has its own for how it went.
  function drawFound(found, box) {
    const text = String(found.full || found.say || "");
    const cut = found.full_cut === true;
    const key = `${found.status}|${cut}|${text}`;
    if (key === drawnFound) return;
    drawnFound = key;
    if (text.trim()) drawText(box, text, cut ? ANSWER_CUT : "");
    else box.replaceChildren(make("p", "nothing", isOpen(found) ? STILL_LOOKING : NOTHING_FOUND));
  }

  // What a step's box says: what came back, or why there is nothing yet.
  function outputOf(one) {
    const output = String(one.step.output || "");
    if (output.length) return output;
    if (one.running) return STILL_RUNNING;
    return one.step.source === WORKED ? NOTHING_MORE : NOTHING_BACK;
  }

  // Whether what a step sent back was cut to the size the page is sent.
  function cutShort(step) {
    return step.cut === true;
  }

  // A step's box, drawn or brought up to date once it has been opened: it holds the newest of what came.
  function fillOutput(one) {
    if (!one.pre) return;
    setText(one.pre, outputOf(one));
    const cut = cutShort(one.step);
    if (cut && !one.note) {
      one.note = make("p", "cut", OUTPUT_CUT);
      one.details.append(one.note);
    }
    if (one.note) one.note.hidden = !cut;
  }

  // A step, closed. What came back is drawn only when it is opened, in a box which scrolls.
  function stepOf() {
    const one = { item: make("li"), details: make("details"), pre: null, note: null, step: {}, running: false };
    const summary = make("summary");
    one.what = make("span", "what");
    one.came = make("span", "came");
    summary.append(one.what, one.came);
    one.details.append(summary);
    one.details.addEventListener("toggle", () => {
      if (!one.details.open || one.pre) return;
      one.pre = make("pre", "output");
      one.details.append(one.pre);
      fillOutput(one);
    });
    one.item.append(one.details);
    return one;
  }

  // A step as it is now: the helper lists a call while it is still running, and fills it in later at the same
  // place, so what's drawn is brought up to date without being closed or moved. Only the last step of a job which
  // is still going can be the one running: an empty one before it was left with nothing. A step of the work on a
  // change says so itself.
  function fillStep(one, step, going, last) {
    one.step = step;
    const running = typeof step.going === "boolean" ? going && step.going
      : going && last && step.ok !== false && !String(step.output || "").length;
    one.running = running;
    one.what.className = step.ok === false ? "what failed" : "what";
    setText(one.what, String(step.what || "A step"));
    setText(one.came, [step.ok === false ? "Failed" : running ? "Running" : "", when(step.at)].filter(Boolean).join(", "));
    fillOutput(one);
  }

  function stepsTitle(title, shown, total) {
    if (!shown) return title;
    if (Number.isFinite(total) && total > shown) return `${title} (${shown} of ${total})`;
    return `${title} (${shown})`;
  }

  function syncSteps(steps, going, total) {
    const list = byId("steps");
    steps.forEach((step, index) => {
      if (!stepsDrawn[index]) {
        stepsDrawn[index] = stepOf();
        list.append(stepsDrawn[index].item);
      }
      fillStep(stepsDrawn[index], step, going, index === steps.length - 1);
    });
    // Fewer than were drawn: the extra ones go.
    while (stepsDrawn.length > steps.length) stepsDrawn.pop().item.remove();
    setText(byId("steps-title"), stepsTitle("Steps", steps.length, total));
    setText(byId("steps-fold-title"), stepsTitle("The steps it took", steps.length, total));
    byId("steps-fold").hidden = !steps.length;
  }

  // Stop's own state: on, off while it is on its way and until the job has ended.
  function drawStop(id) {
    const on = stopping.has(id);
    const button = byId("stop");
    button.disabled = on;
    setText(button, on ? "Stopping..." : "Stop");
  }

  // What is drawn of a job: its title and how it stands, from whatever has them.
  function drawMeta(job, asked) {
    setText(byId("job-title"), nameOf(job));
    const meta = byId("job-meta");
    const { at, cost } = fillDetail(meta, job, standsAs(job));
    setText(at, `Asked ${when(job.asked_at)}`);
    setText(cost, money(job.cost_pounds));
    // What was asked, unless the title already says all of it. A change has it folded, under what matters more.
    const text = String(asked || "");
    const change = job.change === true;
    for (const [name, hidden] of [["job-asked", change], ["asked-fold", !change]]) {
      byId(name).hidden = hidden || !text || text === nameOf(job);
    }
    setText(byId("job-asked"), text);
    setText(byId("asked-text"), text);
  }

  // Which of a job's parts are there: one which looks has what it found and its steps, open, and a change parts of
  // its own, with Stop and the steps in their places there.
  function arrange(change) {
    byId("change").hidden = !change;
    for (const name of ["found-title", "job-found", "steps-title"]) byId(name).hidden = change;
    const places = change ? [["job-actions", "change-actions"], ["steps", "steps-fold"]]
      : [["job-actions", "look-actions"], ["steps", "look-steps"]];
    for (const [name, place] of places) if (byId(name).parentNode !== byId(place)) byId(place).append(byId(name));
  }

  // The job's parts, empty: nothing of another job is left under this one.
  function resetJob() {
    byId("steps").replaceChildren();
    byId("job-found").replaceChildren();
    byId("stop-said").textContent = "";
    stepsDrawn = [];
    drawnFound = null;
    // And of a change: what he was being asked, and what was said about it once that is done with.
    if (drawnJob && told.has(drawnJob) && told.get(drawnJob).came !== "sending") told.delete(drawnJob);
    asking = null;
    changed = null;
    drawnNeed = null;
    drawnPlan = null;
    drawnTrail = null;
    for (const name of ["ending-text", "plan-text", "code-text"]) byId(name).replaceChildren();
    for (const name of ["asked-fold", "plan-fold", "code-fold", "steps-fold"]) byId(name).open = false;
    byId("claude-copy").textContent = "Copy";
    notice(byId("claude-said"), "");
  }

  function drawJob(found) {
    const opened = drawnJob !== found.id;
    if (opened) resetJob();
    drawnJob = found.id;
    byId("pick").hidden = true;
    byId("job").hidden = false;
    notice(byId("job-notice"), "");
    drawMeta(found, found.job);
    const going = isOpen(found);
    const change = found.change === true;
    if (!going || (change && found.stopping !== true && !stopping.get(found.id))) stopping.delete(found.id);
    if (change && going && found.stopping === true) {
      // However it was told to: here before a reload, on another screen or by voice, or by a press nobody answered.
      if (!stopping.has(found.id)) stopping.set(found.id, false);
      setText(byId("stop-said"), "");
    }
    byId("job-actions").hidden = !going;
    drawStop(found.id);
    arrange(change);
    if (change) {
      // One which had stopped before it was opened may be one he took over: its line is still to be had. So is that
      // of one which ends after he asked to take it over, and got no line.
      const asked = told.get(found.id);
      const lost = Boolean(asked) && asked.what === "take-over" && LINE_OWED.includes(asked.came) && asked.at !== waitOf(found);
      const unread = found.status === "stopped" ? opened || (lost && asked.came !== "ended") : lost && cameToNothing(found);
      changed = found;
      readSince(found);
      drawChange();
      if (unread && found.acts === true && !lines.has(found.id)) fetchLine(found.id);
    } else {
      drawFound(found, byId("job-found"));
    }
    const steps = Array.isArray(found.steps) ? found.steps : [];
    syncSteps(steps, going, found.steps_total);
  }

  // A change

  const hide = (name, hidden) => { byId(name).hidden = Boolean(hidden); };

  // Takes in a change which has just been read, for what was said of it before: from now on that is about how the job
  // stands here. What went wrong with something is about the wait it was sent for, so it goes if that has gone.
  function readSince(job) {
    if (stopSaidOf === null) stopSaidOf = standing(job);
    else if (stopSaidOf !== standing(job)) setText(byId("stop-said"), "");
    const one = told.get(job.id);
    if (!one || one.came === "sending" || one.of !== null) return;
    // The job has been read since, so it isn't out of reach any more.
    if (one.came === "unreachable") one.text = REACHED_SINCE;
    // That it had ended isn't all there is to say of one which came to nothing: there's a line for it.
    const line = one.what === "take-over" && one.came === "ended" && cameToNothing(job);
    if ((ofTheJob(one) && !line) || one.at === waitOf(job)) one.of = standing(job);
    else told.delete(job.id);
  }

  // Whether what became of something he did is about how the job then stood, and not about what it waited for.
  const ofTheJob = (one) => ["answered", "ended"].includes(one.came) || (one.came === "done" && one.what !== "answer");

  // Whether what was last said about a job still holds, as the job stands now.
  function stillHolds(one, job) {
    if (one.came === "sending") return true;
    if (one.came === "stopping" && isOpen(job)) return stopping.has(job.id);
    if (one.of === null) return true;
    // It can be again, as what was newer has been put back itself.
    if (one.came === "nothing_live" && job.can_put_back === true) return false;
    // What went wrong with something is so whatever stage the job goes on to, until it waits for something else.
    if (!ofTheJob(one)) return one.at === waitOf(job);
    const done = one.came === "done" ? one.what : "";
    // It is built again through more than one stage, and that ends with whatever it waits for next, or as he stops it.
    if (done === "again") return ["queued", "running"].includes(job.status) && job.stage !== GOING_LIVE && !stopping.has(job.id);
    return one.of === standing(job) && (done !== "drop" || job.status === "stopped");
  }

  // What is said under a change now, or null for nothing.
  function saidOf(job) {
    const one = told.get(job.id);
    if (!one) return null;
    if (!stillHolds(one, job)) {
      told.delete(job.id);
      return null;
    }
    const older = one.came === "answered" && one.what !== "take-over" && needsHim(job) && one.at !== waitOf(job);
    const started = one.what === "put-back" && PRESS_AGAIN.includes(one.came) && job.can_put_back !== true;
    return older ? { ...one, text: OLDER } : started ? { ...one, text: BACK_STARTED } : one;
  }

  // What a change which wants nothing of him is doing, or waits for: "" for one which has ended.
  function doing(job) {
    if (job.stage === GOING_LIVE) return LIVE_NOW;
    if (job.status === "running") return WORKING;
    if (job.status === "queued") return ITS_TURN;
    if (job.status !== "waiting") return "";
    return job.needs ? `${FOR_THE_PLAN} ${carriesOn(job.needs.until)}` : FOR_SOMETHING;
  }

  // How long something has gone on, to say behind its time: "" in its first minute.
  function soFar(at) {
    const minutes = Math.floor((Date.now() / 1000 - at) / 60);
    if (!Number.isFinite(minutes) || minutes < 1) return "";
    if (minutes < 100) return `${minutes} ${minutes === 1 ? "minute" : "minutes"} so far`;
    return `${Math.round(minutes / 60)} hours so far`;
  }

  // What is done for a change while it's worked on, one after another: the newest few, as the fold has them all. Under
  // the one which is under way is how long that has taken, and the newest thing Claude Code did in it.
  function trailOf(job) {
    if (job.status !== "running") return [];
    const steps = (Array.isArray(job.steps) ? job.steps : []).filter((step) => step.source === WORKED);
    // A helper which says nothing of its work has only the look, which is known by the job's stage.
    if (!steps.length && job.stage === "looking") steps.push({ at: job.started_at, what: LOOKED_INTO, going: true });
    const left = steps.length > IN_TRAIL ? steps.length - IN_TRAIL : 0;
    const parts = steps.slice(left).map((step) => {
      const going = step.going === true;
      const newest = going ? String(step.output || "").trim().split("\n").pop() : "";
      const [, clock, words] = /^(\d\d:\d\d) (.+)$/.exec(newest) || [null, "", newest];
      return {
        at: Number.isFinite(step.at) ? clockOf(new Date(step.at * 1000)) : "", what: String(step.what || "A step"), going, failed: step.ok === false,
        under: going ? soFar(step.at) : "", newest: words && clock ? `${clock}: ${words}` : words,
      };
    });
    if (left) parts.unshift({ at: "", what: `${left} earlier ${left === 1 ? "step" : "steps"}, listed further down` });
    return parts;
  }

  function drawTrail(job) {
    const parts = trailOf(job);
    hide("trail-part", !parts.length);
    const key = JSON.stringify(parts);
    if (key === drawnTrail) return;
    drawnTrail = key;
    byId("trail").replaceChildren(...parts.map((part) => {
      const item = make("li", [part.going ? "now" : "", part.failed ? "failed" : ""].filter(Boolean).join(" "));
      if (part.going) item.setAttribute("aria-current", "step");
      const words = make("div", "words");
      words.append(make("p", "what", part.what));
      for (const line of [part.under, part.newest]) if (line) words.append(make("p", "more", line));
      item.append(make("span", "when", part.at), words);
      return item;
    }));
  }

  // Draws the job which is open again, from what is known: after each answer from Nova, and each press.
  function drawChange() {
    const job = changed;
    if (!job) return;
    const { id } = job;
    const open = isOpen(job);
    const live = job.stage === GOING_LIVE;
    const need = needsHim(job);
    const acts = job.acts === true;
    const line = lines.get(id) || "";
    if (asking && (asking.id !== id || asking.at !== waitOf(job))) asking = null;
    if (asking && stopping.has(id)) {
      // Told to stop by voice or on another screen: nothing which was open here can be sent, and he may have written.
      if (asking.what === "why" && byId("why").value.trim()) {
        told.set(id, { what: "again", came: "stopping", at: asking.at, of: null, text: CAME.stopping.all });
      }
      asking = null;
    }
    const said = saidOf(job);
    const busy = stopping.has(id) || Boolean(said && said.came === "sending");
    // Dealt with, though the job hasn't moved on yet: nothing which was for it can be pressed again.
    const settled = Boolean(said) && said.at === waitOf(job) && SETTLED.includes(said.came);
    const idle = acts && !busy && !asking;
    const free = idle && !line;

    drawNeed(job, need);
    hide("question", need !== "question");
    hide("card", need !== "card");
    hide("question-answers", !free || settled);
    hide("card-acts", busy || asking || line || settled);
    hide("card-choices", !acts);
    hide("why-box", !asking || asking.what !== "why");

    // That it's being built again says it already.
    const again = said && said.what === "again" && said.came === "done";
    notice(byId("waiting"), need || line || again ? "" : doing(job));
    drawTrail(job);

    const ended = !open && Boolean(String(job.full || job.say || "").trim());
    hide("ending", !ended);
    if (ended) drawFound(job, byId("ending-text"));

    const sure = asking && has(SURE, asking.what) ? SURE[asking.what] : null;
    hide("sure", !sure);
    if (sure) ["sure-text", "sure-yes", "sure-no"].forEach((name, index) => setText(byId(name), sure[index]));
    byId("sure-yes").className = asking && asking.what === "drop" ? "button danger" : "button";
    notice(byId("told"), said ? said.text : "");

    // What can be done with it besides, and where it can't be done here, where it can.
    // Only the helper knows whether there's anything of it to put back, however it ended.
    const back = job.can_put_back === true;
    const over = open && !live;
    const kept = cameToNothing(job);
    notice(byId("elsewhere"), acts || !(back || over || kept) ? "" : need === "card" ? CARD_ELSEWHERE : ELSEWHERE);
    const gone = said && said.what === "put-back" && ["done", "nothing_live", "stopping"].includes(said.came);
    hide("put-back-part", !back || !idle || gone);
    notice(byId("put-back-why"), back && job.status !== "done" ? MAY_BE_THERE : "");
    const nothingKept = said && said.what === "take-over" && said.came === "ended";
    hide("claude-ask", !free || !(kept ? !nothingKept : over && !settled));
    hide("claude-why", !kept || byId("claude-ask").hidden);
    hide("claude-box", !line);
    hide("claude-part", byId("claude-ask").hidden && !line);
    setText(byId("claude-line"), line);
    // A card is dropped, which is the same: Stop is there with one only while it is under way.
    // Nor is one stopped which goes live, though the word of that may not have got to Nova yet.
    hide("job-actions", !over || !(stopping.has(id) || (free && need !== "card")));

    drawPlan(job);
    drawCode();
  }

  function drawPlan(job) {
    const plan = String(job.plan || "");
    hide("plan-fold", !plan.trim());
    const key = `${job.plan_cut === true}|${plan}`;
    if (key === drawnPlan || !plan.trim()) return;
    drawnPlan = key;
    drawText(byId("plan-text"), plan, job.plan_cut === true ? PLAN_CUT : "");
  }

  // The code change, which can be long, so it is drawn only once it has been opened.
  function drawCode() {
    const code = changed ? String(changed.diff || "") : "";
    hide("code-fold", !code.trim());
    if (byId("code-fold").open) setText(byId("code-text"), code);
    notice(byId("code-cut"), changed && changed.diff_cut === true ? CODE_CUT : "");
  }

  // The question or the card itself, drawn when it is another one than is drawn: a refresh leaves it, and what he
  // is typing under it, alone.
  function drawNeed(job, kind) {
    const key = kind ? JSON.stringify(job.needs) : null;
    if (key === drawnNeed) return;
    drawnNeed = key;
    if (!kind) return;
    putAt = Date.now();
    if (kind === "question") drawQuestion(job.needs);
    else drawCard(job.id, job.needs);
    const [box, button] = kind === "question" ? ["own-words", "own-send"] : ["why", "why-send"];
    byId(box).value = drafts.get(`${job.id} ${job.needs.n}`) || "";
    byId(button).disabled = !byId(box).value.trim();
  }

  function drawQuestion(needs) {
    const options = Array.isArray(needs.options) ? needs.options : [];
    setText(byId("question-text"), String(needs.text || "").trim() || NO_QUESTION);
    byId("question-options").replaceChildren(...options.map((option) => {
      const answer = String(option);
      const button = make("button", "button quiet option", answer);
      button.type = "button";
      button.addEventListener("click", () => (tooSoon() ? null : tell("answer", { n: needs.n, answer }, answer)));
      return button;
    }));
    setText(byId("own-label"), options.length ? "Or in your own words" : "In your own words");
  }

  // One of a card's lines: its name, and its text or its list.
  function aboutRow(name, text) {
    const row = make("div");
    const value = make("dd", "", Array.isArray(text) ? undefined : text);
    if (Array.isArray(text)) value.append(...text.map((one) => make("p", "one", one)));
    row.append(make("dt", "", name), value);
    return row;
  }

  function drawCard(id, needs) {
    const words = (value) => String(value || "").trim();
    const flags = (Array.isArray(needs.flags) ? needs.flags : []).map((flag) => {
      const line = make("p");
      line.append(make("strong", "", "Careful:"), make("span", "", ` ${CAREFUL[has(CAREFUL, flag) ? flag : "other"]}`));
      return line;
    });
    byId("card-careful").replaceChildren(...flags);
    hide("card-careful", !flags.length);

    const rows = [["Project", words(needs.project)], ["Was", words(needs.was)],
      ["Now", words(needs.now) || NO_CHANGE_SAID], ["Tests", words(needs.tests) || NO_TESTS_SAID]].filter(([, text]) => text);
    const also = (Array.isArray(needs.also) ? needs.also : []).map(String);
    if (needs.also_more > 0) also.push(`And ${needs.also_more} more, which this page can't show.`);
    if (also.length) rows.push(["Also goes live", also]);
    byId("card-about").replaceChildren(...rows.map(([name, text]) => aboutRow(name, text)));

    const pictures = Array.isArray(needs.pictures) ? needs.pictures : [];
    byId("card-pictures").replaceChildren(...pictures.map((name) => pictureOf(id, needs.n, String(name))));
    hide("card-pictures", !pictures.length);

    const link = liveLink(needs.link);
    const live = byId("put-live");
    if (link) live.href = link.href;
    else live.removeAttribute("href");
    hide("put-live", !link);
    notice(byId("put-live-where"), link ? `This opens ${link.host}, where you give your OK.` : "");
    // Where nothing can be pressed there's no Not right to press.
    const bad = changed.acts === true ? `${BAD_LINK} Press Not right to get a new card.` : BAD_LINK;
    notice(byId("put-live-bad"), link ? "" : bad);
  }

  // One picture, small, which opens by itself. The card's number is in its address only so that the browser doesn't
  // show the one it kept from the card before, which may have had the same name.
  function pictureOf(id, n, name) {
    const item = make("li");
    const words = pictureWords(name);
    const link = make("a");
    link.href = `${SAY}${id}/pictures/${encodeURIComponent(name)}?n=${n}`;
    link.target = "_blank";
    link.rel = "noopener";
    const picture = make("img");
    picture.alt = words;
    picture.addEventListener("error", () => item.replaceChildren(make("p", "gone", `${words}: this picture can't be shown.`)));
    picture.src = link.href;
    link.append(picture, make("span", "", words));
    item.append(link);
    return item;
  }

  // Saying something about a change

  // Sends something of his to Nova: the status and what came back as JSON, or a null for an answer which never came
  // or made no sense, with whether it was given up on.
  async function send(address, body, within) {
    const controller = new AbortController();
    const limit = setTimeout(() => controller.abort(), within);
    try {
      const response = await fetch(address, {
        method: "POST", credentials: "same-origin", cache: "no-store", signal: controller.signal,
        headers: { "Content-Type": "application/json", "X-Nova": "page" }, body: JSON.stringify(body),
      });
      return { status: response.status, result: await response.json(), unheard: false };
    } catch {
      return { status: 0, result: null, unheard: controller.signal.aborted };
    } finally {
      clearTimeout(limit);
    }
  }

  // Nova's own words for what went wrong, or "" if she sent none.
  const messageOf = (result) => (result && typeof result.message === "string" ? result.message : "");

  // Whether something he said about a job is on its way: one at a time.
  const onItsWay = (id) => (told.get(id) || {}).came === "sending";

  // What became of one of them, as {came, text, result}: a word of Nova's and what the page says for it, which can
  // depend on how the job was as he did it (`how`): what it waited for, or "ended". Anything but a word it knows is an
  // answer which wasn't heard, as it may well have got there.
  async function sendWord(what, body, how = "") {
    const { status, result } = await send(SAY + what, body, SAY_WITHIN[what]);
    if (status === 401 || status === 403) return { came: "refused", text: messageOf(result) || NOT_LET_THROUGH, result };
    const came = result && typeof result.came === "string" ? result.came : "";
    if (came === "done" && result.success === true) return { came, text: DONE[what] || "", result };
    const known = has(CAME, came) ? came : "no_answer";
    return { came: known, text: CAME[known][`${what} ${how}`] || CAME[known][what] || CAME[known].all, result };
  }

  // Tells the helper something about the change which is drawn, and says what became of it under that job, and under
  // no other. `words` is what he answered.
  async function tell(what, body, words) {
    const job = changed;
    if (!job || job.id !== wanted() || job.acts !== true || stopping.has(job.id) || onItsWay(job.id)) return null;
    const { id } = job;
    const at = waitOf(job);
    asking = null;
    const how = what === "take-over" && cameToNothing(job) ? "ended" : needsHim(job);
    told.set(id, { what, came: "sending", at, of: null, text: SENDING[`${what} ${how}`] || SENDING[what] });
    drawChange();
    // The button which was pressed has gone: what is said of it is in its place, for the eye and for the keyboard.
    byId("told").focus({ preventScroll: true });
    byId("told").scrollIntoView({ block: "nearest" });
    const { came, text, result } = await sendWord(what, { id, ...body }, how);
    const youSaid = came === "done" && what === "answer" ? `You said: "${words}". The job goes on.` : "";
    told.set(id, { what, came, at, of: null, text: youSaid || text });
    // Told to stop on another screen: Stop says so here too.
    if (came === "stopping") stopping.set(id, false);
    if (came === "done" && what === "take-over" && typeof result.line === "string") lines.set(id, result.line);
    // It may have come by the page's own ask for it meanwhile.
    if (what === "take-over" && lines.has(id)) told.delete(id);
    if (drawnJob === id) {
      drawStop(id);
      drawChange();
    }
    if (came === "done" && what === "put-back" && /^[0-9a-f]{32}$/.test(result.new)) {
      told.delete(id);
      told.set(result.new, { what: "new", came: "done", at: "", of: null, text: PUTS_BACK });
      if (wanted() === id) {
        // The page goes to the job which puts it back, and asks for that as it does.
        window.location.hash = `#${result.new}`;
        return null;
      }
    }
    return ask();
  }

  // The line for a job which has ended by now: none, for one which stopped and wasn't taken over by him.
  async function fetchLine(id) {
    const { came, result } = await sendWord("take-over", { id });
    if (came === "done" && typeof result.line === "string") lines.set(id, result.line);
    // Said only while the job is still open on the page: opening it again asks again.
    if (drawnJob !== id) return;
    if (lines.has(id)) {
      if (["line", "take-over"].includes((told.get(id) || {}).what)) told.delete(id);
    } else if (!onItsWay(id) && ["no_answer", "unreachable", "try_again"].includes(came)) {
      told.set(id, { what: "line", came, at: waitOf(changed), of: standing(changed),
        text: cameToNothing(changed) ? LINE_LATER : LINE_UNHEARD });
    }
    drawChange();
  }

  // Opens what is asked before something is done, or the box for what isn't right. Nothing is lost by carrying on one
  // which has ended already, so that isn't asked.
  function askFirst(what) {
    const job = changed;
    if (!job || job.id !== wanted()) return null;
    if (what === "take-over" && cameToNothing(job)) return tell(what, {});
    asking = { id: job.id, what, at: waitOf(job) };
    putAt = Date.now();
    told.delete(job.id);
    drawChange();
    const [box, first] = what === "why" ? ["why-box", "why"] : ["sure", "sure-no"];
    if (what === "why") byId("why-send").disabled = !byId("why").value.trim();
    byId(box).scrollIntoView({ block: "nearest" });
    byId(first).focus();
    return null;
  }

  // No, to what was asked: back to the button which asked it.
  function neverMind() {
    const button = asking && ASKED_BY[asking.what];
    asking = null;
    drawChange();
    if (button) byId(button).focus();
  }

  // Yes, to what was asked: nothing, if the job has moved on under it. A card is dropped by its number, as another may
  // have come which the page hasn't seen.
  function sure() {
    if (!asking || !has(SURE, asking.what) || tooSoon()) return null;
    return tell(asking.what, asking.what === "drop" ? { n: changed.needs.n } : {});
  }

  const tooSoon = () => Date.now() - putAt < SEEN_AFTER;

  // What he typed, kept as he types, and sent.
  function typed(box, button) {
    if (changed && changed.needs) drafts.set(`${changed.id} ${changed.needs.n}`, byId(box).value);
    byId(button).disabled = !byId(box).value.trim();
  }

  function sendTyped(box, what, name) {
    const words = byId(box).value.trim();
    return words && changed && changed.needs && !tooSoon() ? tell(what, { n: changed.needs.n, [name]: words }, words) : null;
  }

  // Copies the line, or selects it where a page may not.
  async function copyLine() {
    const line = byId("claude-line");
    try {
      await navigator.clipboard.writeText(line.textContent);
      byId("claude-copy").textContent = "Copied";
      notice(byId("claude-said"), "");
    } catch {
      const range = document.createRange();
      range.selectNodeContents(line);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      notice(byId("claude-said"), NOT_COPIED);
    }
  }

  // Takes the job's answer, if the address asks for one.
  function takeJob(one, id) {
    if (!id) {
      jobGoing = false;
      noJob("");
      return;
    }
    if (one.status === 404) {
      jobGoing = false;
      noJob(NO_SUCH_JOB);
      return;
    }
    if (one.failed || !one.json || one.json.success === false) {
      // What was drawn stays, with a line over it saying it may be old.
      if (drawnJob === id) notice(byId("job-notice"), STALE);
      else noJob(OUT_OF_REACH);
      return;
    }
    jobGoing = isOpen(one.json);
    drawJob(one.json);
  }

  // The job's pane with no job in it: the way to pick one, or why there is none.
  function noJob(text) {
    resetJob();
    drawnJob = null;
    jobGoing = false;
    byId("job").hidden = true;
    byId("pick").hidden = false;
    notice(byId("job-notice"), text);
  }

  // A job which has been tapped, shown at once from its row while it is asked for: its title and how it stands,
  // and no Stop until what is drawn is the job itself.
  function opening(id) {
    resetJob();
    drawnJob = null;
    jobGoing = false;
    const row = jobs.find((job) => job.id === id);
    byId("pick").hidden = true;
    byId("job").hidden = false;
    notice(byId("job-notice"), "");
    byId("job-actions").hidden = true;
    drawMeta(row || { status: "", about: OPENING }, "");
    if (!row) byId("job-meta").replaceChildren();
    arrange(false);
    byId("job-found").replaceChildren(make("p", "nothing", OPENING));
    byId("steps-title").textContent = "Steps";
    // A change has neither: what it has comes with the job itself.
    if (row && row.change === true) for (const name of ["found-title", "steps-title"]) hide(name, true);
  }

  // What the address asks for: a job, or the list - changed on the page at once, and asked for straight away.
  function show() {
    const id = wanted();
    byId("main").dataset.view = id ? "job" : "list";
    byId("back").hidden = !id;
    if (!id) noJob("");
    else if (drawnJob !== id) opening(id);
    if (jobs.length) syncList(jobs, id);
    // The page stays where it is for a refresh; a new view starts at the top.
    window.scrollTo(0, 0);
    return ask();
  }

  // Stop: asks nothing first, as stopping loses nothing which can't be asked for again. It stops the job which
  // is drawn, which is the one the address names.
  async function stop() {
    const id = drawnJob;
    if (!id || id !== wanted() || stopping.has(id) || onItsWay(id)) return null;
    const change = Boolean(changed);
    stopping.set(id, true);
    drawStop(id);
    byId("stop-said").textContent = "";
    drawChange();
    const { result, unheard } = await send(STOP, { id }, change ? STOP_CHANGE_WITHIN : LOOK_WITHIN);
    if (!result || result.success !== true) {
      stopping.delete(id);
      // Said only where the job it is about is still shown: never under another.
      if (drawnJob === id) {
        byId("stop-said").textContent = messageOf(result) || (unheard || change ? STOP_UNHEARD : STOP_FAILED);
        stopSaidOf = null;
        drawStop(id);
        drawChange();
      }
    } else if (stopping.has(id)) {
      stopping.set(id, false);
    }
    return ask();
  }

  function visibilityChanged() {
    if (showing()) return ask();
    // Nothing is asked of a page nobody is looking at: the ask which is out ends, and so does the timer.
    clearTimer();
    if (out) out.abort();
    out = null;
    round += 1;
    return null;
  }

  // Only in a browser's page - the tests also run this with no page at all.
  const inPage = typeof document !== "undefined" && Boolean(document);
  if (inPage) {
    window.addEventListener("hashchange", show);
    document.addEventListener("visibilitychange", visibilityChanged);
    byId("stop").addEventListener("click", stop);
    byId("claude-open").href = CLAUDE;
    const presses = [["own-send", () => sendTyped("own-words", "answer", "answer")],
      ["why-send", () => sendTyped("why", "again", "why")], ["why-cancel", neverMind],
      ["sure-yes", sure], ["sure-no", neverMind], ["claude-copy", copyLine],
      ...Object.entries(ASKED_BY).map(([what, button]) => [button, () => askFirst(what)])];
    for (const [name, press] of presses) byId(name).addEventListener("click", press);
    byId("own-words").addEventListener("input", () => typed("own-words", "own-send"));
    byId("why").addEventListener("input", () => typed("why", "why-send"));
    byId("code-fold").addEventListener("toggle", drawCode);
  }
  const ready = inPage ? show() : Promise.resolve();
  globalThis.NovaJobs = { money, when, statusWords, standsAs, nameOf, show, refresh: ask, stop, ready };
})();
