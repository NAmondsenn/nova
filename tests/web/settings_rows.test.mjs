// The settings page's rows made alive: what each row says, what needs attention, and search - see
// voice_assistant/web/settings.js, settings.html and settings_list.js.
//
// The page's scripts are run in a context of their own, settings_list.js then settings.js, over a
// small stand-in for the page: nodes which keep their children, classes and attributes and which
// the page's own selectors find, the sections the HTML names, and a fetch which answers as Nova
// would. Only small strings, numbers and booleans are compared, never the stand-in's nodes, as a
// failing comparison of those would print the whole tree.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const web = (name) => readFileSync(new URL(`../../voice_assistant/web/${name}`, import.meta.url), "utf8");
const LIST = web("settings_list.js");
const POUNDS = web("pounds.js");
const SCRIPT = web("settings.js");
const HTML = web("settings.html");
const STYLE = web("settings.css");

const BLOCKS = [...HTML.matchAll(/<div class="settings-of" data-settings="([a-z]+)"/g)].map((one) => one[1]);
const SECTION_IDS = ["status", "music", "clock", "devices", "batteries", "displays", "journeys", "football", "news", "article",
                     "calendars", "routines", "satellites", "setup", "approvals", "updates", "sound", "claude", "helper", "conversation", "phone", "plans", "notifications", "memory", "keys",
                     "else"];

// What has the focus, and the top-level nodes of the page now being tested - which is what a node
// is "connected" to.
let active = null;
let roots = new Set();

// One simple selector, as far as the page's own use: a tag, classes, attributes, and :active.
const SIMPLE = /^([a-z0-9]*)((?:\.[\w-]+)*)((?:\[[\w-]+(?:="[^"]*")?\])*)(:active)?$/;

// An element, as far as the page's script uses one.
class Node {
  constructor(tag) {
    this.tag = tag;
    this.id = "";
    this.text = "";
    this.children = [];
    this.parent = null;
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
    this.pressed = false;
    this.dataset = {};
    this.style = { setProperty() {} };
    this.listeners = {};
    this.attributes = new Map();
    this.classes = new Set();
    this.held = "";
    this.scrolled = null;
    this.classList = {
      add: (name) => this.classes.add(name),
      remove: (name) => this.classes.delete(name),
      contains: (name) => this.classes.has(name),
      toggle: (name, force) => {
        if (force === undefined ? !this.classes.has(name) : force) this.classes.add(name);
        else this.classes.delete(name);
      },
    };
  }

  get className() {
    return [...this.classes].join(" ");
  }

  set className(value) {
    this.classes = new Set(String(value).split(/\s+/).filter(Boolean));
  }

  get value() {
    return this.held;
  }

  set value(value) {
    this.held = String(value);
  }

  get parentElement() {
    return this.parent;
  }

  get isConnected() {
    let top = this;
    while (top.parent) top = top.parent;
    return roots.has(top);
  }

  get textContent() {
    return this.text + this.children.map((child) => child.textContent).join("");
  }

  set textContent(value) {
    this.text = String(value);
    this.release();
  }

  // Lets go of every child.
  release() {
    for (const child of this.children) child.parent = null;
    this.children = [];
  }

  append(...nodes) {
    this.children.push(...this.adopt(nodes));
  }

  replaceChildren(...nodes) {
    this.text = "";
    this.release();
    this.children = this.adopt(nodes);
  }

  adopt(nodes) {
    return nodes.map((node) => {
      const made = typeof node === "string" ? Object.assign(new Node("#text"), { text: node }) : node;
      if (made.parent && made.parent !== this) made.parent.children = made.parent.children.filter((one) => one !== made);
      made.parent = this;
      return made;
    });
  }

  remove() {
    if (this.parent) this.parent.children = this.parent.children.filter((one) => one !== this);
    this.parent = null;
  }

  cloneNode() {
    const copy = new Node(this.tag);
    copy.text = this.text;
    copy.children = this.children.map((child) => {
      const made = child.cloneNode();
      made.parent = copy;
      return made;
    });
    return copy;
  }

  addEventListener(kind, listener) {
    (this.listeners[kind] ||= []).push(listener);
  }

  setAttribute(name, value) {
    this.attributes.set(name, String(value));
  }

  getAttribute(name) {
    return this.attributes.has(name) ? this.attributes.get(name) : null;
  }

  removeAttribute(name) {
    this.attributes.delete(name);
  }

  closest(selector) {
    for (let node = this; node; node = node.parent) if (node.matches(selector)) return node;
    return null;
  }

  matches(selector) {
    return selector.split(",").some((part) => {
      const found = SIMPLE.exec(part.trim());
      if (!found) throw new Error(`The stand-in can't match ${part}`);
      const [, tag, classes, attributes, pressed] = found;
      if (tag && this.tag !== tag) return false;
      if (classes.split(".").filter(Boolean).some((name) => !this.classes.has(name))) return false;
      for (const one of attributes.match(/\[[^\]]+\]/g) || []) {
        const [, name, value] = /\[([\w-]+)(?:="([^"]*)")?\]/.exec(one);
        const held = value === undefined ? Boolean(this[name] || this.attributes.has(name)) : this.getAttribute(name) === value;
        if (!held) return false;
      }
      return !pressed || this.pressed;
    });
  }

  querySelectorAll(selector) {
    return descendants(this).filter((one) => one.matches(selector));
  }

  querySelector(selector) {
    // The page's play button has its icon's <use> under it, which the stand-in doesn't draw.
    return this.querySelectorAll(selector)[0] || (selector === "use" ? new Node("use") : null);
  }

  contains(other) {
    return other === this || descendants(this).includes(other);
  }

  focus() {
    active = this;
  }

  blur() {
    if (active === this) active = null;
  }

  scrollIntoView(how) {
    this.scrolled = how.block;
  }
}

// Every node under one, in order.
function descendants(node) {
  return node.children.flatMap((child) => [child, ...descendants(child)]);
}

// What /api/state says, with nothing in it.
const STATE = {
  wake_word: "Hey Nova", muted: false, satellites: [], satellites_unreadable: false, satellite: null,
  status: { reply_ms: null, replies: 0, started: 1700000000, speech_to_text: "ready", ntfy: null, problems: [] },
  volumes: {}, clock: { timers: [], alarms: [] }, memories: [], routines: [],
  displays: { port: 0, list: [] }, keys: [], settings: [], settings_problem: "", restart_needed: false, page: "one",
  journeys: null,
};

// The labels Nova gives the settings these tests use, as settings_page.EDITABLE has them: a search
// has to find a setting by what a person reads, and by its key, not by a label made from it.
const LABELS = {
  "ntfy.quiet_from": "Quiet hours start at",
  "ntfy.quiet_until": "Quiet hours end at",
  "journeys.buffer_minutes": "Minutes to spare when working out when to leave",
  "web_search.enabled": "Search the web when it needs to",
  "news.bbc": "Headlines from the BBC",
  "news.sky": "Headlines from Sky News",
  "news.guardian": "Headlines from the Guardian",
  "music.player": "What plays the music",
  "conversation.enabled": "Conversations can be started",
  "conversation.talk_over": "What cuts in on a reply",
  "wrapped.enabled": "Make a Wrapped of your listening",
  "clean_check.enabled": "Keep clean songs out of the library",
  "usage.daily_limit": "Daily spending alert, in pounds",
};
const labelOf = (key) => LABELS[key] || assert.fail(`No label for ${key}: copy it from EDITABLE`);

// A setting as /api/state gives one, with made-up values.
const timeOf = (key, value) => ({ key, label: labelOf(key), used: "Used straight away", kind: "text", value,
                                  form: "time" });
const number = (key, value) => ({ key, label: labelOf(key), used: "Used straight away", kind: "number", value,
                                  form: "number", min: 0, max: 100, whole: true });
const yesNo = (key, value) => ({ key, label: labelOf(key), used: "Used straight away", kind: "yes/no", value });

// What the other loads say, with nothing the matter.
const MUSIC = { available: true, now: null, playlists: [], spotify: { signed_in: true } };
const HOME = { available: false };
const BATTERIES = { available: true, also_send_when_said: false, devices: [] };
const FOOTBALL = { available: false, message: "Home Assistant isn't connected." };
const CALENDARS = { available: false, message: "Google isn't set up." };

// A song playing, as /api/music says it.
const playing = (track, artist = "Artist") => ({ ...MUSIC, now: { track, artist, album: "", playing: true, cover: null,
                                                                   duration: 0, position: 0 } });

// A battery as /api/batteries gives one.
const battery = (name, level, more = {}) => ({ id: name.toLowerCase(), name, level, charging: false, stale: null,
                                                kind: "mobile", enabled: true, marks: [15, 5], default_marks: [15, 5],
                                                send_to_phone: false, changed: false, ...more });

// The page's scripts over a stand-in page. `answers` is what Nova says to each ask, or null for an
// ask which fails.
function page(answers = {}) {
  roots = new Set();
  const made = new Map();
  const blocks = new Map(BLOCKS.map((id) => [id, Object.assign(new Node("div"), { hidden: true })]));
  for (const [id, block] of blocks) block.setAttribute("data-settings", id);
  const everything = () => [...roots].flatMap((root) => [root, ...descendants(root)]);
  const timers = [];
  const listeners = {};
  const document = {
    hidden: false,
    body: new Node("body"),
    get activeElement() {
      return active;
    },
    getElementById(id) {
      const found = everything().find((one) => one.id === id);
      if (found) return found;
      const node = Object.assign(new Node("div"), { id });
      made.set(id, node);
      roots.add(node);
      return node;
    },
    createElement: (tag) => new Node(tag),
    createElementNS: (namespace, tag) => new Node(tag),
    querySelector: (selector) => everything().find((one) => one.matches(selector)) || null,
    querySelectorAll: (selector) => everything().filter((one) => one.matches(selector)),
    addEventListener(kind, listener) {
      (listeners[kind] ||= []).push(listener);
    },
  };
  // Each section holds its settings' block, as the HTML has it, and the list its three parts.
  for (const id of SECTION_IDS) {
    const section = document.getElementById(`section-${id}`);
    if (blocks.has(id)) section.append(blocks.get(id));
  }
  document.getElementById("list").append(document.getElementById("attention"), document.getElementById("find"),
                                         document.getElementById("rows"));
  const given = { state: STATE, music: MUSIC, home: HOME, batteries: BATTERIES, football: FOOTBALL, calendars: CALENDARS,
                  ...answers };
  const window = { scrollY: 0, matchMedia: () => ({ matches: false, addEventListener() {} }), scrollTo() {},
                   addEventListener() {}, removeEventListener() {} };
  const answer = (body) => (body === null
    ? { ok: false, status: 500, json: async () => ({}), text: async () => "broken" }
    : { ok: true, status: 200, json: async () => body, text: async () => "" });
  const paths = { "/api/state": "state", "/api/music": "music", "/api/home": "home", "/api/batteries": "batteries",
                  "/api/football": "football", "/api/calendars": "calendars",
                  "/api/home-choices": "choices" };
  const context = vm.createContext({
    document,
    window,
    location: { hash: "", pathname: "/settings", search: "" },
    history: { state: null, pushState() {}, replaceState() {}, back() {} },
    // Timers are kept, not run, so what waits two seconds can be let go of without waiting them.
    setTimeout: (run, milliseconds) => timers.push({ run, milliseconds, live: true }),
    clearTimeout: (id) => {
      if (timers[id - 1]) timers[id - 1].live = false;
    },
    AbortController,
    console,
    Option: class extends Node {
      constructor(text, value) {
        super("option");
        this.textContent = text;
        this.value = value;
      }
    },
    async fetch(path) {
      if (path === "/api/login-state") return answer({ route: "direct", logged_in: true, password_set: true, page: "one" });
      return answer(path in paths ? given[paths[path]] : {});
    },
  });
  vm.runInContext(LIST, context);
  vm.runInContext(POUNDS, context);
  vm.runInContext(SCRIPT, context);
  active = null;
  context.setUpList();
  const node = (id) => document.getElementById(id);
  return {
    context,
    node,
    given,
    body: document.body,
    // Each of the loads, as the page asks for them.
    async loadAll() {
      await context.load();
      await context.loadMusic();
      await context.loadHome();
      await context.loadBatteries();
      await context.loadFootball();
      await context.loadCalendars();
    },
    block: (id) => blocks.get(id),
    // A row's line, as the row in the page has it.
    line: (id) => node(`line-${id}`).textContent,
    warns: (id) => node(`line-${id}`).classes.has("warn"),
    // The section rows in the page now, by their section's id, in order.
    rows: () => descendants(node("rows")).filter((one) => one.classes.has("row") && !one.classes.has("hit"))
      .map((one) => one.dataset.open),
    hits: () => descendants(node("rows")).filter((one) => one.classes.has("hit")),
    // The attention rows' words and their sections.
    attention: () => node("attention").children.map((one) => `${one.dataset.open}: ${one.textContent}`),
    async click(one) {
      await Promise.all((one.listeners.click || []).map((listener) => listener({})));
    },
    // Typing in the search box.
    type(text) {
      const box = node("find");
      box.value = text;
      for (const listener of box.listeners.input || []) listener({});
    },
    // A key pressed in the search box.
    press(key) {
      for (const listener of node("find").listeners.keydown || []) listener({ key });
    },
    // An event the browser sends the document.
    fire(kind) {
      for (const listener of listeners[kind] || []) listener({});
    },
    // What has the focus now.
    focused: () => active,
    // Let go of every timer which waits the time given.
    wait(milliseconds) {
      for (const one of timers) {
        if (one.live && one.milliseconds === milliseconds) {
          one.live = false;
          one.run();
        }
      }
    },
    // The page's own variables and what it makes from them.
    view: () => JSON.parse(vm.runInContext("JSON.stringify(currentView())", context)),
    set(code, value) {
      context.value = value;
      vm.runInContext(`${code} = value`, context);
    },
    get: (code) => vm.runInContext(code, context),
  };
}

// The same with one satellite the brain has heard from, as any house but a new one has: with none, the
// list's first attention row leads to Set-up, which the tests of the other rows are not about.
const HOUSE = { ...STATE, satellites: [{ name: "bedroom", spoken: "the Pi", connected: true, default: true, machine: "pi" }] };

// The words of what a stamp in the brain's log would say, for some minutes ago: "2026-11-18 14:05".
const stamp = (minutesAgo) => {
  const when = new Date(Date.now() - minutesAgo * 60000);
  const two = (number) => String(number).padStart(2, "0");
  return { time: `${when.getFullYear()}-${two(when.getMonth() + 1)}-${two(when.getDate())} ${two(when.getHours())}:${two(when.getMinutes())}`,
           clock: `${two(when.getHours())}:${two(when.getMinutes())}` };
};

test("the rows say how each thing is, the low battery in the warning colour, and what needs attention is above", async () => {
  const shown = page({ state: { ...HOUSE, restart_needed: true }, music: playing("Song"),
                       batteries: { ...BATTERIES, devices: [battery("Phone", 80), battery("Tablet", 14)] } });
  assert.equal(shown.line("music"), "");
  await shown.loadAll();
  assert.equal(shown.line("music"), "Song, Artist");
  assert.equal(shown.warns("music"), false);
  assert.equal(shown.line("batteries"), "Tablet at 14%");
  assert.equal(shown.warns("batteries"), true);
  assert.equal(shown.line("status"), "All well");
  assert.equal(shown.line("memory"), "Nothing remembered");
  assert.equal(shown.line("else"), "");
  assert.equal(shown.attention().join("|"), "status: Nova needs a restart to use what's been saved|batteries: Tablet is at 14%");
  const [restart, low] = shown.node("attention").children;
  assert.equal(restart.tag, "button");
  assert.equal(restart.classes.has("attention"), true);
  assert.equal(restart.classes.has("row"), true);
  await shown.click(low);
  assert.equal(shown.body.dataset.open, "batteries");
  await shown.click(restart);
  assert.equal(shown.body.dataset.open, "status");
});

test("a later state with nothing the matter takes the attention rows and the warning away", async () => {
  const shown = page({ state: { ...HOUSE, restart_needed: true },
                       batteries: { ...BATTERIES, devices: [battery("Tablet", 14)] } });
  await shown.loadAll();
  assert.equal(shown.node("attention").children.length, 2);
  shown.given.state = { ...HOUSE, restart_needed: false };
  shown.given.batteries = { ...BATTERIES, devices: [battery("Tablet", 80)] };
  await shown.context.load();
  await shown.context.loadBatteries();
  assert.equal(shown.node("attention").children.length, 0);
  assert.equal(shown.line("batteries"), "Tablet at 80%");
  assert.equal(shown.warns("batteries"), false);
});

test("an attention row which is still wanted is kept as it was, and keeps the focus", async () => {
  const shown = page({ state: { ...HOUSE, restart_needed: true },
                       batteries: { ...BATTERIES, devices: [battery("Tablet", 14)] } });
  await shown.loadAll();
  const [, low] = shown.node("attention").children;
  low.focus();
  // The restart is done, leaving the battery's row alone.
  shown.given.state = { ...HOUSE, restart_needed: false };
  await shown.context.load();
  assert.equal(shown.attention().join("|"), "batteries: Tablet is at 14%");
  assert.equal(shown.node("attention").children[0] === low, true);
  assert.equal(active === low, true);
});

test("a row being pressed is not redrawn, and is at the next load", async () => {
  const shown = page({ state: HOUSE, music: playing("Song") });
  await shown.loadAll();
  assert.equal(shown.line("music"), "Song, Artist");
  descendants(shown.node("rows")).find((one) => one.dataset.open === "status").pressed = true;
  shown.given.music = playing("Tune");
  shown.given.state = { ...HOUSE, restart_needed: true };
  await shown.context.loadMusic();
  await shown.context.load();
  assert.equal(shown.line("music"), "Song, Artist");
  assert.equal(shown.node("attention").children.length, 0);
  descendants(shown.node("rows")).find((one) => one.dataset.open === "status").pressed = false;
  await shown.context.loadMusic();
  assert.equal(shown.line("music"), "Tune, Artist");
  assert.equal(shown.attention().length, 1);
  // An attention row pressed holds the lines back too.
  shown.node("attention").children[0].pressed = true;
  shown.given.music = playing("Other");
  await shown.context.loadMusic();
  assert.equal(shown.line("music"), "Tune, Artist");
});

test("a load which fails leaves its row's line empty, and takes what hung on it from the attention", async () => {
  const shown = page({ state: HOUSE, music: { ...MUSIC, spotify: { signed_in: false } }, batteries: { ...BATTERIES, devices: [battery("Tablet", 14)] } });
  await shown.loadAll();
  assert.equal(shown.line("music"), "Nothing's playing");
  assert.equal(shown.attention().join("|"), "batteries: Tablet is at 14%|music: Sign in to Spotify");
  shown.given.music = null;
  await shown.context.loadMusic();
  assert.equal(shown.line("music"), "");
  assert.equal(shown.attention().join("|"), "batteries: Tablet is at 14%");
  // Thrown, not only refused.
  shown.given.music = playing("Song");
  await shown.context.loadMusic();
  assert.equal(shown.line("music"), "Song, Artist");
  shown.context.fetch = async () => {
    throw new Error("down");
  };
  await shown.context.loadMusic();
  await shown.context.loadBatteries();
  assert.equal(shown.line("music"), "");
  assert.equal(shown.line("batteries"), "");
  assert.equal(shown.attention().length, 0);
});

test("a state which can't be read says nothing, not All well, and then the old state is not shown as now", async () => {
  const shown = page({ state: { ...STATE, memories: ["a", "b"], routines: [{ id: "r", name: "Bedtime", phrases: ["bedtime"], at: "", repeat: "daily", steps: [],
                                                                  satellite: null }] } });
  await shown.loadAll();
  assert.equal(shown.line("status"), "All well");
  assert.equal(shown.line("memory"), "2 things remembered");
  assert.equal(shown.line("routines"), "1 routine");
  shown.given.state = null;
  await shown.context.load();
  for (const id of ["status", "memory", "routines", "clock", "satellites", "keys", "displays"]) {
    assert.equal(shown.line(id), "", id);
  }
  assert.equal(shown.view().loaded, false);
  // The other loads' lines stay, as theirs worked.
  assert.equal(shown.line("music"), "Nothing's playing");
});

test("the view's parts come from what each load said: the clock, the problems and the status tiles", async () => {
  const recent = stamp(5);
  const shown = page({ state: {
    ...HOUSE,
    clock: { timers: [{ id: 1, name: "10 minute timer", due_at: 1 }, { id: 2, name: "Leave for Work reminder", due_at: 2 },
                      { id: 3, name: "Tea reminder", due_at: 3 }], alarms: [{ id: 4, name: "7:00 AM alarm", due_at: 4 }] },
    status: { ...STATE.status, speech_to_text: "missing", ntfy: "not connected",
              problems: [{ time: recent.time, level: "error", message: "x" }, { time: "2026-01-01 00:00", level: "warning", message: "y" }] } } });
  await shown.context.load();
  const view = shown.view();
  assert.equal(JSON.stringify(view.clock), '{"timers":1,"reminders":2,"alarms":1}');
  assert.equal(shown.line("clock"), "1 timer, 2 reminders, 1 alarm");
  assert.equal(view.problems.map((one) => one.level).join(","), "problem,warning");
  assert.equal(view.problems[0].at, new Date(`${recent.time.replace(" ", "T")}:00`).getTime() / 1000);
  assert.equal(view.tiles.map((one) => `${one.name}:${one.good}`).join(","),
               "Running:true,Typical reply:true,Speech to text:false,Notifications:false");
  assert.equal(view.tiles[2].words, "Speech to text is missing");
  assert.equal(shown.line("status"), "Speech to text is missing");
  // With the tiles good, it is the problem in the last hour, at its time.
  shown.given.state = { ...HOUSE, status: { ...STATE.status, problems: [{ time: recent.time, level: "error", message: "x" }] } };
  await shown.context.load();
  assert.equal(shown.line("status"), `A problem at ${recent.clock}`);
  assert.equal(shown.attention().join("|"), `status: A problem at ${recent.clock}`);
  // A warning is not one.
  shown.given.state = { ...HOUSE, status: { ...STATE.status, problems: [{ time: recent.time, level: "warning", message: "y" }] } };
  await shown.context.load();
  assert.equal(shown.line("status"), "All well");
  assert.equal(shown.attention().length, 0);
});

test("ntfy set up only to send to the phone is on, not a connection it can't make", async () => {
  // With no alert topics nothing is listened to, which read as "Not connected" in red though every send worked.
  const shown = page({ state: { ...STATE, status: { ...STATE.status, ntfy: "sending" } } });
  await shown.context.load();
  const tile = shown.context.notifications("sending");
  assert.equal(`${tile.value}|${tile.detail}|${tile.mood}`, "On|Sends to your phone; no alert topics to read out|good");
  assert.equal(shown.view().tiles.map((one) => `${one.name}:${one.good}`).join(","),
               "Running:true,Typical reply:true,Speech to text:true,Notifications:true");
  assert.equal(shown.line("status"), "All well");
});

test("a battery is low as Nova would warn of it: warnings on, not charging, at or under its highest mark", async () => {
  const shown = page({ batteries: { ...BATTERIES, devices: [
    battery("A", 15), battery("B", 16), battery("C", 10, { charging: true }), battery("D", 10, { enabled: false }),
    battery("E", 5, { charging: null, marks: [5] }), battery("F", 40, { marks: [] })] } });
  await shown.context.loadBatteries();
  assert.equal(shown.view().batteries.map((one) => `${one.name}:${one.low}`).join(","),
               "A:true,B:false,C:false,D:false,E:true,F:false");
});

test("the lights, football, the sign-ins and the setting-based parts are read, and left out when they can't be", async () => {
  const shown = page({ state: { ...STATE, settings: [timeOf("ntfy.quiet_from", "23:00"), timeOf("ntfy.quiet_until", "07:00"),
                                                      yesNo("web_search.enabled", false), yesNo("news.bbc", true),
                                                      yesNo("news.sky", false), yesNo("news.guardian", true)] } });
  await shown.context.load();
  shown.set("home", { available: true, success: true, lights: [{ on: true }, { on: false }, { on: true }] });
  shown.set("worked.home", true);
  shown.set("football", { available: true, teams: [{}, {}] });
  shown.set("worked.football", true);
  shown.set("calendars", { available: true, signed_in: false });
  shown.set("worked.calendars", true);
  shown.set("music", { available: true, now: null, spotify: { signed_in: true } });
  shown.set("worked.music", true);
  shown.context.drawList();
  let view = shown.view();
  assert.equal(JSON.stringify(view.lights), '{"on":2,"total":3}');
  assert.equal(shown.line("devices"), "2 lights on");
  assert.equal(JSON.stringify(view.football), '{"teams":2}');
  assert.equal(`${view.google},${view.spotify}`, "out,in");
  assert.equal(shown.line("calendars"), "Sign in to Google");
  assert.equal(shown.warns("calendars"), true);
  assert.equal(JSON.stringify(view.quiet), '{"from":"23:00","until":"07:00"}');
  assert.equal(view.webSearch, false);
  assert.equal(shown.line("news"), "BBC and the Guardian");
  assert.equal(shown.line("notifications"), "Quiet from 23:00 to 07:00");
  assert.equal(shown.line("claude"), "Web search off");
  // The sign-in answers: Google not set up, Spotify not offered, and no night.
  shown.set("calendars", { available: false, message: "" });
  shown.set("music", { available: false });
  shown.given.state = { ...STATE, settings: [timeOf("ntfy.quiet_from", "07:00"), timeOf("ntfy.quiet_until", "07:00")] };
  await shown.context.load();
  view = shown.view();
  assert.equal(`${view.google},${view.spotify},${view.music},${view.quiet},${view.webSearch}`, "off,off,null,false,null");
  assert.equal(view.news, null);
  // A failed load of each is null, though what it held is still there.
  for (const part of ["home", "football", "calendars", "music"]) shown.set(`worked.${part}`, false);
  view = shown.view();
  assert.equal(`${view.lights},${view.football},${view.google},${view.spotify}`, "null,null,null,null");
  shown.context.drawList();
  assert.equal(`${shown.line("devices")}|${shown.line("football")}|${shown.line("calendars")}`, "||");
});

test("Devices with nothing to show says the brain's own reason, and how to connect Home Assistant when it gives none", async () => {
  const shown = page({ home: { available: false, message: "No satellite has been added yet. Add one under Satellites." } });
  await shown.context.load();
  await shown.context.loadHome();
  assert.equal(shown.node("lights").textContent, "No satellite has been added yet. Add one under Satellites.");
  shown.given.home = { available: false };
  await shown.context.loadHome();
  assert.equal(shown.node("lights").textContent,
               "This needs Home Assistant, which isn't set up. Add its address under Everything else, and its token under Keys.");
});

test("the Phone line is read from the two times, and left empty when they can't be known", async () => {
  const minutes = (key, value) => ({ key, label: key, used: "Used straight away", kind: "number", value });
  const settings = [minutes("phone.stop_minutes", 20), minutes("phone.walk_minutes", 90)];
  const shown = page({ state: { ...STATE, settings } });
  await shown.context.load();
  assert.equal(shown.line("phone"), "20 minutes for a stop, 90 for a walk");
  shown.given.state = { ...STATE, settings_problem: "line 3 is wrong", settings };
  await shown.context.load();
  assert.equal(shown.view().phone, null);
  assert.equal(shown.line("phone"), "");
});

test("the Conversation line is read from whether conversations are on and what cuts in, and left empty when they can't be known", async () => {
  const talkOver = { key: "conversation.talk_over", label: labelOf("conversation.talk_over"), used: "Used straight away",
                     kind: "text", value: "wake_word_or_press", choices: ["voice", "wake_word_or_press"] };
  const shown = page({ state: { ...STATE, settings: [yesNo("conversation.enabled", true), talkOver] } });
  await shown.context.load();
  assert.equal(`${shown.view().conversation.on},${shown.view().conversation.talkOver}`, "true,wake_word_or_press");
  assert.equal(shown.line("conversation"), "Conversations on, the wake word or a press cuts in");
  shown.given.state = { ...STATE, settings: [yesNo("conversation.enabled", false), talkOver] };
  await shown.context.load();
  assert.equal(shown.line("conversation"), "Conversations off");
  // Settings which can't be read are Nova's defaults, and say nothing of what is in use.
  shown.given.state = { ...STATE, settings_problem: "line 3 is wrong", settings: [yesNo("conversation.enabled", true), talkOver] };
  await shown.context.load();
  assert.equal(shown.view().conversation, null);
  assert.equal(shown.line("conversation"), "");
});

test("saved settings which can't be read leave the setting-based lines empty, as what is shown is Nova's own", async () => {
  const shown = page({ state: { ...HOUSE, settings_problem: "line 3 is wrong",
                                settings: [timeOf("ntfy.quiet_from", "23:00"), timeOf("ntfy.quiet_until", "07:00"), yesNo("web_search.enabled", true)] } });
  await shown.context.load();
  assert.equal(`${shown.line("notifications")}|${shown.line("claude")}`, "|");
  assert.equal(shown.attention().join("|"), "else: Nova can't read its saved settings");
});

test("the clock displays row says how many there are and nothing of connection, whatever the clock server is doing", async () => {
  const list = [{ id: "1", satellite: null }, { id: "2", satellite: "pc" }];
  const shown = page({ state: { ...STATE, displays: { port: 0, list } } });
  await shown.context.load();
  assert.equal(JSON.stringify(shown.view().displays), '{"total":2}');
  assert.equal(shown.line("displays"), "2 clock displays");
  // With its port on, or its satellites unreadable, no differently.
  shown.given.state = { ...STATE, satellites_unreadable: true, displays: { port: 8765, list: list.slice(0, 1) } };
  await shown.context.load();
  assert.equal(shown.line("displays"), "1 clock display");
  shown.given.state = { ...STATE, displays: { port: 0, list: [] } };
  await shown.context.load();
  assert.equal(shown.line("displays"), "None added");
  shown.given.state = null;
  await shown.context.load();
  assert.equal(shown.line("displays"), "");
});

test("the default satellite being away needs attention, and the volume, journeys and keys are read", async () => {
  const shown = page({ state: { ...STATE, satellites: [{ name: "bedroom", connected: false, default: true, travels: false, machine: "pi" }],
                                keys: [{ set: true }, { set: false }, { set: true }], journeys: { requests: 21, cap: 3000 },
                                memories: ["a"] } });
  await shown.context.load();
  assert.equal(shown.attention().join("|"), "satellites: Bedroom isn't connected");
  assert.equal(shown.line("satellites"), "0 of 1 connected");
  assert.equal(shown.line("keys"), "2 of 3 set");
  assert.equal(shown.line("journeys"), "21 of 3,000 journeys asked this month");
  shown.set("stateSaid", { ...STATE, volumes: { general: 60.4 } });
  assert.equal(shown.view().voice, 60);
  shown.set("stateSaid", { ...STATE, volumes: {} });
  assert.equal(shown.view().voice, null);
});

test("a music volume not known yet shows no number, and its slider still sets one", async () => {
  // Feishin says its volume only once it changes, so until then the brain says null for it.
  const shown = page({ state: { ...STATE, volumes: { general: 60, music: null } } });
  await shown.context.load();
  const tiles = shown.node("volumes").children;
  const music = tiles.find((tile) => tile.querySelector("input") && tile.querySelector("input").id === "volume-music");
  assert.equal(music.querySelector("output").textContent, "");
  const general = tiles.find((tile) => tile.querySelector("input").id === "volume-general");
  assert.equal(general.querySelector("output").textContent, "60%");
});

test("Journeys says how many journeys were asked of Google above its settings, and where its places come from under them", async () => {
  const shown = page({ state: { ...STATE, journeys: { requests: 21, cap: 3000 },
                                settings: [number("journeys.buffer_minutes", 10)] } });
  await shown.context.load();
  assert.equal(shown.node("journeys-used").textContent, "21 of 3,000 journeys asked of Google this month");
  assert.equal(shown.node("journeys-used").hidden, false);
  const parts = shown.block("journeys").children;
  assert.equal(parts[parts.length - 1].textContent, "Places are your zones in Home Assistant.");
  assert.equal(parts[parts.length - 1].classes.has("hint"), true);
  // Nothing to count, nothing said - and not an old count either.
  shown.given.state = { ...STATE, journeys: null, settings: [number("journeys.buffer_minutes", 10)] };
  await shown.context.load();
  assert.equal(shown.node("journeys-used").hidden, true);
  shown.given.state = { ...STATE, journeys: { requests: 3, cap: 10 } };
  await shown.context.load();
  assert.equal(shown.node("journeys-used").textContent, "3 of 10 journeys asked of Google this month");
  shown.given.state = null;
  await shown.context.load();
  assert.equal(shown.node("journeys-used").hidden, true);
});

// The section nodes get a few of their own words, as the page's HTML has: headings, labels,
// buttons and placeholders, one in each place, and some a search must pass over.
function withWords(shown) {
  const own = (id, tag, text, more = {}) => {
    const made = Object.assign(new Node(tag), more);
    made.textContent = text;
    shown.node(`section-${id}`).append(made);
    return made;
  };
  // The microphone's mute, a label and its switch in a row of a list, as the page has them.
  const microphone = own("satellites", "li", "");
  const mute = Object.assign(new Node("label"), { htmlFor: "mute" });
  mute.textContent = "Mute the microphone";
  const muteControl = Object.assign(new Node("input"), { id: "mute", type: "checkbox" });
  microphone.append(mute, muteControl);
  return {
    heading: own("status", "h3", "Recent problems"),
    microphone,
    mute,
    muteControl,
    loose: own("satellites", "label", "Loose label", { htmlFor: "" }),
    add: own("satellites", "button", "Add a satellite"),
    placeholder: own("satellites", "input", "", { type: "text", placeholder: "Its machine's name, e.g. bedroom" }),
    alarm: own("clock", "button", "Add alarm"),
    empty: own("clock", "button", ""),
    hiddenOne: Object.assign(own("music", "button", "Playing hidden"), { hidden: true }),
    insideHidden: (() => {
      const wrapper = Object.assign(own("music", "div", ""), { hidden: true });
      const inner = Object.assign(new Node("button"), { text: "Inside hidden" });
      wrapper.append(inner);
      return inner;
    })(),
    again: own("satellites", "button", "Add a satellite"),
  };
}

const QUIET = [timeOf("ntfy.quiet_from", "23:00"), timeOf("ntfy.quiet_until", "07:00")];

test("typing 'quiet hours' lists Notifications with both night settings as hits, which open it and mark the field", async () => {
  const shown = page({ state: { ...STATE, settings: QUIET } });
  await shown.loadAll();
  withWords(shown);
  shown.type("quiet hours");
  assert.equal(shown.rows().join(","), "notifications");
  assert.equal(shown.hits().map((one) => one.textContent).join("|"), "Quiet hours start at|Quiet hours end at");
  assert.equal(shown.hits()[0].tag, "button");
  // The row in the results has the line, as the list's own does.
  assert.equal(shown.line("notifications"), "Quiet from 23:00 to 07:00");
  await shown.click(shown.hits()[1]);
  assert.equal(shown.body.dataset.open, "notifications");
  const field = shown.node("setting-ntfy.quiet_until").closest(".field");
  assert.equal(field.classes.has("found"), true);
  assert.equal(field.scrolled, "center");
  assert.equal(shown.node("setting-ntfy.quiet_from").closest(".field").classes.has("found"), false);
  // For two seconds, and then not.
  shown.wait(2000);
  assert.equal(field.classes.has("found"), false);
  // The box's words are left in place, so going back is to the same results.
  assert.equal(shown.node("find").value, "quiet hours");
  assert.equal(shown.rows().join(","), "notifications");
});

test("emptying the box puts every row back, with the lines which changed while the results were shown", async () => {
  const shown = page({ state: { ...STATE, settings: QUIET }, music: playing("Song") });
  await shown.loadAll();
  const was = shown.node("rows").children[0];
  shown.type("quiet");
  assert.equal(shown.rows().length, 1);
  shown.given.music = playing("Tune");
  await shown.context.loadMusic();
  shown.type("   ");
  assert.equal(shown.rows().join(","), SECTION_IDS.join(","));
  assert.equal(shown.node("rows").children[0] === was, true);
  assert.equal(shown.line("music"), "Tune, Artist");
  assert.equal(shown.line("notifications"), "Quiet from 23:00 to 07:00");
  // A row's focus goes back to the one in the page now.
  assert.equal(shown.get("rowButtons.get('music')") === descendants(shown.node("rows")).find((one) => one.dataset.open === "music"), true);
});

test("a search with no match says so, and one of pattern characters throws nothing and finds nothing", async () => {
  const shown = page();
  await shown.loadAll();
  shown.type("zzz");
  assert.equal(shown.rows().length, 0);
  const none = shown.node("rows").children[0];
  assert.equal(none.tag, "p");
  assert.equal(none.textContent, "Nothing on this page matches that.");
  assert.equal(none.classes.has("note"), true);
  shown.type(".*(");
  assert.equal(shown.node("rows").children[0].textContent, "Nothing on this page matches that.");
  shown.type("[a-");
  assert.equal(shown.node("rows").children[0].textContent, "Nothing on this page matches that.");
  shown.type("");
  assert.equal(shown.rows().length, SECTION_IDS.length);
});

test("a search reads each section's own words from the page: headings, labels, buttons and placeholders", async () => {
  const shown = page({ state: { ...STATE, settings: QUIET } });
  await shown.loadAll();
  const words = withWords(shown);
  const found = (query) => {
    shown.type(query);
    return `${shown.rows().join(",")}: ${shown.hits().map((one) => one.textContent).join("|")}`;
  };
  assert.equal(found("recent"), "status: Recent problems");
  assert.equal(found("mute"), "satellites: Mute the microphone");
  assert.equal(found("machine's name"), "satellites: Its machine's name, e.g. bedroom");
  // The same words in two places are listed once.
  assert.equal(found("add a sat"), "satellites: Add a satellite");
  // A hidden button, one inside something hidden and an empty one aren't there.
  assert.equal(found("hidden"), ": ");
  assert.equal(found("alarm"), "clock: Add alarm");
  // A section found by its name has no hits, and every word has to be in the section.
  assert.equal(found("timers"), "clock: ");
  assert.equal(found("mute alarm"), ": ");
  // A setting's label is listed with its setting, once.
  assert.equal(found("ntfy quiet from"), "notifications: Quiet hours start at");
  // A label's hit is its control, which a visually hidden label would leave nothing to mark by. What
  // is marked is the row the control is in, not the control, whose own look the mark would paint
  // over; the focus goes to the control itself. A label with no control is itself the target.
  shown.type("mute");
  await shown.click(shown.hits()[0]);
  assert.equal(shown.body.dataset.open, "satellites");
  assert.equal(words.microphone.classes.has("found"), true);
  assert.equal(words.microphone.scrolled, "center");
  assert.equal(words.muteControl.classes.has("found"), false);
  assert.equal(words.mute.classes.has("found"), false);
  assert.equal(shown.focused() === words.muteControl, true);
  shown.type("loose label");
  await shown.click(shown.hits()[0]);
  assert.equal(words.loose.classes.has("found"), true);
  assert.equal(words.microphone.classes.has("found"), false);
  assert.equal(shown.focused() === words.loose, true);
});

test("a button with no words of its own is found by its accessible name", async () => {
  const shown = page();
  await shown.loadAll();
  const next = Object.assign(new Node("button"), {});
  next.setAttribute("aria-label", "Next song");
  shown.node("section-music").append(next);
  shown.type("next song");
  assert.equal(`${shown.rows().join(",")}: ${shown.hits().map((one) => one.textContent).join("|")}`, "music: Next song");
});

test("a setting is found by the words of its help line too, and the hit is its label alone", async () => {
  // The words were in brackets in the label, which a search read: moved under it, they still find it.
  const settings = [{ ...yesNo("clean_check.enabled", false), help: "Sends each song's artist and title to Deezer and LRCLIB" },
                    { ...number("usage.daily_limit", 0), help: "0 for none" }, yesNo("wrapped.enabled", true)];
  const shown = page({ state: { ...STATE, settings } });
  await shown.loadAll();
  const found = (words) => {
    shown.type(words);
    return `${shown.rows().join(",")}: ${shown.hits().map((one) => one.textContent).join("|")}`;
  };
  assert.equal(found("deezer"), "music: Keep clean songs out of the library");
  assert.equal(found("artist and title"), "music: Keep clean songs out of the library");
  // By its label and its help together, and still by its key.
  assert.equal(found("clean songs lrclib"), "music: Keep clean songs out of the library");
  assert.equal(found("for none"), "claude: Daily spending alert, in pounds");
  assert.equal(found("clean check enabled"), "music: Keep clean songs out of the library");
  // The hit is the field itself.
  shown.type("deezer");
  await shown.click(shown.hits()[0]);
  assert.equal(shown.node("setting-clean_check.enabled").closest(".field").classes.has("found"), true);
});

test("a found setting is marked by its field, and a switch takes the focus", async () => {
  const shown = page({ state: { ...STATE, settings: [yesNo("web_search.enabled", true)] } });
  await shown.loadAll();
  shown.type("search the web");
  await shown.click(shown.hits()[0]);
  const input = shown.node("setting-web_search.enabled");
  assert.equal(input.type, "checkbox");
  assert.equal(input.closest(".field").classes.has("found"), true);
  assert.equal(input.classes.has("found"), false);
  assert.equal(shown.focused() === input, true);
});

test("a found field which is typed into is marked but not focused, so no phone's keyboard covers it", async () => {
  const shown = page({ state: { ...STATE, settings: QUIET } });
  await shown.loadAll();
  const words = withWords(shown);
  // A setting's time field: the focus stays on the section's heading, where opening it put it.
  shown.type("quiet hours end");
  await shown.click(shown.hits()[0]);
  const input = shown.node("setting-ntfy.quiet_until");
  assert.equal(input.type, "time");
  assert.equal(input.closest(".field").classes.has("found"), true);
  assert.equal(shown.focused() === shown.node("notifications-title"), true);
  // A text box found by its placeholder, the same.
  shown.type("machine name");
  await shown.click(shown.hits()[0]);
  assert.equal(words.placeholder.classes.has("found"), true);
  assert.equal(shown.focused() === shown.node("satellites-title"), true);
});

test("a found select or button takes the focus", async () => {
  const shown = page();
  await shown.loadAll();
  const words = withWords(shown);
  const label = Object.assign(new Node("label"), { htmlFor: "weather-entity" });
  label.textContent = "Weather from";
  const select = Object.assign(new Node("select"), { id: "weather-entity", type: "select-one" });
  shown.node("section-calendars").append(label, select);
  shown.type("weather from");
  await shown.click(shown.hits()[0]);
  assert.equal(shown.focused() === select, true);
  shown.type("add alarm");
  await shown.click(shown.hits()[0]);
  assert.equal(shown.focused() === words.alarm, true);
});

test("a found sub-heading in a section's settings marks itself, not the panel it is in", async () => {
  const shown = page({ state: { ...STATE, settings: [yesNo("wrapped.enabled", true), number("music.player", 1)] } });
  await shown.loadAll();
  shown.type("wrapped");
  const hit = shown.hits().find((one) => one.textContent === "Wrapped");
  await shown.click(hit);
  const heading = descendants(shown.block("music")).find((one) => one.tag === "h3" && one.textContent === "Wrapped");
  assert.equal(heading.classes.has("found"), true);
  const panel = descendants(shown.block("music")).find((one) => one.classes.has("panel") && one.classes.has("settings"));
  assert.equal(panel.classes.has("found"), false);
});

test("Enter in the search box lets go of it, so a phone's keyboard closes over the results", async () => {
  const shown = page();
  await shown.loadAll();
  shown.node("find").focus();
  shown.type("music");
  shown.press("a");
  assert.equal(shown.focused() === shown.node("find"), true);
  shown.press("Enter");
  assert.equal(shown.focused(), null);
  assert.equal(shown.rows().join(","), "music");
});

test("how many sections a search found is said to a screen reader, and nothing once the box is empty", async () => {
  const shown = page({ state: { ...STATE, settings: QUIET } });
  await shown.loadAll();
  const said = () => shown.node("find-said").textContent;
  shown.type("quiet");
  assert.equal(said(), "1 section found");
  shown.type("a");
  assert.equal(said(), `${shown.rows().length} sections found`);
  shown.type("zzz");
  assert.equal(said(), "Nothing on this page matches that.");
  shown.type("");
  assert.equal(said(), "");
});

test("closing a section whose row isn't in the search's results puts the focus on the search box", async () => {
  const shown = page({ state: { ...STATE, settings: QUIET } });
  await shown.loadAll();
  shown.type("quiet");
  // Opened from somewhere other than the results: an attention row, say.
  shown.context.openSection("memory");
  assert.equal(shown.focused() === shown.node("memory-title"), true);
  await shown.click(shown.node("back"));
  assert.equal(shown.body.dataset.open, undefined);
  assert.equal(shown.focused() === shown.node("find"), true);
});

test("the list is drawn again as the page comes back into view, so a line with a time in it is judged afresh", async () => {
  const shown = page();
  await shown.loadAll();
  assert.equal(shown.line("memory"), "Nothing remembered");
  shown.set("stateSaid", { ...STATE, memories: ["a", "b", "c"] });
  shown.fire("visibilitychange");
  assert.equal(shown.line("memory"), "3 things remembered");
});

test("the choice of satellite to look after has its caption, shown and hidden with it", async () => {
  const two = [{ name: "bedroom", connected: true, default: true, travels: false },
               { name: "kitchen", connected: true, default: false, travels: false }];
  const shown = page({ state: { ...STATE, satellites: two, satellite: "bedroom" } });
  await shown.context.load();
  assert.equal(shown.node("satellite-choice").hidden, false);
  assert.equal(shown.node("satellite-choice-title").hidden, false);
  shown.given.state = { ...STATE, satellites: two.slice(0, 1), satellite: "bedroom" };
  await shown.context.load();
  assert.equal(shown.node("satellite-choice").hidden, true);
  assert.equal(shown.node("satellite-choice-title").hidden, true);
});

// A satellite's row as the page draws it, by its machine name: the rows are in the order Nova gave the satellites.
const satelliteRow = (shown, name) => shown.node("satellites").children[
  shown.given.state.satellites.findIndex((one) => one.name === name)] || assert.fail(`No row for ${name}`);
// What heads a satellite's row - the name it's said by, which the page puts first in the row's `what`, as text -
// and its machine name small beside it, or "" where there is none.
const headOf = (row) => row.querySelector(".what").children[0].text;
const machineOf = (row) => row.querySelectorAll("small").map((one) => one.textContent).join("|");
const badgesOf = (row) => row.querySelectorAll(".badge").map((one) => one.textContent);
const detailsOf = (row) => row.querySelectorAll(".detail").map((one) => one.textContent);
// The box of the names a satellite is also called, and the words beside it.
const calledBox = (row) => row.querySelectorAll("input").find((one) => one.type === "text");

// What /api/state says of some satellites which are each a different machine.
const MACHINES_SEEN = [
  { name: "home-assistant", connected: true, default: true, travels: false, machine: "pi", called: [], saves_notes: false },
  { name: "pc", connected: true, default: false, travels: false, machine: "pc", called: ["Desk", "computer"], saves_notes: true },
  { name: "mac", connected: false, default: false, travels: false, machine: "mac", called: [], saves_notes: true },
  { name: "lab", connected: true, default: false, travels: false, machine: "linux", called: [], saves_notes: false },
  { name: "old", connected: true, default: false, travels: false, machine: null, called: [], saves_notes: false },
];

// What is POSTed, as the page sends it, with each answered as given - everything else as the stand-in does.
function posting(shown, said = { success: true, message: "Done." }) {
  const posts = [];
  const asked = shown.context.fetch;
  shown.context.fetch = async (path, options) => {
    if (!options || options.method !== "POST") return asked(path, options);
    posts.push({ path, ...JSON.parse(options.body) });
    return { ok: true, status: 200, json: async () => said, text: async () => "" };
  };
  return posts;
}

// A Pi and a PC said by their machine's word, a Mac given a name of its own, and two Pis which would each be
// "the Pi", so the brain says each by its machine name - as /api/state gives them.
const NAMED = [
  { name: "bedroom-pi", spoken: "the Pi", connected: true, default: true, travels: false, machine: "pi", called: [] },
  { name: "pc", spoken: "the PC", connected: true, default: false, travels: false, machine: "pc", called: [], push_to_talk: true },
  { name: "macbook", spoken: "Laptop", connected: false, default: false, travels: false, machine: "mac", called: ["Laptop"] },
];
const TWO_PIS = [
  { name: "kitchen", spoken: "kitchen", connected: true, default: true, travels: false, machine: "pi", called: [] },
  { name: "hall", spoken: "hall", connected: true, default: false, travels: false, machine: "pi", called: [] },
];

test("a satellite's row is headed by the name it's said by, with its machine name small beside it where that says more", async () => {
  // The rows were headed by the machine name, "pc", which the Updates section called "PC" and Approvals "The PC".
  const shown = page({ state: { ...STATE, satellites: NAMED, satellite: "bedroom-pi" } });
  await shown.context.load();
  assert.equal(NAMED.map((one) => headOf(satelliteRow(shown, one.name))).join("|"), "The Pi|The PC|Laptop");
  assert.equal(NAMED.map((one) => machineOf(satelliteRow(shown, one.name))).join("|"), "bedroom-pi|pc|macbook");
  // Said by its machine name, there is nothing more for the small one to say.
  shown.given.state = { ...STATE, satellites: TWO_PIS, satellite: "kitchen" };
  await shown.context.load();
  assert.equal(TWO_PIS.map((one) => headOf(satelliteRow(shown, one.name))).join("|"), "Kitchen|Hall");
  assert.equal(TWO_PIS.map((one) => machineOf(satelliteRow(shown, one.name))).join("|"), "|");
});

test("the choice of which to look after, the masthead and the headings name a satellite as its row does", async () => {
  const shown = page({ state: { ...STATE, satellites: NAMED, satellite: "pc" } });
  // The headings which say whose they are, as the HTML has them.
  const whose = Object.assign(shown.context.document.createElement("span"), { hidden: true });
  whose.className = "whose";
  shown.node("list").append(whose);
  await shown.context.load();
  assert.equal(shown.node("satellite-choice").children.map((chip) => chip.textContent).join("|"), "The Pi|The PC|Laptop");
  assert.equal(shown.node("satellite-choice").children.map((chip) => chip.getAttribute("aria-pressed")).join("|"),
               "false|true|false");
  // In the middle of a line, so as it's said: "Nova · the PC".
  assert.equal(whose.textContent, " ·\u00a0the PC");
  // A name given since is drawn, though the machine names are as they were.
  shown.given.state = { ...STATE, satellites: [NAMED[0], { ...NAMED[1], spoken: "Desk" }, NAMED[2]], satellite: "pc" };
  await shown.context.load();
  assert.equal(shown.node("satellite-choice").children.map((chip) => chip.textContent).join("|"), "The Pi|Desk|Laptop");
  assert.equal(whose.textContent, " ·\u00a0Desk");
});

test("a routine's Runs on and a clock's Hears through offer each satellite by the name it's said by, and send its machine name", async () => {
  const displays = { port: 0, list: [{ id: "d1", name: "Desk", satellite: "old-pi", brightness: 50, home_after: 60 }] };
  const shown = page({ state: { ...STATE, satellites: NAMED, satellite: "bedroom-pi", displays } });
  await shown.context.load();
  const options = (select) => select.children.map((option) => `${option.textContent}=${option.value}`).join("|");
  shown.context.showRunsOn("");
  assert.equal(options(shown.node("routine-satellite")), "The default (the Pi)=|The Pi=bedroom-pi|The PC=pc|Laptop=macbook");
  assert.equal(options(shown.node("add-display-satellite")),
               "The default (the Pi)=|The Pi=bedroom-pi|The PC=pc|Laptop=macbook");
  // One removed since has only its machine name left to go by.
  assert.equal(options(shown.node("display-satellite-d1")),
               "The default (the Pi)=|The Pi=bedroom-pi|The PC=pc|Laptop=macbook|Old-pi (removed)=old-pi");
});

test("a satellite's buttons and the questions asked before a change say it as its row does, and what is typed is its machine name", async () => {
  const shown = page({ state: { ...STATE, satellites: NAMED, satellite: "bedroom-pi" } });
  await shown.context.load();
  const labels = (name) => satelliteRow(shown, name).querySelectorAll("button").map((one) => one.getAttribute("aria-label")).join("|");
  assert.equal(labels("pc"), "Make the PC the default|Give the PC a new password|Remove the PC");
  assert.equal(labels("macbook"), "Make Laptop the default|Give Laptop a new password|Remove Laptop");
  const button = (name, words) => satelliteRow(shown, name).querySelectorAll("button").find((one) => one.textContent === words);
  await shown.click(button("pc", "New password"));
  assert.equal(shown.node("renew-about").textContent.startsWith("Give the PC a new password? "), true);
  assert.equal(shown.node("renew-about").textContent.includes(" Nova stops answering on the PC until "), true);
  // The machine name is the key: it is what's typed, and what Nova is asked by.
  assert.equal(shown.node("renew-label").textContent, "Type pc to go ahead");
  const posts = posting(shown, { success: true, message: "Done.", password: "made-up" });
  shown.node("renew-name").value = "pc";
  await shown.context.giveNewPassword();
  assert.equal(posts.map((one) => `${one.path} ${one.name}`).join("|"), "/api/satellites/password pc");
  assert.equal(shown.node("password-about").textContent, "The PC's new password, shown only this once:");
  // Removing the default: what is its goes to the next, each said as its row says it.
  const asked = [];
  shown.context.confirm = (question) => {
    asked.push(question);
    return false;
  };
  await shown.click(button("bedroom-pi", "Remove"));
  assert.equal(asked.length, 1);
  assert.equal(asked[0].startsWith("Remove the Pi? This can't be undone. "), true);
  assert.equal(asked[0].includes(" Its timers and alarms move to the PC, and routines that ran on it run there instead."), true);
  assert.equal(asked[0].endsWith(" The PC becomes the default."), true);
});

// What a panel says, with what it shows as code between backticks and a new line for each line it breaks to.
const withTicks = (node) => node.children.map((one) =>
  (one.tag === "code" ? `\`${one.textContent}\`` : one.tag === "br" ? "\n" : one.textContent)).join("");

test("a new password says where it goes on the kind of machine the satellite is, not a Pi's set-up for them all", async () => {
  // Every satellite was sent to "bash setup.sh --new-password", which a PC and a Mac don't have.
  const other = { connected: false, default: false, travels: false, called: [] };
  const satellites = [...NAMED, { ...other, name: "garage", spoken: "garage", machine: null },
                      { ...other, name: "phone-2", spoken: "my phone", machine: "phone" }];
  const shown = page({ state: { ...STATE, satellites, satellite: "bedroom-pi" } });
  await shown.context.load();
  const asked = async (name) => {
    await shown.click(satelliteRow(shown, name).querySelectorAll("button").find((one) => one.textContent === "New password"));
    return withTicks(shown.node("renew-about"));
  };
  assert.equal(await asked("bedroom-pi"), "Give the Pi a new password? It is shown next, and Nova stops answering on the Pi "
    + "until you run `bash setup.sh --new-password` there and paste it in.");
  // A PC and a Mac were sent to a file to type it into, which their installers now do: each is run again.
  assert.equal(await asked("pc"), "Give the PC a new password? It is shown next, and Nova stops answering on the PC "
    + "until you run Nova's installer again there (`scripts\\windows\\setup.ps1`), type `y` when it offers to take its "
    + "settings again, and paste it in at the password.");
  assert.equal(await asked("macbook"), "Give Laptop a new password? It is shown next, and Nova stops answering on Laptop "
    + "until you run Nova's installer again there (`bash scripts/mac/setup.sh`), answer `n` when it asks whether to keep "
    + "its password, and paste it in.");
  // One the brain has never heard from could be any kind, so none is said here: each is, once it has the password.
  assert.equal(await asked("garage"), "Give garage a new password? It is shown next, and Nova stops answering on garage "
    + "until it has it.");
  // A phone has no box for one: its app has Nova make it another. The button there has its machine name.
  assert.equal(await asked("phone-2"), "Give my phone a new password? It is shown next, and Nova stops answering on my phone "
    + "until you open Nova's settings on it and press “Use phone-2 again”. The password shown isn't needed for that.");
  // The panel which shows it says the same of the same machine.
  const posts = posting(shown, { success: true, message: "Done.", password: "made-up" });
  const given = async (name) => {
    await asked(name);
    shown.node("renew-name").value = name;
    await shown.context.giveNewPassword();
    return withTicks(shown.node("password-how"));
  };
  assert.equal(await given("pc"), "Nova stops answering on the PC until you run Nova's installer again there "
    + "(`scripts\\windows\\setup.ps1`), type `y` when it offers to take its settings again, and paste it in at the password.");
  assert.equal(await given("bedroom-pi"), "Nova stops answering on the Pi until you run `bash setup.sh --new-password` there "
    + "and paste it in.");
  assert.equal(await given("phone-2"), "Nova stops answering on my phone until you open Nova's settings on it and press "
    + "“Use phone-2 again”. The password shown isn't needed for that.");
  assert.equal((await given("garage")).split("\n").join("|"), "Nova stops answering on garage until it has this password.|"
    + "On a Raspberry Pi, run `bash setup.sh --new-password` there and paste it in.|"
    + "On a PC, run Nova's installer again there (`scripts\\windows\\setup.ps1`), type `y` when it offers to take its settings "
    + "again, and paste it in at the password.|"
    + "On a Mac, run Nova's installer again there (`bash scripts/mac/setup.sh`), answer `n` when it asks whether to keep its "
    + "password, and paste it in.");
  assert.equal(posts.length, 4);
  // Nothing of a Pi's old way in, which was for a satellite from before its set-up asked.
  assert.equal(SCRIPT.includes("not yet updated"), false);
  // Nor of the file a PC or a Mac keeps it in: nobody is sent to one.
  assert.equal(SCRIPT.includes("NOVA_BACKEND_TOKEN"), false);
});

test("a satellite just added is told its password goes into its set-up, whatever kind it is, and where the steps are", () => {
  // It said "Type this into setup.sh on the Pi." whatever was being added, and then a line for each kind,
  // two of which sent the reader to a file.
  const shown = page();
  shown.context.showPassword("study", "made-up", true);
  assert.equal(withTicks(shown.node("password-how")), "Paste it in when the set-up on that machine asks for its password. "
    + "The steps for a Raspberry Pi, a PC and a Mac are under Set-up.");
  // The box it is typed into names no kind of machine either.
  assert.equal(HTML.includes(`placeholder="Its machine's name, e.g. bedroom"`), true);
});

test("a satellite just added is named by its machine name, as it was typed, in the panel which shows its password", () => {
  const shown = page();
  shown.context.showPassword("pc", "made-up", true);
  assert.equal(shown.node("password-about").textContent, "The password for pc, shown only this once:");
});

test("a satellite's row says what machine it is, if it says, and whether it saves notes", async () => {
  const shown = page({ state: { ...STATE, satellites: MACHINES_SEEN, satellite: "home-assistant" } });
  await shown.context.load();
  assert.equal(badgesOf(satelliteRow(shown, "home-assistant")).join("|"), "Raspberry Pi|Default");
  assert.equal(badgesOf(satelliteRow(shown, "pc")).join("|"), "PC");
  assert.equal(badgesOf(satelliteRow(shown, "mac")).join("|"), "Mac");
  // A Linux computer which isn't a Pi, and one which doesn't say, are shown without.
  assert.equal(badgesOf(satelliteRow(shown, "lab")).join("|"), "");
  assert.equal(badgesOf(satelliteRow(shown, "old")).join("|"), "");
  // It saves notes where it says it does, in a line of its own, never where it doesn't - the Pi, say.
  const notes = (name) => detailsOf(satelliteRow(shown, name)).includes("Saves notes to its Downloads");
  assert.equal(`${notes("home-assistant")} ${notes("pc")} ${notes("mac")} ${notes("lab")} ${notes("old")}`,
               "false true true false false");
});

test("a phone's row is called Your phone, is tapped to talk, and has no shortcut, ready sound, music or app names", async () => {
  // As the brain sends a phone it has heard from, and a computer pressed to talk beside it.
  const phone = { name: "phone", spoken: "your phone", connected: true, default: false, travels: false, machine: "phone",
                  called: [], saves_notes: false, push_to_talk: true, shortcut: "", opens: false, music_in_offered: false };
  const pc = { ...MACHINES_SEEN[1], push_to_talk: true, shortcut: "ctrl+alt+n" };
  const shown = page({ state: { ...STATE, satellites: [phone, pc], satellite: "phone" } });
  await shown.context.load();
  const row = satelliteRow(shown, "phone");
  assert.equal(headOf(row), "Your phone");
  assert.equal(badgesOf(row).join("|"), "tap to talk");
  const labels = row.querySelectorAll("label").map((one) => one.textContent);
  assert.equal(labels.some((words) => /^(Shortcut to listen|Sound when it's ready|Play music in|Apps also called)/.test(words)),
               false);
  assert.equal(shortcutBox(row), undefined);
  // The computer keeps the badge, the shortcut box and the ready sound it had.
  const pcRow = satelliteRow(shown, "pc");
  assert.equal(badgesOf(pcRow).join("|"), "PC|push-to-talk");
  assert.equal(shortcutBox(pcRow).value, "ctrl+alt+n");
  assert.equal(readySwitch(pcRow) !== undefined, true);
  // Waiting is a tap, not a press of a key, and there is nothing to mute.
  assert.equal(detailsOf(row)[0], "Waiting for a tap");
  assert.equal(shown.node("doing").textContent, "Waiting for a tap");
  assert.equal(shown.node("mute-detail").textContent, "Your phone only listens when you tap it, so there's nothing to mute");
});

test("a phone in the car is listening for its wake word, not tapped to talk", async () => {
  const phone = { name: "phone", spoken: "your phone", connected: true, default: false, travels: false, machine: "phone",
                  called: [], saves_notes: false, push_to_talk: false, wake_word: "Hey Nova", wake_stand_in: false };
  const shown = page({ state: { ...STATE, satellites: [phone], satellite: "phone" } });
  await shown.context.load();
  const row = satelliteRow(shown, "phone");
  assert.equal(badgesOf(row).join("|"), "");
  assert.equal(detailsOf(row)[0], "Listening for “Hey Nova”");
});

test("a phone not heard from yet is only called Phone", async () => {
  const phone = { name: "phone", connected: false, default: false, travels: false, machine: "phone", called: [],
                  saves_notes: false, push_to_talk: true };
  const shown = page({ state: { ...STATE, satellites: [phone], satellite: "phone" } });
  await shown.context.load();
  assert.equal(headOf(satelliteRow(shown, "phone")), "Phone");
});

test("a satellite's row says the wake word it listens for, and a stand-in says why and what to do", async () => {
  // Each said "Listening for its wake word", and the page's other lines the brain's own "Hey Nova".
  const pi = MACHINES_SEEN[0];
  const satellites = [{ ...pi, wake_word: "Hey Nova", wake_stand_in: false },
                      { ...pi, name: "kitchen", default: false, wake_word: "Hey Jarvis", wake_stand_in: true },
                      { ...pi, name: "study", default: false, wake_word: "Alexa", wake_stand_in: false },
                      // An older satellite, which doesn't say, and one pressed to talk, which has none.
                      { ...pi, name: "older", default: false, wake_word: null, wake_stand_in: false },
                      { ...MACHINES_SEEN[1], push_to_talk: true, wake_word: null, wake_stand_in: false }];
  const shown = page({ state: { ...STATE, satellites, satellite: null } });
  await shown.context.load();
  const first = (name) => detailsOf(satelliteRow(shown, name))[0];
  assert.equal(first("home-assistant"), "Listening for “Hey Nova”");
  assert.equal(first("kitchen"), "Listening for “Hey Jarvis”");
  assert.equal(first("study"), "Listening for “Alexa”");
  assert.equal(first("older"), "Listening for its wake word");
  assert.equal(first("pc"), "Waiting for a press");
  const standIn = (name) => detailsOf(satelliteRow(shown, name)).filter((line) => /standing in/.test(line)).join("|");
  assert.equal(standIn("kitchen"), "“Hey Jarvis” is standing in, as this satellite has no model for the wake word it was "
    + "set up with. Add its model or choose a stock wake word: the wake-word guide says how.");
  assert.equal(`${standIn("home-assistant")}|${standIn("study")}|${standIn("older")}|${standIn("pc")}`, "|||");
});

test("the masthead and the mute line say the wake word of the satellite looked after", async () => {
  const shown = page({ state: { ...STATE, wake_word: "Hey Jarvis", satellites: [MACHINES_SEEN[0]], satellite: null } });
  await shown.context.load();
  shown.context.showActivity();
  assert.equal(shown.node("doing").textContent, "Waiting for “Hey Jarvis”");
  assert.equal(shown.node("mute-detail").textContent, "Listening for “Hey Jarvis”");
});

test("before Nova has said anything the masthead says nothing, rather than a wake word nothing may be listening for", async () => {
  assert.equal(HTML.includes('<p class="doing" id="doing"></p>'), true);
  const shown = page();
  shown.context.showActivity();
  assert.equal(shown.node("doing").textContent, "");
  // Nor while another satellite is chosen and not yet asked after.
  await shown.context.load();
  shown.context.fetch = () => new Promise(() => {});
  shown.context.choose("kitchen");
  shown.context.showActivity();
  assert.equal(shown.node("doing").textContent, "");
});

test("with no satellite added the masthead, the mute row and Sound and voice say there's none yet", async () => {
  const shown = page();
  await shown.context.load();
  // Where the list's own row for it leads: it said "add one under Satellites" over a row which said "set one up".
  assert.equal(shown.node("doing").textContent, "No satellite yet: set one up under Set-up");
  assert.equal(shown.node("mute-detail").textContent, "No satellite to mute yet");
  assert.equal(shown.node("mute").disabled, true);
  assert.equal(shown.node("volumes-missing").hidden, false);
  assert.equal(shown.node("volumes-missing").textContent, "No satellite yet: set one up under Set-up.");
  // With no sliders there's nothing to drag.
  assert.equal(shown.node("volumes-hint").hidden, true);
});

test("while those added have never connected the masthead says so and where to set one up, not that one is away", async () => {
  // It said "Garage isn't connected" over a row which said "No satellite has connected yet: set one up".
  const garage = { name: "garage", spoken: "garage", connected: false, default: true, travels: false, machine: null };
  const shown = page({ state: { ...STATE, satellites: [garage], satellite: "garage" } });
  await shown.context.load();
  assert.equal(shown.node("doing").textContent, "No satellite has connected yet: set one up under Set-up");
  // With another which has been heard from, the one looked after is away as any is.
  shown.given.state = { ...STATE, satellites: [garage, { ...garage, name: "pc", spoken: "the PC", default: false, machine: "pc" }],
                        satellite: "garage" };
  await shown.context.load();
  assert.equal(shown.node("doing").textContent, "Garage isn't connected");
});

test("the looked-after satellite not connected is named as that in the masthead and the mute row", async () => {
  // One the brain has heard from before, which is what its knowing the kind of machine means.
  const bedroom = { name: "bedroom", spoken: "bedroom", connected: false, default: true, travels: false, machine: "pi" };
  const shown = page({ state: { ...STATE, satellites: [bedroom], satellite: "bedroom" } });
  await shown.context.load();
  assert.equal(shown.node("doing").textContent, "Bedroom isn't connected");
  assert.equal(shown.node("mute-detail").textContent, "Bedroom isn't connected");
  assert.equal(shown.node("mute").disabled, true);
  assert.equal(shown.node("volumes-missing").textContent, "This satellite isn't connected, so its volumes can't be changed.");
  assert.equal(shown.node("volumes-hint").hidden, true);
  // By the name it's said by, as the Approvals section names it.
  shown.given.state = { ...STATE, satellites: [{ ...bedroom, name: "pc", spoken: "the PC" }], satellite: "pc" };
  await shown.context.load();
  assert.equal(shown.node("doing").textContent, "The PC isn't connected");
});

test("a push-to-talk computer looked after waits for a press, and its mute switch is off as muting does nothing there", async () => {
  const pc = { name: "pc", spoken: "the PC", connected: true, default: true, travels: false, push_to_talk: true, machine: "pc" };
  const shown = page({ state: { ...STATE, satellites: [pc], satellite: "pc", volumes: { general: 50 } } });
  await shown.context.load();
  assert.equal(shown.node("doing").textContent, "Waiting for a press");
  assert.equal(shown.node("mute-detail").textContent, "The PC only listens when its shortcut is pressed, so there's nothing to mute");
  assert.equal(shown.node("mute").disabled, true);
  assert.equal(shown.node("volumes-hint").hidden, false);
  // The same words as its own row says.
  assert.equal(detailsOf(satelliteRow(shown, "pc"))[0], "Waiting for a press");
  // What it's doing still comes first.
  shown.set("activity", "listening");
  shown.context.showActivity();
  assert.equal(shown.node("doing").textContent, "Listening");
  // A wake-word satellite with its volumes has the switch on.
  shown.given.state = { ...STATE, satellites: [{ ...pc, push_to_talk: false }], satellite: "pc", volumes: { general: 50 } };
  shown.set("activity", "idle");
  await shown.context.load();
  assert.equal(shown.node("doing").textContent, "Waiting for “Hey Nova”");
  assert.equal(shown.node("mute").disabled, false);
});

test("a satellite whose room isn't known says what Nova needs to know it", async () => {
  // A room needs Home Assistant, MQTT and an administrator's token, and its device in an area there.
  const satellites = [{ ...MACHINES_SEEN[0], area: "Bedroom" }, { ...MACHINES_SEEN[1], area: null }];
  const shown = page({ state: { ...STATE, satellites, satellite: null } });
  await shown.context.load();
  const line = "Room not known: Nova gets it from Home Assistant, which needs MQTT, an administrator's token "
    + "and its device in an area there.";
  assert.equal(`${detailsOf(satelliteRow(shown, "home-assistant")).includes(line)} `
               + `${detailsOf(satelliteRow(shown, "pc")).includes(line)}`, "false true");
});

test("a satellite's row says what is wrong with its microphone, and where to put it right", async () => {
  // A Mac which macOS isn't letting use the microphone looks connected and ready, and hears nothing.
  const seen = MACHINES_SEEN.map((one) => ({ ...one, connected: true, microphone: one.name === "mac" ? "mic_refused"
    : one.name === "lab" ? "mic_unheard_of" : one.name === "pc" ? "mic_silent" : null }));
  const shown = page({ state: { ...STATE, satellites: seen, satellite: "home-assistant" } });
  await shown.context.load();
  const wrong = (name) => detailsOf(satelliteRow(shown, name)).filter((line) => /microphone/.test(line)).join("|");
  assert.equal(wrong("mac"), "Not allowed to use the microphone: on that Mac, allow Nova in System Settings, "
    + "Privacy and Security, Microphone");
  // A recording given up because the microphone gave nothing at all, on any kind of satellite.
  assert.equal(wrong("pc"), "No sound from its microphone: check it's connected and switched on");
  // Nothing for one with nothing wrong, one which doesn't say, or a problem this page doesn't know.
  assert.equal(`${wrong("home-assistant")}|${wrong("old")}|${wrong("lab")}`, "||");
});

test("a satellite's row says when its computer is away from home, and what that means for its timers", async () => {
  const seen = MACHINES_SEEN.map((one) => ({ ...one, away: one.name === "pc" }));
  const shown = page({ state: { ...STATE, satellites: seen, satellite: "home-assistant" } });
  await shown.context.load();
  const away = (name) => detailsOf(satelliteRow(shown, name)).filter((line) => /Away/.test(line)).join("|");
  assert.equal(away("pc"), "Away from home: timers and alarms set at it ring on it");
  // Not one at home, nor one which isn't connected: the brain doesn't know where that is.
  assert.equal(`${away("home-assistant")}|${away("mac")}|${away("lab")}`, "||");
});

test("a satellite's row has a box for what else it's called, which holds them as written and sends the text on change", async () => {
  const shown = page({ state: { ...STATE, satellites: MACHINES_SEEN, satellite: null } });
  await shown.context.load();
  const box = calledBox(satelliteRow(shown, "pc"));
  assert.equal(box.value, "Desk, computer");
  assert.equal(calledBox(satelliteRow(shown, "home-assistant")).value, "");
  // Said in words by the label round it, which holds it, so it needs no id.
  const label = box.parent;
  assert.equal(`${label.tag} ${label.textContent.startsWith("Also called")} ${label.contains(box)}`, "label true true");
  // Nothing is sent as the page draws, nor as it's typed in.
  const posts = posting(shown);
  box.value = "Desk, , Study ";
  assert.equal(posts.length, 0);
  for (const listener of box.listeners.change || []) await listener({});
  assert.equal(posts.length, 1);
  assert.equal(`${posts[0].path}|${posts[0].name}|${posts[0].called}`, "/api/satellites/called|pc|Desk, , Study ");
  // The text as typed, so the brain's trimming and checking are the same wherever it's sent from.
  assert.equal(Object.keys(posts[0]).sort().join(), "called,name,path");
});

test("a change of names which was refused, or didn't save, is drawn as it is - not as typed", async () => {
  const shown = page({ state: { ...STATE, satellites: MACHINES_SEEN, satellite: null } });
  await shown.context.load();
  const posts = posting(shown, { success: false, message: "Desk is already what you call pc." });
  const box = calledBox(satelliteRow(shown, "mac"));
  box.value = "Desk";
  for (const listener of box.listeners.change || []) await listener({});
  assert.equal(posts.length, 1);
  // Drawn again from what the brain says, which has none: the refused name isn't left in the box.
  assert.equal(calledBox(satelliteRow(shown, "mac")).value, "");
  assert.equal(calledBox(satelliteRow(shown, "mac")) === box, false);
});

test("a row isn't drawn over while a satellite's names are typed, and is once the box is left", async () => {
  const shown = page({ state: { ...STATE, satellites: MACHINES_SEEN, satellite: null } });
  await shown.context.load();
  const box = calledBox(satelliteRow(shown, "pc"));
  box.focus();
  box.value = "Desk, Stu";
  // Something else about a satellite changed, as it does every time one starts speaking.
  shown.given.state = { ...STATE, satellites: MACHINES_SEEN.map((one) => ({ ...one, connected: !one.connected })), satellite: null };
  await shown.context.load();
  assert.equal(calledBox(satelliteRow(shown, "pc")) === box, true);
  assert.equal(box.value, "Desk, Stu");
  box.blur();
  await shown.context.load();
  assert.equal(calledBox(satelliteRow(shown, "pc")) === box, false);
  assert.equal(calledBox(satelliteRow(shown, "pc")).value, "Desk, computer");
});

test("a setting is found by the words of its key too, though its label alone is shown", async () => {
  const shown = page({ state: { ...STATE, settings: [number("journeys.buffer_minutes", 10), ...QUIET] } });
  await shown.loadAll();
  const found = (query) => {
    shown.type(query);
    return `${shown.rows().join(",")}: ${shown.hits().map((one) => one.textContent).join("|")}`;
  };
  assert.equal(found("buffer"), "journeys: Minutes to spare when working out when to leave");
  assert.equal(found("buffer minutes"), "journeys: Minutes to spare when working out when to leave");
  assert.equal(found("quiet from"), "notifications: Quiet hours start at");
  // The hit's words and its accessible name are the label, not the key's.
  shown.type("buffer");
  assert.equal(shown.hits()[0].getAttribute("aria-label"), "Minutes to spare when working out when to leave, in Journeys");
  // And one it has no words of is not found.
  assert.equal(found("buffer volume"), ": ");
});

test("a key's field for a new key is not found until the key is open, as CSS hides it till then", async () => {
  const shown = page();
  await shown.loadAll();
  const key = Object.assign(new Node("form"), {});
  key.className = "tile key";
  const label = Object.assign(new Node("label"), { htmlFor: "key-CLAUDE" });
  label.textContent = "Claude";
  const opener = Object.assign(new Node("button"), {});
  opener.textContent = "Replace";
  const entry = new Node("div");
  entry.className = "entry";
  const paste = Object.assign(new Node("input"), { placeholder: "Paste it here", id: "key-CLAUDE" });
  const save = Object.assign(new Node("button"), {});
  save.textContent = "Save the key";
  entry.append(paste, save);
  key.append(label, opener, entry);
  shown.node("section-keys").append(key);
  const found = (query) => {
    shown.type(query);
    return `${shown.rows().join(",")}: ${shown.hits().map((one) => one.textContent).join("|")}`;
  };
  assert.equal(found("paste"), ": ");
  assert.equal(found("save the key"), ": ");
  // What is shown of it is found.
  assert.equal(found("replace"), "keys: Replace");
  key.classList.add("open");
  assert.equal(found("paste"), "keys: Paste it here");
  assert.equal(found("save the key"), "keys: Save the key");
});

test("a setting says when it's used only if that isn't straight away", async () => {
  const later = { ...number("music.player", 1), used: "Used once Nova restarts" };
  const shown = page({ state: { ...STATE, settings: [later, ...QUIET] } });
  await shown.context.load();
  assert.equal(shown.node("setting-music.player-used").textContent, "Used once Nova restarts");
  assert.equal(shown.node("setting-music.player").getAttribute("aria-describedby"), "setting-music.player-used");
  const field = (key) => shown.node(`setting-${key}`).closest(".field");
  assert.equal(field("ntfy.quiet_from").textContent.includes("Used"), false);
  assert.equal(shown.node("setting-ntfy.quiet_from").getAttribute("aria-describedby"), null);
  // The second night setting is described by its note once the two are the same, and by nothing before.
  const until = shown.node("setting-ntfy.quiet_until");
  assert.equal(until.getAttribute("aria-describedby"), null);
  until.value = shown.node("setting-ntfy.quiet_from").value;
  shown.context.showNight();
  assert.equal(until.getAttribute("aria-describedby"), "setting-ntfy.quiet_until-night");
  until.value = "07:00";
  shown.context.showNight();
  assert.equal(until.getAttribute("aria-describedby"), null);
});

test("a label which holds its field is read as its own words, not the field's choices too", async () => {
  const shown = page();
  await shown.loadAll();
  const label = Object.assign(new Node("label"), { htmlFor: "" });
  const first = new Node("span");
  first.textContent = "Repeats";
  const choices = new Node("span");
  choices.classes.add("select");
  const select = new Node("select");
  select.textContent = "NeverEvery day";
  choices.append(select);
  label.append(first, choices);
  shown.node("section-clock").append(label);
  shown.type("repeats");
  assert.equal(shown.hits().map((one) => one.textContent).join("|"), "Repeats");
});

test("the results are not worked out again by a load, whose new lines still reach them", async () => {
  const shown = page({ music: playing("Song") });
  await shown.loadAll();
  shown.type("song");
  const group = shown.node("rows").children[0];
  assert.equal(shown.rows().join(","), "music");
  assert.equal(shown.line("music"), "Song, Artist");
  shown.given.music = playing("Tune");
  shown.given.state = { ...STATE, memories: ["song of mine"] };
  await shown.context.loadMusic();
  await shown.context.load();
  // Still the one result, though the words no longer match its line.
  assert.equal(shown.node("rows").children[0] === group, true);
  assert.equal(shown.rows().join(","), "music");
  assert.equal(shown.line("music"), "Tune, Artist");
  // A new look at the box finds what is there now.
  shown.type("song ");
  assert.equal(shown.rows().join(","), "");
});

test("a hit whose element has been drawn again since only opens its section", async () => {
  const shown = page({ state: { ...STATE, settings: QUIET } });
  await shown.loadAll();
  shown.type("quiet");
  const field = shown.node("setting-ntfy.quiet_from").closest(".field");
  field.parent.replaceChildren();
  await shown.click(shown.hits()[0]);
  assert.equal(shown.body.dataset.open, "notifications");
  assert.equal(field.classes.has("found"), false);
});

test("the list's rows are the sections in their groups, and a tap on one opens it", async () => {
  const shown = page({ state: { ...STATE, restart_needed: true } });
  await shown.loadAll();
  assert.equal(shown.rows().join(","), SECTION_IDS.join(","));
  const names = descendants(shown.node("rows")).filter((one) => one.tag === "h3").map((one) => one.textContent);
  assert.equal(names.join(","), "Now,Home,Daily,Nova");
  const row = descendants(shown.node("rows")).find((one) => one.dataset.open === "memory");
  await shown.click(row);
  assert.equal(shown.body.dataset.open, "memory");
});

// The opening row: what the brain says of a satellite which has said it opens apps and pages.
const OPENING = [
  { name: "pc", connected: true, default: false, travels: false, machine: "pc", called: [], saves_notes: true,
    opens: true, opens_on: true, apps_found: 42, app_names: { gta: "Grand Theft Auto V Enhanced", fc: "EA SPORTS FC 25" },
    pc_device: null },
  { name: "mac", connected: true, default: false, travels: false, machine: "mac", called: [], saves_notes: true,
    opens: false, opens_on: true, apps_found: 0, app_names: {}, pc_device: null },
];
// The box of the app names, which is the one with the placeholder, and the opening switch, by its words.
const appNamesBox = (row) => row.querySelectorAll("input").find((one) => one.placeholder === "GTA = Grand Theft Auto V Enhanced");
const opensSwitch = (row) => row.querySelectorAll("label").find((one) => one.textContent.startsWith("Opens apps and pages"));

test("opens row shown only when satellite.opens", async () => {
  const shown = page({ state: { ...STATE, satellites: OPENING, satellite: null } });
  await shown.context.load();
  const row = satelliteRow(shown, "pc");
  const label = opensSwitch(row);
  assert.equal(label.querySelector("input").checked, true);
  assert.equal(label.querySelector("input").getAttribute("role"), "switch");
  assert.ok(detailsOf(row).includes("Found 42 apps and games."));
  const box = appNamesBox(row);
  assert.equal(box.value, "gta = Grand Theft Auto V Enhanced, fc = EA SPORTS FC 25");
  assert.equal(box.parent.textContent.startsWith("Apps also called"), true);
  // One which has never said it opens things shows none of it.
  const mac = satelliteRow(shown, "mac");
  assert.equal(`${opensSwitch(mac)} ${appNamesBox(mac)} ${detailsOf(mac).some((one) => one.startsWith("Found"))}`,
               "undefined undefined false");
});

test("the opening switch and the app names are sent as they are changed", async () => {
  const shown = page({ state: { ...STATE, satellites: OPENING, satellite: null } });
  await shown.context.load();
  const posts = posting(shown);
  const row = satelliteRow(shown, "pc");
  const box = opensSwitch(row).querySelector("input");
  box.checked = false;
  for (const listener of box.listeners.change || []) await listener({});
  const names = appNamesBox(satelliteRow(shown, "pc"));
  names.value = "GTA = Grand Theft Auto V Enhanced ";
  for (const listener of names.listeners.change || []) await listener({});
  assert.equal(JSON.stringify(posts), JSON.stringify([
    { path: "/api/satellites/opens", name: "pc", on: false },
    { path: "/api/satellites/app-names", name: "pc", text: "GTA = Grand Theft Auto V Enhanced " }]));
});

// The sound when a satellite is ready: a switch on every satellite's row, whatever it can do.
const readySwitch = (row) => row.querySelectorAll("label").find((one) => one.textContent.startsWith("Sound when it's ready"));

test("every satellite has the ready sound switch, as the brain says it is", async () => {
  const shown = page({ state: { ...STATE, satellites: [
    { ...OPENING[1], ready_sound: true }, { ...OPENING[1], name: "pi", ready_sound: false }], satellite: null } });
  await shown.context.load();
  const mac = readySwitch(satelliteRow(shown, "mac")).querySelector("input");
  assert.equal(mac.checked, true);
  assert.equal(mac.getAttribute("role"), "switch");
  assert.equal(readySwitch(satelliteRow(shown, "pi")).querySelector("input").checked, false);
});

test("the ready sound switch is sent as it is changed", async () => {
  const shown = page({ state: { ...STATE, satellites: [{ ...OPENING[1], ready_sound: true }], satellite: null } });
  await shown.context.load();
  const posts = posting(shown);
  const box = readySwitch(satelliteRow(shown, "mac")).querySelector("input");
  box.checked = false;
  for (const listener of box.listeners.change || []) await listener({});
  assert.equal(JSON.stringify(posts), JSON.stringify([{ path: "/api/satellites/ready-sound", name: "mac", on: false }]));
});

// Where a computer plays Nova's music: a choice on a PC's or a Mac's row, when it can say Feishin, else the one line.
const MUSIC_IN = [
  { name: "pc", connected: true, default: false, travels: false, machine: "pc", called: [], saves_notes: true,
    music_in: "feishin", music_in_offered: true, music_in_missing: false },
  { name: "mac", connected: true, default: false, travels: false, machine: "mac", called: [], saves_notes: true,
    music_in: "nova", music_in_offered: false, music_in_missing: true },
  { name: "pi", connected: true, default: false, travels: false, machine: "pi", called: [], saves_notes: false,
    music_in: "nova", music_in_offered: false, music_in_missing: false },
  // Not connected, so it can't say: offered, as the brain checks again when it connects.
  { name: "laptop", connected: false, default: false, travels: false, machine: "pc", called: [], saves_notes: true,
    music_in: "nova", music_in_offered: true, music_in_missing: false },
];
const musicIn = (row) => row.querySelectorAll("label").find((one) => one.textContent.startsWith("Play music in"));
const NEEDS = "Feishin needs its remote control turned on and its password in Nova's .env on that computer.";

test("a computer which can play in Feishin has the choice, as the brain says it is", async () => {
  const shown = page({ state: { ...STATE, satellites: MUSIC_IN, satellite: null } });
  await shown.context.load();
  const label = musicIn(satelliteRow(shown, "pc"));
  const select = label.querySelector("select");
  assert.equal(select.value, "feishin");
  assert.equal(select.querySelectorAll("option").map((one) => `${one.value}=${one.textContent}`).join("|"),
               "nova=Nova|feishin=Feishin");
  assert.equal(detailsOf(satelliteRow(shown, "pc")).includes(NEEDS), false);
  assert.equal(musicIn(satelliteRow(shown, "laptop")).querySelector("select").value, "nova");
});

test("a computer which can't says what it needs, and any other satellite shows nothing of it", async () => {
  const shown = page({ state: { ...STATE, satellites: MUSIC_IN, satellite: null } });
  await shown.context.load();
  const said = (name) => `${musicIn(satelliteRow(shown, name))} ${detailsOf(satelliteRow(shown, name)).includes(NEEDS)}`;
  assert.equal(said("mac"), "undefined true");
  assert.equal(said("pi"), "undefined false");
});

test("a computer set to Feishin whose app can't keeps the choice, with what it needs beside it", async () => {
  const stuck = { ...MUSIC_IN[1], music_in: "feishin", music_in_offered: true, music_in_missing: true };
  const shown = page({ state: { ...STATE, satellites: [stuck], satellite: null } });
  await shown.context.load();
  assert.equal(musicIn(satelliteRow(shown, "mac")).querySelector("select").value, "feishin");
  assert.equal(detailsOf(satelliteRow(shown, "mac")).includes(NEEDS), true);
});

test("the music choice is sent as it is changed, and the rows drawn again", async () => {
  const shown = page({ state: { ...STATE, satellites: MUSIC_IN, satellite: null } });
  await shown.context.load();
  const posts = posting(shown);
  const select = musicIn(satelliteRow(shown, "pc")).querySelector("select");
  select.value = "nova";
  for (const listener of select.listeners.change || []) await listener({});
  assert.equal(JSON.stringify(posts), JSON.stringify([{ path: "/api/satellites/music-in", name: "pc", value: "nova" }]));
});

// What a phone's row has for driving mode: which of its Bluetooth devices is the car, and forgetting its fingerprint.
const PHONE = { name: "phone", spoken: "your phone", connected: true, default: true, travels: true, machine: "phone", phone: true,
                called: [], saves_notes: false, push_to_talk: true, opens: false, music_in_offered: false,
                bluetooth: [{ id: "00112233445566aa", name: "Example Car" }, { id: "00112233445566bb", name: "Example Buds" }],
                car: "00112233445566aa", fingerprint: true };
const carChoice = (row) => row.querySelectorAll("label").find((one) => one.textContent.startsWith("Your car"));
const forgetButton = (row) => row.querySelectorAll("button").find((one) => one.textContent === "Forget its fingerprint");

test("a phone's row has its car to choose, sent as it is changed", async () => {
  const shown = page({ state: { ...STATE, satellites: [PHONE, MUSIC_IN[2]], satellite: "phone" } });
  await shown.context.load();
  const select = carChoice(satelliteRow(shown, "phone")).querySelector("select");
  assert.equal(select.value, "00112233445566aa");
  assert.equal(select.querySelectorAll("option").map((one) => `${one.value}=${one.textContent}`).join("|"),
               "=Not chosen|00112233445566aa=Example Car|00112233445566bb=Example Buds");
  assert.equal(carChoice(satelliteRow(shown, "pi")), undefined);
  assert.equal(forgetButton(satelliteRow(shown, "pi")), undefined);
  const posts = posting(shown);
  select.value = "00112233445566bb";
  for (const listener of select.listeners.change || []) await listener({});
  assert.equal(JSON.stringify(posts),
               JSON.stringify([{ path: "/api/satellites/car", name: "phone", device: "00112233445566bb" }]));
});

test("a phone which has said no devices has no car to choose, and a car no longer paired is said to be", async () => {
  const none = page({ state: { ...STATE, satellites: [{ ...PHONE, bluetooth: [], car: "" }], satellite: "phone" } });
  await none.context.load();
  assert.equal(carChoice(satelliteRow(none, "phone")), undefined);
  const gone = page({ state: { ...STATE, satellites: [{ ...PHONE, bluetooth: [PHONE.bluetooth[1]] }], satellite: "phone" } });
  await gone.context.load();
  const select = carChoice(satelliteRow(gone, "phone")).querySelector("select");
  const chosen = select.querySelectorAll("option").find((one) => one.value === select.value);
  assert.equal(`${chosen.textContent} ${chosen.disabled}`, "No longer paired true");
});

test("forgetting a phone's fingerprint asks first, and is there only while one is kept", async () => {
  const shown = page({ state: { ...STATE, satellites: [PHONE], satellite: "phone" } });
  await shown.context.load();
  const posts = posting(shown);
  const asked = [];
  let answer = false;
  shown.context.confirm = (question) => {
    asked.push(question);
    return answer;
  };
  await shown.click(forgetButton(satelliteRow(shown, "phone")));
  assert.equal(`${asked.length} ${posts.length}`, "1 0");
  assert.equal(asked[0], "Forget your phone's fingerprint? Big things in driving mode stay locked until you let it in again.");
  answer = true;
  await shown.click(forgetButton(satelliteRow(shown, "phone")));
  assert.equal(JSON.stringify(posts), JSON.stringify([{ path: "/api/satellites/forget-fingerprint", name: "phone" }]));
  const none = page({ state: { ...STATE, satellites: [{ ...PHONE, fingerprint: false }], satellite: "phone" } });
  await none.context.load();
  assert.equal(forgetButton(satelliteRow(none, "phone")), undefined);
});

// The shortcut a push-to-talk satellite listens on: its box, by its words, and the line which says another program has it.
const SHORTCUTS = [
  { name: "pc", connected: true, default: false, travels: false, machine: "pc", called: [], saves_notes: true,
    push_to_talk: true, shortcut: "ctrl+alt+n", shortcut_taken: false },
  { name: "mac", connected: true, default: false, travels: false, machine: "mac", called: [], saves_notes: true,
    push_to_talk: true, shortcut: "", shortcut_taken: true },
  { name: "home-assistant", connected: true, default: true, travels: false, machine: "pi", called: [], saves_notes: false,
    push_to_talk: false, shortcut: "ctrl+alt+n", shortcut_taken: false },
];
const shortcutBox = (row) => row.querySelectorAll("input").find((one) => one.placeholder === "none");
const IN_USE = "In use by another program on that computer.";

test("a push-to-talk satellite has a box for its shortcut, and a wake-word one has none", async () => {
  const shown = page({ state: { ...STATE, satellites: SHORTCUTS, satellite: null } });
  await shown.context.load();
  const box = shortcutBox(satelliteRow(shown, "pc"));
  assert.equal(box.value, "ctrl+alt+n");
  // Said in words by the label which holds it, as the other names' box is.
  assert.equal(`${box.parent.tag} ${box.parent.textContent.startsWith("Shortcut to listen")}`, "label true");
  // None is an empty box, which the placeholder says.
  assert.equal(shortcutBox(satelliteRow(shown, "mac")).value, "");
  assert.equal(shortcutBox(satelliteRow(shown, "home-assistant")), undefined);
  // The names' box is still the first, and the shortcut's is another.
  assert.notEqual(calledBox(satelliteRow(shown, "pc")), box);
});

test("the line about a shortcut in use is drawn only when it is", async () => {
  const shown = page({ state: { ...STATE, satellites: SHORTCUTS, satellite: null } });
  await shown.context.load();
  const inUse = (name) => detailsOf(satelliteRow(shown, name)).includes(IN_USE);
  assert.equal(`${inUse("pc")} ${inUse("mac")} ${inUse("home-assistant")}`, "false true false");
});

test("a shortcut Windows keeps for itself is not sent looking for another program", async () => {
  // Win+L and most Win+letter keys are Windows' own: "another program" had a stranger looking for one
  // that isn't there. The Mac's line is as it was.
  const taken = SHORTCUTS.map((one) => (one.name === "pc" ? { ...one, shortcut_taken: true } : one));
  const shown = page({ state: { ...STATE, satellites: taken, satellite: null } });
  await shown.context.load();
  const details = (name) => detailsOf(satelliteRow(shown, name));
  assert.equal(details("pc").includes("In use by Windows or another program on that computer."), true);
  assert.equal(`${details("pc").includes(IN_USE)} ${details("mac").includes(IN_USE)}`, "false true");
});

test("a shortcut is sent as it is changed, and the rows drawn again", async () => {
  const shown = page({ state: { ...STATE, satellites: SHORTCUTS, satellite: null } });
  await shown.context.load();
  const posts = posting(shown);
  const box = shortcutBox(satelliteRow(shown, "pc"));
  box.value = "Ctrl + Shift + F5 ";
  assert.equal(posts.length, 0);
  for (const listener of box.listeners.change || []) await listener({});
  assert.equal(JSON.stringify(posts), JSON.stringify([
    { path: "/api/satellites/shortcut", name: "pc", text: "Ctrl + Shift + F5 " }]));
  // Enter ends the typing, as it does in the names' box.
  let left = 0;
  box.blur = () => { left += 1; };
  for (const listener of box.listeners.keydown || []) await listener({ key: "Enter" });
  assert.equal(left, 1);
});

// What /api/home-choices says, with the PCs a satellite can be chosen from.
const choices = (satellite_pcs) => ({ available: true, lists: [], sending: [], weather: null, pcs: null, satellite_pcs });

test("a PC choice is shown only when Home Assistant lists more than one PC", async () => {
  const two = [{ ...OPENING[0], pc_device: "laptop" }, OPENING[1]];
  const shown = page({ state: { ...STATE, satellites: two, satellite: null },
                       choices: choices([{ device: "desk", name: "Desk" }, { device: "laptop", name: "Laptop" }]) });
  const choose = (row) => {
    const label = row.querySelectorAll("label").find((one) => one.textContent.startsWith("Which PC in Home Assistant"));
    return label ? label.querySelector("select") : undefined;
  };
  await shown.context.load();
  // Not until Home Assistant's choices have come: the state alone has no PCs.
  assert.equal(choose(satelliteRow(shown, "pc")), undefined);
  await shown.context.loadHomeChoices();
  const select = choose(satelliteRow(shown, "pc"));
  assert.equal(select.value, "laptop");
  assert.equal(select.querySelectorAll("option").map((one) => one.textContent).join("|"), "Not chosen|Desk|Laptop");
  assert.equal(choose(satelliteRow(shown, "mac")), undefined);
  const posts = posting(shown);
  select.value = "desk";
  for (const listener of select.listeners.change || []) await listener({});
  assert.equal(JSON.stringify(posts), JSON.stringify([{ path: "/api/satellites/pc", name: "pc", device: "desk" }]));
  // With one PC, or none, there is nothing to choose from.
  for (const none of [[], [{ device: "desk", name: "Desk" }]]) {
    const one = page({ state: { ...STATE, satellites: OPENING, satellite: null }, choices: choices(none) });
    await one.context.load();
    await one.context.loadHomeChoices();
    assert.equal(choose(satelliteRow(one, "pc")), undefined);
  }
});

test("Status's tile for speech to text says how it is, as the others do, with the model's name as its small line", async () => {
  // Its value was "Nemotron", a model's name, where the tiles beside it say "Listening" and "1.8s".
  const tiles = async (speechToText) => {
    const shown = page({ state: { ...STATE, status: { ...STATE.status, speech_to_text: speechToText } } });
    await shown.context.load();
    return shown.node("status").children[2];
  };
  const parts = (tile) => ["label", "value", "detail"].map((name) => tile.querySelector(`.${name}`).textContent).join("|");
  assert.equal(parts(await tiles("ready")), "Speech to text|Ready|Nemotron, on the brain");
  assert.equal(parts(await tiles("missing")), "Speech to text|Missing|Nemotron, on the brain");
});

test("the page says its public address and spells Nginx Proxy Manager out once, never NPM", () => {
  // "Page password (for NPM)" and "its NPM address" said nothing to someone who has not set that up.
  const words = HTML.replace(/<!--[\s\S]*?-->/g, "");
  assert.equal(/NPM/.test(words), false);
  assert.equal(words.split("Nginx Proxy Manager").length - 1, 1);
  assert.equal(words.includes("The page password is only for the page's public address (through Nginx Proxy Manager): it lets "
    + "you in there, and a new one logs out every other device using it."), true);
  assert.equal(words.includes(">Approvals are only at the page's Tailscale address.</p>"), true);
  const shown = page();
  shown.context.showPagePassword({ route: "tailnet", set: false });
  assert.equal(shown.node("page-password").querySelector("label").textContent, "Page password (for the public address)");
  // No word a person reads in the script has it either: only its notes do.
  const read = SCRIPT.split("\n").filter((line) => !line.trim().startsWith("//")).join("\n");
  assert.equal(/NPM|Nginx/.test(read), false);
});

test("one thing has one name on the page: the restart's two buttons, the library check, and the page never names itself", () => {
  // The save bar's button said "Restart now" where Status's, the same press, says "Restart Nova".
  const button = (id) => new RegExp(`<button[^>]*id="${id}"[^>]*>([^<]*)</button>`).exec(HTML)[1];
  assert.equal(`${button("restart-button")}|${button("restart-now")}`, "Restart Nova|Restart Nova");
  assert.equal(button("clean-start"), "Check the library");
  // "Search Nova's page" and "Nova's page password" named the page on the page itself.
  assert.equal(HTML.includes(`placeholder="Search this page" aria-label="Search this page"`), true);
  assert.equal(HTML.includes(`<label class="how" for="login-password">Page password</label>`), true);
  const words = `${HTML.replace(/<!--[\s\S]*?-->/g, "")}\n${SCRIPT.split("\n").filter((line) => !line.trim().startsWith("//")).join("\n")}`;
  assert.equal(/Nova's page|Nova's settings page/.test(words), false);
  // The player with nothing on says it as its row in the list does, and as Nova says it aloud.
  assert.equal(HTML.includes(`<p class="title" id="track">Nothing's playing</p>`), true);
  assert.equal(/Nothing playing/.test(`${words}\n${LIST}`), false);
});

test("a clock's secret is its password on the page, as a satellite's is, while the address it opens still carries key", async () => {
  // It was a "key" on a clock's row, in its question and in its panel, beside a satellite's "password" for the same thing.
  const displays = { port: 8767, list: [{ id: "d1", name: "Desk", satellite: null, brightness: 50, home_after: 60 }] };
  const shown = page({ state: { ...STATE, displays } });
  await shown.context.load();
  const buttons = shown.node("displays").children[0].querySelectorAll("button");
  assert.equal(buttons.map((one) => `${one.textContent}: ${one.getAttribute("aria-label")}`).join("|"),
               "New password: Give the Desk clock a new password|Remove: Remove the Desk clock");
  const asked = [];
  shown.context.confirm = (question) => {
    asked.push(question);
    return true;
  };
  const posts = posting(shown, { success: true, message: "The Desk clock has a new password. It's shown only this once.",
                                 key: "made-up", path: "/display#key=made-up" });
  await shown.click(buttons[0]);
  assert.equal(asked.join("|"), "Give the Desk clock a new password? Its old one stops working now, so it shows nothing until "
    + "its kiosk app opens the new address.");
  // What Nova is asked, and what it answers with, are named as they were.
  assert.equal(posts.map((one) => `${one.path} ${one.id}`).join("|"), "/api/displays/key d1");
  assert.equal(shown.node("display-key-about").textContent, "The Desk clock's new password, shown only this once:");
  assert.equal(shown.node("display-key-text").textContent, "made-up");
  assert.equal(withTicks(shown.node("display-key-how")), "Open `http://<the brain's address>:8767/display#key=made-up` in the "
    + "clock's kiosk app, with the brain's address on your Wi-Fi.");
  shown.context.showDisplayKey("Hall", { key: "made-up", path: "/display#key=made-up" }, true);
  assert.equal(shown.node("display-key-about").textContent, "The Hall clock's password, shown only this once:");
});

test("every Remove is marked as taking something away, a team's too, and is ember before it's touched", async () => {
  // The ember showed only under a pointer, which a phone hasn't got, and a team's Remove wasn't marked at all.
  const shown = page({ state: { ...STATE, satellites: NAMED, satellite: "pc" }, football: TEAMS });
  await shown.loadAll();
  const removes = (list) => shown.node(list).children.flatMap((row) => row.querySelectorAll("button"))
    .filter((one) => one.textContent === "Remove").map((one) => one.classes.has("danger")).join(",");
  assert.equal(removes("football"), "true,true,true");
  assert.equal(removes("satellites"), "true,true,true");
  assert.match(STYLE, /\n\.button\.quiet\.danger:not\(:disabled\) \{ color: var\(--ember\); \}\n/);
});

test("with a phone's largest text the time goes under Nova's name, whose words stay whole", () => {
  // The name's width counted for nothing there, so it was left a strip beside the time: "N", "ov", "a".
  // On its side the phone had a computer's sizes, and the masthead was the whole screen.
  const phone = STYLE.split("@media (max-width: 719px), (max-height: 499px) {\n")[1];
  assert.match(phone, /^  \.masthead \{\n    flex-wrap: wrap;/);
  assert.match(phone, /\n  \.identity \{\n    flex: 1 1 min-content;/);
  assert.match(STYLE, /\n\.masthead \.name \{ overflow-wrap: break-word; \}\n/);
});

test("each removal with no Undo asks the same way: what goes, that it can't be undone, and what is lost", async () => {
  // A routine asked only "Delete Good morning?", and was the one thing on the page deleted, not removed.
  const routine = { id: "r1", name: "Good morning", phrases: ["good morning"], at: "", repeat: "daily", steps: ["what's on today"],
                    satellite: null };
  const shown = page({ state: { ...STATE, satellites: [NAMED[1]], satellite: "pc", routines: [routine] } });
  await shown.context.load();
  const asked = [];
  shown.context.confirm = (question) => {
    asked.push(question);
    return false;
  };
  await shown.context.removeSatellite(NAMED[1]);
  await shown.context.removeDisplay({ id: "d1", name: "Desk" });
  await shown.context.removePasskey({ id: "p1", name: "Phone" }, shown.node("made-up-button"));
  shown.context.openEditor(routine);
  await shown.context.removeRoutine();
  assert.equal(asked.map((question) => question.split(". ")[0]).join("|"),
    "Remove the PC? This can't be undone|Remove the Desk clock? This can't be undone|"
    + "Remove the Phone passkey? This can't be undone|Remove the Good morning routine? This can't be undone");
  assert.equal(asked[1], "Remove the Desk clock? This can't be undone. It stops working now, and can't until it's added again.");
  assert.equal(asked[2], "Remove the Phone passkey? This can't be undone. It can't approve anything once it's gone.");
  assert.equal(asked[3], "Remove the Good morning routine? This can't be undone. Its words, its time and its steps go with it.");
  // The routine's button says Remove, as every other one on the page does.
  assert.equal(HTML.includes(`id="delete-routine">Remove</button>`), true);
  assert.equal(/>Delete</.test(HTML), false);
});

// A followed team as /api/football gives one, with every announcement on.
const team = (id, name) => ({ id, name, stale: false,
                              switches: { starting: true, goals: true, half_time: true, second_half: true, full_time: true } });
const TEAMS = { available: true, teams: [team("364", "Liverpool"), team("359", "Arsenal")], unknown: ["Stevnage"], trimmed: false };

test("a team Home Assistant can't read right now says so under its name", async () => {
  const shown = page({ football: { ...TEAMS, teams: [{ ...team("364", "Liverpool"), stale: true }, team("359", "Arsenal")] } });
  await shown.loadAll();
  const [stale, fresh] = shown.node("football").children;
  assert.equal(stale.textContent.includes("LiverpoolCan't be read right now"), true);
  assert.equal(fresh.textContent.includes("Can't be read"), false);
});

test("Remove under a team is answered with an Undo, which puts it back and draws the teams again", async () => {
  // It unfollowed at once with no way back but typing the team again, which Home Assistant can take a minute over.
  const shown = page({ football: TEAMS });
  shown.context.requestAnimationFrame = (run) => run();
  await shown.loadAll();
  const asked = [];
  const reach = shown.context.fetch;
  shown.context.fetch = async (path, options) => {
    if (!options || options.method !== "POST") {
      asked.push(path);
      return reach(path, options);
    }
    const body = JSON.parse(options.body);
    asked.push(`POST ${path} ${body.name || body.token}`);
    const said = path === "/api/undo" ? { success: true, message: "You're following Arsenal again." }
      : { success: true, message: "You've stopped following Arsenal.", undo: "made-up-token" };
    return { ok: true, status: 200, json: async () => said, text: async () => "" };
  };
  const remove = (row) => row.querySelectorAll("button").find((one) => one.textContent === "Remove");
  await shown.click(remove(shown.node("football").children[1]));
  assert.equal(asked.join("|"), "POST /api/football/unfollow Arsenal|/api/football");
  // Said in a toast of its own, with Undo, as a timer's removal is.
  const [undo] = shown.node("undos").children;
  assert.equal(undo.textContent, "You've stopped following Arsenal.Undo");
  assert.equal(shown.node("toast").textContent, "");
  await shown.click(undo.querySelector("button"));
  // The teams are asked for again, not only the state, and again once Home Assistant's sensor has caught up.
  assert.equal(asked.slice(2).join("|"), "POST /api/undo made-up-token|/api/football");
  assert.equal(shown.node("undos").children.length, 0);
  assert.equal(shown.node("toast").textContent, "You're following Arsenal again.");
  const before = asked.length;
  shown.wait(8000);
  assert.equal(asked.slice(before).join("|"), "/api/football|/api/football");
  // An entry Home Assistant found no team by is taken out the same way.
  shown.given.football = TEAMS;
  await shown.context.loadFootball();
  await shown.click(remove(shown.node("football").children[2]));
  assert.equal(asked.at(-2), "POST /api/football/unfollow Stevnage");
  assert.equal(shown.node("undos").children.length, 1);
});

test("a Mac which opens things is never asked which PC in Home Assistant it is", async () => {
  // Every satellite which opens apps was asked, and a Mac does: but Nova only ever uses the answer for a PC,
  // to tell whether it is off and which one a power word sleeps.
  const mac = { ...OPENING[1], opens: true, apps_found: 12 };
  const shown = page({ state: { ...STATE, satellites: [OPENING[0], mac], satellite: null },
                       choices: choices([{ device: "desk", name: "Desk" }, { device: "laptop", name: "Laptop" }]) });
  await shown.context.load();
  await shown.context.loadHomeChoices();
  const selects = (name) => satelliteRow(shown, name).querySelectorAll("select").length;
  // The Mac still has its opening switch and its apps' names.
  assert.equal(Boolean(opensSwitch(satelliteRow(shown, "mac"))), true);
  assert.equal(`${selects("pc")} ${selects("mac")}`, "1 0");
});

test("the box for a team to follow has a placeholder a narrow phone has room for, and a label which says the rest", () => {
  // "A team to follow, e.g. Liverpool" was cut at "Liverp" on a phone 360 wide, where the box shows about 27 letters.
  const box = /<input[^>]*id="follow-name"[^>]*>/.exec(HTML)[0];
  const placeholder = /placeholder="([^"]*)"/.exec(box)[1];
  assert.equal(placeholder, "A team, e.g. Liverpool");
  assert.equal(placeholder.length <= 24, true);
  // What it is for is still said to a screen reader, and found by a search, by its label.
  assert.equal(HTML.includes(`<label class="visually-hidden" for="follow-name">A team to follow</label>`), true);
});

test("with Nova out of reach the list keeps what Nova last said, as the sections do, until it answers again", async () => {
  const shown = page({ state: { ...STATE, memories: ["One", "Two"] }, music: playing("Song"), football: TEAMS });
  await shown.loadAll();
  const lines = () => `${shown.line("music")}|${shown.line("memory")}|${shown.line("football")}`;
  const before = "Song, Artist|2 things remembered|2 teams followed";
  assert.equal(lines(), before);
  // Nova goes: each look fails as it comes round. Until the quick look has found Nova gone, a part
  // which fails says nothing, as one which fails while Nova answers does.
  const reach = shown.context.fetch;
  shown.context.fetch = async () => {
    throw new Error("down");
  };
  await shown.context.loadMusic();
  assert.equal(shown.line("music"), "");
  // Found gone, the list is what Nova last said, the song too, and stays so as the other looks fail.
  await shown.context.live();
  assert.equal(shown.body.classes.has("offline"), true);
  assert.equal(lines(), before);
  await shown.context.load();
  await shown.context.loadFootball();
  await shown.context.loadMusic();
  assert.equal(lines(), before);
  // Back at the first look that answers, with what it asks again then left waiting: each line stays
  // until its own look is answered, so none blinks empty as Nova returns.
  shown.context.fetch = async (path, options) => (path === "/api/live" ? reach(path, options) : new Promise(() => {}));
  await shown.context.live();
  assert.equal(shown.body.classes.has("offline"), false);
  assert.equal(lines(), before);
  // Then it is what Nova says now, and a part which fails says nothing, as before Nova went.
  shown.given.music = playing("Tune");
  shown.given.state = { ...STATE, memories: ["One"] };
  shown.context.fetch = async (path, options) => {
    if (path === "/api/football") throw new Error("down");
    return reach(path, options);
  };
  await shown.loadAll();
  assert.equal(lines(), "Tune, Artist|1 thing remembered|");
});

test("with Nova out of reach a line says so wherever the page is, the body is marked, and the song's bar stops", async () => {
  const song = { ...MUSIC, now: { track: "Song", artist: "Artist", album: "", playing: true, cover: null, duration: 200, position: 50 } };
  const shown = page({ music: song });
  // The page's clock, held still: the song was heard of at 0 seconds, Nova lost at 10.
  const at = (seconds) => vm.runInContext(`Date.now = () => ${1800000000000 + seconds * 1000}`, shown.context);
  at(0);
  await shown.loadAll();
  const reach = shown.context.fetch;
  const lost = async (path, options) => {
    if (path === "/api/live") throw new Error("down");
    return reach(path, options);
  };
  shown.context.fetch = lost;
  at(10);
  await shown.context.live();
  assert.equal(shown.node("doing").textContent, "Can't reach Nova");
  assert.equal(shown.body.classes.has("offline"), true);
  assert.equal(shown.node("unreachable").hidden, false);
  assert.equal(shown.node("unreachable").textContent, "Can't reach Nova: showing what it last said");
  // A minute on, the song is where it was when Nova was lost.
  at(70);
  shown.context.drawProgress();
  assert.equal(shown.node("elapsed").textContent, "1:00");
  await shown.context.live();
  shown.context.drawProgress();
  assert.equal(shown.node("elapsed").textContent, "1:00");
  // Back at the first look that answers - with what it asks again then left waiting, as it doesn't matter here.
  shown.context.fetch = async (path, options) => (path === "/api/live" ? reach(path, options) : new Promise(() => {}));
  await shown.context.live();
  assert.equal(shown.body.classes.has("offline"), false);
  assert.equal(shown.node("unreachable").hidden, true);
});
