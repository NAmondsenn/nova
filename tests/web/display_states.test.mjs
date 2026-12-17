// The clock display's Home and what it says of itself - see voice_assistant/web/display.js.
//
// The page's scripts are run in a context of their own, display-gestures.js then display.js,
// over a small stand-in for the page, as display_lights.test.mjs does: timers which run when
// a test moves the clock on, a long poll a test can answer or drop, and a first state which
// can be kept from coming at all. Only small strings, numbers and booleans are compared,
// never the stand-in's nodes.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const web = (name) => readFileSync(new URL(`../../voice_assistant/web/${name}`, import.meta.url), "utf8");
const GESTURES = web("display-gestures.js");
const SCRIPT = web("display.js");
const HTML = web("display.html");

const KEY = "k".repeat(43);

// An element, as far as the page's script uses one.
class Node {
  constructor(id) {
    this.id = id;
    this.textContent = "";
    this.hidden = false;
    this.className = "";
    this.style = {};
    this.attributes = new Map();
    const classes = new Set();
    this.classes = classes;
    this.classList = {
      add: (name) => classes.add(name),
      remove: (name) => classes.delete(name),
      contains: (name) => classes.has(name),
      toggle(name, force) {
        if (force === undefined ? !classes.has(name) : force) classes.add(name);
        else classes.delete(name);
      },
    };
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
  }

  replaceChildren() {}

  append() {}

  // Each stand-in node is a leaf, so it holds only itself.
  contains(other) {
    return other === this;
  }

  getBoundingClientRect() {
    return { left: 0, top: 0, width: 0, height: 0 };
  }
}

// An event, tomorrow at ten on the clock the tests run on.
const EVENT = { title: "Lab session", start: "2026-11-17T10:00", all_day: false };

// What Nova's state says, with whatever a test changes laid over it.
const nova = (changes = {}) => ({
  version: 1, now: 1795010880, utc_offset: 0, connected: true, nova: "idle", heard: "", muted: false,
  weather: null, events: [], music: null, volume: null, background: null, brightness: 80, home_after: 60,
  lights: [], set_up: { weather: true, calendar: true }, page: "0123456789ab",
  ...changes,
});

// Lets every promise waiting to run, run.
const settle = () => new Promise((resolve) => setImmediate(resolve));

// The page over a stand-in, Nova's first state being `first` - or never coming, for null.
// Each element starts hidden or not as the page's HTML has it.
// `answer(path, body)` is what Nova says to anything the page sends - {status, data}, or
// an Error for Nova out of reach.
//
// `key` is the one kept from last time, or null for none; `refused` has Nova turn it down;
// `hash` is the address's, and `storage` stands in for localStorage.
async function clock({ first = nova(), answer = () => ({ status: 200, data: {} }), key = KEY, refused = false,
  hash = "", storage = { getItem: () => key, setItem() {} } } = {}) {
  const nodes = new Map();
  const listeners = {};
  const sent = [];
  const timers = new Map();
  let timerId = 0;
  let now = 0;
  let version = first ? first.version : 1;
  // The state Nova has now, which a page asking afresh - back after Nova was lost - is given.
  let latest = first;
  let reloads = 0;
  // The long poll Nova is holding, if the page has asked.
  let poll = null;
  const document = {
    hidden: false,
    getElementById(id) {
      if (!nodes.has(id)) {
        const made = new Node(id);
        // Hidden from the start as the page's own HTML has it.
        const tag = new RegExp(`<[^>]*id="${id}"[^>]*>`).exec(HTML);
        made.hidden = Boolean(tag && / hidden[ >]/.test(tag[0]));
        nodes.set(id, made);
      }
      return nodes.get(id);
    },
    createElement: () => new Node(""),
    querySelectorAll: () => [],
    addEventListener(kind, listener) {
      (listeners[kind] ||= []).push(listener);
    },
  };
  const fetch = async (path, options) => {
    if (refused) return { ok: false, status: 401, json: async () => null };
    if (path === "/display/api/state") {
      if (!latest) return new Promise(() => {});
      const given = latest;
      return { ok: true, status: 200, json: async () => given };
    }
    if (path.startsWith("/display/api/state?")) {
      return new Promise((resolve, reject) => {
        poll = { resolve, reject };
      });
    }
    const body = JSON.parse(options.body);
    sent.push({ path, ...body });
    const said = await answer(path, body);
    if (said instanceof Error) throw said;
    return { ok: said.status >= 200 && said.status < 300, status: said.status, json: async () => said.data };
  };
  const context = vm.createContext({
    document,
    addEventListener() {},
    location: { hash, pathname: "/display", search: "", reload: () => { reloads += 1; } },
    history: { replaceState() {} },
    localStorage: storage,
    performance: { now: () => now },
    fetch,
    AbortController,
    setTimeout(run, after = 0) {
      timerId += 1;
      timers.set(timerId, { run, at: now + after });
      return timerId;
    },
    clearTimeout(id) {
      timers.delete(id);
    },
    console,
  });
  // The page's window is its global, which display-gestures.js leaves NovaGestures on.
  context.window = context;
  vm.runInContext(GESTURES, context, { filename: "display-gestures.js" });
  vm.runInContext(SCRIPT, context, { filename: "display.js" });
  await settle();
  const node = (id) => document.getElementById(id);
  const fire = (kind, target, x = 100, y = 100) => {
    const finger = { identifier: 1, clientX: x, clientY: y };
    const event = { target, touches: kind === "touchend" ? [] : [finger], changedTouches: [finger], preventDefault() {} };
    for (const listener of listeners[kind] || []) listener(event);
  };
  // Moves the clock on, running whichever timers have come due - each once, as the page's
  // own tick sets the next going as it runs.
  const later = (ms) => {
    now += ms;
    for (const [id, timer] of [...timers]) {
      if (timer.at <= now && timers.delete(id)) timer.run();
    }
  };
  return {
    sent,
    node,
    later,
    // What an element says, or null while it's hidden.
    says: (id) => (node(id).hidden ? null : node(id).textContent),
    reloads: () => reloads,
    // A volume button pressed, as the kiosk app passes it to the page.
    volume: (direction) => context.novaVolume(direction),
    // A finger put down on the page and left there, and lifted again.
    down(target = node("time")) {
      fire("touchstart", target);
    },
    up(target = node("time")) {
      fire("touchend", target);
    },
    // A finger held on the page for a while, then lifted.
    async hold(ms = 1000) {
      fire("touchstart", node("time"));
      later(ms);
      await settle();
      fire("touchend", node("time"));
      await settle();
    },
    // Nova answering the long poll with a new state, or dropping it.
    async push(changes) {
      version += 1;
      latest = nova({ ...changes, version });
      const given = latest;
      poll.resolve({ ok: true, status: 200, json: async () => given });
      await settle();
    },
    async drop() {
      poll.reject(new Error("gone"));
      await settle();
    },
  };
}

// Home's empty words

test("before Nova's first answer, Home's tiles and Now playing say nothing", () => {
  // The page's own HTML, as the clock draws it before display.js has had a state to show.
  for (const id of ["no-weather", "no-next", "no-later", "no-events", "nothing-playing"]) {
    const tag = new RegExp(`<[^>]*id="${id}"[^>]*>`).exec(HTML)[0];
    assert.match(tag, / hidden[ >]/, id);
  }
});

test("with the weather and the calendar set up but empty, Home says so once", async () => {
  const page = await clock();
  assert.equal(page.says("no-weather"), "No weather");
  assert.equal(page.says("no-next"), "Nothing coming up");
  // Later doesn't say it again.
  assert.equal(page.node("no-later").hidden, true);
  assert.equal(page.says("no-events"), "Nothing coming up.");
  assert.equal(page.node("nothing-playing").hidden, false);
});

test("with one event, Later says there's nothing after it", async () => {
  const page = await clock({ first: nova({ events: [EVENT] }) });
  assert.equal(page.says("no-next"), null);
  assert.equal(page.says("no-later"), "Nothing coming up");
});

test("with no Home Assistant or calendar, each tile says what isn't set up, in place", async () => {
  const page = await clock({ first: nova({ set_up: { weather: false, calendar: false } }) });
  assert.equal(page.says("no-weather"), "Not set up");
  assert.equal(page.says("no-next"), "No calendar");
  assert.equal(page.node("no-later").hidden, true);
  assert.equal(page.says("no-events"), "No calendar is set up.");
  // And back to the usual words once they are.
  await page.push({});
  assert.equal(page.says("no-weather"), "No weather");
  assert.equal(page.says("no-next"), "Nothing coming up");
});

test("a brain from before it said what's set up is taken to have both", async () => {
  const before = nova();
  delete before.set_up;
  const page = await clock({ first: before });
  assert.equal(page.says("no-weather"), "No weather");
  assert.equal(page.says("no-next"), "Nothing coming up");
});

// Why a touch did nothing

test("a hold Nova turns down says why for two seconds, then goes", async () => {
  const page = await clock({ answer: () => ({ status: 200, data: { listening: false } }) });
  await page.hold();
  assert.deepEqual(page.sent.map((each) => each.action), ["start", "end"]);
  assert.equal(page.says("why"), "Nova's busy right now.");
  page.later(1900);
  assert.equal(page.says("why"), "Nova's busy right now.");
  page.later(200);
  assert.equal(page.says("why"), null);
});

test("a hold that starts Nova listening says nothing", async () => {
  const page = await clock({ answer: () => ({ status: 200, data: { listening: true } }) });
  await page.hold();
  assert.equal(page.says("why"), null);
});

test("a hold with the satellite away, or Nova out of reach, says that", async () => {
  const away = await clock({ first: nova({ connected: false }), answer: () => ({ status: 200, data: { listening: false } }) });
  await away.hold();
  assert.equal(away.says("why"), "The satellite isn't connected.");
  const gone = await clock({ answer: () => new Error("gone") });
  await gone.hold();
  assert.equal(gone.says("why"), "Couldn't reach Nova.");
});

test("a volume press Nova turns down says why, by what Nova answered", async () => {
  const said = [[409, "The satellite isn't connected."], [429, "Too many tries. Try again in a minute."],
    [401, "Nova didn't accept this clock's password."], [500, "Nova couldn't do that."]];
  for (const [status, why] of said) {
    const page = await clock({ answer: () => ({ status, data: null }) });
    page.volume("up");
    await settle();
    assert.equal(page.says("why"), why);
  }
  const gone = await clock({ answer: () => new Error("gone") });
  gone.volume("down");
  await settle();
  assert.equal(gone.says("why"), "Couldn't reach Nova.");
});

test("a volume press that works shows the volume and says nothing", async () => {
  const page = await clock({ answer: () => ({ status: 200, data: { category: "general", percent: 40 } }) });
  page.volume("up");
  await settle();
  assert.equal(page.says("why"), null);
  assert.equal(page.node("volume").hidden, false);
});

test("why is never said over Nova's blob, and goes when the blob comes", async () => {
  const over = await clock({ first: nova({ nova: "speaking" }), answer: () => ({ status: 409, data: null }) });
  over.volume("up");
  await settle();
  assert.equal(over.says("why"), null);
  const page = await clock({ answer: () => ({ status: 409, data: null }) });
  page.volume("up");
  await settle();
  assert.equal(page.says("why"), "The satellite isn't connected.");
  await page.push({ nova: "listening" });
  assert.equal(page.says("why"), null);
});

// What the clock calls things

test("a clock with no password says where it's made", async () => {
  const page = await clock({ key: null });
  assert.equal(page.says("message-text"), "This clock has no password");
  assert.equal(page.says("message-more"), "Add the clock on Nova's settings page, under Clock displays, then open "
    + "the address it gives in the clock's kiosk app.");
});

test("a password Nova turns down says what to do", async () => {
  const page = await clock({ refused: true });
  assert.equal(page.says("message-text"), "Nova didn't accept this clock's password");
  assert.equal(page.says("message-more"), "Give it a new password on Nova's settings page, under Clock displays, then "
    + "open the new address in the clock's kiosk app.");
});

test("Nova out of reach is said as the settings page says it", () => {
  assert.match(HTML, /<span id="offline"[^>]*>Can't reach Nova<\/span>/);
});

// A page left running across an update

// A light, for a finger to be down on.
const LIGHT = { id: "light.desk", name: "Desk light", on: false, brightness: null, dims: true, reachable: true };

test("a page Nova's been updated since reloads itself, once", async () => {
  const page = await clock();
  await page.push({});
  assert.equal(page.reloads(), 0);
  await page.push({ page: "ba9876543210" });
  // Not until the newer page has been named for a minute.
  page.later(30000);
  assert.equal(page.reloads(), 0);
  page.later(31000);
  assert.equal(page.reloads(), 1);
  await page.push({ page: "ba9876543210", heard: "again" });
  page.later(1100);
  assert.equal(page.reloads(), 1);
});

test("it never reloads mid-hold, and does once the finger lifts", async () => {
  const page = await clock({ answer: () => ({ status: 200, data: { listening: true } }) });
  page.down();
  page.later(500);
  await settle();
  assert.deepEqual(page.sent.map((each) => each.action), ["start"]);
  await page.push({ page: "ba9876543210" });
  page.later(61000);
  assert.equal(page.reloads(), 0);
  page.up();
  await settle();
  page.later(1100);
  assert.equal(page.reloads(), 1);
});

test("it never reloads with a finger on a light, nor before the light's answer", async () => {
  let answered;
  const page = await clock({ first: nova({ lights: [LIGHT] }), answer: () => new Promise((resolve) => {
    answered = resolve;
  }) });
  page.down(page.node("light-0"));
  await page.push({ lights: [LIGHT], page: "ba9876543210" });
  assert.equal(page.reloads(), 0);
  page.later(80);
  page.up(page.node("light-0"));
  page.later(61000);
  assert.deepEqual(page.sent.map((each) => each.on), [true]);
  assert.equal(page.reloads(), 0);
  answered({ status: 200, data: { on: true, brightness: null } });
  await settle();
  page.later(1100);
  assert.equal(page.reloads(), 1);
});

test("it never reloads while Nova's on it, or a line says why", async () => {
  const page = await clock({ first: nova({ nova: "speaking" }) });
  await page.push({ nova: "speaking", page: "ba9876543210" });
  page.later(61000);
  assert.equal(page.reloads(), 0);
  await page.push({ page: "ba9876543210" });
  assert.equal(page.reloads(), 1);
  const refused = await clock({ answer: () => ({ status: 409, data: null }) });
  refused.volume("up");
  await settle();
  await refused.push({ page: "ba9876543210" });
  assert.equal(refused.reloads(), 0);
  refused.later(61000);
  refused.later(1100);
  assert.equal(refused.reloads(), 1);
});

test("a brain which doesn't say its page's hash never reloads it", async () => {
  const before = nova();
  delete before.page;
  const page = await clock({ first: before });
  await page.push({ page: undefined });
  page.later(61000);
  assert.equal(page.reloads(), 0);
});

test("Nova lost while its blob is up never reloads the page until it's been back a minute", async () => {
  const page = await clock({ first: nova({ nova: "speaking" }) });
  await page.push({ nova: "speaking", page: "ba9876543210" });
  page.later(61000);
  assert.equal(page.reloads(), 0);
  // Nova goes: the blob is drawn away, but the page doesn't reload at a brain that's down.
  await page.drop();
  page.later(1100);
  assert.equal(page.reloads(), 0);
  // Asked again after the first wait, and answered as Nova has it now.
  page.later(1000);
  await settle();
  await page.push({ page: "ba9876543210" });
  page.later(30000);
  assert.equal(page.reloads(), 0);
  page.later(31000);
  assert.equal(page.reloads(), 1);
});

test("a newer page named once, then the page's own again, never reloads it", async () => {
  const page = await clock();
  await page.push({ page: "ba9876543210" });
  page.later(30000);
  await page.push({ page: "0123456789ab" });
  page.later(61000);
  assert.equal(page.reloads(), 0);
  // Named again, the minute starts afresh.
  await page.push({ page: "ba9876543210" });
  page.later(30000);
  assert.equal(page.reloads(), 0);
});

test("a clock whose storage throws keeps the page, as a reload would lose its password", async () => {
  const refuses = () => {
    throw new Error("storage is off");
  };
  const page = await clock({ hash: `#key=${KEY}`, storage: { getItem: refuses, setItem: refuses } });
  // The password from the address works for as long as the page runs.
  await page.push({ page: "ba9876543210" });
  page.later(61000);
  assert.equal(page.reloads(), 0);
});
