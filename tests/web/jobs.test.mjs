// The Jobs page - see voice_assistant/web/jobs.js, jobs.html and note.js.
//
// The page's scripts are run in a context of their own over a small stand-in for the page: nodes which keep
// their children, text and classes, a fetch which answers as the test says, and a clock the test steps by hand.
// What the helper wrote is somebody else's text, so most of these are about what is only ever text.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const web = (name) => readFileSync(new URL(`../../voice_assistant/web/${name}`, import.meta.url), "utf8");
const NOTE = web("note.js");
const POUNDS = web("pounds.js");
const SCRIPT = web("jobs.js");
const HTML = web("jobs.html");
const STYLE = web("jobs.css");
const NOTE_STYLE = web("note.css");

const ID = "a1".repeat(16);
const OTHER = "b2".repeat(16);
const THIRD = "c3".repeat(16);
const NOW = Date.parse("2026-12-23T15:00:00");
const AT = NOW / 1000 - 600;

class Node {
  constructor(tag = "div") {
    this.tag = tag;
    this.children = [];
    this.attributes = {};
    this.dataset = {};
    this.className = "";
    this.hidden = false;
    this.disabled = false;
    this.open = false;
    this.listeners = {};
    this.text = "";
    this.parent = null;
  }

  get textContent() {
    return this.children.length ? this.children.map((child) => child.textContent).join("") : this.text;
  }

  set textContent(value) {
    this.children = [];
    this.text = String(value);
  }

  set innerHTML(value) {
    throw new Error(`innerHTML was set to ${String(value).slice(0, 40)}`);
  }

  get parentNode() {
    return this.parent;
  }

  append(...nodes) {
    this.text = "";
    for (const node of nodes) {
      if (node.parent) node.remove();
      node.parent = this;
      this.children.push(node);
    }
  }

  replaceChildren(...nodes) {
    this.children = [];
    this.text = "";
    this.append(...nodes);
  }

  insertBefore(node, before) {
    if (node.parent) node.remove();
    node.parent = this;
    const at = before ? this.children.indexOf(before) : -1;
    if (at < 0) this.children.push(node);
    else this.children.splice(at, 0, node);
  }

  remove() {
    if (this.parent) this.parent.children = this.parent.children.filter((child) => child !== this);
    this.parent = null;
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }

  getAttribute(name) {
    return this.attributes[name] ?? null;
  }

  removeAttribute(name) {
    delete this.attributes[name];
  }

  get href() {
    return this.attributes.href ?? "";
  }

  set href(value) {
    this.attributes.href = String(value);
  }

  addEventListener(kind, listener) {
    (this.listeners[kind] ||= []).push(listener);
  }

  focus() {}

  scrollIntoView() {}

  fire(kind) {
    return Promise.all((this.listeners[kind] || []).map((listener) => listener()));
  }

  // Every node under this one, this included.
  all() {
    return [this, ...this.children.flatMap((child) => child.all())];
  }
}

// A page over jobs.html's own ids, with a fetch answering as `answers` says.
const clock = { now: NOW };

function standIn(answers, hash = "") {
  clock.now = NOW;
  const nodes = {};
  for (const [, id, rest] of HTML.matchAll(/<[a-z0-9]+ [^>]*?id="([^"]+)"([^>]*)>/g)) {
    nodes[id] = new Node();
    nodes[id].hidden = /\shidden(\s|>|$)/.test(` ${rest}`);
  }
  nodes.main.dataset.view = "list";
  const timers = [];
  const calls = [];
  const parsed = [];
  const copied = [];
  const documentListeners = {};
  const location = { hash };
  const sandbox = {
    document: {
      getElementById: (id) => nodes[id],
      createElement: (tag) => new Node(tag),
      importNode: (node) => node,
      addEventListener: (kind, listener) => (documentListeners[kind] ||= []).push(listener),
      visibilityState: "visible",
    },
    window: { addEventListener() {}, scrollTo() {}, location },
    DOMParser: class {
      parseFromString(html) {
        parsed.push(html);
        const node = new Node("parsed");
        node.text = html;
        return { body: { childNodes: [node] } };
      }
    },
    fetch: async (path, options = {}) => {
      calls.push({ path, options });
      const gone = () => Object.assign(new Error("aborted"), { name: "AbortError" });
      const signal = options.signal;
      if (signal && signal.aborted) throw gone();
      // An answer which is still out when the page ends its ask is never given.
      const ended = signal ? new Promise((resolve, reject) => signal.addEventListener("abort", () => reject(gone()))) : null;
      const answer = await (ended ? Promise.race([Promise.resolve(answers(path, options)), ended]) : answers(path, options));
      return { ok: answer.status === undefined || (answer.status >= 200 && answer.status < 300), status: answer.status ?? 200, json: async () => answer.body };
    },
    setTimeout: (run, ms) => {
      // One which has run is spent, as a real one is.
      const timer = { ms, cleared: false, run: () => { timer.cleared = true; return run(); } };
      timers.push(timer);
      return timer;
    },
    clearTimeout: (timer) => { if (timer) timer.cleared = true; },
    encodeURIComponent, decodeURIComponent, Array, String, Number, Promise, Object, Map, Set, Math, JSON, AbortController, URL,
    navigator: { clipboard: { writeText: async (text) => { copied.push(text); } } },
    // The page's own clock, held by the test: what the page calls today, and how long since it last asked.
    Date: class extends Date {
      constructor(...args) {
        super(...(args.length ? args : [clock.now]));
      }

      static now() {
        return clock.now;
      }
    },
  };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(POUNDS, sandbox);
  vm.runInNewContext(NOTE, sandbox);
  vm.runInNewContext(SCRIPT, sandbox);
  const live = () => timers.filter((timer) => !timer.cleared);
  // The one timer for the next ask, if there is one - not the time limit of an ask which is out.
  const polls = () => live().filter((timer) => timer.ms === 3000);
  return { nodes, timers, live, polls, clock, calls, parsed, copied, location, sandbox, page: sandbox.NovaJobs, documentListeners,
           ready: sandbox.NovaJobs.ready };
}

const summary = (id, more = {}) => ({ id, job: `Look into ${id.slice(0, 2)}`, about: "the thing", status: "done",
  asked_at: AT, started_at: AT + 1, finished_at: AT + 90, cost_pounds: 0.2, say: "Fine.", ...more });
const LISTED = (jobs, more = {}) => ({ set_up: true, reachable: true, jobs, spent_today: 0.45, spent_month: 1.2, ...more });
const rowsOf = (nodes) => nodes.list.children.map((row) => row.dataset.id);

test("a cost is in pounds, in pence under a pound, and under 1p for less than a penny", () => {
  const { page } = standIn(() => ({ body: LISTED([]) }));
  assert.equal(page.money(0.004), "under 1p");
  assert.equal(page.money(0.01), "1p");
  assert.equal(page.money(0.236), "24p");
  // Nearly a pound is a pound, as it is on the settings page, which loads the same function.
  assert.equal(page.money(0.994), "99p");
  assert.equal(page.money(0.995), "£1.00");
  assert.equal(page.money(0.999), "£1.00");
  assert.equal(page.money(1), "£1.00");
  assert.equal(page.money(12.345), "£12.35");
  assert.equal(page.money(0), "0p");
  assert.equal(page.money(null), "0p");
  assert.equal(page.money("x"), "0p");
});

test("each status is said in its own words, and one the page doesn't know is not passed on", () => {
  const { page } = standIn(() => ({ body: LISTED([]) }));
  assert.deepEqual(["queued", "running", "done", "failed", "limit", "stopped"].map(page.statusWords),
    ["Queued", "In progress", "Completed", "Failed", "Limit reached", "Stopped"]);
  assert.equal(page.statusWords("<b>x</b>"), "Unknown");
  assert.equal(page.statusWords("constructor"), "Unknown");
});

test("a time is the time of day for today, and the day for any other", () => {
  const { page } = standIn(() => ({ body: LISTED([]) }));
  const now = new Date(NOW);
  assert.equal(page.when(NOW / 1000 - 600, now), "14:50");
  assert.equal(page.when(Date.parse("2026-12-20T09:05:00") / 1000, now), "20 Dec, 09:05");
  assert.equal(page.when(Date.parse("2025-12-20T09:05:00") / 1000, now), "20 Dec 2025, 09:05");
  assert.equal(page.when(undefined, now), "");
});

test("the list is newest first with how each stands and what it cost, and what was spent over it", async () => {
  const page = standIn(() => ({ body: LISTED([summary(ID, { status: "running", cost_pounds: 0.003 }),
    summary(OTHER, { status: "limit", about: "", cost_pounds: 1.5 })]) }));
  await page.ready;
  assert.equal(page.nodes.layout.hidden, false);
  assert.deepEqual(rowsOf(page.nodes), [ID, OTHER]);
  const [first, second] = page.nodes.list.children;
  assert.equal(first.children[0].children[0].textContent, "the thing");
  assert.deepEqual(first.children[0].children[1].children.map((one) => one.textContent), ["In progress", "14:50", "under 1p"]);
  // With nothing it is about, what was asked.
  assert.equal(second.children[0].children[0].textContent, `Look into ${OTHER.slice(0, 2)}`);
  assert.deepEqual(second.children[0].children[1].children.map((one) => one.textContent), ["Limit reached", "14:50", "£1.50"]);
  assert.equal(page.nodes.spent.textContent, "Spent today 45p · this month £1.20");
  assert.equal(first.children[0].getAttribute("href"), `#${ID}`);
});

test("nothing yet says so, and how a job gets here", async () => {
  const page = standIn(() => ({ body: LISTED([]) }));
  await page.ready;
  assert.equal(page.nodes.message.hidden, false);
  assert.match(page.nodes.message.textContent, /^No jobs in the last week\./);
  assert.equal(page.nodes.layout.hidden, true);
});

test("a helper not set up, or out of reach, is said, with a link to the Helper section", async () => {
  for (const [body, words] of [[LISTED([], { set_up: false, reachable: false }), /isn't set up/],
    [LISTED([], { reachable: false }), /Can't reach the helper/]]) {
    const page = standIn(() => ({ body }));
    await page.ready;
    assert.match(page.nodes.message.textContent, words);
    assert.equal(page.nodes["message-link"].hidden, false);
    assert.equal(page.nodes["message-link"].href, "/#helper");
    assert.equal(page.nodes.layout.hidden, true);
  }
});

test("a helper which stops answering leaves the list, with a line saying it may be old", async () => {
  let down = false;
  const page = standIn(() => (down ? { status: 500, body: {} } : { body: LISTED([summary(ID, { status: "running" })]) }));
  await page.ready;
  const row = page.nodes.list.children[0];
  down = true;
  await page.page.refresh();
  assert.equal(page.nodes.layout.hidden, false);
  assert.equal(page.nodes.list.children[0], row);
  assert.equal(page.nodes.notice.hidden, false);
  assert.match(page.nodes.notice.textContent, /Can't reach the helper/);
  down = false;
  await page.page.refresh();
  assert.equal(page.nodes.notice.hidden, true);
});

test("a login not let in, or not logged in, is told so", async () => {
  const page = standIn(() => ({ status: 401, body: {} }));
  await page.ready;
  assert.match(page.nodes.message.textContent, /^Log in, then/);
  const other = standIn(() => ({ status: 403, body: {} }));
  await other.ready;
  assert.match(other.nodes.message.textContent, /doesn't have access/);
});

// What the helper wrote is only ever text.

const HOSTILE = [
  "<script>alert(1)</script>",
  '<img src=x onerror="alert(1)">',
  "[a link](https://example.test/x) and [another](javascript:alert(1))",
  "x".repeat(50000),
].join("\n\n");

function hostile() {
  return standIn((path) => {
    if (path.startsWith("/api/jobs/job")) {
      return { body: { ...summary(ID, { about: "<b>about</b><script>1</script>", job: '<img onerror="1">' }),
        full: HOSTILE,
        steps: [{ at: AT, what: "<i>step</i>", source: "x", ok: true, output: HOSTILE, cut: false },
          { at: AT + 1, what: "Another", source: "x", ok: false, output: "y".repeat(20000), cut: false }] } };
    }
    return { body: LISTED([summary(ID, { about: "<b>about</b><script>1</script>" })]) };
  }, `#${ID}`);
}

test("what a job is about, asked and each step's name is text, and nothing is ever set as markup", async () => {
  const page = hostile();
  await page.ready;
  // The Node stand-in throws if anything sets innerHTML, so reaching here is the first check.
  assert.equal(page.nodes["job-title"].textContent, "<b>about</b><script>1</script>");
  assert.equal(page.nodes["job-asked"].textContent, '<img onerror="1">');
  assert.equal(page.nodes.list.children[0].children[0].children[0].textContent, "<b>about</b><script>1</script>");
  assert.equal(page.nodes.steps.children[0].children[0].children[0].children[0].textContent, "<i>step</i>");
});

test("an answer is drawn by drawNote: the script, the image and the links are text, a long line is whole", async () => {
  const page = hostile();
  await page.ready;
  const [html] = page.parsed;
  assert.ok(!html.includes("<script") && !html.includes("<img") && !html.includes("<a "));
  assert.ok(html.includes("&lt;script&gt;alert(1)&lt;/script&gt;"));
  assert.ok(html.includes("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;"));
  assert.ok(html.includes("a link") && html.includes("another") && !html.includes("example.test")
    && !html.includes("javascript"));
  assert.ok(html.includes("x".repeat(50000)));
  assert.ok(!html.includes("href"));
});

test("a step is drawn only when it is opened, as text in a box, and a long one whole", async () => {
  const page = hostile();
  await page.ready;
  const [first, second] = page.nodes.steps.children.map((item) => item.children[0]);
  assert.equal(first.children.length, 1);
  assert.equal(second.children.length, 1);
  first.open = true;
  await first.fire("toggle");
  const output = first.children[1];
  assert.equal(output.tag, "pre");
  assert.equal(output.textContent, HOSTILE);
  // Shut and opened again it isn't drawn twice.
  await first.fire("toggle");
  assert.equal(first.children.length, 2);
  second.open = true;
  await second.fire("toggle");
  assert.equal(second.children[1].textContent.length, 20000);
  assert.ok(/\.steps \.output \{[^}]*overflow: auto;/.test(STYLE) && /\.steps \.output \{[^}]*max-height: 260px;/.test(STYLE));
});

test("the page takes the helper's words only through textContent and drawNote: it has no markup setters at all", () => {
  for (const setter of ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "createContextualFragment"]) {
    assert.ok(!SCRIPT.includes(setter), setter);
  }
  assert.ok(!HTML.includes("http") && !HTML.includes("<style") && !HTML.includes(" style="));
});

// One job

test("a job shows its answer, then each step with its name, and a failed step says so", async () => {
  const page = hostile();
  await page.ready;
  assert.equal(page.nodes.main.dataset.view, "job");
  assert.equal(page.nodes.job.hidden, false);
  assert.equal(page.nodes.pick.hidden, true);
  assert.equal(page.nodes["steps-title"].textContent, "Steps (2)");
  const [, second] = page.nodes.steps.children;
  assert.equal(second.children[0].children[0].children[1].textContent, "Failed, 14:50");
  assert.equal(second.children[0].children[0].children[0].className, "what failed");
  // The list's row for it is marked as the one shown.
  assert.equal(page.nodes.list.children[0].className, "shown");
});

test("a job still going with nothing yet says it is still looking, and has Stop", async () => {
  const page = standIn((path) => (path.startsWith("/api/jobs/job")
    ? { body: { ...summary(ID, { status: "running", say: "" }), full: "", steps: [] } }
    : { body: LISTED([summary(ID, { status: "running", say: "" })]) }), `#${ID}`);
  await page.ready;
  assert.equal(page.nodes["job-found"].textContent, "Still in progress. No result yet.");
  assert.equal(page.nodes["job-actions"].hidden, false);
  assert.equal(page.nodes["steps-title"].textContent, "Steps");
});

test("what was asked isn't shown again under a title which is the same words", async () => {
  const answer = (job, about) => (path) => (path.startsWith("/api/jobs/job")
    ? { body: { ...summary(ID, { job, about }), full: "", steps: [] } } : { body: LISTED([summary(ID, { job, about })]) });
  const same = standIn(answer("Check the thing", ""), `#${ID}`);
  await same.ready;
  assert.equal(same.nodes["job-asked"].hidden, true);
  const other = standIn(answer("Check the thing, and say what's odd.", "the thing"), `#${ID}`);
  await other.ready;
  assert.equal(other.nodes["job-asked"].hidden, false);
});

test("a failed or limited job's colour is one the page itself defines", () => {
  assert.ok(/--ember: #[0-9a-f]{6};/.test(STYLE) && STYLE.includes("var(--ember)"));
});

test("a finished job has no Stop", async () => {
  const page = hostile();
  await page.ready;
  assert.equal(page.nodes["job-actions"].hidden, true);
});

test("a job the helper hasn't says so, and the list stays", async () => {
  const page = standIn((path) => (path.startsWith("/api/jobs/job") ? { status: 404, body: { success: false } }
    : { body: LISTED([summary(OTHER)]) }), `#${THIRD}`);
  await page.ready;
  assert.equal(page.nodes["job-notice"].textContent, "This job doesn't exist.");
  assert.equal(page.nodes.job.hidden, true);
  assert.deepEqual(rowsOf(page.nodes), [OTHER]);
});

test("Stop asks nothing first, sends the job's id as the page, and asks again straight away", async () => {
  const state = { stopped: false };
  const page = standIn((path, options) => {
    if (path === "/api/jobs/stop") {
      state.stopped = true;
      return { body: { success: true, message: "Stopped." } };
    }
    const status = state.stopped ? "stopped" : "running";
    if (path.startsWith("/api/jobs/job")) return { body: { ...summary(ID, { status }), full: "", steps: [] } };
    return { body: LISTED([summary(ID, { status })]) };
  }, `#${ID}`);
  await page.ready;
  await page.nodes.stop.fire("click");
  const sent = page.calls.find((call) => call.path === "/api/jobs/stop");
  assert.equal(sent.options.method, "POST");
  assert.equal(sent.options.headers["X-Nova"], "page");
  assert.deepEqual(JSON.parse(sent.options.body), { id: ID });
  assert.equal(page.nodes["job-meta"].children[0].textContent, "Stopped");
  assert.equal(page.nodes["job-actions"].hidden, true);
});

test("a stop which fails says why and lets it be pressed again", async () => {
  const page = standIn((path) => {
    if (path === "/api/jobs/stop") return { body: { success: false, message: "That one's just finished." } };
    if (path.startsWith("/api/jobs/job")) return { body: { ...summary(ID, { status: "running" }), full: "", steps: [] } };
    return { body: LISTED([summary(ID, { status: "running" })]) };
  }, `#${ID}`);
  await page.ready;
  await page.nodes.stop.fire("click");
  assert.equal(page.nodes["stop-said"].textContent, "That one's just finished.");
  assert.equal(page.nodes.stop.disabled, false);
});

// Asking again

test("while a job is running the page asks again every 3 seconds, and stops when none is", async () => {
  let status = "running";
  const page = standIn(() => ({ body: LISTED([summary(ID, { status })]) }));
  await page.ready;
  assert.deepEqual(page.live().map((timer) => timer.ms), [3000]);
  const before = page.calls.length;
  await page.live()[0].run();
  assert.equal(page.calls.length, before + 1);
  assert.deepEqual(page.live().map((timer) => timer.ms), [3000]);
  status = "done";
  await page.live()[0].run();
  assert.equal(page.live().length, 0);
});

test("a waiting job counts as going, and a list with none going asks nothing more", async () => {
  const waiting = standIn(() => ({ body: LISTED([summary(ID, { status: "queued" })]) }));
  await waiting.ready;
  assert.equal(waiting.live().length, 1);
  const done = standIn(() => ({ body: LISTED([summary(ID), summary(OTHER, { status: "failed" })]) }));
  await done.ready;
  assert.equal(done.live().length, 0);
});

test("a hidden page asks nothing, and asks at once when it is shown again", async () => {
  const page = standIn(() => ({ body: LISTED([summary(ID, { status: "running" })]) }));
  await page.ready;
  page.sandbox.document.visibilityState = "hidden";
  await Promise.all(page.documentListeners.visibilitychange.map((listener) => listener()));
  assert.equal(page.live().length, 0);
  const before = page.calls.length;
  page.sandbox.document.visibilityState = "visible";
  await Promise.all(page.documentListeners.visibilitychange.map((listener) => listener()));
  assert.equal(page.calls.length, before + 1);
  assert.equal(page.live().length, 1);
});

test("a refresh leaves what is open open and the rows where they are", async () => {
  const page = standIn((path) => {
    if (path.startsWith("/api/jobs/job")) {
      return { body: { ...summary(ID, { status: "running" }), full: "Looking.",
        steps: [{ at: AT, what: "One", source: "x", ok: true, output: "out" }] } };
    }
    return { body: LISTED([summary(ID, { status: "running" }), summary(OTHER)]) };
  }, `#${ID}`);
  await page.ready;
  const row = page.nodes.list.children[0];
  const step = page.nodes.steps.children[0];
  const details = step.children[0];
  details.open = true;
  await details.fire("toggle");
  const output = details.children[1];
  await page.live()[0].run();
  assert.equal(page.nodes.list.children[0], row);
  assert.equal(page.nodes.steps.children[0], step);
  assert.equal(details.open, true);
  assert.equal(details.children[1], output);
  // The answer wasn't drawn again either: nothing in it had changed.
  assert.equal(page.parsed.length, 1);
});

test("a job which gets a new step shows it after the others", async () => {
  let steps = [{ at: AT, what: "One", source: "x", ok: true, output: "a" }];
  const page = standIn((path) => (path.startsWith("/api/jobs/job")
    ? { body: { ...summary(ID, { status: "running" }), full: "", steps } }
    : { body: LISTED([summary(ID, { status: "running" })]) }), `#${ID}`);
  await page.ready;
  const first = page.nodes.steps.children[0];
  steps = [...steps, { at: AT + 5, what: "Two", source: "x", ok: true, output: "b" }];
  await page.live()[0].run();
  assert.equal(page.nodes.steps.children.length, 2);
  assert.equal(page.nodes.steps.children[0], first);
  assert.equal(page.nodes["steps-title"].textContent, "Steps (2)");
});

test("the page asks only for its own routes, with no key or address of its own", () => {
  assert.ok(/"\/api\/jobs"/.test(SCRIPT) && /"\/api\/jobs\/job"/.test(SCRIPT) && /"\/api\/jobs\/stop"/.test(SCRIPT));
  assert.ok(!/helper-host|HELPER_KEY|Authorization|8780/.test(SCRIPT + HTML + STYLE));
});

test("the page's top is the plans page's, and its ring is never taken off anything", () => {
  assert.ok(HTML.includes('<a href="/">Nova</a>'));
  assert.ok(HTML.indexOf('<script src="note.js" defer>') < HTML.indexOf('<script src="jobs.js" defer>'));
  assert.ok(/(^|\n):focus-visible \{\s*outline: 2px solid var\(--starlight\);/.test(STYLE));
  assert.equal(/outline:\s*(none|0)\b/.test(STYLE), false);
  assert.ok(/\.list a:focus-visible \{[^}]*outline-offset: -2px;/.test(STYLE));
  assert.ok(/\.actions \.button \{[^}]*min-height: 44px;/.test(STYLE));
});

// Fix round 1: asking, and what is shown while an ask is out

// A job's own answer and the list round it, as the helper gives them, with each ask kept by its path.
function helperAs(state) {
  return (path, options) => {
    state.asked.push(path);
    if (path === "/api/jobs/stop") return state.stop ? state.stop(options) : { body: { success: true, message: "Stopped." } };
    if (path.startsWith("/api/jobs/job")) {
      const id = new URLSearchParams(path.split("?")[1]).get("id");
      const found = state.jobs[id];
      if (!found) return { status: 404, body: { success: false } };
      return { body: { ...found, full: state.full ?? "Looking.", steps: state.steps?.[id] ?? [] } };
    }
    return { body: LISTED(Object.values(state.jobs), state.listing || {}) };
  };
}

const stateOf = (jobs, more = {}) => ({ asked: [], jobs: Object.fromEntries(jobs.map((job) => [job.id, job])), ...more });
const hashTo = async (page, id) => {
  page.location.hash = id ? `#${id}` : "";
  return page.page.show();
};

test("opening and closing jobs leaves one timer, and none while the page is hidden", async () => {
  const state = stateOf([summary(ID, { status: "running" }), summary(OTHER, { status: "running" })]);
  const page = standIn(helperAs(state));
  await page.ready;
  for (const id of [ID, "", OTHER, "", ID, OTHER, ""]) {
    await hashTo(page, id);
    assert.equal(page.polls().length, 1, `after going to ${id || "the list"}`);
  }
  // A timer which fires and asks again is replaced by one, not added to.
  await page.polls()[0].run();
  assert.equal(page.polls().length, 1);
  page.sandbox.document.visibilityState = "hidden";
  await Promise.all(page.documentListeners.visibilitychange.map((listener) => listener()));
  assert.equal(page.live().length, 0);
  // Going somewhere while hidden asks (the address changed) but sets no timer for it.
  await hashTo(page, ID);
  assert.equal(page.polls().length, 0);
});

test("a timer which comes due as a view changes does not add a second", async () => {
  const state = stateOf([summary(ID, { status: "running" })]);
  const page = standIn(helperAs(state));
  await page.ready;
  const due = page.polls()[0];
  page.location.hash = `#${ID}`;
  const shown = page.page.show();
  // The one which was due runs as well: its ask replaces the other, and only one timer is left.
  const late = due.run();
  await Promise.all([shown, late]);
  assert.equal(page.polls().length, 1);
});

const RUNNING = (more = {}) => ({ at: AT, what: "Read the log", source: "files", ok: true, output: "", cut: false, ...more });

test("a step first seen running is brought up to date where it is, open or closed, and is never moved", async () => {
  const state = stateOf([summary(ID, { status: "running" })], { steps: { [ID]: [RUNNING()] } });
  const page = standIn(helperAs(state), `#${ID}`);
  await page.ready;
  const item = page.nodes.steps.children[0];
  const details = item.children[0];
  const [what, came] = details.children[0].children;
  assert.equal(came.textContent, "Running, 14:50");
  // Opened while it is still going, an empty step says so.
  details.open = true;
  await details.fire("toggle");
  assert.equal(details.children[1].textContent, "Still running.");
  const box = details.children[1];
  // The helper fills it in at the same place: a new name and time, and its output.
  state.steps[ID] = [RUNNING({ what: "Read the log on the box", at: AT + 90, output: "line one" })];
  await page.polls()[0].run();
  assert.equal(page.nodes.steps.children[0], item);
  assert.equal(details.open, true);
  assert.equal(details.children[1], box);
  assert.equal(box.textContent, "line one");
  assert.equal(what.textContent, "Read the log on the box");
  assert.equal(came.textContent, "14:51");
  // And one which failed says so, in the same place.
  state.steps[ID] = [RUNNING({ what: "Read the log on the box", at: AT + 100, ok: false, output: "no route" })];
  await page.polls()[0].run();
  assert.equal(came.textContent, "Failed, 14:51");
  assert.equal(what.className, "what failed");
  assert.equal(box.textContent, "no route");
  assert.equal(page.nodes.steps.children.length, 1);
});

test("a step not yet opened is drawn with what is newest when it is opened", async () => {
  const state = stateOf([summary(ID, { status: "running" })], { steps: { [ID]: [RUNNING()] } });
  const page = standIn(helperAs(state), `#${ID}`);
  await page.ready;
  state.steps[ID] = [RUNNING({ output: "the later output" })];
  await page.polls()[0].run();
  const details = page.nodes.steps.children[0].children[0];
  details.open = true;
  await details.fire("toggle");
  assert.equal(details.children[1].textContent, "the later output");
});

test("an empty step in a job which has ended says it sent nothing back, not that it is running", async () => {
  const state = stateOf([summary(ID, { status: "done" })], { steps: { [ID]: [RUNNING()] } });
  const page = standIn(helperAs(state), `#${ID}`);
  await page.ready;
  const details = page.nodes.steps.children[0].children[0];
  assert.equal(details.children[0].children[1].textContent, "14:50");
  details.open = true;
  await details.fire("toggle");
  assert.equal(details.children[1].textContent, "No output.");
});

test("a tap shows the job from its row at once, whatever ask is out, and asks for it without waiting", async () => {
  const state = stateOf([summary(ID, { status: "running", about: "the first" }), summary(OTHER, { about: "the second" })]);
  const answer = helperAs(state);
  let hold = false;
  const page = standIn((path, options) => {
    if (hold && !path.startsWith("/api/jobs/job")) {
      hold = false;
      return new Promise(() => {});
    }
    return answer(path, options);
  });
  await page.ready;
  // An ask is out and will not come.
  hold = true;
  const stuck = page.page.refresh();
  const before = page.calls.length;
  page.location.hash = `#${OTHER}`;
  const asking = page.page.show();
  // Shown now, before anything came back: the title from its row, and Opening.
  assert.equal(page.nodes["job-title"].textContent, "the second");
  assert.equal(page.nodes["job-found"].textContent, "Loading...");
  assert.equal(page.nodes.job.hidden, false);
  assert.equal(page.nodes.main.dataset.view, "job");
  assert.equal(page.nodes["job-actions"].hidden, true);
  assert.ok(page.calls.length > before, "its ask went out at once");
  // The ask which was out was ended, as nobody waits for it.
  assert.equal(page.calls[before - 1].options.signal.aborted, true);
  await asking;
  await stuck;
  assert.equal(page.nodes["job-found"].textContent, "<p>Looking.</p>");
});

test("an answer for a view which has gone changes nothing the reader is looking at", async () => {
  const state = stateOf([summary(ID, { about: "the first" }), summary(OTHER, { about: "the second" })]);
  const answer = helperAs(state);
  const late = [];
  const page = standIn((path, options) => {
    if (path === `/api/jobs/job?id=${ID}` && state.hold) {
      return new Promise((resolve) => late.push(() => resolve(answer(path, options))));
    }
    return answer(path, options);
  });
  await page.ready;
  state.hold = true;
  const first = hashTo(page, ID);
  // Gone to the other job before the first one's answer came.
  state.hold = false;
  await hashTo(page, OTHER);
  await first;
  assert.equal(page.nodes["job-title"].textContent, "the second");
  for (const release of late) release();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(page.nodes["job-title"].textContent, "the second");
  assert.equal(page.nodes["steps-title"].textContent, "Steps");
});

test("an ask is given 8 seconds, and then the page says what it can", async () => {
  const state = stateOf([summary(ID, { status: "running" })]);
  const answer = helperAs(state);
  let stuck = false;
  const page = standIn((path, options) => (stuck ? new Promise(() => {}) : answer(path, options)));
  await page.ready;
  const rows = page.nodes.list.children.slice();
  stuck = true;
  const asking = page.polls()[0].run();
  const limit = page.live().find((timer) => timer.ms === 8000);
  assert.ok(limit, "an ask has a time limit");
  limit.run();
  await asking;
  assert.equal(page.nodes.notice.hidden, false);
  assert.match(page.nodes.notice.textContent, /Can't reach the helper/);
  assert.deepEqual(page.nodes.list.children, rows);
  // And it goes on asking, as a job is still going.
  assert.equal(page.polls().length, 1);
});

test("Stop is for the job shown: not while another is being opened, and its words never land under another", async () => {
  const state = stateOf([summary(ID, { status: "running" }), summary(OTHER, { status: "running" })]);
  const release = [];
  state.stop = () => new Promise((resolve) => release.push(() => resolve({ body: { success: false, message: "That one's just finished." } })));
  const page = standIn(helperAs(state), `#${ID}`);
  await page.ready;
  const stopping = page.nodes.stop.fire("click");
  // Gone to the other job while the stop is on its way.
  await hashTo(page, OTHER);
  assert.equal(page.nodes["stop-said"].textContent, "");
  release[0]();
  await stopping;
  assert.equal(page.nodes["stop-said"].textContent, "");
  assert.equal(page.nodes["job-title"].textContent, "the thing");
  // While a job is being opened there is no Stop, and pressing it would stop nothing.
  const sentBefore = page.calls.filter((call) => call.path === "/api/jobs/stop").length;
  page.location.hash = `#${ID}`;
  const opening = page.page.show();
  assert.equal(page.nodes["job-actions"].hidden, true);
  await page.page.stop();
  assert.equal(page.calls.filter((call) => call.path === "/api/jobs/stop").length, sentBefore);
  await opening;
});

test("Stop says Stopping... while it is on its way and until the job has ended, and a refresh doesn't turn it on again", async () => {
  const state = stateOf([summary(ID, { status: "running" })]);
  let stopped = false;
  const page = standIn(helperAs(state), `#${ID}`);
  state.stop = () => {
    stopped = true;
    return { body: { success: true, message: "Stopped." } };
  };
  await page.ready;
  assert.equal(page.nodes.stop.textContent, "Stop");
  await page.nodes.stop.fire("click");
  assert.ok(stopped);
  // The helper hasn't ended it yet: the button waits.
  assert.equal(page.nodes.stop.textContent, "Stopping...");
  assert.equal(page.nodes.stop.disabled, true);
  await page.polls()[0].run();
  assert.equal(page.nodes.stop.textContent, "Stopping...");
  assert.equal(page.nodes.stop.disabled, true);
  // Pressed again meanwhile it sends nothing more.
  const sent = page.calls.filter((call) => call.path === "/api/jobs/stop").length;
  await page.page.stop();
  assert.equal(page.calls.filter((call) => call.path === "/api/jobs/stop").length, sent);
  state.jobs[ID] = summary(ID, { status: "stopped" });
  await page.polls()[0].run();
  assert.equal(page.nodes["job-actions"].hidden, true);
  assert.equal(page.nodes["job-meta"].children[0].textContent, "Stopped");
});

test("a stop which fails or isn't heard from lets Stop be pressed again, with its words under that job", async () => {
  const state = stateOf([summary(ID, { status: "running" })]);
  state.stop = () => new Promise(() => {});
  const page = standIn(helperAs(state), `#${ID}`);
  await page.ready;
  const stopping = page.nodes.stop.fire("click");
  await Promise.resolve();
  assert.equal(page.nodes.stop.textContent, "Stopping...");
  page.live().find((timer) => timer.ms === 8000).run();
  await stopping;
  assert.match(page.nodes["stop-said"].textContent, /may not have stopped/);
  assert.equal(page.nodes.stop.disabled, false);
  assert.equal(page.nodes.stop.textContent, "Stop");
});

test("what's shown may be out of date is said above the job, and says a wrong key looks the same", async () => {
  const state = stateOf([summary(ID, { status: "running" })]);
  const answer = helperAs(state);
  let down = false;
  const page = standIn((path, options) => (down ? { status: 500, body: {} } : answer(path, options)), `#${ID}`);
  await page.ready;
  down = true;
  await page.polls()[0].run();
  assert.equal(page.nodes["job-notice"].hidden, false);
  assert.match(page.nodes["job-notice"].textContent, /Can't reach the helper, or its key is wrong/);
  // Above the job, not under its steps, so a phone shows it first.
  assert.ok(HTML.indexOf('id="job-notice"') < HTML.indexOf('id="job"'));
  assert.ok(HTML.indexOf('id="job-notice"') < HTML.indexOf('id="steps"'));
  down = false;
  await page.polls()[0].run();
  assert.equal(page.nodes["job-notice"].hidden, true);
  // And the page's whole-page words say it too.
  const gone = standIn(() => ({ status: 500, body: {} }));
  await gone.ready;
  assert.match(gone.nodes.message.textContent, /its key is wrong/);
});

test("a job named in the address is shown when there are none in the week", async () => {
  const state = stateOf([]);
  const page = standIn((path) => {
    if (path.startsWith("/api/jobs/job")) return { body: { ...summary(ID, { status: "done" }), full: "Old news.", steps: [] } };
    return { body: LISTED([]) };
  }, `#${ID}`);
  await page.ready;
  assert.equal(page.nodes.layout.hidden, false);
  assert.equal(page.nodes["job-title"].textContent, "the thing");
  assert.equal(page.nodes.notice.textContent, "No other jobs in the last week.");
  assert.equal(page.nodes.message.hidden, true);
  assert.ok(state);
});

test("once the login has ended the page sets no timer, and asks once more only when shown again", async () => {
  const state = stateOf([summary(ID, { status: "running" })]);
  const answer = helperAs(state);
  let ended = false;
  const page = standIn((path, options) => (ended ? { status: 401, body: {} } : answer(path, options)));
  await page.ready;
  ended = true;
  await page.polls()[0].run();
  assert.match(page.nodes.message.textContent, /^Log in, then/);
  assert.equal(page.live().length, 0);
  const calls = page.calls.length;
  page.sandbox.document.visibilityState = "hidden";
  await Promise.all(page.documentListeners.visibilitychange.map((listener) => listener()));
  page.sandbox.document.visibilityState = "visible";
  await Promise.all(page.documentListeners.visibilitychange.map((listener) => listener()));
  // Shown again, it looks once (the login may have been given again), and with it still ended sets no timer.
  assert.equal(page.calls.length, calls + 1);
  assert.equal(page.live().length, 0);
});

// What was spent is the helper's own figure, asked for when it is needed

const spentAsks = (page) => page.calls.filter((call) => call.path.startsWith("/api/jobs?spent=1")).length;

test("what was spent today and this month is the helper's figure, asked for when the page opens and then 30 seconds apart", async () => {
  const state = stateOf([summary(ID, { status: "running" })], { listing: { spent_today: 0.19, spent_month: 1.03 } });
  const page = standIn(helperAs(state));
  await page.ready;
  assert.equal(spentAsks(page), 1);
  assert.equal(page.nodes.spent.textContent, "Spent today 19p · this month £1.03");
  assert.equal(page.nodes.spent.hidden, false);
  // The 3-second asks don't carry it.
  for (let ask = 0; ask < 5; ask += 1) {
    clock.now += 3000;
    await page.polls()[0].run();
  }
  assert.equal(spentAsks(page), 1);
  assert.ok(page.calls.some((call) => call.path === "/api/jobs"));
  // Thirty seconds on, and again.
  clock.now += 30000;
  state.listing = { spent_today: 0.25, spent_month: 1.09 };
  await page.polls()[0].run();
  assert.equal(spentAsks(page), 2);
  assert.equal(page.nodes.spent.textContent, "Spent today 25p · this month £1.09");
});

test("a job which has ended has what it cost asked for straight away", async () => {
  const state = stateOf([summary(ID, { status: "running" })], { listing: { spent_today: 0.19, spent_month: 1.03 } });
  const page = standIn(helperAs(state));
  await page.ready;
  assert.equal(spentAsks(page), 1);
  state.jobs[ID] = summary(ID, { status: "done" });
  state.listing = { spent_today: 0.4, spent_month: 1.24 };
  clock.now += 3000;
  await page.polls()[0].run();
  assert.equal(spentAsks(page), 2);
  assert.equal(page.nodes.spent.textContent, "Spent today 40p · this month £1.24");
  assert.equal(page.live().length, 0);
});

test("with no figure from the helper the line isn't drawn, and it is back when there is one", async () => {
  const state = stateOf([summary(ID, { status: "running" })], { listing: { spent_today: null, spent_month: null } });
  const page = standIn(helperAs(state));
  await page.ready;
  assert.equal(page.nodes.spent.hidden, true);
  state.listing = { spent_today: 0.19, spent_month: 1.03 };
  clock.now += 30000;
  await page.polls()[0].run();
  assert.equal(page.nodes.spent.hidden, false);
  assert.equal(page.nodes.spent.textContent, "Spent today 19p · this month £1.03");
});

test("the page works nothing out about days or sums itself", () => {
  assert.equal(/spent_week|getTime\(\) *>=|setHours/.test(SCRIPT), false);
});

// Text which was cut says so

test("an answer cut at 20,000 characters says so, and one which was whole doesn't", async () => {
  const cut = standIn((path) => (path.startsWith("/api/jobs/job")
    ? { body: { ...summary(ID), full: "word ".repeat(4000), full_cut: true, steps: [] } } : { body: LISTED([summary(ID)]) }), `#${ID}`);
  await cut.ready;
  const last = cut.nodes["job-found"].children.at(-1);
  assert.match(last.textContent, /first 20,000 characters/);
  const whole = standIn((path) => (path.startsWith("/api/jobs/job")
    ? { body: { ...summary(ID), full: "Fine.", full_cut: false, steps: [] } } : { body: LISTED([summary(ID)]) }), `#${ID}`);
  await whole.ready;
  assert.equal(/characters/.test(whole.nodes["job-found"].textContent), false);
});

test("a step's output cut at 20,000 characters says so inside the step", async () => {
  const page = standIn((path) => (path.startsWith("/api/jobs/job")
    ? { body: { ...summary(ID), full: "x", steps: [RUNNING({ output: "z".repeat(20000), cut: true }), RUNNING({ output: "short" })] } }
    : { body: LISTED([summary(ID)]) }), `#${ID}`);
  await page.ready;
  const [first, second] = page.nodes.steps.children.map((item) => item.children[0]);
  first.open = true;
  await first.fire("toggle");
  assert.match(first.children.at(-1).textContent, /first 20,000 characters/);
  second.open = true;
  await second.fire("toggle");
  assert.equal(second.children.length, 2);
});

test("steps left out say how many there were", async () => {
  const steps = (count) => Array.from({ length: count }, (_, number) => RUNNING({ what: `Step ${number}`, output: "x" }));
  const known = standIn((path) => (path.startsWith("/api/jobs/job")
    ? { body: { ...summary(ID), full: "x", steps: steps(200), steps_total: 340 } } : { body: LISTED([summary(ID)]) }), `#${ID}`);
  await known.ready;
  assert.equal(known.nodes["steps-title"].textContent, "Steps (200 of 340)");
  const whole = standIn((path) => (path.startsWith("/api/jobs/job")
    ? { body: { ...summary(ID), full: "x", steps: steps(3), steps_total: 3 } } : { body: LISTED([summary(ID)]) }), `#${ID}`);
  await whole.ready;
  assert.equal(whole.nodes["steps-title"].textContent, "Steps (3)");
});

// The stylesheets

test("every colour and size the Jobs page's stylesheet asks for is defined, here or in note.css's own", () => {
  const defined = new Set([...STYLE.matchAll(/(--[\w-]+)\s*:/g)].map((one) => one[1]));
  const used = new Set([...(STYLE + NOTE_STYLE).matchAll(/var\((--[\w-]+)/g)].map((one) => one[1]));
  const missing = [...used].filter((name) => !defined.has(name));
  assert.deepEqual(missing, []);
});

test("what drawNote draws is note.css's, loaded by both pages, and not copied into either", () => {
  const plans = readFileSync(new URL("../../voice_assistant/web/plans.css", import.meta.url), "utf8");
  const plansPage = readFileSync(new URL("../../voice_assistant/web/plans.html", import.meta.url), "utf8");
  for (const rule of [".body li.task input:checked::after", ".body blockquote", ".body h2"]) {
    assert.ok(NOTE_STYLE.includes(rule), rule);
    assert.equal(STYLE.includes(rule), false, `jobs.css has ${rule}`);
    assert.equal(plans.includes(rule), false, `plans.css has ${rule}`);
  }
  assert.ok(HTML.includes('<link rel="stylesheet" href="note.css">') && plansPage.includes('<link rel="stylesheet" href="note.css">'));
  assert.equal(/plans|plan's|a plan/i.test(STYLE), false, "jobs.css speaks of plans");
});

test("the Jobs page loads the one function which says money, before its own script", () => {
  assert.ok(HTML.indexOf('<script src="pounds.js" defer>') < HTML.indexOf('<script src="jobs.js" defer>'));
  assert.equal(/function money/.test(SCRIPT), false);
});

// A look on websites, with a picture of the page its answer came from

const ADDRESS = "https://www.example.test/pitches?day=today&page=2";
const ON_WEBSITES = (more = {}) => summary(ID, { pictures: ["answer.png"], ...more });
const webStep = (what) => RUNNING({ what, source: "web", output: "Page 1 of 2" });
const picturesOf = (page) => page.nodes["page-pictures"].children;

test("the picture of a look is under its answer", async () => {
  const state = stateOf([ON_WEBSITES(), summary(OTHER)], { steps: { [ID]: [webStep("Opened example.test"), webStep('Clicked "Sometown"')] } });
  const page = standIn(helperAs(state), `#${ID}`);
  await page.ready;
  assert.equal(sees(page, "page-part"), true);
  assert.match(HTML, /id="job-found"><\/div>\s*(<!--[^>]*-->\s*)?<section id="page-part"[^>]*>\s*<h3 class="part" id="page-title">The page<\/h3>\s*<ul class="pictures" id="page-pictures">/);
  assert.ok(HTML.indexOf('id="page-pictures"') < HTML.indexOf('id="steps-title"'));
  assert.equal(picturesOf(page).length, 1);
  const [link] = picturesOf(page)[0].children;
  assert.deepEqual([link.tag, link.href, link.target, link.rel], ["a", `/api/jobs/${ID}/pictures/answer.png`, "_blank", "noopener"]);
  // Named by the heading over it, and so by nothing under it.
  assert.deepEqual(link.children.map((one) => [one.tag, one.src, one.alt]), [["img", `/api/jobs/${ID}/pictures/answer.png`, "The page"]]);
  // The steps are the helper's own words.
  assert.deepEqual(page.nodes.steps.children.map((item) => item.children[0].children[0].children[0].textContent),
    ["Opened example.test", 'Clicked "Sometown"']);
  // Another job, tapped, has none of it from the first moment on.
  const shown = hashTo(page, OTHER);
  assert.equal(sees(page, "page-part"), false);
  assert.equal(picturesOf(page).length, 0);
  await shown;
  assert.equal(sees(page, "page-part"), false);
});

test("a look opened after another whose picture has the same name shows its own", async () => {
  const page = standIn(helperAs(stateOf([ON_WEBSITES(), summary(OTHER, { pictures: ["answer.png"] })])), `#${ID}`);
  await page.ready;
  for (const id of [ID, OTHER, ID]) {
    await hashTo(page, id);
    assert.equal(sees(page, "page-part"), true);
    assert.deepEqual(picturesOf(page).map((item) => [item.children[0].href, item.children[0].children[0].src]),
      [[`/api/jobs/${id}/pictures/answer.png`, `/api/jobs/${id}/pictures/answer.png`]]);
  }
});

test("a picture of a look which can't be had says so", async () => {
  const page = standIn(helperAs(stateOf([ON_WEBSITES()])), `#${ID}`);
  await page.ready;
  await picturesOf(page)[0].children[0].children[0].fire("error");
  assert.equal(sees(page, "page-part"), true);
  assert.equal(picturesOf(page)[0].textContent, "This picture can't be shown.");
});

test("a look which gets its picture while it's open shows it, and no refresh fetches it again", async () => {
  const state = stateOf([ON_WEBSITES({ status: "running", pictures: [] }), summary(OTHER, { status: "running" })]);
  const page = standIn(helperAs(state), `#${ID}`);
  await page.ready;
  assert.equal(sees(page, "page-part"), false);
  state.jobs[ID] = ON_WEBSITES();
  await page.polls()[0].run();
  assert.equal(sees(page, "page-part"), true);
  const [drawn] = picturesOf(page);
  await page.polls()[0].run();
  assert.ok(picturesOf(page).length === 1 && picturesOf(page)[0] === drawn);
});

test("a look without one has no heading for it", async () => {
  // None was taken, it's no look on websites, or the helper is an older one. A change's are its card's.
  for (const job of [ON_WEBSITES({ pictures: [] }), summary(ID), summary(ID, { pictures: "answer.png" }), waits(CARD), isLive(ID)]) {
    const page = standIn(helperAs(stateOf([job])), `#${ID}`);
    await page.ready;
    assert.equal(sees(page, "page-part"), false);
    assert.equal(picturesOf(page).length, 0);
  }
});

test("an address in an answer is text", async () => {
  const state = stateOf([ON_WEBSITES({ say: ADDRESS })], { full: `Two are free at 8.\n\nLooked at example.test at 18:05.\n${ADDRESS}\n<${ADDRESS}>`,
    steps: { [ID]: [webStep(`Opened ${ADDRESS}`)] } });
  const page = standIn(helperAs(state), `#${ID}`);
  await page.ready;
  const [html] = page.parsed;
  assert.ok(html.includes(ADDRESS.replace("&", "&amp;")) && !html.includes("<a") && !html.includes("href"), html);
  // The one link of the job's is its picture, which comes from Nova.
  const links = ["job-found", "page-pictures", "steps"].flatMap((name) => page.nodes[name].all()).filter((node) => node.tag === "a" || node.href);
  assert.deepEqual(links.map((link) => link.href), [`/api/jobs/${ID}/pictures/answer.png`]);
});

test("the picture of a page is as wide as its column and no wider, and has its room before it comes", () => {
  const rule = (name) => (new RegExp(`(?:^|\\n)${name.replace(/[.#]/g, "\\$&")} \\{([^}]*)\\}`).exec(STYLE) || [])[1] || "";
  assert.match(rule(".pictures img"), /\n  width: 100%;/);
  assert.match(rule("#page-pictures"), /grid-template-columns: minmax\(0, 1fr\);/);
  assert.match(rule("#page-pictures img"), /aspect-ratio: 64 \/ 45;/);
});

// Fix round 2

const twoGoing = (more = {}) => stateOf([summary(ID, { status: "running" }), summary(OTHER, { status: "running" })], more);

test("what a job costs is asked for when any job ends, not only the last one going", async () => {
  const state = twoGoing({ listing: { spent_today: 0.19, spent_month: 1.03 } });
  const page = standIn(helperAs(state));
  await page.ready;
  assert.equal(spentAsks(page), 1);
  state.jobs[ID] = summary(ID, { status: "done" });
  state.listing = { spent_today: 0.4, spent_month: 1.24 };
  clock.now += 3000;
  await page.polls()[0].run();
  assert.equal(spentAsks(page), 2);
  assert.equal(page.nodes.spent.textContent, "Spent today 40p · this month £1.24");
  // The other one is still going, so the page still asks.
  assert.equal(page.polls().length, 1);
});

test("an ask which didn't get through doesn't use up the 30 seconds: the next which does asks for the figure", async () => {
  for (const down of [{ status: 500, body: {} }, { body: LISTED([summary(ID, { status: "running" })], { reachable: false, spent_today: null, spent_month: null }) }]) {
    const state = stateOf([summary(ID, { status: "running" })], { listing: { spent_today: 0.19, spent_month: 1.03 } });
    const answer = helperAs(state);
    let away = false;
    const page = standIn((path, options) => (away ? down : answer(path, options)));
    await page.ready;
    assert.equal(spentAsks(page), 1);
    clock.now += 30000;
    away = true;
    await page.polls()[0].run();
    away = false;
    state.listing = { spent_today: 0.25, spent_month: 1.09 };
    clock.now += 3000;
    const before = spentAsks(page);
    await page.polls()[0].run();
    assert.equal(spentAsks(page), before + 1);
    assert.equal(page.nodes.spent.textContent, "Spent today 25p · this month £1.09");
  }
});

test("once the login has ended, asking starts again when an answer comes through, or the page is shown again", async () => {
  const state = stateOf([summary(ID, { status: "running" }), summary(OTHER, { status: "running" })]);
  const answer = helperAs(state);
  let ended = false;
  const page = standIn((path, options) => (ended ? { status: 401, body: {} } : answer(path, options)));
  await page.ready;
  ended = true;
  await page.polls()[0].run();
  assert.equal(page.live().length, 0);
  // He logs in elsewhere and goes to a job: it is answered, so the page goes on asking.
  ended = false;
  await hashTo(page, ID);
  assert.equal(page.polls().length, 1);
  // Ended again, then the page is hidden and shown after he has logged in again.
  ended = true;
  await page.polls()[0].run();
  assert.equal(page.live().length, 0);
  page.sandbox.document.visibilityState = "hidden";
  await Promise.all(page.documentListeners.visibilitychange.map((listener) => listener()));
  ended = false;
  const calls = page.calls.length;
  page.sandbox.document.visibilityState = "visible";
  await Promise.all(page.documentListeners.visibilitychange.map((listener) => listener()));
  assert.ok(page.calls.length > calls);
  assert.equal(page.polls().length, 1);
});

test("an ask which has been ended by a newer one changes nothing while the newer one is still out", async () => {
  const state = stateOf([summary(ID, { status: "running" })]);
  const answer = helperAs(state);
  let hold = false;
  const page = standIn((path, options) => (hold ? new Promise(() => {}) : answer(path, options)));
  await page.ready;
  hold = true;
  const old = page.polls()[0].run();
  // A newer view, which is out and not answered.
  hashTo(page, ID);
  await old;
  assert.equal(page.nodes.notice.hidden, true);
  assert.equal(page.nodes["job-notice"].hidden, true);
  assert.equal(page.polls().length, 0);
});

const stepTimes = (page) => page.nodes.steps.children.map((item) => item.children[0].children[0].children[1].textContent);

test("only the last step of a job still going says it is running: an empty one before it says it sent nothing", async () => {
  const state = stateOf([summary(ID, { status: "running" })], { steps: { [ID]: [RUNNING({ what: "One" }), RUNNING({ what: "Two", at: AT + 5 })] } });
  const page = standIn(helperAs(state), `#${ID}`);
  await page.ready;
  assert.deepEqual(stepTimes(page), ["14:50", "Running, 14:50"]);
  const first = page.nodes.steps.children[0].children[0];
  first.open = true;
  await first.fire("toggle");
  assert.equal(first.children[1].textContent, "No output.");
  const last = page.nodes.steps.children[1].children[0];
  last.open = true;
  await last.fire("toggle");
  assert.equal(last.children[1].textContent, "Still running.");
  // A third arrives: the second is no longer the last, so it stops saying so.
  state.steps[ID] = [...state.steps[ID], RUNNING({ what: "Three", at: AT + 9 })];
  await page.polls()[0].run();
  assert.deepEqual(stepTimes(page), ["14:50", "14:50", "Running, 14:50"]);
  assert.equal(last.children[1].textContent, "No output.");
});

test("if the steps listed get fewer, the extra ones drawn go", async () => {
  const state = stateOf([summary(ID, { status: "running" })], { steps: { [ID]: [RUNNING({ what: "One", output: "a" }), RUNNING({ what: "Two", output: "b" }), RUNNING({ what: "Three" })] } });
  const page = standIn(helperAs(state), `#${ID}`);
  await page.ready;
  assert.equal(page.nodes.steps.children.length, 3);
  state.steps[ID] = state.steps[ID].slice(0, 2);
  await page.polls()[0].run();
  assert.equal(page.nodes.steps.children.length, 2);
  assert.equal(page.nodes["steps-title"].textContent, "Steps (2)");
  // And one which comes back is drawn fresh, not under the old one's state.
  state.steps[ID] = [...state.steps[ID], RUNNING({ what: "Three again" })];
  await page.polls()[0].run();
  assert.equal(page.nodes.steps.children.length, 3);
});

test("if the extra ask after the last job ends fails, the page tries again until one gets through", async () => {
  const state = stateOf([summary(ID, { status: "running" })], { listing: { spent_today: 0.19, spent_month: 1.03 } });
  const answer = helperAs(state);
  let calls = 0;
  let failAfter = Infinity;
  const page = standIn((path, options) => {
    calls += 1;
    return calls > failAfter ? { status: 500, body: {} } : answer(path, options);
  });
  await page.ready;
  state.jobs[ID] = summary(ID, { status: "done" });
  state.listing = { spent_today: 0.4, spent_month: 1.24 };
  // The ask which sees it end gets through; the extra ask for what it cost does not.
  failAfter = calls + 1;
  clock.now += 3000;
  await page.polls()[0].run();
  assert.match(page.nodes.notice.textContent, /Can't reach the helper/);
  // The page goes on asking, though nothing is going, until one gets through.
  assert.equal(page.polls().length, 1);
  failAfter = Infinity;
  clock.now += 3000;
  await page.polls()[0].run();
  assert.equal(page.nodes.notice.hidden, true);
  assert.equal(page.nodes.spent.textContent, "Spent today 40p · this month £1.24");
  assert.equal(page.live().length, 0);
});

// A change: what it needs, and what he does about it

const change = (id, more = {}) => summary(id, { status: "running", say: "", finished_at: null, cost_pounds: 0.5,
  change: true, stage: "building", needs: null, acts: true, stopping: false, can_put_back: false, plan: "", diff: "", ...more });
// One which is live, and one which went wrong.
const isLive = (id, more = {}) => change(id, { status: "done", stage: "", can_put_back: true, ...more });
const wentWrong = (more = {}) => change(ID, { status: "failed", stage: "", say: "Nothing went live, and the work so far is kept.", ...more });
const waits = (needs, more = {}) => change(ID, { status: "waiting", needs, ...more });
const QUESTION = { kind: "question", n: 3, text: "Which of the two?", options: ["This one", "That one"] };
const CARD = { kind: "card", n: 4, project: "Clock", was: "Dark at six.", now: "Dark at ten.", tests: "All passed.",
  also: [], also_more: 0, flags: [], link: "https://door.example.test/p/1", pictures: [] };
const LIMIT = { kind: "limit", n: 5, until: null };

// What the page posts about a change, in the order it did.
const said = (page) => page.calls.filter((call) => call.options.method === "POST")
  .map((call) => [call.path, JSON.parse(call.options.body)]);

// A helper whose job is state.jobs[ID], where what is posted does what state.on has for it, or is answered with a word.
function changer(state) {
  const look = helperAs(state);
  return (path, options = {}) => {
    if (options.method !== "POST" || path === "/api/jobs/stop") return look(path, options);
    const on = (state.on || {})[path.split("/").pop()];
    const body = JSON.parse(options.body);
    const came = typeof on === "function" ? on(body) : on;
    // The helper says so of the job as well.
    if (came === "nothing_live") state.jobs[body.id] = { ...state.jobs[body.id], can_put_back: false };
    return came && came.then ? came : typeof came === "object" && came !== null ? came
      : { body: { success: came === "done", came: came || "no_such_job" } };
  };
}

async function opened(job, more = {}) {
  const state = stateOf([job, summary(OTHER)], { full: "", ...more });
  const page = standIn(changer(state), `#${job.id}`);
  await page.ready;
  // He has had a moment to see it.
  clock.now += 1000;
  return Object.assign(page, { state });
}

// Whether he can see a node: it and everything it is in, by jobs.html, is shown.
function shownIds(nodes) {
  const shown = new Set();
  const above = [];
  for (const [tag, closing, name, rest] of HTML.replace(/<!--[\s\S]*?-->/g, "").matchAll(/<(\/?)([a-z][a-z0-9]*)([^>]*)>/g)) {
    if (closing) {
      above.pop();
      continue;
    }
    const id = (/ id="([^"]+)"/.exec(rest) || [])[1];
    const seen = (!above.length || above.at(-1)) && !(id ? nodes[id].hidden : / hidden/.test(rest));
    if (id && seen) shown.add(id);
    if (!/^(meta|link|img|br|input)$/.test(name) && !tag.endsWith("/>")) above.push(seen);
  }
  return shown;
}
const sees = (page, id) => shownIds(page.nodes).has(id);

const OF_A_CHANGE = ["needs-part", "others-title", "change", "trail-part", "question", "card", "why-box", "sure", "put-back-part", "claude-part",
  "asked-fold", "plan-fold", "code-fold", "steps-fold", "told", "elsewhere"];

test("with a helper which only looks nothing on the page is different", async () => {
  const looks = ["queued", "running", "done", "failed", "limit", "stopped", "unknown"].map((status, at) => (
    summary(String(at).repeat(32), { status })));
  const state = stateOf(looks, { steps: { [looks[2].id]: [RUNNING({ output: "x" })] } });
  const page = standIn(helperAs(state));
  await page.ready;
  assert.deepEqual(rowsOf(page.nodes), looks.map((job) => job.id));
  assert.deepEqual(page.nodes.list.children.map((row) => row.children[0].children[1].children[0].textContent),
    ["Queued", "In progress", "Completed", "Failed", "Limit reached", "Stopped", "Unknown"]);
  for (const job of looks) {
    await hashTo(page, job.id);
    for (const id of OF_A_CHANGE) assert.equal(sees(page, id), false, `${id} for ${job.status}`);
    for (const id of ["job-title", "job-meta", "job-asked", "found-title", "job-found", "steps-title", "steps"]) {
      assert.equal(sees(page, id), true, `${id} for ${job.status}`);
    }
    assert.equal(sees(page, "stop"), ["queued", "running"].includes(job.status), job.status);
  }
  // What it asks is what it always asked.
  assert.ok(state.asked.every((path) => /^\/api\/jobs(\?spent=1|\/job\?id=\w+)?$/.test(path)), state.asked.join());
  // Stop and the steps are where they were, for a look.
  assert.equal(page.nodes["job-actions"].parentNode, page.nodes["look-actions"]);
  assert.equal(page.nodes.steps.parentNode, page.nodes["look-steps"]);
});

test("jobs which need him stand at the top under Waiting for you, with a word of what for", async () => {
  const jobs = [summary("0".repeat(32), { status: "running" }), change("1".repeat(32), { status: "waiting", needs: { kind: "card", n: 1 } }),
    change("2".repeat(32), { status: "waiting", needs: { kind: "limit", n: 1, until: null } }),
    change("3".repeat(32), { status: "waiting", needs: { kind: "question", n: 1 } })];
  const state = stateOf(jobs);
  const page = standIn(helperAs(state));
  // The list's parts in their order, which says where what was spent stands: under those jobs, or over the list.
  const parts = ["spent", "notice", "needs-part", "others-title", "list"];
  const pane = page.nodes["list-pane"];
  pane.append(...parts.map((id) => page.nodes[id]));
  const order = () => pane.children.map((node) => parts.find((id) => page.nodes[id] === node));
  await page.ready;
  assert.deepEqual(order(), ["notice", "needs-part", "spent", "others-title", "list"]);
  const words = (list) => page.nodes[list].children.map((row) => [row.dataset.id[0], row.children[0].children[1].children[0].textContent]);
  assert.equal(sees(page, "needs-part"), true);
  assert.deepEqual(words("needs"), [["1", "Ready for your approval"], ["3", "Question for you"]]);
  assert.equal(sees(page, "others-title"), true);
  assert.deepEqual(words("list"), [["0", "In progress"], ["2", "Paused for your Claude plan"]]);
  assert.ok(HTML.indexOf('id="needs-part"') < HTML.indexOf('id="list"'));
  // One which has been answered goes back among the others, and with none left the page is as it was.
  for (const job of jobs) state.jobs[job.id] = { ...job, status: "running", needs: null };
  await page.polls()[0].run();
  assert.equal(sees(page, "needs-part"), false);
  assert.equal(sees(page, "others-title"), false);
  assert.equal(page.nodes.list.children.length, 4);
  assert.deepEqual(order(), parts);
});

test("a running change says its stage in plain words, and one which waits what for", () => {
  const { page } = standIn(() => ({ body: LISTED([]) }));
  const words = (more) => page.standsAs(change(ID, more));
  assert.deepEqual(["looking", "planning", "building", "checking", "going_live", "fixing", ""].map((stage) => words({ stage })),
    ["Investigating", "Planning", "Building", "Reviewing", "Going live", "Fixing", "In progress"]);
  assert.equal(words({ status: "queued", stage: "" }), "Queued");
  assert.equal(words({ status: "waiting", needs: QUESTION }), "Waiting for you");
  assert.equal(words({ status: "waiting", needs: CARD }), "Waiting for you");
  assert.equal(words({ status: "waiting", needs: LIMIT }), "Paused for your Claude plan");
  assert.equal(words({ status: "waiting", needs: null }), "Waiting");
  assert.deepEqual(["done", "failed", "limit", "stopped"].map((status) => words({ status })),
    ["Completed", "Failed", "Limit reached", "Stopped"]);
});

test("a running change says when it's likely to be ready or live, to five minutes, and nothing while nobody can tell", async () => {
  const { page } = standIn(() => ({ body: LISTED([]) }));
  const words = (more) => page.standsAs(change(ID, { stage: "building", ...more }));
  const now = NOW / 1000;  // 15:00
  assert.equal(words({ ready_at: now + 21 * 60 }), "Building, ready around 15:25");
  assert.equal(words({ ready_at: now + 20 * 60 }), "Building, ready around 15:20");
  assert.equal(words({ ready_at: now + 10 * 3600 }), "Building, ready around 24 Dec, 01:00");
  assert.equal(words({ ready_at: now + 90 }), "Building, ready any minute");
  assert.equal(words({ ready_at: now - 90 }), "Building, ready any minute");
  assert.equal(words({ stage: "going_live", ready_at: now + 170 }), "Going live, live around 15:05");
  for (const none of [null, undefined, "soon", NaN]) assert.equal(words({ ready_at: none }), "Building");
  assert.equal(words({ status: "waiting", needs: CARD, ready_at: now + 600 }), "Waiting for you");
  // On the list and on the job's own page.
  const opens = await opened(change(ID, { ready_at: now + 21 * 60 }));
  const said = [opens.nodes.list.children[0].children[0].children[1], opens.nodes["job-meta"]];
  assert.deepEqual(said.map((detail) => detail.children[0].textContent), Array(2).fill("Building, ready around 15:25"));
});

const WORK = (what, more = {}) => ({ at: AT, what, source: "workshop", ok: true, output: "", going: false, ...more });
const trailOf = (page) => page.nodes.trail.children.map((item) => [item.className,
  item.children[0].textContent, ...item.children[1].children.map((line) => line.textContent)]);

test("a change which is worked on shows each step with its time, and what is done in the one under way", async () => {
  const steps = [
    { at: AT, what: "Read a note", source: "vault", ok: true, output: "a note" },
    WORK("Making the change", { at: AT + 60, output: "14:51 Reading app.js" }),
    WORK("The tests of notes failed", { at: AT + 120, ok: false, output: "red" }),
    WORK("Putting it right", { at: AT + 180, going: true, output: "14:53 Reading app.js\n14:58 Changing app.js" }),
  ];
  const page = await opened(change(ID, { started_at: AT - 60 }), { steps: { [ID]: steps } });
  assert.equal(sees(page, "trail"), true);
  assert.deepEqual(trailOf(page), [
    ["", "14:51", "Making the change"],
    ["failed", "14:52", "The tests of notes failed"],
    ["now", "14:53", "Putting it right", "7 minutes so far", "14:58: Changing app.js"],
  ]);
  assert.equal(page.nodes.trail.children[2].getAttribute("aria-current"), "step");
  // A refresh with nothing new leaves it alone, and a new step is there at once.
  const first = page.nodes.trail.children[0];
  await page.polls()[0].run();
  assert.equal(page.nodes.trail.children[0], first);
  page.state.steps[ID] = [...steps.slice(0, 3), { ...steps[3], going: false }, WORK("Running the tests", { at: AT + 595, going: true })];
  await page.polls()[0].run();
  assert.deepEqual(trailOf(page).slice(2), [["", "14:53", "Putting it right"], ["now", "14:59", "Running the tests"]]);
  // In the list of all the steps it is the one which runs, though the one before sent nothing back either.
  const came = page.nodes.steps.children.map((item) => item.children[0].children[0].children[1].textContent);
  assert.deepEqual(came.slice(2), ["Failed, 14:52", "14:53", "Running, 14:59"]);
});

test("of a change with many steps the newest are shown, each with the clock alone", async () => {
  const many = Array.from({ length: 10 }, (_, n) => WORK(`Step ${n}`, { at: AT - 86400 + n * 60 }));
  const page = await opened(change(ID), { steps: { [ID]: many } });
  const trail = trailOf(page);
  assert.deepEqual(trail.slice(0, 2), [["", "", "2 earlier steps, listed below"], ["", "14:52", "Step 2"]]);
  assert.equal(trail.length, 9);
  page.state.steps[ID] = many.slice(0, 9);
  await page.polls()[0].run();
  assert.equal(trailOf(page)[0][2], "1 earlier step, listed below");
});

test("where a change is shows only while it is worked on, and not from a helper which says nothing of it", async () => {
  const steps = { [ID]: [WORK("Making the change", { going: true })] };
  const page = await opened(change(ID, { stage: "looking", started_at: AT }));
  assert.deepEqual(trailOf(page), [["now", "14:50", "Investigating the request", "10 minutes so far"]]);
  for (const job of [change(ID), waits(QUESTION), waits(CARD), isLive(ID), change(ID, { status: "queued", stage: "" })]) {
    const other = await opened(job, { steps: job.status === "running" ? {} : steps });
    assert.equal(sees(other, "trail"), false, job.status);
  }
  // Looked into once more, it is the step which says so, and since when.
  const again = [WORK("Making the change"), WORK("Investigating the request", { at: AT + 300, going: true })];
  const twice = await opened(change(ID, { stage: "looking", started_at: AT }), { steps: { [ID]: again } });
  assert.deepEqual(trailOf(twice), [["", "14:50", "Making the change"],
    ["now", "14:55", "Investigating the request", "5 minutes so far"]]);
  const goes = await opened(change(ID, { stage: "going_live" }), { steps });
  assert.equal(sees(goes, "trail"), true);
});

test("a change which goes on says that nothing goes live until he says yes, and one going live that it can't be stopped", async () => {
  const page = await opened(change(ID));
  assert.equal(page.nodes.waiting.textContent, "In progress. Nothing goes live without your approval.");
  assert.equal(sees(page, "stop"), true);
  assert.equal(sees(page, "found-title") || sees(page, "job-found") || sees(page, "ending"), false);
  page.state.jobs[ID] = change(ID, { status: "queued", stage: "" });
  await page.polls()[0].run();
  assert.equal(page.nodes.waiting.textContent, "Queued. Nothing goes live without your approval.");
  // Something small on a server, for which nobody is asked.
  page.state.jobs[ID] = change(ID, { stage: "fixing" });
  await page.polls()[0].run();
  assert.equal(page.nodes.waiting.textContent, "Putting it right on the server. This needs no approval.");
  assert.equal(sees(page, "stop"), true);
  page.state.jobs[ID] = change(ID, { stage: "going_live" });
  await page.polls()[0].run();
  assert.equal(page.nodes.waiting.textContent, "Going live now. It can't be stopped at this point.");
  for (const id of ["stop", "claude-ask", "put-live", "drop", "put-back", "question-answers"]) assert.equal(sees(page, id), false, id);
});

// The buttons of what a press has just opened, pressed as he would, once he has seen it.
const later = (page, button) => {
  clock.now += 1000;
  return page.nodes[button].fire("click");
};
const yes = (page) => later(page, "sure-yes");
const sendWhy = (page) => later(page, "why-send");

// A question

test("a question has its words, its options as buttons and a box for his own", async () => {
  const page = await opened(waits(QUESTION));
  assert.equal(page.nodes["question-text"].textContent, "Which of the two?");
  const options = page.nodes["question-options"].children;
  assert.deepEqual(options.map((one) => [one.tag, one.textContent]), [["button", "This one"], ["button", "That one"]]);
  for (const id of ["question", "question-answers", "own-words", "own-send", "stop", "claude-ask"]) assert.equal(sees(page, id), true, id);
  for (const id of ["card", "put-back-part", "waiting", "ending", "told"]) assert.equal(sees(page, id), false, id);
  // Nothing to send yet.
  assert.equal(page.nodes["own-send"].disabled, true);
});

test("a tap on an option sends it, and says what was sent until the job has moved on", async () => {
  let answered;
  const page = await opened(waits(QUESTION), { on: { answer: () => new Promise((resolve) => { answered = resolve; }) } });
  const [option] = page.nodes["question-options"].children;
  const tapping = option.fire("click");
  assert.deepEqual(said(page), [["/api/jobs/answer", { id: ID, n: 3, answer: "This one" }]]);
  assert.equal(page.nodes.told.textContent, "Sending your answer...");
  // Nothing can be pressed meanwhile, nor by a refresh.
  await page.page.refresh();
  for (const id of ["question-answers", "claude-ask", "stop"]) assert.equal(sees(page, id), false, id);
  await option.fire("click");
  await page.page.stop();
  assert.equal(said(page).length, 1);
  answered({ body: { success: true, came: "done" } });
  await tapping;
  // The job hasn't moved on yet: what he said stands there, and the question can't be answered again.
  assert.equal(page.nodes.told.textContent, 'You answered: "This one". The job continues.');
  assert.equal(sees(page, "question-text"), true);
  assert.equal(sees(page, "question-answers"), false);
  page.state.jobs[ID] = change(ID);
  await page.polls()[0].run();
  assert.equal(sees(page, "told"), false);
  assert.equal(sees(page, "question"), false);
  assert.equal(page.nodes.waiting.textContent, "In progress. Nothing goes live without your approval.");
});

test("his own words are sent as they are, and a refresh doesn't take them away as he types", async () => {
  const page = await opened(waits(QUESTION), { on: { answer: "done" } });
  const box = page.nodes["own-words"];
  box.value = "   ";
  await box.fire("input");
  assert.equal(page.nodes["own-send"].disabled, true);
  await page.nodes["own-send"].fire("click");
  assert.deepEqual(said(page), []);
  box.value = " Neither.\nA third ";
  await box.fire("input");
  assert.equal(page.nodes["own-send"].disabled, false);
  const options = page.nodes["question-options"].children.slice();
  await page.polls()[0].run();
  assert.equal(box.value, " Neither.\nA third ");
  assert.deepEqual(page.nodes["question-options"].children, options);
  // Nor does a look at another job.
  await hashTo(page, OTHER);
  await hashTo(page, ID);
  assert.equal(box.value, " Neither.\nA third ");
  assert.equal(page.nodes["own-send"].disabled, false);
  clock.now += 1000;
  await page.nodes["own-send"].fire("click");
  assert.deepEqual(said(page), [["/api/jobs/answer", { id: ID, n: 3, answer: "Neither.\nA third" }]]);
  assert.ok(/<textarea id="own-words"[^>]* maxlength="2000"/.test(HTML) && /<textarea id="why"[^>]* maxlength="2000"/.test(HTML));
  // The next question starts with an empty box.
  page.state.jobs[ID] = waits({ ...QUESTION, n: 6 });
  await page.polls()[0].run();
  assert.equal(box.value, "");
  assert.equal(page.nodes["own-send"].disabled, true);
  assert.equal(sees(page, "question-answers"), true);
});

test("a second tap says it was answered", async () => {
  const page = await opened(waits(QUESTION), { on: { answer: () => {
    page.state.jobs[ID] = change(ID);
    return "answered";
  } } });
  await page.nodes["question-options"].children[1].fire("click");
  assert.equal(page.nodes.told.textContent,
    "This question is no longer waiting. The job has moved on or ended.");
  assert.equal(sees(page, "question"), false);
  assert.equal(page.nodes["job-meta"].children[0].textContent, "Building");
});

test("a question with no words says so, and its box is still there", async () => {
  const page = await opened(waits({ ...QUESTION, text: " ", options: [] }));
  assert.equal(page.nodes["question-text"].textContent, "The question has no text.");
  assert.equal(sees(page, "own-words"), true);
});

// A card

const partsOf = (page) => page.nodes["card-about"].children.map((row) => row.children.map((one) => (one.children.length
  ? one.children.map((line) => line.textContent) : one.textContent)));

test("a card has the project, what was, what will be and the tests, then what he can do", async () => {
  const page = await opened(waits({ ...CARD, project: "clock" }));
  assert.deepEqual(partsOf(page), [["Project", "Clock"], ["Before", "Dark at six."], ["After", "Dark at ten."], ["Tests", "All passed."]]);
  assert.equal(page.nodes["put-live"].href, "https://door.example.test/p/1");
  assert.equal(page.nodes["put-live-where"].textContent, "Opens door.example.test, where you approve it.");
  for (const id of ["card", "put-live", "put-live-where", "not-right", "drop", "claude-ask"]) assert.equal(sees(page, id), true, id);
  // Dropping it ends it, so Stop beside that would only be another word for the same.
  for (const id of ["card-careful", "card-pictures", "put-live-bad", "stop", "question", "why-box", "sure"]) assert.equal(sees(page, id), false, id);
  const order = ["card-careful", "card-about", "card-pictures", "put-live", "not-right", "drop", "claude-part", "plan-fold", "code-fold", "steps-fold"];
  assert.deepEqual([...order].sort((a, b) => HTML.indexOf(`id="${a}"`) - HTML.indexOf(`id="${b}"`)), order);
  assert.ok(/<a [^>]*id="put-live"[^>]* target="_blank" rel="noopener noreferrer"/.test(HTML));
});

test("what else goes live is listed, and what there was no room for is counted", async () => {
  const page = await opened(waits({ ...CARD, also: ["A smaller font", "The phone app"], also_more: 12 }));
  assert.deepEqual(partsOf(page).at(-1), ["Also going live", ["A smaller font", "The phone app", "And 12 more, not shown here."]]);
});

test("a card says to be careful in words, first, for its own rules, for his OK, and for what the page doesn't know", async () => {
  const page = await opened(waits({ ...CARD, flags: ["rules", "approvals", "other"] }));
  assert.equal(sees(page, "card-careful"), true);
  assert.deepEqual(page.nodes["card-careful"].children.map((one) => one.textContent), [
    "Careful: This changes the helper's safety rules.", "Careful: This changes how Nova asks for your approval.",
    "Careful: The helper marked this change as sensitive."]);
});

test("a card with none of its words says that they are missing", async () => {
  const page = await opened(waits({ ...CARD, project: "", was: "", now: " ", tests: "" }));
  assert.deepEqual(partsOf(page), [["After", "No description was given."],
    ["Tests", "No test results were given."]]);
});

test("a link which is not https with a plain host is no button", async () => {
  for (const link of ["", "http://door.example.test/p/1", "javascript:alert(1)", "https://me@door.example.test/", "https://me:pw@door.example.test/",
    "nonsense", "https://door.example.test:99999/", undefined]) {
    const page = await opened(waits({ ...CARD, link }));
    assert.equal(sees(page, "put-live"), false, link);
    assert.equal(sees(page, "put-live-where"), false, link);
    assert.equal(page.nodes["put-live-bad"].textContent, "The link to put it live isn't valid. Press Request changes to get a new card.");
    assert.equal(sees(page, "put-live-bad"), true, link);
    assert.equal(page.nodes["put-live"].getAttribute("href"), null, link);
    assert.equal(sees(page, "not-right"), true, link);
  }
  // One which takes a good one's place takes its address away too.
  const page = await opened(waits(CARD));
  page.state.jobs[ID] = waits({ ...CARD, n: 5, link: "" });
  await page.polls()[0].run();
  assert.equal(page.nodes["put-live"].getAttribute("href"), null);
  assert.equal(sees(page, "put-live"), false);
});

test("a picture comes through Nova, opens by itself on a tap, and says so if it can't be had", async () => {
  const page = await opened(waits({ ...CARD, pictures: ["before.png", "after-2.png"] }));
  assert.equal(sees(page, "card-pictures"), true);
  const [first, second] = page.nodes["card-pictures"].children.map((item) => item.children[0]);
  // The card's number is in the address, so that a new card's picture of the same name isn't the old one, kept.
  assert.equal(first.href, `/api/jobs/${ID}/pictures/before.png?n=4`);
  assert.deepEqual([first.target, first.rel], ["_blank", "noopener"]);
  const [picture, name] = second.children;
  assert.deepEqual([picture.tag, picture.src, picture.alt, name.textContent], ["img", `/api/jobs/${ID}/pictures/after-2.png?n=4`, "After 2", "After 2"]);
  await picture.fire("error");
  assert.equal(page.nodes["card-pictures"].children[1].textContent, "After 2: this picture can't be shown.");
});

test("Request changes asks what to change, sends it, and says what comes next", async () => {
  const page = await opened(waits(CARD), { on: { again: () => {
    page.state.jobs[ID] = change(ID, { status: "queued", stage: "" });
    return "done";
  } } });
  await page.nodes["not-right"].fire("click");
  for (const id of ["why-box", "why", "why-send", "why-cancel"]) assert.equal(sees(page, id), true, id);
  // One thing at a time: the card stays to be read, and its other buttons go.
  for (const id of ["put-live", "drop", "claude-ask"]) assert.equal(sees(page, id), false, id);
  assert.equal(sees(page, "card-about"), true);
  await sendWhy(page);
  assert.deepEqual(said(page), []);
  page.nodes.why.value = "It's too bright ";
  await page.nodes.why.fire("input");
  // What he has typed is still there after a refresh, and after Never mind.
  await page.polls()[0].run();
  assert.equal(sees(page, "why-box"), true);
  await page.nodes["why-cancel"].fire("click");
  assert.equal(sees(page, "why-box"), false);
  assert.equal(sees(page, "put-live"), true);
  await page.nodes["not-right"].fire("click");
  assert.equal(page.nodes.why.value, "It's too bright ");
  await sendWhy(page);
  assert.deepEqual(said(page), [["/api/jobs/again", { id: ID, n: 4, why: "It's too bright" }]]);
  const NEXT = "Sent. You'll get a new version to approve.";
  assert.equal(page.nodes.told.textContent, NEXT);
  assert.equal(sees(page, "card-acts"), false);
  // It says so while it's being built, and no longer once the new card is there.
  page.state.jobs[ID] = change(ID);
  await page.polls()[0].run();
  assert.equal(page.nodes.told.textContent, NEXT);
  // That is all it says: that it's working on it is in those words.
  assert.equal(sees(page, "waiting"), false);
  page.state.jobs[ID] = waits({ ...CARD, n: 6, now: "Dimmer." });
  await page.polls()[0].run();
  assert.equal(sees(page, "told"), false);
  assert.equal(sees(page, "card-acts"), true);
  assert.equal(partsOf(page)[2][1], "Dimmer.");
  assert.equal(page.nodes.why.value, "");
});

test("a new card takes the place of the old one, whatever he had open of that", async () => {
  const page = await opened(waits(CARD));
  await page.nodes["not-right"].fire("click");
  page.state.jobs[ID] = waits({ ...CARD, n: 5 });
  await page.polls()[0].run();
  assert.equal(sees(page, "why-box"), false);
  assert.equal(sees(page, "put-live"), true);
  await page.nodes.drop.fire("click");
  page.state.jobs[ID] = change(ID, { stage: "going_live" });
  await page.polls()[0].run();
  assert.equal(sees(page, "sure"), false);
  // Its yes, had it been under his thumb, does nothing.
  await yes(page);
  assert.deepEqual(said(page), []);
});

test("Reject asks once, and says it's rejected only when it is", async () => {
  const page = await opened(waits(CARD), { on: { drop: () => {
    page.state.jobs[ID] = change(ID, { status: "stopped", stage: "", say: "You didn't want it." });
    return "done";
  } } });
  await page.nodes.drop.fire("click");
  assert.equal(page.nodes["sure-text"].textContent, "Reject this change? Nothing goes live.");
  assert.deepEqual([page.nodes["sure-yes"].textContent, page.nodes["sure-no"].textContent], ["Reject", "Cancel"]);
  assert.equal(page.nodes["sure-yes"].className, "button danger");
  for (const id of ["card-acts", "claude-ask"]) assert.equal(sees(page, id), false, id);
  await page.nodes["sure-no"].fire("click");
  assert.equal(sees(page, "sure"), false);
  assert.equal(sees(page, "card-acts"), true);
  assert.deepEqual(said(page), []);
  await page.nodes.drop.fire("click");
  await yes(page);
  assert.deepEqual(said(page), [["/api/jobs/drop", { id: ID, n: 4 }]]);
  assert.equal(page.nodes.told.textContent, "Rejected. Nothing goes live.");
  assert.equal(page.nodes["job-meta"].children[0].textContent, "Stopped");
  assert.equal(sees(page, "card"), false);
  assert.equal(sees(page, "ending"), true);
});

test("a second tap which comes at once is not a yes to what the first one opened", async () => {
  const page = await opened(waits(CARD), { on: { drop: "done", again: "done" } });
  await page.nodes.drop.fire("click");
  await page.nodes["sure-yes"].fire("click");
  clock.now += 400;
  await page.nodes["sure-yes"].fire("click");
  assert.deepEqual(said(page), []);
  assert.equal(sees(page, "sure"), true);
  await page.nodes["sure-no"].fire("click");
  // Nor does it send what he had typed before.
  page.nodes.why.value = "Too bright";
  await page.nodes["not-right"].fire("click");
  await page.nodes["why-send"].fire("click");
  assert.deepEqual(said(page), []);
  await sendWhy(page);
  assert.equal(said(page).length, 1);
});

test("a tap which was on its way as a question came is not an answer to it", async () => {
  const page = await opened(waits(QUESTION), { on: { answer: "done" } });
  page.state.jobs[ID] = waits({ ...QUESTION, n: 7, options: ["Delete it", "Cancel"] });
  await page.polls()[0].run();
  await page.nodes["question-options"].children[0].fire("click");
  assert.deepEqual(said(page), []);
  clock.now += 1000;
  await page.nodes["question-options"].children[0].fire("click");
  assert.deepEqual(said(page), [["/api/jobs/answer", { id: ID, n: 7, answer: "Delete it" }]]);
});

const EVERY_WORD = ["answered", "ended", "nothing_live", "busy", "stopping", "try_again", "no_answer", "unreachable", "no_such_job", "refused"];
const DO = {
  answer: { job: waits(QUESTION), press: (page) => page.nodes["question-options"].children[0].fire("click") },
  again: { job: waits(CARD), press: async (page) => {
    page.nodes.why.value = "No";
    await page.nodes["not-right"].fire("click");
    await sendWhy(page);
  } },
  drop: { job: waits(CARD), press: async (page) => {
    await page.nodes.drop.fire("click");
    await yes(page);
  } },
  "take-over": { job: change(ID), press: async (page) => {
    await page.nodes["claude-ask"].fire("click");
    await yes(page);
  } },
  "put-back": { job: isLive(ID, { say: "It stays lit." }), press: async (page) => {
    await page.nodes["put-back"].fire("click");
    await yes(page);
  } },
};

// What the page says of a word which came back for something he did.
async function sentence(what, word, job = DO[what].job) {
  const page = await opened(job, { on: { [what]: word } });
  await DO[what].press(page);
  return page.nodes.told.textContent;
}

test("every word which can come back has a sentence for everything he can do, and none claims what isn't known", async () => {
  for (const [what, { job, press }] of Object.entries(DO)) {
    const sentences = new Set();
    for (const word of EVERY_WORD) {
      const page = await opened(job, { on: { [what]: () => {
        page.state.jobs[ID] = { ...job, stopping: word === "stopping" };
        return word;
      } } });
      await press(page);
      const words = page.nodes.told.textContent;
      assert.ok(sees(page, "told") && /^[A-Z].*\.$/.test(words) && words.length < 160, `${what} ${word}: ${words}`);
      assert.equal(/undefined|Rejected\.|Sent\.|You answered|new job|didn't work|failed/.test(words), false, `${what} ${word}: ${words}`);
      if (word === "no_answer") assert.match(words, /^No reply, so .* may not have /);
      if (["try_again", "no_answer", "unreachable"].includes(word)) assert.match(words, /again/, `${what} ${word}`);
      sentences.add(words);
      // Where the same can be sent again, its button is there for it.
      const button = { answer: "question-answers", again: "card-acts", drop: "card-acts", "take-over": "claude-ask", "put-back": "put-back" }[what];
      assert.equal(sees(page, button), !["answered", "ended", "nothing_live", "stopping"].includes(word)
        || (what === "put-back" && word !== "nothing_live" && word !== "stopping"), `${what} ${word}`);
    }
    assert.equal(sentences.size, EVERY_WORD.length, what);
  }
});

test("one to be sent again is said to wait for him still, and not to have failed", async () => {
  // One he sent before it may be on its way, and get there yet.
  const again = (what, job) => sentence(what, "try_again", job);
  const card = "The change is still waiting.";
  const until = "Until then, Put it live may not work.";
  assert.equal(await again("answer"), "The question is still waiting. Send your answer again.");
  assert.equal(await again("again"), `${card} Send this again. ${until}`);
  assert.equal(await again("drop"), `${card} Press Reject again. ${until}`);
  assert.equal(await again("put-back"), "The helper couldn't do that right now. Press Put it back again.");
  // Taken over, a card is taken back first as well.
  const over = "Nova still has this job. Press Continue in Claude again.";
  assert.equal(await again("take-over"), over);
  assert.equal(await again("take-over", waits(CARD)), `${over} ${until}`);
});

test("a helper which can't be had is out of reach or doesn't take its key, for as long as the page can't read the job", async () => {
  const words = "Can't reach the helper, or its key is wrong, so this wasn't sent. "
    + "Try again, or check the settings page, under Helper.";
  const since = "The helper couldn't be reached, so this wasn't sent. Try again.";
  for (const [what, { job, press }] of Object.entries(DO)) {
    let down = false;
    const page = await opened(job, { on: { [what]: () => {
      down = true;
      return "unreachable";
    } } });
    const look = page.sandbox.fetch;
    page.sandbox.fetch = (path, options) => (down && options.method !== "POST"
      ? Promise.resolve({ ok: true, status: 200, json: async () => (path.startsWith("/api/jobs/job") ? { success: false } : LISTED([], { reachable: false })) })
      : look(path, options));
    await press(page);
    assert.equal(page.nodes.told.textContent, words, what);
    await page.page.refresh();
    assert.equal(page.nodes.told.textContent, words, what);
    // Read again, it can be reached: all that is still so is that his press did nothing.
    down = false;
    await page.page.refresh();
    assert.equal(page.nodes.told.textContent, since, what);
    // Read again straight away, it never says otherwise.
    assert.equal(await sentence(what, "unreachable"), since, what);
  }
});

test("what is said of a word is true of every way it can come", async () => {
  // It has been put back, something newer went live as he pressed, or it's one which put another back itself.
  assert.equal(await sentence("put-back", "nothing_live"),
    "This can't be put back now. It may be back already, or a newer change has to be put back first.");
  // By a card's end it may have been sent back, put live, dropped or left for too long.
  for (const what of ["again", "drop"]) {
    assert.equal(await sentence(what, "answered"),
      "This change is no longer waiting. The job has moved on or ended.");
  }
  // By the time this is read it may be live.
  assert.equal(await sentence("take-over", "answered"),
    "It was already going live, so it can't be continued in Claude.");
  // Other words don't help with everything a helper can't take.
  assert.equal(await sentence("answer", "refused"), "The helper didn't accept that answer. Try different words.");
  assert.equal(await sentence("again", "refused"), "The helper didn't accept that. Try different words.");
});

test("after Request changes, what the job waits for is said in its place, and that it goes live", async () => {
  const page = await opened(waits(CARD), { on: { again: () => {
    page.state.jobs[ID] = change(ID, { status: "queued", stage: "" });
    return "done";
  } } });
  await DO.again.press(page);
  const NEXT = "Sent. You'll get a new version to approve.";
  for (const stage of ["planning", "building", "checking"]) {
    assert.equal(page.nodes.told.textContent, NEXT);
    assert.equal(sees(page, "waiting"), false);
    page.state.jobs[ID] = change(ID, { stage });
    await page.polls()[0].run();
  }
  assert.equal(sees(page, "told"), true);
  page.state.jobs[ID] = waits({ ...LIMIT, until: Date.parse("2026-12-23T18:05:00") / 1000 });
  await page.polls()[0].run();
  const PLAN = "Paused for your Claude plan. It continues by itself at 18:05.";
  assert.deepEqual([sees(page, "told"), sees(page, "waiting"), page.nodes.waiting.textContent], [false, true, PLAN]);
  await hashTo(page, "");
  await hashTo(page, ID);
  assert.deepEqual([sees(page, "told"), page.nodes.waiting.textContent], [false, PLAN]);
  // Put live while the page wasn't looking.
  page.state.jobs[ID] = waits({ ...CARD, n: 8 });
  await page.polls()[0].run();
  await DO.again.press(page);
  page.state.jobs[ID] = change(ID, { stage: "going_live" });
  await page.polls()[0].run();
  assert.equal(sees(page, "told"), false);
  assert.equal(page.nodes.waiting.textContent, "Going live now. It can't be stopped at this point.");
});

test("what was said is gone once he has been to the list, and never stands under a new card", async () => {
  const page = await opened(waits(CARD), { on: { drop: "answered" } });
  await DO.drop.press(page);
  assert.equal(sees(page, "told"), true);
  await hashTo(page, "");
  page.state.jobs[ID] = waits({ ...CARD, n: 9 });
  await hashTo(page, ID);
  assert.equal(sees(page, "told"), false);
  assert.equal(sees(page, "card-acts"), true);
  // Nor what went wrong with it, under the same card.
  page.state.on.drop = "busy";
  await DO.drop.press(page);
  assert.equal(sees(page, "told"), true);
  await hashTo(page, "");
  await hashTo(page, ID);
  assert.equal(sees(page, "told"), false);
});

test("what became of it is said only for as long as the job stands as it did then", async () => {
  // It was going live, and then it's done.
  const live = await opened(change(ID), { on: { "take-over": () => {
    live.state.jobs[ID] = change(ID, { stage: "going_live" });
    return "answered";
  } } });
  await DO["take-over"].press(live);
  assert.match(live.nodes.told.textContent, /^It was already going live/);
  await live.polls()[0].run();
  assert.equal(sees(live, "told"), true);
  live.state.jobs[ID] = change(ID, { status: "done", stage: "", say: "It's in." });
  await live.polls()[0].run();
  assert.equal(sees(live, "told"), false);
  // Dealt with already, it was being built, and then it's being tried out.
  const page = await opened(waits(CARD), { on: { again: () => {
    page.state.jobs[ID] = change(ID);
    return "answered";
  } } });
  await DO.again.press(page);
  assert.equal(page.nodes.told.textContent, "This change is no longer waiting. The job has moved on or ended.");
  await page.polls()[0].run();
  assert.equal(sees(page, "told"), true);
  page.state.jobs[ID] = change(ID, { stage: "checking" });
  await page.polls()[0].run();
  assert.equal(sees(page, "told"), false);
  // What an ended job was ended by stays, as nothing of that changes.
  const dropped = await opened(waits(CARD), { on: { drop: () => {
    dropped.state.jobs[ID] = change(ID, { status: "stopped", stage: "", say: "You didn't want it." });
    return "done";
  } } });
  await DO.drop.press(dropped);
  await dropped.page.refresh();
  assert.equal(dropped.nodes.told.textContent, "Rejected. Nothing goes live.");
  // But not if it's read to have ended in another way.
  dropped.state.jobs[ID] = change(ID, { status: "done", stage: "", say: "It's in." });
  await dropped.page.refresh();
  assert.equal(sees(dropped, "told"), false);
});

test("what is read right after it decides what is said of it", async () => {
  // Presses, and has the job stand as it does by the time it is read again; what the page then says, or "".
  const then = async (what, came, stands, job) => {
    const page = await opened(job || DO[what].job, { on: { [what]: () => {
      page.state.jobs[ID] = stands;
      return came;
    } } });
    await DO[what].press(page);
    return sees(page, "told") ? page.nodes.told.textContent : "";
  };
  const next = waits({ ...CARD, n: 9 });
  // What went wrong with one card isn't said of the next, nor that it still waits.
  for (const came of ["try_again", "no_answer", "busy", "unreachable"]) {
    assert.equal(await then("drop", came, next), "", came);
  }
  assert.equal(await then("answer", "done", change(ID)), "");
  assert.equal(await then("drop", "done", change(ID, { status: "done", stage: "" })), "");
  assert.equal(await then("take-over", "try_again", change(ID, { stage: "going_live" })), "");
  // It isn't for a card or a question that this was sent, so none is older.
  assert.match(await then("take-over", "answered", next), /^It was already going live/);
});

test("nothing is asked any more of a change which has gone live meanwhile", async () => {
  const page = await opened(change(ID));
  await page.nodes["claude-ask"].fire("click");
  page.state.jobs[ID] = change(ID, { stage: "checking" });
  await page.polls()[0].run();
  assert.equal(sees(page, "sure"), true);
  page.state.jobs[ID] = change(ID, { stage: "going_live" });
  await page.polls()[0].run();
  assert.equal(sees(page, "sure"), false);
});

test("a job which puts another back says so until it goes on", async () => {
  const page = await opened(isLive(ID), { on: { "put-back": () => ({ body: { success: true, came: "done", new: THIRD } }) } });
  page.state.jobs[THIRD] = change(THIRD, { stage: "looking" });
  await DO["put-back"].press(page);
  await page.page.show();
  await page.polls()[0].run();
  assert.equal(page.nodes.told.textContent, "This job puts the change back.");
  page.state.jobs[THIRD] = change(THIRD);
  await page.polls()[0].run();
  assert.equal(sees(page, "told"), false);
});

test("a yes to dropping one card, said before the page has seen the next, names the one he saw", async () => {
  const page = await opened(waits(CARD), { on: { drop: "answered" } });
  await page.nodes.drop.fire("click");
  // The phone sleeps, and another card comes.
  page.state.jobs[ID] = waits({ ...CARD, n: 9, now: "Dimmer." });
  await yes(page);
  assert.deepEqual(said(page), [["/api/jobs/drop", { id: ID, n: 4 }]]);
  assert.equal(page.nodes.told.textContent, "That was for an older version. This one is new.");
  assert.equal(partsOf(page)[2][1], "Dimmer.");
  assert.equal(sees(page, "card-acts"), true);
});

test("told to stop meanwhile, the page says so and waits for that, and no longer than that is so", async () => {
  const page = await opened(waits(QUESTION), { on: { answer: () => {
    page.state.jobs[ID] = waits(QUESTION, { stopping: true });
    return "stopping";
  } } });
  await DO.answer.press(page);
  assert.equal(page.nodes.told.textContent, "The job is stopping, so this wasn't sent.");
  assert.equal(page.nodes.stop.textContent, "Stopping...");
  assert.equal(page.nodes.stop.disabled, true);
  assert.equal(sees(page, "question-answers"), false);
  // That stop came to nothing, so the question can be answered again.
  page.state.jobs[ID] = waits(QUESTION);
  await page.polls()[0].run();
  assert.equal(sees(page, "told"), false);
  assert.equal(page.nodes.stop.textContent, "Stop");
  for (const id of ["question-answers", "stop", "claude-ask"]) assert.equal(sees(page, id), true, id);
});

test("an answer for an older card says so once there's a new one", async () => {
  const page = await opened(waits(CARD), { on: { again: () => {
    page.state.jobs[ID] = waits({ ...CARD, n: 9 });
    return "answered";
  } } });
  await DO.again.press(page);
  assert.equal(page.nodes.told.textContent, "That was for an older version. This one is new.");
  assert.equal(sees(page, "card-acts"), true);
});

test("the page waits as long as it says for each, and then only says that it can't tell", async () => {
  // That each is longer than Nova may take is held by tests/test_helper_changes.py, which can work that out.
  const within = new Map(Array.from(/const SAY_WITHIN = \{([^}]*)\};/.exec(SCRIPT)[1].matchAll(/"?([a-z-]+)"?: (\d+)/g),
    ([, what, ms]) => [what, Number(ms)]));
  assert.deepEqual([...within.keys()], Object.keys(DO));
  for (const [what, { job, press }] of Object.entries(DO)) {
    const page = await opened(job, { on: { [what]: () => new Promise(() => {}) } });
    const before = new Set(page.live());
    const pressing = press(page);
    await new Promise((resolve) => setTimeout(resolve, 0));
    const [limit] = page.live().filter((timer) => !before.has(timer) && timer.ms !== 3000 && timer.ms !== 8000);
    assert.equal(limit.ms, within.get(what), what);
    assert.match(page.nodes.told.textContent, /\.\.\./, what);
    limit.run();
    await pressing;
    assert.match(page.nodes.told.textContent, /^No reply, so .* may not have /, what);
  }
});

test("an answer which makes no sense, or a fault of Nova's own, is not known to have done nothing", async () => {
  for (const answer of [{ status: 500, body: { success: false, message: "Nova hit a problem." } }, { body: null }, { body: { success: true } },
    { body: { success: true, came: "constructor" } }, { body: { success: false, came: "done" } }]) {
    const page = await opened(waits(CARD), { on: { drop: () => answer } });
    await DO.drop.press(page);
    assert.match(page.nodes.told.textContent, /^No reply/);
  }
  const refused = await opened(waits(CARD), { on: { drop: () => ({ status: 403, body: { success: false, message: "Only at the other address." } }) } });
  await DO.drop.press(refused);
  assert.equal(refused.nodes.told.textContent, "Only at the other address.");
});

test("what he did about one job is never said of another", async () => {
  let release;
  const other = change(OTHER, { status: "waiting", needs: { ...CARD, n: 1 }, about: "another" });
  const page = await opened(waits(CARD), { on: { drop: () => new Promise((resolve) => { release = resolve; }) } });
  page.state.jobs[OTHER] = other;
  const dropping = DO.drop.press(page);
  await new Promise((resolve) => setTimeout(resolve, 0));
  await hashTo(page, OTHER);
  assert.equal(sees(page, "told"), false);
  assert.equal(sees(page, "card-acts"), true);
  release({ body: { success: true, came: "done" } });
  await dropping;
  assert.equal(sees(page, "told"), false);
  assert.equal(page.nodes["job-title"].textContent, "another");
  assert.equal(sees(page, "card-acts"), true);
});

test("one which is still on its way is still so when the job is opened again, and what went wrong with it then isn't", async () => {
  let release;
  const page = await opened(waits(CARD), { on: { drop: () => new Promise((resolve) => { release = resolve; }) } });
  const dropping = DO.drop.press(page);
  await new Promise((resolve) => setTimeout(resolve, 0));
  await hashTo(page, OTHER);
  // A change is opened from its row with none of the headings of a job which looks.
  page.location.hash = `#${ID}`;
  const showing = page.page.show();
  for (const id of ["found-title", "steps-title"]) assert.equal(sees(page, id), false, id);
  await showing;
  assert.equal(page.nodes.told.textContent, "Rejecting...");
  assert.equal(sees(page, "card-acts"), false);
  release({ body: { success: false, came: "try_again" } });
  await dropping;
  assert.match(page.nodes.told.textContent, /^The change is still waiting\./);
  // Pressing it again takes those words away, and so does leaving the job; what was being asked goes with it.
  await page.nodes.drop.fire("click");
  assert.equal(sees(page, "told"), false);
  await page.nodes["sure-no"].fire("click");
  page.state.on.drop = "busy";
  await DO.drop.press(page);
  assert.equal(sees(page, "told"), true);
  await hashTo(page, OTHER);
  await hashTo(page, ID);
  assert.equal(sees(page, "told"), false);
  await page.nodes.drop.fire("click");
  await hashTo(page, OTHER);
  await hashTo(page, ID);
  assert.equal(sees(page, "sure"), false);
  assert.equal(sees(page, "card-acts"), true);
});

test("a job which can't be read again after an answer doesn't offer its question again", async () => {
  let down = false;
  const page = await opened(waits(QUESTION), { on: { answer: () => {
    down = true;
    return "done";
  } } });
  const look = page.sandbox.fetch;
  page.sandbox.fetch = (path, options) => (down && options.method !== "POST" ? Promise.reject(new Error("away")) : look(path, options));
  await DO.answer.press(page);
  assert.equal(page.nodes["job-notice"].hidden, false);
  assert.equal(page.nodes.told.textContent, 'You answered: "This one". The job continues.');
  assert.equal(sees(page, "question-answers"), false);
});

// Waiting for Claude's limit

test("a job which waits for his plan says when it carries on, by itself", async () => {
  const at = (day, hour) => Date.parse(`2026-12-${day}T${hour}:00`) / 1000;
  for (const [until, words] of [[at(23, "18:05"), "It continues by itself at 18:05."], [at(24, "09:00"), "It continues by itself on 24 Dec at 09:00."],
    [null, "It continues by itself when it can."], [at(23, "14:00"), "It continues by itself when it can."]]) {
    const page = await opened(waits({ ...LIMIT, until }));
    assert.equal(page.nodes.waiting.textContent, `Paused for your Claude plan. ${words}`);
    assert.equal(page.nodes["job-meta"].children[0].textContent, "Paused for your Claude plan");
    for (const id of ["question", "card"]) assert.equal(sees(page, id), false, id);
    for (const id of ["stop", "claude-ask"]) assert.equal(sees(page, id), true, id);
  }
  const unknown = await opened(waits(null));
  assert.equal(unknown.nodes.waiting.textContent, "Waiting, but the reason is unknown.");
});

// Putting one back

test("a finished change can be put back, which makes a job of its own", async () => {
  const done = isLive(ID, { say: "It stays lit until ten." });
  const page = await opened(done, { full: "It stays lit.", on: { "put-back": () => {
    page.state.jobs[ID] = { ...done, can_put_back: false };
    return { body: { success: true, came: "done", new: THIRD } };
  } } });
  assert.equal(sees(page, "ending"), true);
  assert.equal(page.nodes["ending-text"].textContent, "<p>It stays lit.</p>");
  // What is live wants no words of its own round the button.
  for (const id of ["stop", "claude-part", "waiting", "put-back-why"]) assert.equal(sees(page, id), false, id);
  await page.nodes["put-back"].fire("click");
  assert.equal(page.nodes["sure-text"].textContent, "Put this change back? Nothing changes without your approval.");
  assert.deepEqual([page.nodes["sure-yes"].textContent, page.nodes["sure-no"].textContent], ["Put it back", "Cancel"]);
  page.state.jobs[THIRD] = change(THIRD, { about: "putting back the thing" });
  await yes(page);
  assert.deepEqual(said(page), [["/api/jobs/put-back", { id: ID }]]);
  assert.equal(page.location.hash, `#${THIRD}`);
  await page.page.show();
  assert.equal(page.nodes["job-title"].textContent, "putting back the thing");
  assert.equal(page.nodes.told.textContent, "This job puts the change back.");
  // The one it's from can't be put back again while that goes on.
  await hashTo(page, ID);
  for (const id of ["told", "put-back"]) assert.equal(sees(page, id), false, id);
  // It can once that was dropped, and not once it's done.
  for (const can of [true, false]) {
    page.state.jobs[ID] = { ...done, can_put_back: can };
    await page.page.refresh();
    assert.equal(sees(page, "put-back"), can);
  }
});

test("a put back which is answered once he has gone on to another job doesn't take him away from it", async () => {
  let release;
  const page = await opened(isLive(ID), { on: { "put-back": () => new Promise((resolve) => { release = resolve; }) } });
  const putting = DO["put-back"].press(page);
  await new Promise((resolve) => setTimeout(resolve, 0));
  await hashTo(page, OTHER);
  release({ body: { success: true, came: "done", new: THIRD } });
  await putting;
  assert.equal(page.location.hash, `#${OTHER}`);
});

test("a change can be put back when the helper says so, whatever its status, and not otherwise", async () => {
  for (const status of ["done", "failed", "limit", "stopped", "running", "queued"]) {
    for (const says of [true, false, undefined, "yes"]) {
      const page = await opened(change(ID, { status, stage: "", can_put_back: says }), { on: { "take-over": "ended" } });
      assert.equal(sees(page, "put-back"), says === true, `${status} ${says}`);
    }
  }
});

test("one which went wrong and can be put back says only that some of it may still be there", async () => {
  // The page can't tell which of these it is, so what it says is so of each.
  for (const say of ["It went wrong, and something was left half way.",
    "It's still on GitHub, but Nova couldn't update herself with it.",
    "It's live, but I couldn't tell how it ended."]) {
    const page = await opened(wentWrong({ can_put_back: true, say }));
    for (const id of ["put-back", "put-back-why"]) assert.equal(sees(page, id), true, `${id}: ${say}`);
    assert.equal(page.nodes["put-back-why"].textContent,
      "Part of this change may still be in place. You can put it back. Nothing changes without your approval.");
  }
  const left = wentWrong({ can_put_back: true });
  const page = await opened(left, { on: { "put-back": "busy" } });
  await DO["put-back"].press(page);
  assert.deepEqual(said(page), [["/api/jobs/put-back", { id: ID }]]);
  assert.equal(page.nodes.told.textContent, "Too many jobs are queued. Try again when one has finished.");
  // It can be carried on in Claude as well, and neither takes the other away.
  for (const id of ["put-back", "claude-ask"]) assert.equal(sees(page, id), true, id);
  page.state.on["put-back"] = "nothing_live";
  await DO["put-back"].press(page);
  assert.deepEqual([sees(page, "put-back"), sees(page, "claude-ask")], [false, true]);
  const other = await opened(left, { on: { "take-over": () => ({ body: { success: true, came: "done", line: LINE } }) } });
  await other.nodes["claude-ask"].fire("click");
  assert.deepEqual([sees(other, "put-back"), sees(other, "claude-line")], [true, true]);
  // Where it can only be read it says where to go.
  const read = await opened({ ...left, acts: false });
  for (const id of ["put-back", "put-back-why", "claude-part"]) assert.equal(sees(read, id), false, id);
  assert.match(read.nodes.elsewhere.textContent, /^View only\./);
});

test("a change something newer was in the way of can be put back once that has been", async () => {
  const page = await opened(isLive(ID), { on: { "put-back": "nothing_live" } });
  await DO["put-back"].press(page);
  assert.deepEqual([sees(page, "told"), sees(page, "put-back")], [true, false]);
  // For as long as the helper says so.
  await page.page.refresh();
  assert.deepEqual([sees(page, "told"), sees(page, "put-back")], [true, false]);
  page.state.jobs[ID] = isLive(ID);
  await page.page.refresh();
  assert.deepEqual([sees(page, "told"), sees(page, "put-back")], [false, true]);
});

test("a put back which wasn't heard from isn't to be pressed again once the helper has no more to put back", async () => {
  for (const came of ["no_answer", "try_again", "busy", "unreachable"]) {
    const page = await opened(isLive(ID), { on: { "put-back": came } });
    await DO["put-back"].press(page);
    assert.match(page.nodes.told.textContent, /again/i, came);
    assert.equal(sees(page, "put-back"), true, came);
    page.state.jobs[ID] = isLive(ID, { can_put_back: false });
    await page.page.refresh();
    assert.equal(page.nodes.told.textContent, "It has started, or it can't be put back now. Check the list of jobs.", came);
    assert.equal(sees(page, "put-back"), false, came);
  }
});

// Carrying on in Claude

const LINE = "Carry on Nova's job a1a1a1a1: <b>the clock</b>";

test("Continue in Claude says what happens first, then gives the line to copy and the way there", async () => {
  const page = await opened(change(ID), { on: { "take-over": () => {
    page.state.jobs[ID] = change(ID, { status: "stopped", stage: "" });
    return { body: { success: true, came: "done", line: LINE } };
  } } });
  await page.nodes["claude-ask"].fire("click");
  assert.equal(page.nodes["sure-text"].textContent, "Nova stops this job, and you continue it in Claude.");
  assert.deepEqual([page.nodes["sure-yes"].textContent, page.nodes["sure-no"].textContent], ["Continue", "Cancel"]);
  assert.equal(sees(page, "stop"), false);
  await yes(page);
  assert.deepEqual(said(page), [["/api/jobs/take-over", { id: ID }]]);
  assert.equal(page.nodes["claude-line"].textContent, LINE);
  for (const id of ["claude-line", "claude-copy", "claude-open"]) assert.equal(sees(page, id), true, id);
  for (const id of ["claude-ask", "stop", "told", "sure"]) assert.equal(sees(page, id), false, id);
  assert.equal(page.nodes["claude-open"].href, "https://claude.ai/code");
  assert.ok(/<a [^>]*id="claude-open"[^>]* target="_blank" rel="noopener noreferrer"/.test(HTML));
  await page.nodes["claude-copy"].fire("click");
  assert.deepEqual(page.copied, [LINE]);
  assert.equal(page.nodes["claude-copy"].textContent, "Copied");
});

test("the line comes back as the job is opened again, asked for once, and one which was only stopped has none", async () => {
  const stopped = change(ID, { status: "stopped", stage: "" });
  const page = await opened(stopped, { on: { "take-over": () => ({ body: { success: true, came: "done", line: LINE } }) } });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(page.nodes["claude-line"].textContent, LINE);
  assert.equal(sees(page, "claude-line"), true);
  await page.page.refresh();
  assert.equal(said(page).length, 1);
  // Opened again in the same page, it is still known.
  await hashTo(page, OTHER);
  assert.equal(sees(page, "claude-line"), false);
  await hashTo(page, ID);
  assert.equal(sees(page, "claude-line"), true);
  assert.equal(said(page).length, 1);
  const other = await opened(stopped, { on: { "take-over": "ended" } });
  await new Promise((resolve) => setTimeout(resolve, 0));
  await other.page.refresh();
  assert.equal(said(other).length, 1);
  assert.equal(sees(other, "claude-part"), false);
  assert.equal(sees(other, "told"), false);
  // A look which was stopped isn't asked about.
  const look = await opened(summary(ID, { status: "stopped" }));
  assert.deepEqual(said(look), []);
});

test("a line which was lost on its way is asked for again once the job is seen to have stopped", async () => {
  let asked = 0;
  const page = await opened(change(ID), { on: { "take-over": () => {
    asked += 1;
    if (asked === 1) return "no_answer";
    return { body: { success: true, came: "done", line: LINE } };
  } } });
  await DO["take-over"].press(page);
  assert.equal(page.nodes.told.textContent, "No reply, so the job may not have stopped. Press it again to get the line.");
  page.state.jobs[ID] = change(ID, { status: "stopped", stage: "" });
  await page.polls()[0].run();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(asked, 2);
  assert.equal(page.nodes["claude-line"].textContent, LINE);
  assert.equal(sees(page, "told"), false);
});

test("one which came to nothing by itself is carried on in Claude at one press, as often as it's opened", async () => {
  for (const status of ["failed", "limit"]) {
    const page = await opened(wentWrong({ status }), { on: { "take-over": () => ({ body: { success: true, came: "done", line: LINE } }) } });
    // Nothing is sent before he presses.
    assert.deepEqual(said(page), []);
    for (const id of ["ending", "claude-ask", "claude-why"]) assert.equal(sees(page, id), true, id);
    assert.ok(HTML.includes("This job has ended. You can continue it in Claude with the work so far.<"));
    for (const id of ["stop", "put-back-part"]) assert.equal(sees(page, id), false, id);
    let sending = "";
    const { focus } = page.nodes.told;
    page.nodes.told.focus = () => { sending = page.nodes.told.textContent; };
    await page.nodes["claude-ask"].fire("click");
    page.nodes.told.focus = focus;
    // Nothing of it is stopped, so he isn't asked first, nor told that it is.
    assert.equal(sending, "Getting the line...");
    assert.deepEqual(said(page), [["/api/jobs/take-over", { id: ID }]]);
    assert.equal(page.nodes["claude-line"].textContent, LINE);
    for (const id of ["claude-line", "claude-copy", "claude-open"]) assert.equal(sees(page, id), true, id);
    for (const id of ["claude-ask", "claude-why", "told", "sure"]) assert.equal(sees(page, id), false, id);
    // It stays as it ended, and gives its line again after a reload.
    const again = await opened(wentWrong({ status }), { on: page.state.on });
    assert.equal(sees(again, "claude-ask"), true);
    await again.nodes["claude-ask"].fire("click");
    assert.equal(sees(again, "claude-line"), true);
  }
});

test("what is said of a line which one that has ended doesn't give is true of it", async () => {
  const says = async (word) => {
    const page = await opened(wentWrong(), { on: { "take-over": word } });
    await page.nodes["claude-ask"].fire("click");
    return [page.nodes.told.textContent, sees(page, "claude-ask"), said(page).length];
  };
  // It's with nobody any more, and nothing of it is there to stop.
  const LATER = "The line isn't available right now. Press Continue in Claude to try again.";
  assert.deepEqual(await says("try_again"), [LATER, true, 1]);
  assert.deepEqual(await says("no_answer"), [LATER, true, 1]);
  assert.deepEqual(await says("ended"), ["The helper no longer has this job, so it can't be continued in Claude.", false, 1]);
  // One which had ended in another way as he pressed.
  const page = await opened(change(ID), { on: { "take-over": () => {
    page.state.jobs[ID] = change(ID, { status: "done", stage: "", say: "It's in." });
    return "ended";
  } } });
  await DO["take-over"].press(page);
  assert.equal(page.nodes.told.textContent, "This job had already ended, so there's nothing to continue.");
  assert.equal(sees(page, "claude-part"), false);
});

test("one which ends by itself as he takes it over gives him his line all the same", async () => {
  for (const word of ["no_answer", "try_again", "ended"]) {
    for (const status of ["failed", "limit"]) {
      let asked = 0;
      const page = await opened(change(ID), { on: { "take-over": () => {
        asked += 1;
        page.state.jobs[ID] = wentWrong({ status });
        return asked === 1 ? word : { body: { success: true, came: "done", line: LINE } };
      } } });
      await DO["take-over"].press(page);
      await new Promise((resolve) => setTimeout(resolve, 0));
      assert.deepEqual([asked, sees(page, "claude-line"), sees(page, "told")], [2, true, false], `${word} ${status}`);
    }
  }
  // Not there the second time either, it's his to ask for.
  const page = await opened(change(ID), { on: { "take-over": () => {
    page.state.jobs[ID] = wentWrong();
    return "no_answer";
  } } });
  await DO["take-over"].press(page);
  await new Promise((resolve) => setTimeout(resolve, 0));
  await page.page.refresh();
  assert.equal(said(page).length, 2);
  assert.equal(page.nodes.told.textContent, "The line isn't available right now. Press Continue in Claude to try again.");
  assert.equal(sees(page, "claude-ask"), true);
});

test("his own press and the page's ask for one line, crossing, leave the line and no word of the one which failed", async () => {
  const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
  const good = { body: { success: true, came: "done", line: LINE } };
  const bad = { body: { success: false, came: "no_answer" } };
  // Which of the two is answered first, and which of them has the line.
  for (const [first, pressHasIt] of [["press", true], ["press", false], ["page", true], ["page", false]]) {
    const held = [];
    const page = await opened(change(ID), { on: { "take-over": () => new Promise((resolve) => { held.push(resolve); }) } });
    const pressing = DO["take-over"].press(page);
    await settle();
    page.state.jobs[ID] = wentWrong();
    held.shift()(bad);
    await pressing;
    await settle();
    // The page asks for it by itself, and he presses before that is answered.
    page.nodes["claude-ask"].fire("click");
    await settle();
    const [own, press] = held;
    const answers = { page: () => own(pressHasIt ? bad : good), press: () => press(pressHasIt ? good : bad) };
    answers[first]();
    await settle();
    if (first === "page") assert.deepEqual([sees(page, "claude-line"), sees(page, "told")], [!pressHasIt, pressHasIt]);
    if (first === "page" && pressHasIt) assert.equal(page.nodes.told.textContent, "Getting the line...");
    answers[first === "page" ? "press" : "page"]();
    await settle();
    assert.deepEqual([sees(page, "claude-line"), sees(page, "told")], [true, false], `${first} ${pressHasIt}`);
  }
});

test("a lost Continue in Claude is said through every stage, and leads to his line once the job has stopped", async () => {
  for (const [word, words] of [["no_answer", /^No reply, so the job may not have stopped\./], ["try_again", /^Nova still has this job\./]]) {
    let asked = 0;
    const page = await opened(change(ID, { stage: "planning" }), { on: { "take-over": () => {
      asked += 1;
      return asked === 1 ? word : { body: { success: true, came: "done", line: LINE } };
    } } });
    await DO["take-over"].press(page);
    for (const stage of ["building", "checking"]) {
      page.state.jobs[ID] = change(ID, { stage });
      await page.polls()[0].run();
      assert.match(page.nodes.told.textContent, words, stage);
      assert.equal(sees(page, "told"), true, stage);
    }
    assert.equal(asked, 1);
    page.state.jobs[ID] = change(ID, { status: "stopped", stage: "" });
    await page.polls()[0].run();
    await new Promise((resolve) => setTimeout(resolve, 0));
    assert.deepEqual([asked, sees(page, "claude-line"), sees(page, "told")], [2, true, false], word);
  }
  // Once the job waits for something of his, or goes live, that's what counts.
  for (const next of [waits(CARD), change(ID, { stage: "going_live" })]) {
    const page = await opened(change(ID), { on: { "take-over": "try_again" } });
    await DO["take-over"].press(page);
    page.state.jobs[ID] = next;
    await page.polls()[0].run();
    assert.equal(sees(page, "told"), false);
  }
});

test("a line which can't be had says so without saying he took it over, and not once it is there", async () => {
  const stopped = change(ID, { status: "stopped", stage: "" });
  const page = await opened(stopped, { on: { "take-over": "unreachable" } });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(page.nodes.told.textContent, "If you continued this in Claude, the line isn't available right now. Open the job again to retry.");
  // Asked for again as the job is opened again; an answer which comes once he has left is kept for the next time.
  let release;
  page.state.on["take-over"] = () => new Promise((resolve) => { release = resolve; });
  await hashTo(page, OTHER);
  await hashTo(page, ID);
  await hashTo(page, OTHER);
  release({ body: { success: false, came: "unreachable" } });
  await new Promise((resolve) => setTimeout(resolve, 0));
  page.state.on["take-over"] = () => ({ body: { success: true, came: "done", line: LINE } });
  await hashTo(page, ID);
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(sees(page, "claude-line"), true);
  assert.equal(sees(page, "told"), false);
});

test("two asks for one line, crossing, leave the line and no word of the one which failed", async () => {
  const held = [];
  const page = await opened(change(ID, { status: "stopped", stage: "" }), { on: { "take-over": () => new Promise((resolve) => { held.push(resolve); }) } });
  await hashTo(page, OTHER);
  await hashTo(page, ID);
  const [first, second] = held;
  const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
  first({ body: { success: false, came: "unreachable" } });
  await settle();
  assert.equal(sees(page, "told"), true);
  second({ body: { success: true, came: "done", line: LINE } });
  await settle();
  assert.equal(sees(page, "told"), false);
  assert.equal(sees(page, "claude-line"), true);
});

test("the keyboard goes to what was opened, and back to the button which opened it", async () => {
  const page = await opened(waits(CARD), { on: { drop: "busy" } });
  const focused = [];
  for (const id of ["sure-no", "why", "drop", "not-right", "told"]) page.nodes[id].focus = () => focused.push(id);
  await page.nodes.drop.fire("click");
  await page.nodes["sure-no"].fire("click");
  await page.nodes["not-right"].fire("click");
  await page.nodes["why-cancel"].fire("click");
  await DO.drop.press(page);
  assert.deepEqual(focused, ["sure-no", "drop", "why", "not-right", "sure-no", "told"]);
});

test("a line which can't be copied is selected, and the page says so", async () => {
  const page = await opened(change(ID, { status: "stopped", stage: "" }), { on: { "take-over": () => ({ body: { success: true, came: "done", line: LINE } }) } });
  await new Promise((resolve) => setTimeout(resolve, 0));
  const selected = [];
  page.sandbox.navigator.clipboard.writeText = async () => { throw new Error("no"); };
  page.sandbox.document.createRange = () => ({ selectNodeContents: (node) => selected.push(node) });
  page.sandbox.window.getSelection = () => ({ removeAllRanges() {}, addRange() {} });
  await page.nodes["claude-copy"].fire("click");
  assert.deepEqual(selected, [page.nodes["claude-line"]]);
  assert.equal(page.nodes["claude-said"].textContent, "Couldn't copy it. It's selected, so copy it from there.");
});

// What is folded under a change

test("what he asked, the plan, the code and the steps are folded, and a code change is drawn only when it's opened", async () => {
  const job = waits(CARD, { job: "The clock goes dark at six", plan: "# First\n- look", diff: "-six\n+ten" });
  const page = await opened(job, { steps: { [ID]: [RUNNING({ output: "x" })] } });
  for (const id of ["asked-fold", "plan-fold", "code-fold", "steps-fold"]) {
    assert.equal(sees(page, id), true, id);
    assert.ok(new RegExp(`<details [^>]*id="${id}"`).test(HTML), id);
  }
  for (const id of ["job-asked", "steps-title"]) assert.equal(sees(page, id), false, id);
  assert.equal(page.nodes["asked-text"].textContent, "The clock goes dark at six");
  assert.ok(page.parsed.some((html) => html.includes("First") && html.includes("<li>look</li>")));
  assert.equal(page.nodes["steps-fold-title"].textContent, "Steps (1)");
  assert.equal(page.nodes.steps.parentNode, page.nodes["steps-fold"]);
  assert.ok(HTML.includes("Code changes"));
  assert.equal(page.nodes["code-text"].textContent, "");
  page.nodes["code-fold"].open = true;
  await page.nodes["code-fold"].fire("toggle");
  assert.equal(page.nodes["code-text"].textContent, "-six\n+ten");
  // Kept up to date while it's open.
  page.state.jobs[ID] = { ...job, diff: "-six\n+eleven" };
  await page.polls()[0].run();
  assert.equal(page.nodes["code-text"].textContent, "-six\n+eleven");
  // What isn't there has no fold, and another job starts with them shut.
  page.state.jobs[OTHER] = change(OTHER);
  await hashTo(page, OTHER);
  assert.equal(page.nodes["code-fold"].open, false);
  for (const id of ["plan-fold", "code-fold", "steps-fold"]) assert.equal(sees(page, id), false, id);
  // And a look opened after a change has its parts back.
  page.state.jobs[THIRD] = summary(THIRD);
  await hashTo(page, THIRD);
  assert.equal(sees(page, "change"), false);
  assert.equal(page.nodes.steps.parentNode, page.nodes["look-steps"]);
  for (const id of ["job-found", "steps-title"]) assert.equal(sees(page, id), true, id);
});

test("a plan or a code change which was cut says so", async () => {
  const page = await opened(change(ID, { plan: "p", plan_cut: true, diff: "d", diff_cut: true }));
  assert.match(page.nodes["plan-text"].children.at(-1).textContent, /first 20,000 characters/);
  assert.match(page.nodes["code-cut"].textContent, /first 100,000 characters/);
  assert.equal(sees(page, "code-cut"), true);
});

test("markup from the helper is drawn as text", async () => {
  const markup = '<img src=x onerror="alert(1)"><script>1</script>';
  const question = await opened(waits({ ...QUESTION, text: markup, options: [markup] }), { on: { answer: "done" } });
  assert.equal(question.nodes["question-text"].textContent, markup);
  assert.equal(question.nodes["question-options"].children[0].textContent, markup);
  await question.nodes["question-options"].children[0].fire("click");
  assert.equal(question.nodes.told.textContent, `You answered: "${markup}". The job continues.`);
  const card = await opened(waits({ ...CARD, project: markup, was: markup, now: markup, tests: markup, also: [markup] },
    { job: markup, about: markup, plan: markup, diff: markup }));
  assert.deepEqual(partsOf(card), [["Project", markup], ["Before", markup], ["After", markup], ["Tests", markup], ["Also going live", [markup]]]);
  assert.equal(card.nodes["asked-text"].textContent, markup);
  card.nodes["code-fold"].open = true;
  await card.nodes["code-fold"].fire("toggle");
  assert.equal(card.nodes["code-text"].textContent, markup);
  assert.ok(card.parsed.length && card.parsed.every((html) => !html.includes("<img") && !html.includes("<script")));
});

// Where it can only be read, and Stop

test("at an address where nothing can be said of a change it can be read, and says where to go", async () => {
  const page = await opened(waits(CARD, { acts: false }));
  // Put it live is a link away from Nova, so it is there as well.
  assert.equal(page.nodes.elsewhere.textContent, "To request changes or reject it, open Nova's page at its Tailscale address.");
  for (const id of ["elsewhere", "card-about", "put-live"]) assert.equal(sees(page, id), true, id);
  for (const id of ["not-right", "drop", "claude-ask", "stop"]) assert.equal(sees(page, id), false, id);
  const question = await opened(waits(QUESTION, { acts: false }));
  assert.equal(sees(question, "question-text"), true);
  assert.equal(sees(question, "question-answers"), false);
  assert.equal(question.nodes.elsewhere.textContent, "View only. To act on it, open Nova's page at its Tailscale address.");
  // Nor is the line asked for there.
  const stopped = await opened(change(ID, { status: "stopped", stage: "", acts: false }));
  assert.deepEqual(said(stopped), []);
  assert.equal(sees(stopped, "elsewhere"), false);
});

test("the stop of a change is given longer than a look's, as it ends what is running first", async () => {
  for (const [job, limit] of [[change(ID), 30000], [summary(ID, { status: "running" }), 8000]]) {
    const page = await opened(job, { stop: () => new Promise(() => {}) });
    const before = new Set(page.live());
    page.nodes.stop.fire("click");
    await Promise.resolve();
    assert.deepEqual(page.live().filter((timer) => !before.has(timer)).map((timer) => timer.ms), [limit]);
  }
});

test("while a change is being stopped nothing else can be said of it, and a stop which wasn't heard from isn't known", async () => {
  let release;
  const page = await opened(waits(QUESTION), { stop: () => new Promise((resolve, reject) => { release = reject; }) });
  const stopped = page.nodes.stop.fire("click");
  for (const id of ["question-answers", "claude-ask"]) assert.equal(sees(page, id), false, id);
  assert.equal(sees(page, "stop"), true);
  await page.nodes["question-options"].children[0].fire("click");
  assert.deepEqual(said(page).map(([path]) => path), ["/api/jobs/stop"]);
  // Nor does a look which came meanwhile, and which Nova answered before she had the stop, bring it back.
  await page.polls()[0].run();
  assert.equal(page.nodes.stop.textContent, "Stopping...");
  release(new Error("gone"));
  await stopped;
  const UNHEARD = "No reply, so it may not have stopped.";
  assert.equal(page.nodes["stop-said"].textContent, UNHEARD);
  assert.equal(sees(page, "question-answers"), true);
  // Said for as long as the job stands so.
  await page.polls()[0].run();
  assert.equal(page.nodes["stop-said"].textContent, UNHEARD);
  page.state.jobs[ID] = change(ID);
  await page.polls()[0].run();
  assert.equal(page.nodes["stop-said"].textContent, "");
  // And again for the next, though the job had moved on by the time it was read.
  const second = page.nodes.stop.fire("click");
  page.state.jobs[ID] = change(ID, { stage: "checking" });
  release(new Error("gone"));
  await second;
  assert.equal(page.nodes["stop-said"].textContent, UNHEARD);
});

test("a change is being stopped for as long as Nova says so, and never beside going live", async () => {
  const page = await opened(change(ID), { stop: () => {
    page.state.jobs[ID] = change(ID, { stopping: true });
    return { body: { success: true, message: "Stopped." } };
  } });
  await page.nodes.stop.fire("click");
  await page.polls()[0].run();
  const stopIs = () => [page.nodes.stop.textContent, page.nodes.stop.disabled, sees(page, "stop")];
  assert.deepEqual(stopIs(), ["Stopping...", true, true]);
  assert.equal(sees(page, "claude-ask"), false);
  // The stop didn't get there in the end, and the job goes on.
  page.state.jobs[ID] = change(ID);
  await page.polls()[0].run();
  assert.deepEqual(stopIs(), ["Stop", false, true]);
  assert.equal(sees(page, "claude-ask"), true);
  // Or it went live first, which Nova hears of only with her next try.
  await page.nodes.stop.fire("click");
  page.state.jobs[ID] = change(ID, { stage: "going_live", stopping: true });
  await page.polls()[0].run();
  assert.equal(page.nodes.waiting.textContent, "Going live now. It can't be stopped at this point.");
  assert.equal(sees(page, "stop"), false);
});

test("a change Nova is stopping already says so as it's opened, and nothing else can be pressed", async () => {
  // Told by voice, on another screen, or here before a reload.
  for (const [job, gone] of [[waits(QUESTION, { stopping: true }), "question-answers"], [waits(CARD, { stopping: true }), "card-acts"],
    [change(ID, { stopping: true }), "sure"]]) {
    const page = await opened(job);
    const stopIs = () => [page.nodes.stop.textContent, page.nodes.stop.disabled, sees(page, "stop")];
    assert.deepEqual(stopIs(), ["Stopping...", true, true]);
    for (const id of [gone, "claude-ask"]) assert.equal(sees(page, id), false, id);
    await page.nodes.stop.fire("click");
    assert.deepEqual(said(page), []);
    // Until Nova says that it isn't any more, or it has ended.
    page.state.jobs[ID] = { ...job, stopping: false };
    await page.polls()[0].run();
    assert.equal(page.nodes.stop.textContent, "Stop");
    assert.equal(sees(page, "claude-ask"), true);
    page.state.jobs[ID] = { ...job, stopping: true };
    await page.polls()[0].run();
    assert.deepEqual(stopIs(), ["Stopping...", true, true]);
    page.state.jobs[ID] = change(ID, { status: "stopped", stage: "" });
    page.state.on = { "take-over": "ended" };
    await page.polls()[0].run();
    assert.equal(sees(page, "stop"), false);
  }
});

// What he can have open as the job is told to stop by voice, by its button and the button which sends it.
for (const [what, job, button, box, yesTo] of [
  ["Reject this change?", waits(CARD), "drop", "sure", "sure-yes"],
  ["Continue in Claude", change(ID), "claude-ask", "sure", "sure-yes"],
  ["Request changes, with nothing written", waits(CARD), "not-right", "why-box", "why-send"],
  ["Request changes, with something written", waits(CARD), "not-right", "why-box", "why-send"],
]) {
  test(`what he has open closes once the job is told to stop by voice: ${what}`, async () => {
    const written = what.endsWith("something written");
    const page = await opened(job);
    await page.nodes[button].fire("click");
    if (written) {
      page.nodes.why.value = "Too bright";
      await page.nodes.why.fire("input");
    }
    assert.equal(sees(page, box), true);
    page.state.jobs[ID] = { ...job, stopping: true };
    await page.polls()[0].run();
    assert.equal(page.nodes.stop.textContent, "Stopping...");
    assert.equal(sees(page, box), false, "the box is still there");
    // What he wrote isn't sent, and he's told so. There's nothing to say of a question he hadn't answered.
    const isTold = () => sees(page, "told") && page.nodes.told.textContent;
    const words = written && "The job is stopping, so this wasn't sent.";
    assert.equal(isTold(), words);
    // So it is for as long as that is under way, and a press which was on its way to the box sends nothing.
    await later(page, yesTo);
    await page.polls()[0].run();
    assert.deepEqual([said(page), isTold()], [[], words]);
    // If that stop came to nothing he can do it again, with his words still there.
    page.state.jobs[ID] = job;
    await page.polls()[0].run();
    assert.deepEqual([isTold(), sees(page, box), sees(page, button)], [false, false, true]);
    await page.nodes[button].fire("click");
    assert.equal(sees(page, box), true);
    if (written) assert.equal(page.nodes.why.value, "Too bright");
  });
}

test("a stop which wasn't heard from, and which Nova has, is only said to be under way", async () => {
  const page = await opened(change(ID), { stop: () => {
    page.state.jobs[ID] = change(ID, { stopping: true });
    return Promise.reject(new Error("gone"));
  } });
  await page.nodes.stop.fire("click");
  assert.equal(page.nodes.stop.textContent, "Stopping...");
  assert.equal(page.nodes["stop-said"].textContent, "");
});

test("that a new card comes isn't said any more once he has told it to stop", async () => {
  const page = await opened(waits(CARD), { on: { again: () => {
    page.state.jobs[ID] = change(ID);
    return "done";
  } }, stop: () => {
    page.state.jobs[ID] = change(ID, { stopping: true });
    return { body: { success: true, message: "Stopped." } };
  } });
  await DO.again.press(page);
  assert.equal(page.nodes.told.textContent, "Sent. You'll get a new version to approve.");
  await page.nodes.stop.fire("click");
  assert.equal(page.nodes.stop.textContent, "Stopping...");
  assert.equal(sees(page, "told"), false);
  // Nor if it's by voice that he has.
  const voice = await opened(waits(CARD), { on: { again: () => {
    voice.state.jobs[ID] = change(ID);
    return "done";
  } } });
  await DO.again.press(voice);
  voice.state.jobs[ID] = change(ID, { stopping: true });
  await voice.polls()[0].run();
  assert.equal(sees(voice, "told"), false);
});

test("coming back to the page asks how a card stands at once", async () => {
  const page = await opened(waits(CARD));
  page.sandbox.document.visibilityState = "hidden";
  await Promise.all(page.documentListeners.visibilitychange.map((listener) => listener()));
  assert.equal(page.live().length, 0);
  page.state.jobs[ID] = change(ID, { stage: "going_live" });
  page.sandbox.document.visibilityState = "visible";
  await Promise.all(page.documentListeners.visibilitychange.map((listener) => listener()));
  assert.equal(page.nodes["job-meta"].children[0].textContent, "Going live");
  assert.equal(sees(page, "card"), false);
  // It goes on asking while a job waits for him, as while one runs.
  assert.equal(page.polls().length, 1);
});
