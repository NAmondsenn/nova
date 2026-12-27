// A feature's settings in its own section, and the one save bar - see
// voice_assistant/web/settings.js, settings.html and settings_list.js.
//
// The page's scripts are run in a context of their own, settings_list.js then settings.js, over
// a small stand-in for the page: nodes which keep their children, attributes and classes, the
// blocks the HTML names for the settings, and a fetch which answers as Nova would. Only small
// strings, numbers and booleans are compared, never the stand-in's nodes, as a failing
// comparison of those would print the whole tree.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const web = (name) => readFileSync(new URL(`../../voice_assistant/web/${name}`, import.meta.url), "utf8");
const LIST = web("settings_list.js");
const SCRIPT = web("settings.js");
const HTML = web("settings.html");

// The sections which have a block for their settings in the page.
const BLOCKS = [...HTML.matchAll(/<div class="settings-of" data-settings="([a-z]+)"/g)].map((one) => one[1]);

// What has the focus, as the stand-in page has it.
let active = null;

// An element, as far as the page's script uses one.
class Node {
  constructor(tag) {
    this.tag = tag;
    this.text = "";
    this.children = [];
    this.parent = null;
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
    this.dataset = {};
    this.style = { setProperty() {} };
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

  get textContent() {
    return this.text + this.children.map((child) => child.textContent).join("");
  }

  set textContent(value) {
    this.text = String(value);
    this.children = [];
  }

  // Text is a node of its own here, as the page appends it as well as elements.
  append(...nodes) {
    this.children.push(...this.adopt(nodes));
  }

  replaceChildren(...nodes) {
    this.text = "";
    this.children = this.adopt(nodes);
  }

  adopt(nodes) {
    return nodes.map((node) => {
      const made = typeof node === "string" ? Object.assign(new Node("#text"), { text: node }) : node;
      made.parent = this;
      return made;
    });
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

  // The nearest of this node and the ones above it with the class named, as ".field".
  closest(selector) {
    const name = selector.slice(1);
    for (let node = this; node; node = node.parent) if (node.classes.has(name)) return node;
    return null;
  }

  contains(other) {
    for (let node = other; node; node = node.parent) if (node === this) return true;
    return false;
  }

  querySelector() {
    return null;
  }

  querySelectorAll() {
    return [];
  }

  focus() {
    active = this;
  }
}

// Every node under one, in order.
function descendants(node) {
  return node.children.flatMap((child) => [child, ...descendants(child)]);
}

// What /api/state says, with no settings.
const STATE = {
  wake_word: "Hey Nova", muted: false, satellites: [], satellites_unreadable: false, satellite: null,
  status: { reply_ms: null, replies: 0, started: 1700000000, speech_to_text: "ready", ntfy: null, problems: [] },
  volumes: {}, clock: { timers: [], alarms: [] }, memories: [], routines: [],
  displays: { port: 0, list: [] }, keys: [], settings: [], settings_problem: "", restart_needed: false, page: "one",
};

// A setting as /api/state gives one, with made-up values.
const number = (key, value) => ({ key, label: `Label of ${key}`, used: "Used straight away", kind: "number", value,
                                  form: "number", min: 0, max: 100, whole: true });
const yesNo = (key, value) => ({ key, label: `Label of ${key}`, used: "Used straight away", kind: "yes/no", value });
const timeOf = (key, value) => ({ key, label: `Label of ${key}`, used: "Used straight away", kind: "text", value,
                                  form: "time" });
const SETTINGS = [number("football.kickoff_minutes", 15), number("voice.speed", 1),
                  yesNo("sounds.reminder_enabled", true), number("made.up", 7)];

// The page's scripts over a stand-in page, the save answered as `saved`.
function page({ state = { ...STATE, settings: SETTINGS }, saved = { success: true, message: "Saved." } } = {}) {
  const nodes = new Map();
  const blocks = new Map(BLOCKS.map((id) => [id, new Node("div")]));
  const listeners = {};
  const posted = [];
  const everything = () => [...blocks.values()].flatMap((block) => descendants(block));
  const document = {
    hidden: false,
    body: new Node("body"),
    get activeElement() {
      return active;
    },
    getElementById(id) {
      const found = everything().find((one) => one.id === id);
      if (found) return found;
      if (!nodes.has(id)) nodes.set(id, new Node("div"));
      return nodes.get(id);
    },
    createElement: (tag) => new Node(tag),
    createElementNS: (namespace, tag) => new Node(tag),
    // The only two things the settings are looked for by: a section's block, and what's
    // part of the settings form wherever it's drawn.
    querySelector(selector) {
      const block = /^\[data-settings="([a-z]+)"\]$/.exec(selector);
      return block ? blocks.get(block[1]) || null : null;
    },
    querySelectorAll(selector) {
      if (!selector.includes('[form="settings"]')) return [];
      return everything().filter((one) => ["input", "select"].includes(one.tag) && one.getAttribute("form") === "settings");
    },
    addEventListener(kind, listener) {
      (listeners[kind] ||= []).push(listener);
    },
  };
  // The window keeps its listeners, for the one which asks before the page is left.
  const windowListeners = {};
  const window = {
    scrollY: 0,
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    scrollTo() {},
    addEventListener(kind, listener) {
      (windowListeners[kind] ||= []).push(listener);
    },
    removeEventListener(kind, listener) {
      windowListeners[kind] = (windowListeners[kind] || []).filter((one) => one !== listener);
    },
  };
  const answers = { state };
  const answer = (body) => ({ ok: true, status: 200, json: async () => body, text: async () => "" });
  // Each reload the page asks for, with how many listeners would ask before leaving as it does.
  const reloads = [];
  // How many times the page asked what it may do, and whether it needs a login.
  let looks = 0;
  const context = vm.createContext({
    document,
    window,
    location: { hash: "", pathname: "/settings", search: "", reload: () => reloads.push((windowListeners.beforeunload || []).length) },
    history: { state: null, pushState() {}, replaceState() {}, back() {} },
    setTimeout,
    clearTimeout,
    AbortController,
    console,
    Option: class extends Node {
      constructor(text, value) {
        super("option");
        this.textContent = text;
        this.value = value;
      }
    },
    async fetch(path, options) {
      if (path === "/api/login-state") looks += 1;
      if (path === "/api/login-state") return answer({ route: "direct", logged_in: true, password_set: true, page: "one" });
      if (path === "/api/state") return answer(answers.state);
      if (path === "/api/logout") return answer({ success: true, message: "Logged out." });
      if (path === "/api/settings") {
        posted.push(options.body);
        return answer(saved);
      }
      return answer({});
    },
  });
  vm.runInContext(LIST, context);
  vm.runInContext(SCRIPT, context);
  active = null;
  context.setUpSettings();
  const node = (id) => document.getElementById(id);
  const shown = {
    context,
    node,
    answers,
    posted,
    reloads,
    looks: () => looks,
    block: (id) => blocks.get(id),
    // The headings in a block, as one string.
    headings: (id) => descendants(blocks.get(id)).filter((one) => one.tag === "h3").map((one) => one.textContent).join(","),
    // The input of a setting, wherever it is drawn.
    input: (key) => everything().find((one) => one.name === key),
    // The words of what's said above the block's settings, or null with none drawn.
    problemIn: (id) => {
      const first = blocks.get(id).children[0];
      return first && first.classes.has("problem") ? first : null;
    },
    // A change made in an input, as the browser tells the page of one.
    typed(key, value) {
      const input = this.input(key);
      if (input.type === "checkbox") input.checked = value;
      else input.value = value;
      for (const listener of listeners.input || []) listener({ target: input });
    },
    // The save bar's words.
    said: () => node("unsaved").textContent,
    // The window's listeners for an event, as a count.
    listening: (kind) => (windowListeners[kind] || []).length,
    // The browser about to leave the page: whether the page asked it to check first.
    leaving() {
      let asked = false;
      const event = { returnValue: undefined, preventDefault: () => (asked = true) };
      for (const listener of windowListeners.beforeunload || []) listener(event);
      return asked && event.returnValue !== undefined;
    },
    async submit() {
      let prevented = false;
      for (const listener of node("settings").listeners.submit || []) await listener({ preventDefault: () => (prevented = true) });
      assert.equal(prevented, true);
    },
  };
  return shown;
}

// What the page does as it is shown, logged in: its first look at Nova.
async function arrived(shown) {
  await shown.context.load();
}

test("each setting is drawn in its feature's block, under the Contract's sub-heading where there is one", async () => {
  const shown = page();
  await arrived(shown);
  assert.equal(shown.block("football").children.length > 0, true);
  assert.equal(shown.input("football.kickoff_minutes").name, "football.kickoff_minutes");
  assert.equal(descendants(shown.block("football")).includes(shown.input("football.kickoff_minutes")), true);
  assert.equal(shown.headings("football"), "");
  assert.equal(descendants(shown.block("sound")).includes(shown.input("voice.speed")), true);
  assert.equal(descendants(shown.block("sound")).includes(shown.input("sounds.reminder_enabled")), true);
  assert.equal(shown.headings("sound"), "Voice,Sounds");
  assert.equal(descendants(shown.block("else")).includes(shown.input("made.up")), true);
  assert.equal(shown.headings("else"), "Other");
});

test("the conversation settings are drawn in the Conversation block and the two older ones stay in Claude's", async () => {
  const keys = ["conversation.history_max_age", "conversation.history_length", "conversation.enabled",
                "conversation.history_exchanges"];
  const shown = page({ state: { ...STATE, settings: keys.map((key) => number(key, 5)) } });
  await arrived(shown);
  const inBlock = (id, key) => descendants(shown.block(id)).includes(shown.input(key));
  assert.equal(`${inBlock("claude", "conversation.history_max_age")},${inBlock("claude", "conversation.history_length")}`, "true,true");
  assert.equal(`${inBlock("conversation", "conversation.enabled")},${inBlock("conversation", "conversation.history_exchanges")}`, "true,true");
  assert.equal(inBlock("conversation", "conversation.history_max_age"), false);
  assert.equal(inBlock("claude", "conversation.enabled"), false);
  assert.equal(shown.headings("conversation"), "");
  assert.equal(shown.headings("claude"), "");
});

test("sub-headings are in the old groups' order, whatever order Nova lists the settings in", async () => {
  const keys = ["thresholds.voice_check", "sounds.chime_enabled", "voice.speed", "wrapped.enabled", "music.provider",
                "logging.audio", "mqtt.host", "made.up"];
  const shown = page({ state: { ...STATE, settings: keys.map((key) => number(key, 1)) } });
  await arrived(shown);
  assert.equal(shown.headings("music"), "Music,Wrapped");
  assert.equal(shown.headings("sound"), "Voice,Sounds,Listening");
  assert.equal(shown.headings("else"), "Home,Privacy,Other");
});

test("a setting with a note says it under its label, and one without says nothing more", async () => {
  const note = "No connected satellite has a trained voice check, so this does nothing yet.";
  const settings = [{ ...number("thresholds.voice_check", 0.2), note }, number("thresholds.wake_word_confidence", 0.5)];
  const shown = page({ state: { ...STATE, settings } });
  await arrived(shown);
  const notes = (key) => {
    const field = descendants(shown.block("sound")).find((one) => one.children.includes(shown.input(key)));
    return descendants(field).filter((one) => one.classes.has("detail")).map((one) => one.textContent).join("|");
  };
  assert.equal(notes("thresholds.voice_check"), note);
  assert.equal(notes("thresholds.wake_word_confidence"), "");
  // Read out with the field, as when a setting is used is.
  const said = shown.input("thresholds.voice_check").attributes.get("aria-describedby");
  assert.equal(said, "setting-thresholds.voice_check-note");
});

test("a setting's help is a small line under its label, before when it's used and what Nova says of it now", async () => {
  const help = "0 for no check";
  const note = "No connected satellite has a trained voice check, so this does nothing yet.";
  const settings = [{ ...number("thresholds.voice_check", 0.2), help, note, used: "Used once Nova restarts" },
                    { ...number("thresholds.silence_duration", 1), help: "Made up" },
                    number("thresholds.wake_word_confidence", 0.5)];
  const shown = page({ state: { ...STATE, settings } });
  await arrived(shown);
  const field = (key) => descendants(shown.block("sound")).find((one) => one.children.includes(shown.input(key)));
  const lines = (key) => descendants(field(key)).filter((one) => one.classes.has("detail")).map((one) => one.textContent).join("|");
  assert.equal(lines("thresholds.voice_check"), `${help}|Used once Nova restarts|${note}`);
  assert.equal(lines("thresholds.silence_duration"), "Made up");
  assert.equal(lines("thresholds.wake_word_confidence"), "");
  // The label holds none of it: it is the label alone which names the field.
  const label = descendants(field("thresholds.voice_check")).find((one) => one.tag === "label");
  assert.equal(label.textContent, "Label of thresholds.voice_check");
  // Read out with the field, in the order they are shown.
  const said = (key) => shown.input(key).attributes.get("aria-describedby");
  assert.equal(said("thresholds.voice_check"), ["help", "used", "note"].map((kind) => `setting-thresholds.voice_check-${kind}`).join(" "));
  assert.equal(said("thresholds.silence_duration"), "setting-thresholds.silence_duration-help");
  assert.equal(said("thresholds.wake_word_confidence"), undefined);
});

test("a section with no settings on this Nova has no block drawn and no sub-heading", async () => {
  const shown = page();
  await arrived(shown);
  for (const id of ["claude", "conversation", "notifications", "music", "journeys", "displays"]) {
    assert.equal(shown.block(id).hidden, true, id);
    assert.equal(shown.block(id).children.length, 0, id);
  }
  assert.equal(shown.block("football").hidden, false);
  // And one drawn goes again when its settings are no longer there.
  shown.answers.state = { ...STATE, settings: [number("made.up", 7)] };
  await shown.context.load();
  assert.equal(shown.block("football").hidden, true);
  assert.equal(shown.block("football").children.length, 0);
  assert.equal(shown.block("sound").hidden, true);
});

test("every input is part of the settings form, wherever it is drawn", async () => {
  const shown = page();
  await arrived(shown);
  for (const setting of SETTINGS) {
    assert.equal(shown.input(setting.key).getAttribute("form"), "settings", setting.key);
  }
  // A choice's select too.
  const choice = { ...SETTINGS[0], key: "journeys.distance_unit", kind: "text", choices: ["miles", "km"], value: "km" };
  shown.answers.state = { ...STATE, settings: [choice] };
  await shown.context.load();
  assert.equal(shown.input("journeys.distance_unit").getAttribute("form"), "settings");
});

test("a choice left empty says none is chosen yet, before the choices", async () => {
  // As the music player is on a new install, until one is chosen.
  const shown = page();
  await arrived(shown);
  const player = { ...SETTINGS[0], key: "music.player", kind: "text", choices: ["navidrome", "spotify"], value: "" };
  shown.answers.state = { ...STATE, settings: [player] };
  await shown.context.load();
  const options = shown.input("music.player").children.map((option) => option.textContent);
  assert.deepEqual(options, ["None chosen yet", "Navidrome", "Spotify"]);
  assert.equal(shown.input("music.player").value, "");
});

test("a choice is shown in proper words while what is saved stays the setting's own word", async () => {
  const shown = page();
  await arrived(shown);
  const choice = (key, choices, value) => ({ ...SETTINGS[0], key, kind: "text", choices, value });
  shown.answers.state = { ...STATE, settings: [
    choice("conversation.talk_over", ["voice_at_computers", "voice", "wake_word_or_press"], "voice_at_computers"),
    choice("conversation.bigger_model", ["claude-sonnet-5-5", "claude-opus-5-5"], "claude-sonnet-5-5"),
    choice("computer.search_site", ["google", "duckduckgo", "bing"], "duckduckgo"),
    choice("journeys.distance_unit", ["miles", "km"], "km"),
  ] };
  await shown.context.load();
  const texts = (key) => shown.input(key).children.map((option) => option.textContent);
  assert.deepEqual(texts("conversation.talk_over"),
    ["Your voice, with headphones", "Your voice, anywhere", "The wake word or a press"]);
  assert.deepEqual(texts("conversation.bigger_model"), ["Sonnet 5.5", "Opus 5.5"]);
  assert.deepEqual(texts("computer.search_site"), ["Google", "DuckDuckGo", "Bing"]);
  assert.deepEqual(texts("journeys.distance_unit"), ["Miles", "Kilometres"]);
  // The option's value is still the word config.yaml holds, so a save writes that.
  assert.equal(shown.input("conversation.talk_over").value, "voice_at_computers");
  assert.equal(shown.input("computer.search_site").children[1].value, "duckduckgo");
});

test("what updates follow is shown as Releases or Every change, with what every change brings under it", async () => {
  const shown = page();
  await arrived(shown);
  shown.answers.state = { ...STATE, settings: [{ ...SETTINGS[0], key: "updates.follow", label: "Updates follow",
    help: "Every change brings work in progress too", kind: "text", choices: ["releases", "every_change"],
    value: "every_change" }] };
  await shown.context.load();
  const options = shown.input("updates.follow").children;
  assert.deepEqual(options.map((option) => option.textContent), ["Releases", "Every change"]);
  // What is saved is still config.yaml's word, which the update scripts read.
  assert.deepEqual(options.map((option) => option.value), ["releases", "every_change"]);
  assert.equal(shown.input("updates.follow").value, "every_change");
});

test("the line under Update Nova follows what is saved for the row", async () => {
  const shown = page();
  await arrived(shown);
  const follow = { ...SETTINGS[0], key: "updates.follow", label: "Updates follow", kind: "text",
    choices: ["releases", "every_change"], value: "releases" };
  shown.answers.state = { ...STATE, settings: [follow] };
  await shown.context.load();
  assert.match(shown.node("updates-how").textContent, /to the newest release\./);
  // Saved the other way, which is what the update scripts then read.
  shown.answers.state = { ...STATE, settings: [{ ...follow, value: "every_change" }] };
  await shown.context.load();
  assert.match(shown.node("updates-how").textContent, /to the newest code\./);
});

test("a sound is picked from its choices, and Hear it plays the one picked before it is saved", async () => {
  const shown = page();
  await arrived(shown);
  shown.answers.state = { ...STATE, settings: [{ ...SETTINGS[0], key: "sounds.alarm_sound", label: "Alarm", kind: "text",
    choices: ["wooden tune", "calm bell", "digital clock"], value: "wooden tune" }] };
  await shown.context.load();
  const select = shown.input("sounds.alarm_sound");
  assert.deepEqual(select.children.map((option) => option.textContent), ["Wooden tune", "Calm bell", "Digital clock"]);
  const sent = [];
  shown.context.send = async (path, body) => { sent.push([path, { ...body }]); return { success: true, message: "Playing." }; };
  select.value = "calm bell";
  const hear = descendants(shown.block("sound")).find((one) => one.textContent === "Hear it");
  assert.equal(hear.getAttribute("aria-label"), "Hear this sound");
  await Promise.all(hear.listeners.click.map((listener) => listener()));
  assert.deepEqual(sent, [["/api/sounds/hear", { sound: "alarm_sound", choice: "calm bell" }]]);
  assert.equal(hear.disabled, false);
});

test("the bar is hidden while nothing is changed", async () => {
  const shown = page();
  await arrived(shown);
  assert.equal(shown.node("settings").hidden, true);
  assert.equal(shown.context.document.body.classes.has("save-bar-shown"), false);
});

test("a change in Football and one in Sound make the bar say 2 changes, and a new look redraws neither", async () => {
  const shown = page();
  await arrived(shown);
  shown.typed("football.kickoff_minutes", "20");
  assert.equal(shown.said(), "1 change not saved yet.");
  shown.typed("sounds.reminder_enabled", false);
  assert.equal(shown.said(), "2 changes not saved yet.");
  assert.equal(shown.node("settings").hidden, false);
  assert.equal(shown.context.document.body.classes.has("save-bar-shown"), true);
  assert.equal(shown.node("save-settings").disabled, false);
  assert.equal(shown.node("save-settings").hidden, false);
  assert.equal(shown.node("restart-now").hidden, true);
  const football = shown.input("football.kickoff_minutes");
  const sound = shown.input("sounds.reminder_enabled");
  // Nova says another value for each, and a new setting.
  shown.answers.state = { ...STATE, settings: [number("football.kickoff_minutes", 30), yesNo("sounds.reminder_enabled", true),
                                               number("made.up", 7)] };
  await shown.context.load();
  assert.equal(shown.input("football.kickoff_minutes") === football, true);
  assert.equal(shown.input("sounds.reminder_enabled") === sound, true);
  assert.equal(football.value, "20");
  assert.equal(sound.checked, false);
  assert.equal(shown.said(), "2 changes not saved yet.");
  // The one change back, and then the other: the bar goes.
  shown.typed("football.kickoff_minutes", "15");
  assert.equal(shown.said(), "1 change not saved yet.");
  shown.typed("sounds.reminder_enabled", true);
  assert.equal(shown.node("settings").hidden, true);
  assert.equal(shown.context.document.body.classes.has("save-bar-shown"), false);
});

test("the settings are drawn again once nothing is changed, but not while one has the focus", async () => {
  const shown = page();
  await arrived(shown);
  const was = shown.input("football.kickoff_minutes");
  shown.answers.state = { ...STATE, settings: [number("football.kickoff_minutes", 30)] };
  active = shown.input("voice.speed");
  await shown.context.load();
  assert.equal(shown.input("football.kickoff_minutes") === was, true, "kept while another section's has the focus");
  active = null;
  await shown.context.load();
  assert.equal(shown.input("football.kickoff_minutes") === was, false);
  assert.equal(shown.input("football.kickoff_minutes").value, "30");
});

test("saving saves every section's changes in one go, and the bar goes", async () => {
  const shown = page();
  await arrived(shown);
  shown.typed("football.kickoff_minutes", "20");
  shown.typed("sounds.reminder_enabled", false);
  await shown.submit();
  assert.equal(shown.posted.length, 1);
  assert.equal(shown.posted[0], JSON.stringify({ changes: { "football.kickoff_minutes": "20", "sounds.reminder_enabled": false } }));
  assert.equal(shown.node("settings").hidden, true);
  assert.equal(shown.said(), "Nothing's changed yet.");
});

test("leaving the page is checked with the browser while anything is unsaved, and only then", async () => {
  const shown = page();
  await arrived(shown);
  // None while nothing is changed, so the browser's back/forward cache is never held back by it.
  assert.equal(shown.listening("beforeunload"), 0);
  shown.typed("football.kickoff_minutes", "20");
  assert.equal(shown.listening("beforeunload"), 1);
  assert.equal(shown.leaving(), true);
  shown.typed("sounds.reminder_enabled", false);
  assert.equal(shown.listening("beforeunload"), 1);
  // Changed back, one and then the other.
  shown.typed("football.kickoff_minutes", "15");
  assert.equal(shown.listening("beforeunload"), 1);
  shown.typed("sounds.reminder_enabled", true);
  assert.equal(shown.listening("beforeunload"), 0);
  assert.equal(shown.leaving(), false);
  // And saved.
  shown.typed("football.kickoff_minutes", "20");
  assert.equal(shown.listening("beforeunload"), 1);
  await shown.submit();
  assert.equal(shown.listening("beforeunload"), 0);
});

test("Log out reloads at once with something unsaved, the browser not asked first", async () => {
  const shown = page();
  await arrived(shown);
  shown.typed("football.kickoff_minutes", "20");
  assert.equal(shown.listening("beforeunload"), 1);
  await shown.context.logOut();
  assert.equal(shown.reloads.join(","), "0");
});

test("a save which hides the bar puts the focus on the open section's heading, or the search box on the list", async () => {
  const shown = page();
  await arrived(shown);
  const save = shown.node("save-settings");
  shown.node("settings").append(save);
  shown.typed("football.kickoff_minutes", "20");
  save.focus();
  await shown.submit();
  assert.equal(active === shown.node("find"), true);
  // A section open, with the focus dropped as the button it was on was turned off.
  shown.context.document.body.dataset.open = "football";
  shown.typed("football.kickoff_minutes", "25");
  active = null;
  await shown.submit();
  assert.equal(active === shown.node("football-title"), true);
  // Saved with Enter in a field, which keeps the focus it has.
  const field = shown.input("football.kickoff_minutes");
  shown.typed("football.kickoff_minutes", "30");
  field.focus();
  await shown.submit();
  assert.equal(active === field, true);
});

test("a save which needs a restart keeps the bar, offering Restart Nova, until Nova has restarted", async () => {
  const shown = page({ saved: { success: true, message: "Saved. Some of it waits.", restart_needed: true } });
  await arrived(shown);
  shown.typed("football.kickoff_minutes", "20");
  await shown.submit();
  assert.equal(shown.node("settings").hidden, false);
  assert.equal(shown.said(), "Saved. Some of it waits.");
  assert.equal(shown.node("restart-now").hidden, false);
  assert.equal(shown.node("save-settings").hidden, true);
  assert.equal(shown.context.document.body.classes.has("save-bar-shown"), true);
  // Restarted: Nova no longer says it needs one.
  shown.answers.state = { ...STATE, settings: SETTINGS, restart_needed: false };
  await shown.context.load();
  assert.equal(shown.node("settings").hidden, true);
  assert.equal(shown.context.document.body.classes.has("save-bar-shown"), false);
});

test("a save which fails says so in the bar, which stays", async () => {
  const shown = page({ saved: { success: false, message: "Nova said no." } });
  await arrived(shown);
  shown.typed("football.kickoff_minutes", "20");
  await shown.submit();
  assert.equal(shown.said(), "Nova said no.");
  assert.equal(shown.node("settings").hidden, false);
  assert.equal(shown.node("unsaved").classes.has("bad"), true);
});

test("a save's sentence is said once: in the bar while the bar stays, else in a toast", async () => {
  // It was said in both at once, 60 pixels apart.
  const waits = page({ saved: { success: true, message: "Saved. Some of it waits.", restart_needed: true } });
  await arrived(waits);
  waits.typed("football.kickoff_minutes", "20");
  await waits.submit();
  assert.equal(waits.said(), "Saved. Some of it waits.");
  assert.equal(waits.node("toast").textContent, "");

  const refused = page({ saved: { success: false, message: "Nova said no." } });
  await arrived(refused);
  refused.typed("football.kickoff_minutes", "20");
  await refused.submit();
  assert.equal(refused.said(), "Nova said no.");
  assert.equal(refused.node("toast").textContent, "");

  // Used straight away, the bar goes, so the toast says it.
  const used = page({ saved: { success: true, message: "Saved. It's used straight away.", restart_needed: false } });
  await arrived(used);
  used.typed("football.kickoff_minutes", "20");
  await used.submit();
  assert.equal(used.node("settings").hidden, true);
  assert.equal(used.node("toast").textContent, "Saved. It's used straight away.");
});

test("the quiet hours are in Notifications, with their ids, and say so when the two are the same", async () => {
  const quiet = [timeOf("ntfy.quiet_from", "23:00"), timeOf("ntfy.quiet_until", "07:00")];
  const shown = page({ state: { ...STATE, settings: quiet } });
  await arrived(shown);
  assert.equal(shown.node("setting-ntfy.quiet_from").name, "ntfy.quiet_from");
  assert.equal(descendants(shown.block("notifications")).includes(shown.node("setting-ntfy.quiet_until")), true);
  assert.equal(shown.node("setting-ntfy.quiet_until-night").hidden, true);
  shown.typed("ntfy.quiet_until", "23:00");
  assert.equal(shown.node("setting-ntfy.quiet_until-night").hidden, false);
  assert.equal(shown.said(), "1 change not saved yet.");
});

test("the two limits on code work are shown only while his key is picked to pay, and none is saved unseen", async () => {
  const code = (pays) => [
    { key: "helper.code_pays", label: "Who pays for code work", value: pays, kind: "text", used: "Used straight away", choices: ["plan", "key"] },
    number("helper.code_job_limit", 3), number("helper.code_day_limit", 10)];
  const hidden = (shown) => ["helper.code_job_limit", "helper.code_day_limit"].map((key) => shown.input(key).closest(".field").hidden).join(",");
  const shown = page({ state: { ...STATE, settings: code("plan") } });
  await arrived(shown);
  const words = descendants(shown.input("helper.code_pays")).filter((one) => one.tag === "option").map((one) => one.textContent);
  assert.equal(words.join(","), "Your Claude plan,Your Claude key");
  assert.equal(hidden(shown), "true,true");
  // Picked, they are there at once, before it's saved.
  shown.typed("helper.code_pays", "key");
  assert.equal(hidden(shown), "false,false");
  shown.typed("helper.code_job_limit", "5");
  assert.equal(shown.said(), "2 changes not saved yet.");
  // Back on the plan, a change he can't see any more isn't kept to be saved.
  shown.typed("helper.code_pays", "plan");
  assert.equal(hidden(shown), "true,true");
  assert.equal(shown.said(), "Nothing's changed yet.");
  assert.equal(shown.input("helper.code_job_limit").value, "3");
  const paying = page({ state: { ...STATE, settings: code("key") } });
  await arrived(paying);
  assert.equal(hidden(paying), "false,false");
});

test("that Nova's settings can't be read is said at the top of every block drawn, and kept", async () => {
  const shown = page({ state: { ...STATE, settings: SETTINGS, settings_problem: "line 3 is wrong" } });
  await arrived(shown);
  for (const id of ["football", "sound", "else"]) {
    const problem = shown.problemIn(id);
    assert.equal(problem !== null, true, id);
    assert.equal(problem.tag, "p", id);
    assert.equal(problem.hidden, false, id);
    assert.equal(problem.classes.has("panel"), true, id);
    assert.equal(problem.textContent.includes("line 3 is wrong"), true, id);
    assert.equal(problem.textContent.startsWith("Couldn't read your saved settings"), true, id);
  }
  // The same words in each, none where there are no settings, and the problem kept for the list.
  assert.equal(shown.problemIn("football").textContent, shown.problemIn("else").textContent);
  assert.equal(shown.block("claude").children.length, 0);
  assert.equal(vm.runInContext("settingsProblem", shown.context), "line 3 is wrong");
  // Put right: gone from each, and from what's kept.
  shown.answers.state = { ...STATE, settings: SETTINGS, settings_problem: "" };
  await shown.context.load();
  assert.equal(shown.problemIn("football").hidden, true);
  assert.equal(shown.problemIn("else").textContent, "");
  assert.equal(vm.runInContext("settingsProblem", shown.context), "");
});

test("a problem is said in a block drawn after it was, and while a field is being changed in another", async () => {
  const shown = page({ state: { ...STATE, settings: [number("made.up", 7)], settings_problem: "broken" } });
  await arrived(shown);
  assert.equal(shown.problemIn("else").hidden, false);
  // Football's settings come to be, with the problem still there.
  shown.answers.state = { ...STATE, settings: [number("made.up", 7), number("football.kickoff_minutes", 15)],
                          settings_problem: "broken" };
  await shown.context.load();
  assert.equal(shown.problemIn("football").hidden, false);
  assert.equal(shown.problemIn("football").textContent.includes("broken"), true);
  // A field changed holds back the redraw but not the problem's going.
  shown.typed("made.up", "8");
  shown.answers.state = { ...STATE, settings: [number("made.up", 7), number("football.kickoff_minutes", 15)],
                          settings_problem: "" };
  await shown.context.load();
  assert.equal(shown.problemIn("football").hidden, true);
  assert.equal(shown.problemIn("else").hidden, true);
});

test("the page has a block as the last of each section which holds settings, and the bar outside them all", () => {
  const list = vm.createContext({});
  vm.runInContext(LIST, list);
  const wanted = vm.runInContext(
    "NovaList.SECTIONS.filter((section) => section.starts.length).map((section) => section.id).join(',')", list);
  assert.equal(BLOCKS.slice().sort().join(","), wanted.split(",").sort().join(","));
  for (const id of BLOCKS) {
    assert.equal(HTML.split(`data-settings="${id}"`).length - 1, 1, id);
    // Hidden until something is drawn in it, and the last thing in its section.
    assert.equal(HTML.includes(`<div class="settings-of" data-settings="${id}" hidden></div>\n        </section>`), true, id);
    const section = HTML.slice(HTML.indexOf(`id="section-${id}"`), HTML.indexOf("</section>", HTML.indexOf(`id="section-${id}"`)));
    assert.equal(section.includes(`data-settings="${id}"`), true, id);
  }
  // The old form's pieces are gone from the sections.
  assert.equal(HTML.includes("setting-groups"), false);
  assert.equal(HTML.includes('id="settings-problem"'), false);
  // The form is the save bar: after the last section, outside them all, and hidden to begin with.
  const form = HTML.indexOf('<form class="save-form" id="settings"');
  assert.equal(form > HTML.lastIndexOf("</section>"), true);
  assert.equal(HTML.slice(form).startsWith('<form class="save-form" id="settings" novalidate hidden>'), true);
  for (const id of ["unsaved", "save-settings", "restart-now"]) {
    assert.equal(HTML.indexOf(`id="${id}"`) > form, true, id);
  }
});

test("letting the password address do everything needs his OK, and stopping it doesn't", async () => {
  const shown = page();
  await arrived(shown);
  const box = (checked, saved) => ({ name: "settings_page.proxy_everything", type: "checkbox", checked, value: "on", dataset: { saved } });
  const needs = shown.context.needsOk;
  assert.equal(needs(box(true, "false")), true);
  assert.equal(needs(box(false, "true")), false);
  assert.equal(needs(box(true, "true")), false);
  assert.equal(needs({ ...box(true, "false"), name: "wrapped.enabled" }), false);
});

test("a save of what the password address may do asks Nova again what this page may do, before it's drawn", async () => {
  const shown = page({ state: { ...STATE, settings: [yesNo("settings_page.proxy_everything", true), ...SETTINGS] } });
  await arrived(shown);
  // The look just before had asked, which an ordinary look straight after doesn't do again.
  await shown.context.checkLogin();
  const before = shown.looks();
  shown.typed("settings_page.proxy_everything", false);
  await shown.submit();
  assert.equal(shown.looks(), before + 1);
});

test("raising a helper limit needs his OK as raising an approval does, and lowering one doesn't", async () => {
  const shown = page();
  await arrived(shown);
  const input = (name, value, saved) => ({ name, value, dataset: { saved } });
  const needs = shown.context.needsOk;
  for (const name of ["helper.job_limit", "helper.day_limit", "helper.code_job_limit", "helper.code_day_limit",
                      "approvals.trust_minutes", "phone.stop_minutes", "phone.walk_minutes"]) {
    assert.equal(needs(input(name, "5", "3")), true, `raising ${name}`);
    assert.equal(needs(input(name, "3", "5")), false, `lowering ${name}`);
    assert.equal(needs(input(name, "3", "3")), false, `leaving ${name}`);
  }
  // Having his key pay does too, and going back to his plan doesn't.
  assert.equal(needs(input("helper.code_pays", "key", "plan")), true);
  assert.equal(needs(input("helper.code_pays", "plan", "key")), false);
  assert.equal(needs(input("helper.code_pays", "key", "key")), false);
  assert.equal(needs(input("helper.url", "http://x", "")), false);
  assert.equal(needs(input("football.kickoff_minutes", "30", "20")), false);
  // How sure the phone must be of its wake word loosens nothing.
  assert.equal(needs(input("phone.wake_word_confidence", "0.9", "0.5")), false);
  assert.equal(needs(input("ntfy.phone", "a", "b")), true);
  assert.ok(/changed\.some\(needsOk\)/.test(SCRIPT), "the save asks needsOk");
});
