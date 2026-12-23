// The Jobs page - see voice_assistant/helper.py, which hands jobs to Nova's helper, and
// settings_page.py, which serves this and answers for the helper.
//
// The list comes from /api/jobs, newest first, a week of them; tapping one opens it (its id goes in
// the address after a #, so back and reload work) from /api/jobs/job: its answer, then every step it
// took, each opening to what came back. A running job has Stop, and while one is running or waiting
// the page asks again every 3 seconds, so long as it is showing.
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

  // Where the list and one job are asked for, and where a stop is sent.
  const LIST = "/api/jobs";
  const JOB = "/api/jobs/job";
  const STOP = "/api/jobs/stop";

  // The settings page, at its Helper section: where the helper is set up.
  const SETTINGS = "/#helper";

  // Milliseconds between asks while a job is running or waiting.
  const EVERY = 3000;

  // How each status of a job is said.
  const STATUS_WORDS = {
    queued: "Waiting", running: "Looking into it", done: "Done", failed: "Couldn't finish",
    limit: "Reached its limit", stopped: "Stopped",
  };
  const OPEN_STATUSES = ["queued", "running"];

  const NOT_SET_UP = "Your helper isn't set up. Add its address and key on the settings page, under Helper.";
  const OUT_OF_REACH = "Can't reach your helper right now. Check it's on, or its address on the settings page, under Helper.";
  const STALE = "Can't reach your helper, so what's shown may be out of date.";
  const NO_JOBS = "No jobs in the last week. When Nova hands your helper one, it shows here.";
  const STILL_LOOKING = "It's still looking. Nothing to show yet.";
  const NOTHING_FOUND = "It said nothing.";

  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  // How a job stands, in words: the status the helper sent, or "Unclear" for one this page doesn't know.
  function statusWords(status) {
    return Object.prototype.hasOwnProperty.call(STATUS_WORDS, status) ? STATUS_WORDS[status] : "Unclear";
  }

  // Whether a job is still going, or waiting its turn.
  function isOpen(job) {
    return Boolean(job) && OPEN_STATUSES.includes(job.status);
  }

  // What a job cost, from pounds: "under 1p" for less than a penny, pence under a pound, else pounds and pence.
  function money(pounds) {
    const amount = Number(pounds);
    if (!Number.isFinite(amount) || amount <= 0) return "0p";
    if (amount < 0.01) return "under 1p";
    if (amount < 1) return `${Math.round(amount * 100)}p`;
    return `£${amount.toFixed(2)}`;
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

  // Which view was asked for last, so a slow answer to an earlier one doesn't draw over it.
  let current = 0;
  // Whether an ask is out, so none overlaps; and the timer for the next.
  let asking = false;
  let timer = null;
  // Whether a new view was asked for while an ask was out: it is drawn as soon as that one ends.
  let waiting = false;
  // The newest list the page has had, and whether a job is going or waiting in it, or in the one opened.
  let jobs = [];
  let listOpen = false;
  let jobOpen = false;
  // What the opened job's parts last showed, so a refresh only draws what changed.
  let drawnJob = null;
  let drawnFound = null;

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

  // The answer to a request as JSON, or what to say if it isn't one: null when it's been said, and a
  // result with `failed` when the page can say nothing yet but the helper can't be had.
  async function asked(address, mine, options) {
    let response;
    try {
      response = await fetch(address, { cache: "no-store", credentials: "same-origin", ...options });
    } catch {
      return mine === current ? { failed: true } : null;
    }
    // A newer view has been asked for since: this answer is out of date, and says nothing.
    if (mine !== current) return null;
    if (response.status === 401) {
      say("Log in first, then open your jobs again.", "/", "Log in");
      return null;
    }
    if (response.status === 403) {
      say("This Tailscale login isn't let in. The settings page says what to change.", "/", "Open the settings page");
      return null;
    }
    if (response.status === 404) return { missing: true };
    try {
      if (response.ok) {
        const json = await response.json();
        return mine === current ? json : null;
      }
    } catch {
      // Said below.
    }
    return mine === current ? { failed: true } : null;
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

  function fillRow(item, job, shown) {
    const link = item.children[0];
    const [title, detail] = link.children;
    const href = `#${job.id}`;
    if (link.getAttribute("href") !== href) link.setAttribute("href", href);
    setText(title, nameOf(job));
    item.className = shown ? "shown" : "";
    if (!detail.children.length) detail.append(make("span", "state"), make("span", "when"), make("span", "cost"));
    const [state, at, cost] = detail.children;
    setText(state, statusWords(job.status));
    state.dataset.status = Object.prototype.hasOwnProperty.call(STATUS_WORDS, job.status) ? job.status : "unknown";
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

  function spentLine(found) {
    const spent = byId("spent");
    spent.replaceChildren(make("span", "", "Spent today "), make("strong", "", money(found.spent_today)),
      make("span", "", " · past 7 days "), make("strong", "", money(found.spent_week)));
  }

  // Draws the list from an answer, and what is wrong with it. Returns whether there is a list to show.
  function drawList(found, opened) {
    const notice = byId("notice");
    if (!found || found.failed) {
      // The list held stays, with a line over it saying it may be old.
      if (!jobs.length) {
        say(OUT_OF_REACH, SETTINGS, "Open the settings page");
        return false;
      }
      setText(notice, STALE);
      notice.hidden = false;
      return true;
    }
    if (found.set_up === false) {
      say(NOT_SET_UP, SETTINGS, "Open the settings page");
      return false;
    }
    if (found.reachable === false) {
      if (!jobs.length) {
        say(OUT_OF_REACH, SETTINGS, "Open the settings page");
        return false;
      }
      setText(notice, STALE);
      notice.hidden = false;
      return true;
    }
    notice.hidden = true;
    jobs = Array.isArray(found.jobs) ? found.jobs.filter((job) => job && typeof job.id === "string") : [];
    listOpen = jobs.some(isOpen);
    if (!jobs.length) {
      say(NO_JOBS);
      return false;
    }
    showLayout();
    spentLine(found);
    syncList(jobs, opened);
    return true;
  }

  // One job

  // The answer as the page draws it: parsed, not set as markup.
  function drawFound(found) {
    const text = String(found.full || found.say || "");
    const key = `${found.status}|${text}`;
    if (key === drawnFound) return;
    drawnFound = key;
    const box = byId("job-found");
    if (!text.trim()) {
      box.replaceChildren(make("p", "nothing", isOpen(found) ? STILL_LOOKING : NOTHING_FOUND));
      return;
    }
    const parsed = new DOMParser().parseFromString(drawNote(text), "text/html");
    box.replaceChildren(...Array.from(parsed.body.childNodes, (node) => document.importNode(node, true)));
  }

  // A step, closed. What came back is drawn only when it is opened, in a box which scrolls.
  function stepOf(step) {
    const item = make("li");
    const details = make("details");
    const summary = make("summary");
    summary.append(make("span", step.ok ? "what" : "what failed", String(step.what || "A step")),
      make("span", "came", [step.ok ? "" : "Failed", when(step.at)].filter(Boolean).join(", ")));
    details.append(summary);
    let drawn = false;
    details.addEventListener("toggle", () => {
      if (!details.open || drawn) return;
      drawn = true;
      details.append(make("pre", "output", String(step.output || "").length ? String(step.output) : "It sent nothing back."));
    });
    item.append(details);
    return item;
  }

  // New steps are added after those drawn: the ones already there, open or not, stay as they are.
  function syncSteps(steps) {
    const list = byId("steps");
    for (let index = list.children.length; index < steps.length; index += 1) list.append(stepOf(steps[index]));
    setText(byId("steps-title"), steps.length ? `Steps (${steps.length})` : "Steps");
  }

  function drawJob(found) {
    const same = drawnJob === found.id;
    if (!same) {
      byId("steps").replaceChildren();
      byId("job-found").replaceChildren();
      drawnFound = null;
      byId("stop-said").textContent = "";
    }
    drawnJob = found.id;
    byId("pick").hidden = true;
    byId("job").hidden = false;
    byId("job-notice").hidden = true;
    setText(byId("job-title"), nameOf(found));
    const meta = byId("job-meta");
    if (!meta.children.length) meta.append(make("span", "state"), make("span", "when"), make("span", "cost"));
    const [state, at, cost] = meta.children;
    setText(state, statusWords(found.status));
    state.dataset.status = Object.prototype.hasOwnProperty.call(STATUS_WORDS, found.status) ? found.status : "unknown";
    setText(at, `Asked ${when(found.asked_at)}`);
    setText(cost, money(found.cost_pounds));
    // What was asked, unless the title already says all of it.
    const asked = String(found.job || "");
    setText(byId("job-asked"), asked);
    byId("job-asked").hidden = !asked || asked === nameOf(found);
    byId("job-actions").hidden = !isOpen(found);
    if (isOpen(found)) byId("stop").disabled = false;
    drawFound(found);
    syncSteps(Array.isArray(found.steps) ? found.steps : []);
  }

  function noJob(text) {
    drawnJob = null;
    byId("job").hidden = true;
    byId("pick").hidden = false;
    const notice = byId("job-notice");
    setText(notice, text || "");
    notice.hidden = !text;
  }

  // Asking, and asking again

  async function loadList(mine, opened) {
    const found = await asked(LIST, mine);
    if (!found) return false;
    return drawList(found, opened);
  }

  async function loadJob(id, mine) {
    const found = await asked(`${JOB}?id=${encodeURIComponent(id)}`, mine);
    if (!found) return;
    if (found.missing) {
      jobOpen = false;
      noJob("There's no such job.");
      return;
    }
    if (found.failed || found.success === false) {
      // What was drawn stays, with a line saying it may be old.
      if (drawnJob === id) {
        const notice = byId("job-notice");
        setText(notice, STALE);
        notice.hidden = false;
      } else {
        noJob(OUT_OF_REACH);
      }
      return;
    }
    jobOpen = isOpen(found);
    drawJob(found);
  }

  function showing() {
    return typeof document === "undefined" || document.visibilityState !== "hidden";
  }

  // The page as the address asks, one ask at a time.
  async function draw(mine) {
    const id = wanted();
    byId("main").dataset.view = id ? "job" : "list";
    byId("back").hidden = !id;
    const listed = await loadList(mine, id);
    if (mine !== current) return;
    if (id) await loadJob(id, mine);
    else {
      jobOpen = false;
      noJob("");
    }
  }

  // Asks again in a moment if a job is going or waiting and the page is showing - and not otherwise: a page
  // nobody is looking at, or with nothing running, asks nothing.
  function again() {
    if (timer !== null) clearTimeout(timer);
    timer = null;
    if (!(listOpen || jobOpen) || !showing()) return;
    timer = setTimeout(refresh, EVERY);
  }

  async function refresh() {
    timer = null;
    // Nothing overlaps: an ask still out holds the next back, and is followed by it.
    if (asking) {
      waiting = true;
      return null;
    }
    asking = true;
    try {
      await draw(current);
    } finally {
      asking = false;
    }
    if (waiting) {
      waiting = false;
      return refresh();
    }
    return again();
  }

  // What the address asks for: a job, or the list.
  function show() {
    current += 1;
    drawnJob = null;
    drawnFound = null;
    // The page stays where it is for a refresh; a new view starts at the top.
    window.scrollTo(0, 0);
    return refresh();
  }

  // Stop: asks nothing first, as stopping loses nothing which can't be asked for again.
  async function stop() {
    const id = wanted();
    if (!id) return null;
    const button = byId("stop");
    const said = byId("stop-said");
    button.disabled = true;
    said.textContent = "";
    let result = null;
    try {
      const response = await fetch(STOP, {
        method: "POST", credentials: "same-origin", cache: "no-store",
        headers: { "Content-Type": "application/json", "X-Nova": "page" }, body: JSON.stringify({ id }),
      });
      result = await response.json();
    } catch {
      result = null;
    }
    if (!result || result.success !== true) {
      said.textContent = result && typeof result.message === "string" ? result.message : "Couldn't stop it.";
      button.disabled = false;
    }
    current += 1;
    if (timer !== null) clearTimeout(timer);
    return refresh();
  }

  function visibilityChanged() {
    if (showing()) return refresh();
    if (timer !== null) clearTimeout(timer);
    timer = null;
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
  globalThis.NovaJobs = { money, when, statusWords, nameOf, show, refresh, stop, ready };
})();
