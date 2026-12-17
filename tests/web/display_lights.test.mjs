// The clock display's light buttons on Home - see voice_assistant/web/display.js and
// docs/decisions/0045.
//
// The page's scripts are run in a context of their own, display-gestures.js then display.js,
// over a small stand-in for the page, as display_mic.test.mjs does - but with timers which
// run when a test moves the clock on, a long poll a test can answer, and answers which can
// be kept waiting, as the buttons' drags and races need. Only small strings, numbers and
// booleans are compared, never the stand-in's nodes.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const web = (name) => readFileSync(new URL(`../../voice_assistant/web/${name}`, import.meta.url), "utf8");
const GESTURES = web("display-gestures.js");
const SCRIPT = web("display.js");

const KEY = "k".repeat(43);

// Where each button is on the clock's screen, as display.css puts them.
const BOXES = { "light-0": { left: 520, top: 300, width: 250, height: 65 }, "light-1": { left: 520, top: 385, width: 250, height: 65 } };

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
    return BOXES[this.id] || { left: 0, top: 0, width: 0, height: 0 };
  }
}

// A light as Nova's state has it - the desk light, on at 60%, unless a test says otherwise.
const light = (changes = {}) => ({
  id: "light.desk", name: "Desk light", on: true, brightness: 60, dims: true, reachable: true, ...changes,
});
const LAMP = { id: "light.lamp", name: "Floor lamp", on: false, brightness: null, dims: false };

// What Nova's state says, with whatever a test changes laid over it.
const nova = (changes = {}) => ({
  version: 1, now: 1795010880, utc_offset: 0, connected: true, nova: "idle", heard: "", muted: false,
  weather: null, events: [], music: null, volume: null, background: null, brightness: 80, home_after: 60,
  lights: [light()],
  ...changes,
});

// Lets every promise waiting to run, run.
const settle = () => new Promise((resolve) => setImmediate(resolve));

// An answer kept waiting until a test lets it go.
function waiting() {
  let go;
  const promise = new Promise((resolve) => {
    go = resolve;
  });
  return { promise, go };
}

// The page over a stand-in, Nova's first state being `first`. `answer(body)` is what Nova
// says to a button - {status, data}, a promise of one, or an Error for Nova out of reach.
async function clock({ first = nova(), answer = (body) => ({ status: 200, data: { on: body.on ?? true, brightness: body.brightness ?? null } }) } = {}) {
  const nodes = new Map();
  const listeners = {};
  const sent = [];
  const timers = new Map();
  let timerId = 0;
  let now = 0;
  let version = first.version;
  // The long poll Nova is holding, if the page has asked.
  let poll = null;
  const document = {
    hidden: false,
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, new Node(id));
      return nodes.get(id);
    },
    createElement: () => new Node(""),
    querySelectorAll: () => [],
    addEventListener(kind, listener) {
      (listeners[kind] ||= []).push(listener);
    },
  };
  const fetch = async (path, options) => {
    if (path === "/display/api/state") return { ok: true, status: 200, json: async () => first };
    if (path.startsWith("/display/api/state?")) {
      return new Promise((resolve, reject) => {
        poll = { resolve, reject };
      });
    }
    const body = JSON.parse(options.body);
    sent.push({ path, method: options.method, key: options.headers.Authorization, ...body });
    const said = await answer(body);
    if (said instanceof Error) throw said;
    return { ok: said.status === 200, status: said.status, json: async () => said.data };
  };
  const context = vm.createContext({
    document,
    addEventListener() {},
    location: { hash: "", pathname: "/display", search: "" },
    history: { replaceState() {} },
    localStorage: { getItem: () => KEY, setItem() {} },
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
  const fire = (kind, target, x, y) => {
    const finger = { identifier: 1, clientX: x, clientY: y };
    const event = { target, touches: kind === "touchend" ? [] : [finger], changedTouches: [finger], preventDefault() {} };
    for (const listener of listeners[kind] || []) listener(event);
  };
  // Moves the clock on, running whichever timers have come due - the hold's, say.
  const later = (ms) => {
    now += ms;
    for (const [id, timer] of [...timers]) {
      if (timer.at <= now && timers.delete(id)) timer.run();
    }
  };
  const button = (index) => document.getElementById(`light-${index}`);
  return {
    sent,
    button,
    later,
    // Any other node of the page, by its id.
    node: (id) => document.getElementById(id),
    // What a button shows: whether it's there, its words, how full it is and how it's drawn.
    shown(index = 0) {
      const node = button(index);
      return {
        hidden: node.hidden,
        name: document.getElementById(`light-${index}-name`).textContent,
        says: document.getElementById(`light-${index}-state`).textContent,
        fill: document.getElementById(`light-${index}-fill`).style.transform,
        on: node.classes.has("on"),
      };
    },
    home: () => [...document.getElementById("home").classes].sort().join(" "),
    // The line saying why a touch did nothing, or null while there's none - the stand-in's
    // nodes aren't hidden until the page hides them, as the page's own HTML has it.
    why: () => (document.getElementById("why").hidden ? null : document.getElementById("why").textContent || null),
    // Which page is open.
    page: () => ["home", "coming-up", "now-playing"].find((id) => !document.getElementById(id).hidden),
    // A quick tap on a node, a button or anything else.
    tap(target = button(0)) {
      fire("touchstart", target, 600, 330);
      later(80);
      fire("touchend", target, 600, 330);
      later(1000);
    },
    // A finger put down on a button at one x and slid to another, not yet lifted.
    slide(from, to, index = 0) {
      fire("touchstart", button(index), from, 330);
      later(100);
      fire("touchmove", button(index), (from + to) / 2, 331);
      later(100);
      fire("touchmove", button(index), to, 332);
    },
    move(x, y, index = 0) {
      later(100);
      fire("touchmove", button(index), x, y);
    },
    lift(x, index = 0, y = 332) {
      later(100);
      fire("touchend", button(index), x, y);
      later(1000);
    },
    // A finger put down on a node and left there, and lifted again.
    down(target = button(0)) {
      fire("touchstart", target, 600, 330);
      later(80);
    },
    up(target = button(0)) {
      fire("touchend", target, 600, 330);
      later(1000);
    },
    press(target, ms) {
      fire("touchstart", target, 600, 330);
      later(ms);
      fire("touchend", target, 600, 330);
    },
    // Nova answering the long poll with a new state, or dropping it.
    async push(changes) {
      version += 1;
      poll.resolve({ ok: true, status: 200, json: async () => nova({ ...changes, version }) });
      await settle();
    },
    async drop() {
      poll.reject(new Error("gone"));
      await settle();
    },
  };
}

test("with no lights, Home is as it was", async () => {
  const page = await clock({ first: nova({ lights: [] }) });
  assert.equal(page.shown(0).hidden, true);
  assert.equal(page.shown(1).hidden, true);
  assert.equal(page.home(), "");
  // A brain from before the buttons says nothing of lights at all.
  const before = nova();
  delete before.lights;
  assert.equal((await clock({ first: before })).shown(0).hidden, true);
});

test("each of the room's lights has a button saying how it's set", async () => {
  const page = await clock({ first: nova({ lights: [light(), light(LAMP)] }) });
  assert.deepEqual(page.shown(0), { hidden: false, name: "Desk light", says: "On · 60%", fill: "scaleX(0.6)", on: true });
  assert.deepEqual(page.shown(1), { hidden: false, name: "Floor lamp", says: "Off", fill: "scaleX(0)", on: false });
  assert.equal(page.home(), "has-lights");
  assert.equal(page.button(0).classes.has("lamp"), false);
  assert.equal(page.button(1).classes.has("lamp"), true);
});

test("one light has the whole space, and one which only switches is full when on", async () => {
  const page = await clock({ first: nova({ lights: [light({ dims: false, brightness: null })] }) });
  assert.equal(page.home(), "has-lights one-light");
  assert.deepEqual(page.shown(0), { hidden: false, name: "Desk light", says: "On", fill: "scaleX(1)", on: true });
  assert.equal(page.shown(1).hidden, true);
});

test("a light out of reach says so, and a tap on it does nothing", async () => {
  const page = await clock({ first: nova({ lights: [light({ on: false, brightness: null, reachable: false })] }) });
  assert.equal(page.shown().says, "Unavailable");
  assert.equal(page.button(0).classes.has("away"), true);
  page.tap();
  assert.equal(page.sent.length, 0);
  assert.equal(page.page(), "home");
});

test("a tap switches the light with the clock's key, shown before Nova answers", async () => {
  const page = await clock();
  page.tap();
  assert.deepEqual(page.sent, [{ path: "/display/api/light", method: "POST", key: `Bearer ${KEY}`, id: "light.desk", on: false }]);
  assert.deepEqual(page.shown(), { hidden: false, name: "Desk light", says: "Off", fill: "scaleX(0)", on: false });
  await settle();
  assert.equal(page.shown().says, "Off");
  // A tap on a button is the light's, not a page turn.
  assert.equal(page.page(), "home");
});

test("a tap on a light that's off switches it on", async () => {
  const page = await clock({ first: nova({ lights: [light({ on: false, brightness: null })] }) });
  page.tap();
  assert.equal(page.sent[0].on, true);
  assert.equal(page.shown().says, "On");
  await settle();
  await page.push({ lights: [light({ brightness: 45 })] });
  assert.deepEqual(page.shown(), { hidden: false, name: "Desk light", says: "On · 45%", fill: "scaleX(0.45)", on: true });
});

test("Nova's answer never undoes a newer state", async () => {
  const held = waiting();
  const page = await clock({ first: nova({ lights: [light({ on: false, brightness: null })] }), answer: () => held.promise });
  page.tap();
  // The state with the light on arrives before the answer to the tap does.
  await page.push({ lights: [light({ brightness: 45 })] });
  held.go({ status: 200, data: { on: true, brightness: null } });
  await settle();
  assert.equal(page.shown().says, "On · 45%");
});

test("a tap Nova or Home Assistant turns down, or can't hear, is put back, saying why for two seconds", async () => {
  const answers = [[{ status: 502, data: null }, "Couldn't reach Home Assistant."],
    [{ status: 404, data: null }, "Nova couldn't do that."], [{ status: 409, data: null }, "Home Assistant isn't set up."],
    [new Error("gone"), "Couldn't reach Nova."]];
  for (const [said, why] of answers) {
    const page = await clock({ answer: () => said });
    page.tap();
    assert.equal(page.shown().says, "Off");
    assert.equal(page.why(), null);
    await settle();
    assert.deepEqual(page.shown(), { hidden: false, name: "Desk light", says: "On · 60%", fill: "scaleX(0.6)", on: true });
    assert.equal(page.why(), why);
    page.later(2000);
    assert.equal(page.why(), null);
  }
});

test("a light change that works says nothing", async () => {
  const page = await clock();
  page.tap();
  await settle();
  assert.equal(page.why(), null);
});

test("a second tap waits for the first's answer, so they reach Home Assistant in order", async () => {
  const answers = [waiting(), waiting()];
  let asked = 0;
  const page = await clock({ answer: () => answers[asked++].promise });
  page.tap();
  page.tap();
  await settle();
  // Shown at once, as each wants - but only the first is on its way.
  assert.equal(page.shown().says, "On · 60%");
  assert.deepEqual(page.sent.map((each) => each.on), [false]);
  answers[0].go({ status: 200, data: { on: false, brightness: null } });
  await settle();
  await settle();
  assert.deepEqual(page.sent.map((each) => each.on), [false, true]);
  // The first's answer doesn't show while the second is asked.
  assert.equal(page.shown().says, "On · 60%");
  answers[1].go({ status: 200, data: { on: true, brightness: null } });
  await settle();
  assert.equal(page.shown().says, "On · 60%");
  assert.equal(page.shown().on, true);
});

test("taps overtaken while they wait are never sent - only the last", async () => {
  const answers = [waiting(), waiting()];
  let asked = 0;
  const page = await clock({ answer: () => answers[asked++].promise });
  page.tap();
  page.tap();
  page.tap();
  assert.equal(page.shown().says, "Off");
  answers[0].go({ status: 200, data: { on: false, brightness: null } });
  await settle();
  await settle();
  assert.deepEqual(page.sent.map((each) => each.on), [false, false]);
  answers[1].go({ status: 200, data: { on: false, brightness: null } });
  await settle();
  assert.equal(page.shown().says, "Off");
});

test("each button waits only on itself", async () => {
  const held = waiting();
  const page = await clock({ first: nova({ lights: [light(), light(LAMP)] }), answer: () => held.promise });
  page.tap(page.button(0));
  page.tap(page.button(1));
  await settle();
  assert.deepEqual(page.sent.map((each) => each.id), ["light.desk", "light.lamp"]);
});

test("a button which becomes another light's under the finger does nothing", async () => {
  const page = await clock({ first: nova({ lights: [light(), light(LAMP)] }) });
  page.down(page.button(0));
  // A light whose name comes first is added to the room, so the desk light moves down one.
  await page.push({ lights: [light({ id: "light.arch", name: "Arch light" }), light()] });
  page.up(page.button(0));
  await settle();
  assert.equal(page.sent.length, 0);
  assert.equal(page.shown(0).name, "Arch light");
  assert.equal(page.page(), "home");
  // The same for a drag.
  page.slide(540, 707.5);
  await page.push({ lights: [light(), light(LAMP)] });
  page.lift(707.5);
  await settle();
  assert.equal(page.sent.length, 0);
  assert.equal(page.shown(0).says, "On · 60%");
});

test("a drag along a light sets how bright it is, the fill following the finger", async () => {
  const page = await clock();
  page.slide(540, 707.5);
  assert.equal(page.shown().fill, "scaleX(0.75)");
  assert.equal(page.shown().says, "On · 75%");
  assert.equal(page.sent.length, 0);
  page.lift(645);
  assert.deepEqual(page.sent, [{ path: "/display/api/light", method: "POST", key: `Bearer ${KEY}`, id: "light.desk", brightness: 50 }]);
  assert.equal(page.shown().says, "On · 50%");
  await settle();
  assert.equal(page.shown().fill, "scaleX(0.5)");
  assert.equal(page.page(), "home");
});

test("a drag which wanders is still a drag, set to where the fill was left", async () => {
  const page = await clock();
  // Along to 25%, then back and down a little - nearer the start than it's far from its line.
  page.slide(540, 582.5);
  page.move(560, 360);
  assert.equal(page.shown().fill, "scaleX(0.16)");
  page.lift(560, 0, 360);
  assert.deepEqual(page.sent.map((each) => each.brightness), [16]);
  assert.equal(page.shown().says, "On · 16%");
});

test("a drag switches a light that's off on, at where the finger lifts", async () => {
  const page = await clock({ first: nova({ lights: [light({ on: false, brightness: null })] }) });
  page.slide(540, 582.5);
  page.lift(582.5);
  assert.equal(page.sent[0].brightness, 25);
  assert.equal(page.shown().on, true);
});

test("a state arriving while a finger drags leaves the fill under the finger", async () => {
  const page = await clock();
  page.slide(540, 707.5);
  await page.push({ lights: [light({ brightness: 20 })] });
  assert.equal(page.shown().fill, "scaleX(0.75)");
  assert.equal(page.shown().says, "On · 75%");
  page.lift(707.5);
  assert.equal(page.sent[0].brightness, 75);
});

test("a drag along a light which only switches does nothing, and turns no page", async () => {
  const page = await clock({ first: nova({ lights: [light({ dims: false, brightness: null })] }) });
  page.slide(700, 540);
  assert.equal(page.shown().fill, "scaleX(1)");
  page.lift(540);
  assert.equal(page.sent.length, 0);
  assert.equal(page.page(), "home");
});

test("a finger held on a button never makes Nova listen", async () => {
  const page = await clock();
  page.press(page.button(0), 1500);
  await settle();
  assert.equal(page.sent.length, 0);
  assert.equal(page.shown().says, "On · 60%");
  // Held anywhere else, it does.
  page.press(new Node("time"), 1500);
  await settle();
  await settle();
  assert.deepEqual(page.sent.map((each) => each.action), ["start", "end"]);
});

test("with Nova out of reach the buttons do nothing, and turn no page", async () => {
  const page = await clock();
  await page.drop();
  page.tap();
  page.slide(540, 707.5);
  assert.equal(page.shown().fill, "scaleX(0.6)");
  page.lift(707.5);
  assert.equal(page.sent.length, 0);
  assert.equal(page.page(), "home");
});

test("with Nova out of reach the buttons are greyed, keep their words, and come back with it", async () => {
  const page = await clock({ first: nova({ lights: [light(), light(LAMP)] }) });
  assert.equal(page.button(0).classes.has("away"), false);
  await page.drop();
  assert.deepEqual([page.button(0).classes.has("away"), page.button(1).classes.has("away")], [true, true]);
  assert.equal(page.shown(0).says, "On · 60%");
  assert.equal(page.shown(1).says, "Off");
  // Asked again after the first wait, and answered.
  page.later(2000);
  await settle();
  await page.push({ lights: [light(), light(LAMP)] });
  assert.deepEqual([page.button(0).classes.has("away"), page.button(1).classes.has("away")], [false, false]);
});

test("while Nova's blob shows, a touch on a button is the page's", async () => {
  const page = await clock({ first: nova({ nova: "listening" }) });
  page.tap();
  assert.equal(page.sent.length, 0);
  assert.equal(page.page(), "coming-up");
});

test("a tap anywhere else still turns the page, and switches nothing", async () => {
  const page = await clock({ first: nova({ lights: [light(), light(LAMP)] }) });
  page.tap(new Node("time"));
  assert.equal(page.page(), "coming-up");
  assert.equal(page.sent.length, 0);
});

test("the second button works the second light", async () => {
  const page = await clock({ first: nova({ lights: [light(), light(LAMP)] }) });
  page.tap(page.button(1));
  assert.deepEqual(page.sent.map((each) => [each.id, each.on]), [["light.lamp", true]]);
  assert.equal(page.shown(1).says, "On");
  assert.equal(page.shown(0).says, "On · 60%");
});

// A light's colour

// How a button is coloured: its fill, and its icon's ground and drawing.
const coloured = (page, index = 0) => {
  const icon = page.node(`light-${index}-icon`).style;
  return [page.node(`light-${index}-fill`).style.backgroundColor || "", icon.backgroundColor || "", icon.color || ""];
};

test("a light set to a colour fills and lights its button in it", async () => {
  const page = await clock({ first: nova({ lights: [light({ colour: [255, 82, 206] }), light(LAMP)] }) });
  assert.deepEqual(coloured(page, 0), ["rgba(255, 82, 206, 0.5)", "rgba(255, 82, 206, 0.28)", "rgb(255, 125, 218)"]);
  // One with no colour keeps the page's own pale fill and amber.
  assert.deepEqual(coloured(page, 1), ["", "", ""]);
  assert.equal(page.shown(0).says, "On · 60%");
});

test("the colour goes when the light is switched off, and follows a new one", async () => {
  const page = await clock({ first: nova({ lights: [light({ colour: [255, 82, 206] })] }) });
  page.tap();
  assert.deepEqual(coloured(page), ["", "", ""]);
  await settle();
  await page.push({ lights: [light({ colour: [0, 0, 255] })] });
  assert.deepEqual(coloured(page), ["rgba(0, 0, 255, 0.5)", "rgba(0, 0, 255, 0.28)", "rgb(64, 64, 255)"]);
  await page.push({ lights: [light({ colour: null })] });
  assert.deepEqual(coloured(page), ["", "", ""]);
});

test("a drag keeps the light's colour under the finger", async () => {
  const page = await clock({ first: nova({ lights: [light({ colour: [255, 82, 206] })] }) });
  page.slide(540, 707.5);
  assert.equal(coloured(page)[0], "rgba(255, 82, 206, 0.5)");
  assert.equal(page.shown().fill, "scaleX(0.75)");
});

test("a colour which isn't three numbers is no colour", async () => {
  for (const colour of ["red", [255, 82], [255, "82", 206], [255, 82, 206, 1], [300, -5, 82.6], {}]) {
    const page = await clock({ first: nova({ lights: [light({ colour })] }) });
    const drawn = coloured(page);
    if (Array.isArray(colour) && colour.length === 3 && colour.every((part) => typeof part === "number")) {
      // Kept to what a colour can be.
      assert.deepEqual(drawn, ["rgba(255, 0, 83, 0.5)", "rgba(255, 0, 83, 0.28)", "rgb(255, 64, 126)"]);
    } else {
      assert.deepEqual(drawn, ["", "", ""]);
    }
  }
});
