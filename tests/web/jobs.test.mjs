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
const SCRIPT = web("jobs.js");
const HTML = web("jobs.html");
const STYLE = web("jobs.css");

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
function standIn(answers, hash = "") {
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
      const answer = await answers(path, options);
      return { ok: answer.status === undefined || (answer.status >= 200 && answer.status < 300), status: answer.status ?? 200, json: async () => answer.body };
    },
    setTimeout: (run, ms) => {
      // One which has run is spent, as a real one is.
      const timer = { ms, cleared: false, run: () => { timer.cleared = true; return run(); } };
      timers.push(timer);
      return timer;
    },
    clearTimeout: (timer) => { if (timer) timer.cleared = true; },
    encodeURIComponent, decodeURIComponent, Array, String, Date, Number, Promise, Object, Map, Set, Math, JSON,
  };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(NOTE, sandbox);
  vm.runInNewContext(SCRIPT, sandbox);
  const live = () => timers.filter((timer) => !timer.cleared);
  return { nodes, timers, live, calls, parsed, location, sandbox, page: sandbox.NovaJobs, documentListeners,
           ready: sandbox.NovaJobs.ready };
}

const summary = (id, more = {}) => ({ id, job: `Look into ${id.slice(0, 2)}`, about: "the thing", status: "done",
  asked_at: AT, started_at: AT + 1, finished_at: AT + 90, cost_pounds: 0.2, say: "Fine.", ...more });
const LISTED = (jobs, more = {}) => ({ set_up: true, reachable: true, jobs, spent_today: 0.45, spent_week: 1.2, ...more });
const rowsOf = (nodes) => nodes.list.children.map((row) => row.dataset.id);

test("a cost is in pounds, in pence under a pound, and under 1p for less than a penny", () => {
  const { page } = standIn(() => ({ body: LISTED([]) }));
  assert.equal(page.money(0.004), "under 1p");
  assert.equal(page.money(0.01), "1p");
  assert.equal(page.money(0.236), "24p");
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
  assert.equal(page.nodes.spent.textContent, "Spent today 45p · past 7 days £1.20");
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
        steps: [{ at: AT, what: "<i>step</i>", source: "x", ok: true, output: HOSTILE },
          { at: AT + 1, what: "Another", source: "x", ok: false, output: "y".repeat(20000) }] } };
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

test("nothing overlaps: an ask still out holds the next back", async () => {
  let release = null;
  let held = false;
  const page = standIn((path) => {
    if (held) return new Promise((resolve) => { release = () => resolve({ body: LISTED([summary(ID, { status: "running" })]) }); });
    return { body: LISTED([summary(ID, { status: "running" })]) };
  });
  await page.ready;
  held = true;
  const slow = page.live()[0].run();
  await Promise.resolve();
  const during = page.calls.length;
  // Another comes due while the first is out.
  await page.page.refresh();
  assert.equal(page.calls.length, during);
  held = false;
  release();
  await slow;
  // The one held back was made once the first ended, not at the same time.
  assert.equal(page.calls.length, during + 1);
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

test("a view asked for while one is out is drawn when that one ends, and a late answer never draws over it", async () => {
  let release = null;
  let hold = true;
  const page = standIn((path) => {
    if (hold) {
      hold = false;
      return new Promise((resolve) => { release = () => resolve({ body: LISTED([summary(OTHER)]) }); });
    }
    if (path.startsWith("/api/jobs/job")) return { body: { ...summary(ID), full: "Mine.", steps: [] } };
    return { body: LISTED([summary(ID), summary(OTHER)]) };
  });
  const first = page.ready;
  await Promise.resolve();
  page.location.hash = `#${ID}`;
  const second = page.page.show();
  release();
  await first;
  await second;
  assert.equal(page.nodes.main.dataset.view, "job");
  assert.deepEqual(rowsOf(page.nodes), [ID, OTHER]);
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
