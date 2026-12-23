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

  append(...nodes) {
    this.text = "";
    for (const node of nodes) {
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

  addEventListener(kind, listener) {
    (this.listeners[kind] ||= []).push(listener);
  }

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
    encodeURIComponent, decodeURIComponent, Array, String, Number, Promise, Object, Map, Set, Math, JSON, AbortController,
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
  return { nodes, timers, live, polls, clock, calls, parsed, location, sandbox, page: sandbox.NovaJobs, documentListeners,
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
    ["Waiting", "Looking into it", "Done", "Couldn't finish", "Reached its limit", "Stopped"]);
  assert.equal(page.statusWords("<b>x</b>"), "Unclear");
  assert.equal(page.statusWords("constructor"), "Unclear");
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
  assert.deepEqual(first.children[0].children[1].children.map((one) => one.textContent), ["Looking into it", "14:50", "under 1p"]);
  // With nothing it is about, what was asked.
  assert.equal(second.children[0].children[0].textContent, `Look into ${OTHER.slice(0, 2)}`);
  assert.deepEqual(second.children[0].children[1].children.map((one) => one.textContent), ["Reached its limit", "14:50", "£1.50"]);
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
    [LISTED([], { reachable: false }), /Can't reach your helper/]]) {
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
  assert.match(page.nodes.notice.textContent, /Can't reach your helper/);
  down = false;
  await page.page.refresh();
  assert.equal(page.nodes.notice.hidden, true);
});

test("a login not let in, or not logged in, is told so", async () => {
  const page = standIn(() => ({ status: 401, body: {} }));
  await page.ready;
  assert.match(page.nodes.message.textContent, /Log in first/);
  const other = standIn(() => ({ status: 403, body: {} }));
  await other.ready;
  assert.match(other.nodes.message.textContent, /isn't let in/);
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
  assert.equal(page.nodes["job-found"].textContent, "It's still looking. Nothing to show yet.");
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
  assert.equal(page.nodes["job-notice"].textContent, "There's no such job.");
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
  assert.equal(details.children[1].textContent, "It sent nothing back.");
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
  assert.equal(page.nodes["job-found"].textContent, "Opening...");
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
  assert.match(page.nodes.notice.textContent, /Can't reach your helper/);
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
  assert.match(page.nodes["stop-said"].textContent, /may or may not have stopped/);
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
  assert.match(page.nodes["job-notice"].textContent, /Can't reach your helper, or it doesn't accept its key/);
  // Above the job, not under its steps, so a phone shows it first.
  assert.ok(HTML.indexOf('id="job-notice"') < HTML.indexOf('id="job"'));
  assert.ok(HTML.indexOf('id="job-notice"') < HTML.indexOf('id="steps"'));
  down = false;
  await page.polls()[0].run();
  assert.equal(page.nodes["job-notice"].hidden, true);
  // And the page's whole-page words say it too.
  const gone = standIn(() => ({ status: 500, body: {} }));
  await gone.ready;
  assert.match(gone.nodes.message.textContent, /doesn't accept its key/);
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
  assert.match(page.nodes.message.textContent, /Log in first/);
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

test("steps left out say how many there were, or that they are the first 200 when the number isn't known", async () => {
  const steps = (count) => Array.from({ length: count }, (_, number) => RUNNING({ what: `Step ${number}`, output: "x" }));
  const known = standIn((path) => (path.startsWith("/api/jobs/job")
    ? { body: { ...summary(ID), full: "x", steps: steps(200), steps_total: 340 } } : { body: LISTED([summary(ID)]) }), `#${ID}`);
  await known.ready;
  assert.equal(known.nodes["steps-title"].textContent, "Steps (200 of 340)");
  const unknown = standIn((path) => (path.startsWith("/api/jobs/job")
    ? { body: { ...summary(ID), full: "x", steps: steps(200) } } : { body: LISTED([summary(ID)]) }), `#${ID}`);
  await unknown.ready;
  assert.equal(unknown.nodes["steps-title"].textContent, "Steps (the first 200)");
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
  assert.equal(first.children[1].textContent, "It sent nothing back.");
  const last = page.nodes.steps.children[1].children[0];
  last.open = true;
  await last.fire("toggle");
  assert.equal(last.children[1].textContent, "Still running.");
  // A third arrives: the second is no longer the last, so it stops saying so.
  state.steps[ID] = [...state.steps[ID], RUNNING({ what: "Three", at: AT + 9 })];
  await page.polls()[0].run();
  assert.deepEqual(stepTimes(page), ["14:50", "14:50", "Running, 14:50"]);
  assert.equal(last.children[1].textContent, "It sent nothing back.");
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
  assert.match(page.nodes.notice.textContent, /Can't reach your helper/);
  // The page goes on asking, though nothing is going, until one gets through.
  assert.equal(page.polls().length, 1);
  failAfter = Infinity;
  clock.now += 3000;
  await page.polls()[0].run();
  assert.equal(page.nodes.notice.hidden, true);
  assert.equal(page.nodes.spent.textContent, "Spent today 40p · this month £1.24");
  assert.equal(page.live().length, 0);
});
