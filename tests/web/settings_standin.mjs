// A stand-in for the settings page, for the tests of its parts which change things: lights, volumes,
// routines, clocks, keys and passkeys, the login, Undo and Restart, and a reload for an update - see
// voice_assistant/web/settings.js and settings.html. It is not a test file itself.
//
// As in settings_rows.test.mjs, the page's scripts are run in a context of their own (settings_list.js,
// phone_app.js, base64url.js, then settings.js) over nodes which keep their children, classes and attributes
// and which the page's own selectors find. Besides that: every ask the page makes is kept, with what a change
// sent; the page's clock is held by the test and stepped by hand, so nothing waits on real time; and the page
// can be set up as the browser does at its load, which is where the add forms, the routine editor, Restart
// and Log out everywhere are given their handlers. Only small strings, numbers and booleans are compared, never the
// stand-in's nodes, as a failing comparison of those would print the whole tree.

import { readFileSync } from "node:fs";
import vm from "node:vm";

const web = (name) => readFileSync(new URL(`../../voice_assistant/web/${name}`, import.meta.url), "utf8");
const LIST = web("settings_list.js");
const PHONE = web("phone_app.js");
const BASE64URL = web("base64url.js");
const POUNDS = web("pounds.js");
const SCRIPT = web("settings.js");
export const HTML = web("settings.html");

// What has the focus, and the top-level nodes of the page now being tested - which is what a node is
// "connected" to.
let active = null;
let roots = new Set();

// One simple selector, as far as the page's own use: a tag, classes, attributes, and :active.
const SIMPLE = /^([a-z0-9]*)((?:\.[\w-]+)*)((?:\[[\w-]+(?:="[^"]*")?\])*)(:active)?$/;

// What can be typed in or chosen from, as a form's elements.
const FIELDS = new Set(["input", "select", "textarea"]);

// An element, as far as the page's script uses one.
export class Node {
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
    // Each property set on the style, which a test can read back.
    const properties = new Map();
    this.style = {
      properties,
      setProperty: (name, value) => properties.set(name, value),
      removeProperty: (name) => properties.delete(name),
    };
    this.listeners = {};
    this.attributes = new Map();
    this.classes = new Set();
    this.held = "";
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

  // A value is always text, as the browser's is.
  get value() {
    return this.held;
  }

  set value(value) {
    this.held = String(value);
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

  get childElementCount() {
    return this.children.filter((child) => child.tag !== "#text").length;
  }

  // What a form holds which can be typed in or chosen from.
  get elements() {
    return descendants(this).filter((one) => FIELDS.has(one.tag));
  }

  // A form put back as it was drawn: here, every field emptied.
  reset() {
    for (const one of this.elements) one.value = "";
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

  scrollIntoView() {}
}

// Every node under one, in order.
export function descendants(node) {
  return node.children.flatMap((child) => [child, ...descendants(child)]);
}

// What /api/state says, with nothing in it.
export const STATE = {
  wake_word: "Hey Nova", muted: false, satellites: [], satellites_unreadable: false, satellite: null,
  status: { reply_ms: null, replies: 0, started: 1700000000, speech_to_text: "ready", ntfy: null, problems: [] },
  volumes: {}, clock: { timers: [], alarms: [] }, memories: [], routines: [],
  displays: { port: 0, list: [] }, keys: [], settings: [], settings_problem: "", restart_needed: false, page: "one",
  journeys: null,
};

// What /api/login-state says at the page's Tailscale address, where no login is needed.
export const DIRECT = { route: "direct", logged_in: true, password_set: true, page: "one" };

// A moment well away from any change of clock, in epoch milliseconds, which the page's clock starts at.
const START = Date.UTC(2026, 10, 18, 14, 0, 0);

// Lets everything the page has begun that waits on nothing but answers already given run to its end.
export async function settle() {
  for (let turn = 0; turn < 20; turn += 1) await new Promise((done) => setImmediate(done));
}

// An answer from Nova with a status other than 200, as a 401 for a login which has ended.
export class Status {
  constructor(status, body = {}) {
    this.status = status;
    this.body = body;
  }
}

// The page's scripts over a stand-in page.
//
// `answers` is what Nova says to each path the page asks, by the path: what it answers with, or a function
// of what was asked ({ path, method, body }) which gives that, or null for an ask which fails with a 500, or a
// Status for one answered with another.
// A change (a POST) not answered here is answered { success: true, message: "Done." }. `wired` leaves the
// page to be set up by wire(), as the browser does at its load, rather than with its list alone.
// `navigator` and `protocol` are the browser's, and `passkeys` whether it can make one. `app` is what the
// window of Nova's app for Android phones has to talk to the app by, which no browser's has.
export function page({ answers = {}, wired = false, navigator = {}, protocol = "https:", passkeys = false,
                       app = null } = {}) {
  roots = new Set();
  active = null;
  const everything = () => [...roots].flatMap((root) => [root, ...descendants(root)]);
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

  // The page's clock, held still until a test steps it. Each timer is kept with when it is due.
  const clock = { now: START, timers: [] };
  const setTimeout = (run, milliseconds = 0) => {
    clock.timers.push({ run, at: clock.now + Math.max(0, Number(milliseconds) || 0), live: true });
    return clock.timers.length;
  };
  const clearTimeout = (id) => {
    if (clock.timers[id - 1]) clock.timers[id - 1].live = false;
  };

  // Each ask, in order, as "GET /api/state" or "POST /api/light"; and what each change sent, with its path.
  const asked = [];
  const sent = [];
  const reloads = [];
  const questions = [];
  const shown = {};
  const given = { "/api/login-state": DIRECT, "/api/state": STATE, "/api/live": { activity: "idle", stoppable: false },
                  "/api/home": { available: false }, ...answers };
  const reply = (status, body) => ({ ok: status < 400, status, json: async () => body, text: async () => "" });
  const window = {
    scrollY: 0,
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    scrollTo() {},
    addEventListener() {},
    removeEventListener() {},
    ...(passkeys ? { PublicKeyCredential: class PublicKeyCredential {} } : {}),
    ...(app ? { novaPhone: app } : {}),
  };
  const context = vm.createContext({
    document,
    window,
    navigator,
    location: { hash: "", pathname: "/settings", search: "", protocol, reload: () => reloads.push(clock.now) },
    history: { state: null, pushState() {}, replaceState() {}, back() {} },
    setTimeout,
    clearTimeout,
    requestAnimationFrame: (run) => run(),
    AbortController,
    console,
    atob,
    btoa,
    NovaSky: { draw() {} },
    // What the page asks before something is done, answered as the test says (yes, unless told otherwise).
    confirm(question) {
      questions.push(question);
      return shown.confirming !== false;
    },
    Option: class extends Node {
      constructor(text, value) {
        super("option");
        this.textContent = text;
        this.value = value;
      }
    },
    async fetch(path, options = {}) {
      const method = options.method || "GET";
      const body = options.body ? JSON.parse(options.body) : null;
      asked.push(`${method} ${path}`);
      if (method === "POST") sent.push({ path, ...body });
      if (shown.down) throw new TypeError("Failed to fetch");
      if (!(path in given)) return reply(200, method === "POST" ? { success: true, message: "Done." } : {});
      const said = typeof given[path] === "function" ? given[path]({ path, method, body }) : given[path];
      if (said === null) return reply(500, {});
      // An answer with a status of its own, as a 401 for a login which has ended.
      if (said instanceof Status) return reply(said.status, said.body);
      return reply(200, said);
    },
  });
  context.heldNow = () => clock.now;
  vm.runInContext("Date.now = () => heldNow()", context);
  vm.runInContext(LIST, context);
  vm.runInContext(PHONE, context);
  vm.runInContext(BASE64URL, context);
  vm.runInContext(POUNDS, context);
  vm.runInContext(SCRIPT, context);
  const node = (id) => document.getElementById(id);

  Object.assign(shown, {
    context,
    node,
    given,
    asked,
    sent,
    reloads,
    questions,
    clock,
    body: document.body,
    // Whether the page's confirm() says yes; and whether Nova can be reached at all.
    confirming: true,
    down: false,
    // What has the focus now.
    focused: () => active,
    // The asks made since the count given, as one string.
    since: (count) => asked.slice(count).join("|"),
    // The changes sent to a path, each as what was sent.
    sentTo: (path) => sent.filter((one) => one.path === path),
    // The page set up as the browser does when its document has loaded: every handler given, then the
    // first look at the login, which shows the page. Hidden meanwhile, so none of the regular looks starts:
    // each test asks for what it needs itself.
    async wire() {
      document.hidden = true;
      for (const listener of listeners.DOMContentLoaded || []) listener({});
      await settle();
      document.hidden = false;
    },
    // A click, as the browser sends one, waited for.
    async click(one) {
      await Promise.all((one.listeners.click || []).map((listener) => listener({ target: one, preventDefault() {} })));
      await settle();
    },
    // A form sent: its submit listeners, waited for.
    async submit(form) {
      await Promise.all((form.listeners.submit || []).map((listener) => listener({ target: form, preventDefault() {} })));
      await settle();
    },
    // A field given a value as it's typed or dragged: its input listeners.
    input(field, value) {
      field.value = value;
      for (const listener of field.listeners.input || []) listener({ target: field });
    },
    // A field let go of with a value: its change listeners, waited for.
    async change(field, value) {
      if (value !== undefined) {
        if (field.type === "checkbox") field.checked = value;
        else field.value = value;
      }
      await Promise.all((field.listeners.change || []).map((listener) => listener({ target: field })));
      await settle();
    },
    // A key pressed in a field.
    press(field, key) {
      for (const listener of field.listeners.keydown || []) listener({ key, target: field });
    },
    // The page's clock stepped on by the milliseconds given, each timer due by then run in turn as it
    // falls due, with what it begins let run. What has been answered already is let run first.
    async advance(milliseconds) {
      await settle();
      const until = clock.now + milliseconds;
      for (;;) {
        const due = clock.timers.filter((one) => one.live && one.at <= until).sort((a, b) => a.at - b.at)[0];
        if (!due) break;
        due.live = false;
        clock.now = Math.max(clock.now, due.at);
        due.run();
        await settle();
      }
      clock.now = until;
    },
    // Whether the text given is anywhere in the page: in a node's words, a field's value or an attribute.
    holds: (text) => everything().some((one) => one.text.includes(text) || one.held.includes(text)
      || [...one.attributes.values()].some((value) => value.includes(text))),
    // How many timers are waiting.
    waiting: () => clock.timers.filter((one) => one.live).length,
    // The page's own variables and what it makes from them.
    get: (code) => vm.runInContext(code, context),
    set(code, value) {
      context.value = value;
      vm.runInContext(`${code} = value`, context);
    },
  });
  if (!wired) context.setUpList();
  return shown;
}

// An element made for a test, as the HTML would have it in the page: a form's button, say.
export function made(tag, fields = {}) {
  return Object.assign(new Node(tag), fields);
}
