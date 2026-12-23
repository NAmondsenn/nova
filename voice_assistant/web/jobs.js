// The Jobs page - see voice_assistant/helper.py, which hands jobs to Nova's helper, and
// settings_page.py, which serves this and answers for the helper.
//
// The list comes from /api/jobs, newest first, a week of them; tapping one opens it (its id goes in
// the address after a #, so back and reload work) from /api/jobs/job: its answer, then every step it
// took, each opening to what came back. A running job has Stop, and while one is running or waiting
// the page asks again every 3 seconds, so long as it is showing.
//
// How it stays true to what is shown: there is one timer, set only when an ask has ended and cleared when
// the next goes out; one ask at a time, each with a time limit; and a newer view (a tap, Back, a stop)
// ends the ask which is out. What an answer changes is decided when it comes, by what is shown then:
// an answer for a view which has gone changes nothing.
//
// Everything the helper wrote - what a job was about, its answer, each step's name and output - is
// somebody else's text. It reaches the page only as text (textContent), or its answer through
// note.js's drawNote, which escapes it, draws a link as its words alone and is parsed by DOMParser,
// which runs no script. Nothing here sets markup.
//
// Through NPM, /api/jobs needs the settings page's login, which this page hasn't a form for: refused,
// it says so and links to the settings page to log in there.

"use strict";

(() => {
  const { drawNote } = globalThis.NovaNote;
  const { money } = globalThis.NovaPounds;

  // Where the list and one job are asked for, and where a stop is sent.
  const LIST = "/api/jobs";
  const JOB = "/api/jobs/job";
  const STOP = "/api/jobs/stop";

  // The settings page, at its Helper section: where the helper is set up.
  const SETTINGS = "/#helper";

  // Milliseconds between asks while a job is running or waiting; the most one ask is given, as the settings
  // page gives its own; and the longest the helper's own figure for what it spent goes unasked for.
  const EVERY = 3000;
  const LOOK_WITHIN = 8000;
  const SPENT_EVERY = 30000;

  // The most characters of an answer or a step's output the page is sent, and steps: what is cut says so.
  const MOST_TEXT = 20000;
  const MOST_STEPS = 200;

  // How each status of a job is said.
  const STATUS_WORDS = {
    queued: "Waiting", running: "Looking into it", done: "Done", failed: "Couldn't finish",
    limit: "Reached its limit", stopped: "Stopped",
  };
  const OPEN_STATUSES = ["queued", "running"];

  const NOT_SET_UP = "Your helper isn't set up. Add its address and key on the settings page, under Helper.";
  // A key the helper doesn't accept looks the same from here as a helper which is off.
  const OUT_OF_REACH = "Can't reach your helper right now, or it doesn't accept its key. Check it's on, and its address and key on the settings page, under Helper.";
  const STALE = "Can't reach your helper, or it doesn't accept its key, so what's shown may be out of date.";
  const NO_JOBS = "No jobs in the last week. When Nova hands your helper one, it shows here.";
  const NO_OTHER_JOBS = "No other jobs in the last week.";
  const NO_SUCH_JOB = "There's no such job.";
  const OPENING = "Opening...";
  const STILL_LOOKING = "It's still looking. Nothing to show yet.";
  const NOTHING_FOUND = "It said nothing.";
  const STILL_RUNNING = "Still running.";
  const NOTHING_BACK = "It sent nothing back.";
  const ANSWER_CUT = `The answer was longer than the page shows: this is its first ${MOST_TEXT.toLocaleString("en-GB")} characters.`;
  const OUTPUT_CUT = `It sent more than the page shows: this is the first ${MOST_TEXT.toLocaleString("en-GB")} characters.`;
  const STOP_UNHEARD = "Didn't hear back, so it may or may not have stopped.";
  const STOP_FAILED = "Couldn't stop it.";

  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  // How a job stands, in words: the status the helper sent, or "Unclear" for one this page doesn't know.
  function statusWords(status) {
    return Object.prototype.hasOwnProperty.call(STATUS_WORDS, status) ? STATUS_WORDS[status] : "Unclear";
  }

  // Whether a job is still going, or waiting its turn.
  function isOpen(job) {
    return Boolean(job) && OPEN_STATUSES.includes(job.status);
  }

  // A moment as the other pages write one: the time of day alone if it is today, else with the day,
  // and the year if it isn't this one. `now` is a Date.
  function when(seconds, now = new Date()) {
    if (typeof seconds !== "number" || !Number.isFinite(seconds)) return "";
    const date = new Date(seconds * 1000);
    const clock = `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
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
  const known = (status) => Object.prototype.hasOwnProperty.call(STATUS_WORDS, status);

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
  // The jobs being stopped: until each is seen to have ended, its button says so and stays off.
  const stopping = new Set();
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
  function fillDetail(detail, job) {
    if (!detail.children.length) detail.append(make("span", "state"), make("span", "when"), make("span", "cost"));
    const [state, at, cost] = detail.children;
    setText(state, statusWords(job.status));
    state.dataset.status = known(job.status) ? job.status : "unknown";
    return { at, cost };
  }

  function fillRow(item, job, shown) {
    const link = item.children[0];
    const [title, detail] = link.children;
    const href = `#${job.id}`;
    if (link.getAttribute("href") !== href) link.setAttribute("href", href);
    setText(title, nameOf(job));
    item.className = shown ? "shown" : "";
    const { at, cost } = fillDetail(detail, job);
    setText(at, when(job.asked_at));
    setText(cost, money(job.cost_pounds));
  }

  // The rows, each kept where it is while it is still there: a row drawn again under a thumb loses the tap.
  function syncList(listed, shown) {
    const list = byId("list");
    const have = new Map(Array.from(list.children, (item) => [item.dataset.id, item]));
    listed.forEach((job, index) => {
      const item = have.get(job.id) || rowOf(job);
      have.delete(job.id);
      fillRow(item, job, job.id === shown);
      if (list.children[index] !== item) list.insertBefore(item, list.children[index] || null);
    });
    for (const gone of have.values()) gone.remove();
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

  // The answer as the page draws it: parsed, not set as markup. Cut where the page was sent no more, and says so.
  function drawFound(found) {
    const text = String(found.full || found.say || "");
    const cut = found.full_cut === true || (found.full_cut === undefined && String(found.full || "").length >= MOST_TEXT);
    const key = `${found.status}|${cut}|${text}`;
    if (key === drawnFound) return;
    drawnFound = key;
    const box = byId("job-found");
    if (!text.trim()) {
      box.replaceChildren(make("p", "nothing", isOpen(found) ? STILL_LOOKING : NOTHING_FOUND));
      return;
    }
    const parsed = new DOMParser().parseFromString(drawNote(text), "text/html");
    const parts = Array.from(parsed.body.childNodes, (node) => document.importNode(node, true));
    if (cut) parts.push(make("p", "cut", ANSWER_CUT));
    box.replaceChildren(...parts);
  }

  // What a step's box says: what came back, or why there is nothing yet.
  function outputOf(one) {
    const output = String(one.step.output || "");
    if (output.length) return output;
    return one.running ? STILL_RUNNING : NOTHING_BACK;
  }

  // Whether what a step sent back was cut to the size the page is sent.
  function cutShort(step) {
    return step.cut === true || (step.cut === undefined && String(step.output || "").length >= MOST_TEXT);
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
  // is still going can be the one running: an empty one before it was left with nothing.
  function fillStep(one, step, going, last) {
    one.step = step;
    const running = going && last && step.ok !== false && !String(step.output || "").length;
    one.running = running;
    one.what.className = step.ok === false ? "what failed" : "what";
    setText(one.what, String(step.what || "A step"));
    setText(one.came, [step.ok === false ? "Failed" : running ? "Running" : "", when(step.at)].filter(Boolean).join(", "));
    fillOutput(one);
  }

  function stepsTitle(shown, total) {
    if (!shown) return "Steps";
    if (Number.isFinite(total) && total > shown) return `Steps (${shown} of ${total})`;
    if (!Number.isFinite(total) && shown >= MOST_STEPS) return `Steps (the first ${MOST_STEPS})`;
    return `Steps (${shown})`;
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
    setText(byId("steps-title"), stepsTitle(steps.length, total));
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
    const { at, cost } = fillDetail(meta, job);
    setText(at, `Asked ${when(job.asked_at)}`);
    setText(cost, money(job.cost_pounds));
    // What was asked, unless the title already says all of it.
    const text = String(asked || "");
    setText(byId("job-asked"), text);
    byId("job-asked").hidden = !text || text === nameOf(job);
  }

  // The job's parts, empty: nothing of another job is left under this one.
  function resetJob() {
    byId("steps").replaceChildren();
    byId("job-found").replaceChildren();
    byId("stop-said").textContent = "";
    stepsDrawn = [];
    drawnFound = null;
  }

  function drawJob(found) {
    if (drawnJob !== found.id) resetJob();
    drawnJob = found.id;
    byId("pick").hidden = true;
    byId("job").hidden = false;
    notice(byId("job-notice"), "");
    drawMeta(found, found.job);
    const going = isOpen(found);
    if (!going) stopping.delete(found.id);
    byId("job-actions").hidden = !going;
    drawStop(found.id);
    drawFound(found);
    const steps = Array.isArray(found.steps) ? found.steps : [];
    syncSteps(steps, going, found.steps_total);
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
    drawnJob = null;
    jobGoing = false;
    resetJob();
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
    byId("job-found").replaceChildren(make("p", "nothing", OPENING));
    byId("steps-title").textContent = "Steps";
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
    if (!id || id !== wanted() || stopping.has(id)) return null;
    stopping.add(id);
    drawStop(id);
    byId("stop-said").textContent = "";
    const controller = new AbortController();
    const limit = setTimeout(() => controller.abort(), LOOK_WITHIN);
    let result = null;
    let unheard = false;
    try {
      const response = await fetch(STOP, {
        method: "POST", credentials: "same-origin", cache: "no-store", signal: controller.signal,
        headers: { "Content-Type": "application/json", "X-Nova": "page" }, body: JSON.stringify({ id }),
      });
      result = await response.json();
    } catch {
      result = null;
      unheard = controller.signal.aborted;
    } finally {
      clearTimeout(limit);
    }
    if (!result || result.success !== true) {
      stopping.delete(id);
      // Said only where the job it is about is still shown: never under another.
      if (drawnJob === id) {
        const words = result && typeof result.message === "string" ? result.message : unheard ? STOP_UNHEARD : STOP_FAILED;
        byId("stop-said").textContent = words;
        drawStop(id);
      }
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
  }
  const ready = inPage ? show() : Promise.resolve();
  globalThis.NovaJobs = { money, when, statusWords, nameOf, show, refresh: ask, stop, ready };
})();
