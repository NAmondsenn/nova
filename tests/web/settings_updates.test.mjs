// The settings page's Updates section - see voice_assistant/web/settings.js: every machine's
// version and state, the Update Nova button and when the last update was.
//
// The page's own script is run in a context of its own, over a small stand-in for the
// page: just enough of the DOM for what the block draws, and a fetch which keeps what was
// asked and answers as Nova would. Only small strings are compared, never the stand-in's
// nodes, as a failing comparison of those would print the whole tree.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const SCRIPT = readFileSync(new URL("../../voice_assistant/web/settings.js", import.meta.url), "utf8");
const STYLE = readFileSync(new URL("../../voice_assistant/web/settings.css", import.meta.url), "utf8");

// An element, as far as the block uses one.
class Node {
  constructor(tag) {
    this.tag = tag;
    this.text = "";
    this.children = [];
    this.hidden = false;
    this.disabled = false;
    this.className = "";
    this.dataset = {};
    this.style = {};
    this.attributes = {};
    this.listeners = {};
    this.classList = { add() {}, remove() {}, toggle() {}, contains: () => false };
  }

  get textContent() {
    return this.text + this.children.map((child) => child.textContent).join("");
  }

  set textContent(value) {
    this.text = String(value);
    this.children = [];
  }

  // A string is a piece of text, as in the page.
  append(...nodes) {
    this.children.push(...nodes.map((node) => {
      if (typeof node !== "string") return node;
      const text = new Node("#text");
      text.text = node;
      return text;
    }));
  }

  replaceChildren(...nodes) {
    this.text = "";
    this.children = nodes;
  }

  addEventListener(kind, listener) {
    (this.listeners[kind] ||= []).push(listener);
  }

  setAttribute(name, value) {
    this.attributes[name] = value;
  }

  querySelector() {
    return null;
  }

  // Each of the listeners for a click, waited for.
  click() {
    return Promise.all((this.listeners.click || []).map((listener) => listener()));
  }
}

// The nodes of a tag under one, in order.
function all(node, tag) {
  return node.children.flatMap((child) => [...(child.tag === tag ? [child] : []), ...all(child, tag)]);
}

// The page's script over a stand-in page, with Nova answering /api/state with the state given.
function page(state = {}) {
  const nodes = new Map();
  const asked = [];
  const copied = [];
  const document = {
    hidden: false,
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, new Node("div"));
      return nodes.get(id);
    },
    createElement: (tag) => new Node(tag),
    createElementNS: (namespace, tag) => new Node(tag),
    addEventListener() {},
  };
  const answer = (body) => ({ ok: true, status: 200, json: async () => body, text: async () => "" });
  const context = vm.createContext({
    document,
    setTimeout,
    clearTimeout,
    AbortController,
    console,
    navigator: { clipboard: { writeText: async (text) => { copied.push(text); } } },
    async fetch(path, options = {}) {
      asked.push(`${options.method || "GET"} ${path}`);
      if (path === "/api/state") return answer(state);
      if (path === "/api/login-state") return answer({ route: "tailnet", password_set: false, logged_in: true });
      return answer({ success: true, message: "Updating. I'll be back in a minute." });
    },
  });
  vm.runInContext(SCRIPT, context);
  return { context, asked, copied, node: (id) => document.getElementById(id) };
}


const BRAIN = { version: "b".repeat(40), short: "bbbbbbb", date: "2026-11-26" };
const PI = { name: "pi", version: "a".repeat(40), short: "aaaaaaa", date: "2026-11-20", connected: true,
             state: "behind", reason: null, command: null };
const PC = { name: "pc", version: "c".repeat(40), short: "ccccccc", date: "2026-11-25", connected: false,
             state: "current", reason: null, command: null };
const NONE = { state: null, at: null, from: null, to: null, reason: null, command: null, needs_you: [] };
const DONE = { ...NONE, state: "done", at: new Date().toISOString() };

const updates = (changes = {}) => ({ versions: { brain: BRAIN, satellites: [PI, PC] }, last: DONE, running: false, ...changes });

// The detail lines of a row, in order.
const details = (row) => all(row, "span").filter((span) => /detail/.test(span.className)).map((span) => span.textContent);

// What a row says, as its own text and the code lines in it.
const rows = (shown) => all(shown.node("updates-machines"), "li");
const said = (row) => row.textContent;
const commands = (row) => all(row, "code").map((code) => code.textContent);

test("the brain is listed first, then each satellite by name, with its commit, date and state", () => {
  const shown = page();
  shown.context.showUpdates(updates());
  const lines = rows(shown).map(said);
  assert.equal(lines.length, 3);
  assert.match(lines[0], /^The brain/);
  assert.match(lines[0], /bbbbbbb/);
  assert.match(lines[0], /26 Nov/);
  assert.match(lines[0], /Up to date/);
  assert.match(lines[1], /^Pi/);
  assert.match(lines[1], /aaaaaaa/);
  assert.match(lines[1], /20 Nov/);
  assert.match(lines[1], /Behind/);
  assert.match(lines[2], /^PC/);
  assert.match(lines[2], /Up to date/);
});

test("a satellite which isn't connected says so beside the version it last had", () => {
  const shown = page();
  shown.context.showUpdates(updates());
  const badges = (row) => all(row, "span").filter((span) => /badge/.test(span.className)).map((span) => span.textContent);
  // It said "Away", which everywhere else is where a computer is: one asleep on the desk at
  // home was "Away", and one connected from a café was not.
  assert.equal(badges(rows(shown)[2]).join("|"), "Not connected");
  assert.match(said(rows(shown)[2]), /ccccccc/);
  assert.equal(badges(rows(shown)[1]).join("|"), "");
  assert.doesNotMatch(rows(shown).map(said).join("|"), /Away/);
});

test("each state of a satellite is said in words", () => {
  const shown = page();
  const row = (changes) => {
    shown.context.showUpdates(updates({ versions: { brain: BRAIN, satellites: [{ ...PI, ...changes }] } }));
    return rows(shown)[1];
  };
  assert.match(said(row({ state: "updating" })), /Updating/);
  assert.match(said(row({ state: "failed", reason: "It wouldn't start" })), /Failed/);
  assert.doesNotMatch(said(row({ state: "failed", reason: "It wouldn't start" })), /Failed:/);
  // The reason on a line beneath the state, not run on after it.
  assert.deepEqual(details(row({ state: "failed", reason: "It wouldn't start" })).slice(-2), ["Failed", "It wouldn't start"]);
  // In words which say what to do, and what it means: it was "Old: update by hand once".
  assert.equal(details(row({ state: "old" })).at(-1), "Too old to update itself: set it up again once");
  // A Mac whose app takes no update is the same, now it has an installer to be set up again with: it had
  // a state of its own, "Updated by hand, not by Update Nova", which the brain no longer says.
  const mac = row({ name: "mac", state: "old" });
  assert.equal(details(mac).at(-1), "Too old to update itself: set it up again once");
  assert.doesNotMatch(said(mac), /Unknown|deploy/);
  assert.deepEqual(commands(mac), []);
  assert.equal(SCRIPT.includes("own_deploy"), false);
  const needs = row({ state: "needs_you", reason: "A package is missing", command: "pip install thing" });
  assert.match(said(needs), /Needs you/);
  assert.match(said(needs), /A package is missing/);
  assert.deepEqual(commands(needs), ["pip install thing"]);
});

test("a Mac needs-you with no command shows the why and no command line", () => {
  const shown = page();
  const why = "Nova.app was rebuilt, so the Mac needs its permissions again: open Nova on the Mac.";
  for (const command of ["", null]) {
    shown.context.showUpdates(updates({ versions: { brain: BRAIN, satellites: [
      { ...PI, name: "mac", state: "needs_you", reason: why, command }] } }));
    const mac = rows(shown)[1];
    assert.match(said(mac), /^Mac/);
    assert.match(said(mac), /Needs you/);
    assert.match(said(mac), /permissions again/);
    assert.deepEqual(commands(mac), []);
    assert.equal(all(mac, "button").length, 0);
  }
});

test("the brain's row follows the last outcome, with each thing it needs as its own command line", () => {
  const shown = page();
  const brain = (last, running = false) => {
    shown.context.showUpdates(updates({ last, running }));
    return rows(shown)[0];
  };
  assert.match(said(brain(DONE)), /Up to date/);
  assert.match(said(brain(NONE)), /Up to date/);
  assert.match(said(brain({ ...DONE, state: "failed", reason: "Tests failed", command: null })), /Failed/);
  assert.match(said(brain(DONE, true)), /Updating/);
  const needs = brain({ ...DONE, state: "needs_you", reason: "New package", command: "sudo apt install x",
                         needs_you: [{ why: "New package", command: "sudo apt install x" },
                                     { why: "New unit", command: "sudo systemctl enable y" }] });
  assert.match(said(needs), /Needs you/);
  assert.deepEqual(commands(needs), ["sudo apt install x", "sudo systemctl enable y"]);
});

// The line which says where a row's commands are run, if it has one.
const where = (row) => all(row, "span").filter((span) => /\bwhere\b/.test(span.className)).map((span) => span.textContent);

// The kinds of machine the brain has heard each satellite to be, as /api/state gives them.
const KINDS = [{ name: "pi", machine: "pi" }, { name: "pc", machine: "pc" }, { name: "mac", machine: "mac" },
               { name: "nuc", machine: "linux" }, { name: "garage", machine: null }];

test("a command is headed by where it is run: on the brain, or on which kind of machine the row's satellite is", () => {
  // Every "needs you" showed a command with nothing saying which machine it is typed on.
  const shown = page();
  shown.context.kinds = KINDS;
  vm.runInContext("satellites = kinds", shown.context);
  const needing = (name, command) => ({ ...PC, name, connected: true, state: "needs_you", reason: "Why.", command });
  shown.context.showUpdates(updates({
    last: { ...DONE, state: "needs_you", reason: "New unit.", command: null,
            needs_you: [{ why: "New unit.", command: "bash /home/nova/Home-Assistant/setup.sh" },
                        { why: "Not restarted.", command: "systemctl restart nova-backend" }] },
    versions: { brain: BRAIN, satellites: [
      needing("pi", "bash /home/pi/Home-Assistant/setup.sh"),
      needing("pc", "powershell -ExecutionPolicy Bypass -File scripts\\windows\\setup.ps1"),
      needing("mac", "tccutil reset Accessibility io.github.example.nova"),
      needing("nuc", "bash /home/someone/Home-Assistant/setup.sh"),
      needing("garage", "something"),
      { ...PI, name: "pi" }] } }));
  const [brain, pi, pc, mac, nuc, garage, quiet] = rows(shown);
  // Once for the brain's row, however many commands it has - and a brain set up by a user with sudo
  // puts sudo in front, which the commands themselves leave out.
  assert.deepEqual(where(brain), ["On the brain, as root, or with sudo in front:"]);
  assert.deepEqual(commands(brain), ["bash /home/nova/Home-Assistant/setup.sh", "systemctl restart nova-backend"]);
  assert.deepEqual(where(pi), ["On that Pi, as its own user:"]);
  // The installer's line is run from the folder Nova's code is in; a line with no file of Nova's in it, anywhere.
  assert.deepEqual(where(pc), ["On that PC, in the folder Nova's code is in:"]);
  assert.deepEqual(where(mac), ["On that Mac:"]);
  assert.deepEqual(where(nuc), ["On that computer, as its own user:"]);
  assert.deepEqual(where(garage), ["On that machine:"]);
  // A row with nothing to run says nothing of where.
  assert.deepEqual(where(quiet), []);
  // Under the reason and over the first box.
  const parts = brain.children[0].children;
  const at = parts.findIndex((one) => /\bwhere\b/.test(one.className));
  assert.equal(parts[at - 1].textContent, "New unit.");
  assert.equal(parts[at + 1].className, "command");
  // A Mac's installer is run from the folder too.
  shown.context.showUpdates(updates({ versions: { brain: BRAIN, satellites: [needing("mac", "bash scripts/mac/setup.sh")] } }));
  assert.deepEqual(where(rows(shown)[1]), ["On that Mac, in the folder Nova's code is in:"]);
});

test("where a command is run is said once: by the line over it, or by the reason where that names the machine itself", () => {
  // The brain's reasons end "Run this on the brain, as root.", and the line over the command said it again;
  // a PC's said "... on that PC, in the folder Nova's code is in." over the same words.
  const shown = page();
  shown.context.kinds = KINDS;
  vm.runInContext("satellites = kinds", shown.context);
  const needing = (name, reason, command) => ({ ...PC, name, connected: true, state: "needs_you", reason, command });
  const units = "The update changes the system's own service files, which only root can install.";
  shown.context.showUpdates(updates({
    last: { ...DONE, state: "needs_you", reason: null, command: null,
            needs_you: [{ why: `${units} Run this on the brain, as root.`, command: "bash /home/nova/Home-Assistant/setup.sh" }] },
    versions: { brain: BRAIN, satellites: [
      needing("pi", "The update needs system packages installed, which setup does. Run this on the satellite, as its own user.",
              "bash /home/pi/Home-Assistant/setup.sh"),
      needing("pc", "The PC has no update task, so run Nova's installer again on that PC, in the folder Nova's code is in.",
              "powershell -ExecutionPolicy Bypass -File scripts\\windows\\setup.ps1"),
      needing("mac", "The Mac has no update agent. Run Nova's installer again on that Mac, from the folder Nova's code is in.",
              "bash scripts/mac/setup.sh"),
      needing("nuc", "Under Accessibility, remove Nova with the minus button and add it with +, or run this there.", "something"),
      // With nothing to run there is no line over it, so the reason is all there is to say where.
      { ...PC, name: "garage", state: "failed", reason: "It stopped. Run this on the brain, as root.", command: null }] } }));
  const [brain, pi, pc, mac, nuc, garage] = rows(shown);
  // The line over the command says it, with what the reason's own sentence left out: sudo.
  assert.deepEqual(details(brain).slice(-2), [units, "On the brain, as root, or with sudo in front:"]);
  assert.deepEqual(details(pi).slice(-2), ["The update needs system packages installed, which setup does.", "On that Pi, as its own user:"]);
  // A reason which names the machine itself is left whole, and no line is put under it.
  assert.deepEqual(where(pc), []);
  assert.equal(details(pc).at(-1), "The PC has no update task, so run Nova's installer again on that PC, in the folder Nova's code is in.");
  assert.deepEqual(where(mac), []);
  assert.equal(details(mac).at(-1), "The Mac has no update agent. Run Nova's installer again on that Mac, from the folder Nova's code is in.");
  assert.deepEqual(commands(mac), ["bash scripts/mac/setup.sh"]);
  // "There" names no machine, so the line does.
  assert.deepEqual(where(nuc), ["On that computer, as its own user:"]);
  assert.equal(details(garage).at(-1), "It stopped. Run this on the brain, as root.");
});

test("a satellite on older code which asks for the owner's deploy script is shown the installer's line instead", () => {
  // A PC or a Mac from before they had installers still says to run a script which only runs from a third
  // machine set up for it: nothing a stranger has, and not run on the machine the row is for.
  const shown = page();
  shown.context.kinds = KINDS;
  vm.runInContext("satellites = kinds", shown.context);
  const old = (name, command) => ({ ...PC, name, connected: true, state: "needs_you", command,
                                    reason: `The ${name} has no update agent yet, so it needs one deploy by hand.` });
  shown.context.showUpdates(updates({ versions: { brain: BRAIN, satellites: [
    old("pc", "bash scripts/deploy_pc.sh"), old("mac", "bash scripts/deploy_mac.sh"),
    // Only those two lines, whole: anything else a satellite sends is shown as it sent it.
    old("pi", "bash scripts/deploy_pc.sh --dry-run")] } }));
  const [, pc, mac, pi] = rows(shown);
  assert.deepEqual(commands(pc), ["powershell -ExecutionPolicy Bypass -File scripts\\windows\\setup.ps1"]);
  assert.deepEqual(where(pc), ["On that PC, in the folder Nova's code is in:"]);
  assert.deepEqual(commands(mac), ["bash scripts/mac/setup.sh"]);
  assert.deepEqual(where(mac), ["On that Mac, in the folder Nova's code is in:"]);
  assert.deepEqual(commands(pi), ["bash scripts/deploy_pc.sh --dry-run"]);
  // Its own sentence is the satellite's, and is shown as sent.
  assert.match(said(mac), /so it needs one deploy by hand\./);
});

test("what satellites say is drawn as text, never as markup", () => {
  const nasty = '<img src=x onerror="alert(1)">';
  const shown = page();
  shown.context.showUpdates(updates({ versions: { brain: BRAIN, satellites: [
    { ...PI, name: nasty, state: "failed", reason: nasty },
    { ...PC, name: "pc", state: "needs_you", reason: nasty, command: nasty }] } }));
  const list = shown.node("updates-machines");
  assert.equal(all(list, "img").length, 0);
  assert.ok(said(rows(shown)[1]).includes(nasty));
  assert.deepEqual(commands(rows(shown)[2]), [nasty]);
});

test("a command line's Copy puts the command on the clipboard", async () => {
  const shown = page();
  shown.context.showUpdates(updates({ versions: { brain: BRAIN, satellites: [
    { ...PI, state: "needs_you", reason: "Why", command: "pip install thing" }] } }));
  const copy = all(rows(shown)[1], "button")[0];
  assert.equal(copy.textContent, "Copy");
  await copy.click();
  assert.deepEqual(shown.copied, ["pip install thing"]);
  assert.equal(copy.textContent, "Copied");
});

test("a command breaks at its spaces, each word kept whole, and one wider than its box breaks inside itself and never scrolls", () => {
  // On a phone the PC's command broke after its hyphen, as "-" and "Confirm:$false" on two lines,
  // which reads as "- Confirm" to someone typing it from the screen.
  const command = "Unregister-ScheduledTask 'Nova update' -Confirm:$false";
  const shown = page();
  shown.context.showUpdates(updates({ versions: { brain: BRAIN, satellites: [
    { ...PC, name: "pc", state: "needs_you", reason: "Why", command }] } }));
  const code = all(rows(shown)[1], "code")[0];
  assert.equal(code.textContent, command);
  assert.equal(all(code, "span").map((word) => word.textContent).join("|"),
               "Unregister-ScheduledTask|'Nova|update'|-Confirm:$false");
  const rule = (selector) => STYLE.match(new RegExp(`\\n${selector.replace(/\./g, "\\.")} \\{([^}]*)\\}`))[1];
  // A word wider than the box scrolled sideways inside it, so on a phone "bash /home/nova/Home-Assistant/
  // setup.sh" ended at "se", with the file's name out of sight. It goes on to the next line instead, as a
  // line under Set-up does: the two kinds of box on the page are drawn by one rule each, with the same words.
  const word = rule(".updates .command code span");
  assert.match(word, /display: inline-block;/);
  assert.match(word, /max-width: 100%;/);
  assert.match(word, /overflow-wrap: anywhere;/);
  assert.doesNotMatch(word, /nowrap/);
  assert.doesNotMatch(rule(".updates .command code"), /overflow-x/);
  assert.equal(word.replace(/\s+/g, " "), rule(".set-up .command code span").replace(/\s+/g, " "));
});

test("Last updated gives the time as the page gives others, and nothing without an outcome", () => {
  const shown = page();
  const when = new Date();
  shown.context.showUpdates(updates({ last: { ...DONE, at: when.toISOString() } }));
  const at = when.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  assert.equal(shown.node("updates-last").hidden, false);
  assert.equal(shown.node("updates-last").textContent, `Last updated today at ${at}`);
  shown.context.showUpdates(updates({ last: NONE }));
  assert.equal(shown.node("updates-last").hidden, true);
  assert.equal(shown.node("updates-last").textContent, "");
});

test("the button is Update Nova, and while one runs it is disabled and says Updating...", () => {
  const shown = page();
  shown.context.showUpdates(updates());
  assert.equal(shown.node("updates-button").textContent, "Update Nova");
  assert.equal(shown.node("updates-button").disabled, false);
  shown.context.showUpdates(updates({ running: true }));
  assert.equal(shown.node("updates-button").textContent, "Updating...");
  assert.equal(shown.node("updates-button").disabled, true);
});

test("pressing it sends the update, says what Nova answered and looks again", async () => {
  const shown = page();
  // The whole page's drawing isn't what is tried here, so a look at the state is only noted.
  shown.context.load = async () => { shown.asked.push("look"); };
  shown.context.setUpUpdates();
  await shown.node("updates-button").click();
  assert.deepEqual(shown.asked, ["POST /api/update", "look"]);
  assert.equal(shown.node("toast").textContent, "Updating. I'll be back in a minute.");
});

test("the state is looked at every 3 seconds while an update runs, and every 20 otherwise", () => {
  const shown = page();
  assert.equal(shown.context.stateEvery(), 20000);
  shown.context.showUpdates(updates({ running: true }));
  assert.equal(shown.context.stateEvery(), 3000);
  shown.context.showUpdates(updates());
  assert.equal(shown.context.stateEvery(), 20000);
});

test("with nothing said of updates the section shows no machines and no button", () => {
  const shown = page();
  shown.context.showUpdates(null);
  assert.equal(rows(shown).length, 0);
  assert.equal(shown.node("updates-button").disabled, true);
});

test("an unknown version says so, as short() gives \"unknown\" and never nothing", () => {
  const shown = page();
  shown.context.showUpdates(updates({ versions: { brain: BRAIN, satellites: [
    { ...PI, version: null, short: "unknown", date: null }] } }));
  assert.match(said(rows(shown)[1]), /Version not known/);
  assert.doesNotMatch(said(rows(shown)[1]), /unknown/);
});

test("a done update which left things for him still shows the brain as needing him, each command copyable", () => {
  const shown = page();
  shown.context.showUpdates(updates({ last: { ...DONE, needs_you: [
    { why: "New unit", command: "sudo systemctl enable y" }, { why: "New package", command: "sudo apt install x" }] } }));
  const brain = rows(shown)[0];
  assert.match(said(brain), /Needs you/);
  assert.deepEqual(commands(brain), ["sudo systemctl enable y", "sudo apt install x"]);
  // It did restart into the new code, so that was an update.
  assert.match(shown.node("updates-last").textContent, /^Last updated /);
});

test("an update which didn't start says so with its reason, and the time is Last tried", () => {
  const shown = page();
  const busy = { ...DONE, state: "busy", reason: "Nova was busy for 10 minutes, so the update didn't start." };
  shown.context.showUpdates(updates({ last: busy }));
  assert.match(said(rows(shown)[0]), /Didn't start/);
  assert.deepEqual(details(rows(shown)[0]).slice(-2), ["Didn't start", busy.reason]);
  assert.doesNotMatch(said(rows(shown)[0]), /Up to date/);
  assert.match(shown.node("updates-last").textContent, /^Last tried /);
  shown.context.showUpdates(updates({ last: { ...DONE, state: "failed", reason: "Broke" } }));
  assert.match(shown.node("updates-last").textContent, /^Last tried /);
  shown.context.showUpdates(updates({ last: { ...DONE, state: "needs_you", reason: "x", command: "c",
                                              needs_you: [{ why: "x", command: "c" }] } }));
  assert.match(shown.node("updates-last").textContent, /^Last tried /);
  // A check which installed nothing is not an update.
  shown.context.showUpdates(updates({ last: { ...DONE, state: "current" } }));
  assert.match(shown.node("updates-last").textContent, /^Last checked .*, already up to date$/);
});

test("the list reads the brain as needing him when its update left things for him, whatever the state", () => {
  const shown = page();
  const machines = (last) => JSON.parse(JSON.stringify(shown.context.updateMachines(updates({ last }))));
  const left = { ...DONE, needs_you: [{ why: "New unit", command: "sudo systemctl enable y" }] };
  assert.equal(machines(left)[0].state, "needs_you");
  assert.equal(machines(DONE)[0].state, "current");
  assert.equal(machines({ ...DONE, state: "busy", reason: "Busy" })[0].state, "busy");
});

test("a needs-you state has no colon, and a brain with no reason of its own gives the first thing's why", () => {
  const shown = page();
  shown.context.showUpdates(updates({ last: { ...DONE, needs_you: [
    { why: "New unit", command: "sudo systemctl enable y" }] } }));
  // Then where its command is run, which is the last of the row's small lines.
  assert.deepEqual(details(rows(shown)[0]).slice(-3), ["Needs you", "New unit", "On the brain, as root, or with sudo in front:"]);
  assert.doesNotMatch(said(rows(shown)[0]), /Needs you:/);
});

// What heads a machine's row: its name, which is the row's first piece of text.
const head = (row) => row.children[0].children[0].textContent;

test("satellites are named as the rest of the page names them, or capitalised with PC and Pi in the right case", () => {
  const shown = page();
  vm.runInContext('satellites = [{ name: "bedroom", spoken: "the PC" }]', shown.context);
  assert.equal(shown.context.spokenByName("bedroom"), "the PC");
  // One the page was told nothing of is its machine name, with PC and Pi in their usual case.
  assert.equal(shown.context.spokenByName("pc"), "PC");
  assert.equal(shown.context.spokenByName("pi"), "Pi");
  assert.equal(shown.context.spokenByName("lounge"), "lounge");
  shown.context.showUpdates(updates({ versions: { brain: BRAIN, satellites: [{ ...PI, name: "bedroom" }, PC, { ...PC, name: "lounge" }] } }));
  assert.equal(rows(shown).map(head).join("|"), "The brain|The PC|PC|Lounge");
  const machines = JSON.parse(JSON.stringify(shown.context.updateMachines(updates({ versions: {
    brain: BRAIN, satellites: [{ ...PI, name: "bedroom" }] } }))));
  assert.equal(machines[1].spoken, "the PC");
  assert.equal(machines[0].spoken, "the brain");
});

test("a machine's row is headed as the Satellites section heads it: The Pi, not Pi, and the brain is The brain", () => {
  // The rows said "Brain", "Pi" and "PC" where every other part of the page said "the Pi" and "the PC".
  const shown = page();
  vm.runInContext('satellites = [{ name: "home-assistant", machine: "pi", spoken: "the Pi" }]', shown.context);
  assert.equal(shown.context.spokenByName("home-assistant"), "the Pi");
  shown.context.showUpdates(updates({ versions: { brain: BRAIN, satellites: [{ ...PI, name: "home-assistant", state: "failed", reason: "x" }] } }));
  assert.equal(rows(shown).map(head).join("|"), "The brain|The Pi");
  // A name he gave it stays as he gave it, with a capital to head the row.
  vm.runInContext('satellites = [{ name: "home-assistant", machine: "pi", spoken: "the den" }]', shown.context);
  shown.context.showUpdates(updates({ versions: { brain: BRAIN, satellites: [{ ...PI, name: "home-assistant" }] } }));
  assert.equal(head(rows(shown)[1]), "The den");
});

test("a check which found no release to update to says so by the button, not that it is up to date", () => {
  const shown = page();
  vm.runInContext('satellites = [{ name: "pc", machine: "pc", spoken: "the PC" }]', shown.context);
  const line = (last) => {
    shown.context.showUpdates(updates({ last: { ...DONE, state: "current", ...last } }));
    return shown.node("updates-last").textContent;
  };
  assert.match(line({ no_release: true }), /^Last checked .*, no release yet$/);
  // What it did do comes first: the satellites behind the brain were still brought level.
  assert.match(line({ no_release: true, updating: ["pc"] }), /^Last checked .*, updating the PC$/);
  // And an outcome kept before releases, or by a brain on its newest, reads as it did.
  assert.match(line({ no_release: false }), /, already up to date$/);
});

test("the line under Update Nova says it brings the newest release where releases are followed", () => {
  const shown = page();
  const brings = (follow) => {
    shown.context.showUpdateBrings(follow);
    return shown.node("updates-how").textContent;
  };
  const free = " Nova waits until it is free, so it never cuts in on you.";
  assert.equal(brings("releases"), "Brings the brain and every satellite to the newest release." + free);
  assert.equal(brings("every_change"), "Brings the brain and every satellite to the newest code." + free);
  // A page which can't tell says what an install with no line of its own does.
  assert.equal(brings(undefined), "Brings the brain and every satellite to the newest code." + free);
});

test("a check which found the brain current but offered satellites says it is updating them", () => {
  const shown = page();
  vm.runInContext('satellites = [{ name: "pc", machine: "pc", spoken: "the PC" }, { name: "pi", machine: "pi", spoken: "the Pi" }]', shown.context);
  const line = (last) => {
    shown.context.showUpdates(updates({ last: { ...DONE, state: "current", ...last } }));
    return shown.node("updates-last").textContent;
  };
  assert.match(line({ updating: ["pc"] }), /^Last checked .*, updating the PC$/);
  assert.match(line({ updating: ["pc", "pi"] }), /, updating the PC and the Pi$/);
  assert.match(line({ updating: [] }), /, already up to date$/);
  assert.match(line({}), /, already up to date$/);
});

test("a satellite whose spoken name is just its raw machine name is written as PC, Pi or Mac", () => {
  const shown = page();
  vm.runInContext('satellites = [{ name: "pc", spoken: "pc" }, { name: "pi", spoken: "pi" }, { name: "den", spoken: "the den" }]', shown.context);
  assert.equal(shown.context.spokenByName("pc"), "PC");
  assert.equal(shown.context.spokenByName("pi"), "Pi");
  // A name he gave it stays as he gave it.
  assert.equal(shown.context.spokenByName("den"), "the den");
  vm.runInContext('satellites = [{ name: "pc", spoken: "Pc" }]', shown.context);
  assert.equal(shown.context.spokenByName("pc"), "Pc");
});


// How an update ended, as the page tells him: the outcome's message, once, in the toast.

const ended = (at, message, state = "current") => ({ ...DONE, state, at, message });

test("an update the page saw run says how it ended, once", () => {
  const shown = page();
  shown.context.showUpdates(updates({ last: ended("2026-11-26T09:00:00+00:00", "Nova is updated.", "done") }));
  assert.equal(shown.node("toast").textContent, "");
  shown.context.showUpdates(updates({ running: true }));
  shown.context.showUpdates(updates({ last: ended("2026-11-27T09:00:00+00:00", "Already up to date.") }));
  assert.equal(shown.node("toast").textContent, "Already up to date.");
  shown.node("toast").textContent = "";
  shown.context.showUpdates(updates({ last: ended("2026-11-27T09:00:00+00:00", "Already up to date.") }));
  assert.equal(shown.node("toast").textContent, "");
});

test("an update which began from the button says how it ended even if it was never seen running", async () => {
  const shown = page();
  shown.context.load = async () => {};
  shown.context.setUpUpdates();
  shown.context.showUpdates(updates({ last: ended("2026-11-26T09:00:00+00:00", "Nova is updated.", "done") }));
  await shown.node("updates-button").click();
  assert.equal(shown.node("toast").textContent, "Updating. I'll be back in a minute.");
  shown.context.showUpdates(updates({ last: ended("2026-11-26T09:00:00+00:00", "Nova is updated.", "done") }));
  assert.equal(shown.node("toast").textContent, "Updating. I'll be back in a minute.");
  shown.context.showUpdates(updates({ last: ended("2026-11-27T09:00:00+00:00", "Already up to date.") }));
  assert.equal(shown.node("toast").textContent, "Already up to date.");
});

test("a press which didn't work doesn't arm the end being told", async () => {
  const shown = page();
  shown.context.change = async () => ({ success: false, message: "Couldn't reach Nova." });
  shown.context.setUpUpdates();
  shown.context.showUpdates(updates({ last: ended("2026-11-26T09:00:00+00:00", "Old.", "done") }));
  await shown.node("updates-button").click();
  shown.context.showUpdates(updates({ last: ended("2026-11-27T09:00:00+00:00", "Already up to date.") }));
  assert.equal(shown.node("toast").textContent, "");
});

test("an update the brain restarted for is told once the page reaches the brain again", () => {
  const shown = page();
  shown.context.showUpdates(updates({ last: ended("2026-11-26T09:00:00+00:00", "Old.", "done") }));
  shown.context.showUpdates(updates({ running: true }));
  // The state couldn't be had meanwhile, so showUpdates wasn't called; then the brain is back.
  shown.context.showUpdates(updates({ last: ended("2026-11-27T09:00:00+00:00", "Nova is updated.", "done") }));
  assert.equal(shown.node("toast").textContent, "Nova is updated.");
});

test("an outcome with no message, or one which isn't newer, tells nothing", () => {
  const shown = page();
  shown.context.showUpdates(updates({ last: ended("2026-11-26T09:00:00+00:00", "Old.", "done") }));
  shown.context.showUpdates(updates({ running: true }));
  shown.context.showUpdates(updates({ last: ended("2026-11-26T09:00:00+00:00", "Old.", "done") }));
  assert.equal(shown.node("toast").textContent, "");
  shown.context.showUpdates(updates({ running: true }));
  shown.context.showUpdates(updates({ last: { ...DONE, at: "2026-11-28T09:00:00+00:00" } }));
  assert.equal(shown.node("toast").textContent, "");
});

test("the message is shown as text", () => {
  const shown = page();
  shown.context.showUpdates(updates({ running: true }));
  shown.context.showUpdates(updates({ last: ended("2026-11-27T09:00:00+00:00", "<b>x</b>") }));
  assert.equal(shown.node("toast").textContent, "<b>x</b>");
  assert.equal(all(shown.node("toast"), "b").length, 0);
});

test("a brain waiting for Nova to be free says for what, beneath Updating, and clears it after", () => {
  const shown = page();
  const brainRow = () => rows(shown)[0];
  vm.runInContext('satellites = [{ name: "home-assistant", machine: "pi", spoken: "the Pi" }]', shown.context);
  shown.context.showUpdates(updates({ running: true, waiting: { what: "talking", satellite: "home-assistant" } }));
  assert.match(brainRow().textContent, /Updating/);
  assert.match(brainRow().textContent, /Waiting for Nova to be free: talking at the Pi/);
  shown.context.showUpdates(updates({ running: true, waiting: { what: "a conversation", satellite: null } }));
  assert.match(brainRow().textContent, /Waiting for Nova to be free: a conversation/);
  shown.context.showUpdates(updates({ running: true, waiting: null }));
  assert.doesNotMatch(brainRow().textContent, /Waiting for Nova/);
  shown.context.showUpdates(updates({ waiting: { what: "an approval", satellite: null } }));
  assert.doesNotMatch(brainRow().textContent, /Waiting for Nova/);
});

test("a row leads with Nova's release, or that it isn't known, and never shows a commit's id alone", () => {
  const shown = page();
  shown.context.showUpdates(updates({ versions: { brain: { ...BRAIN, release: "0.9.0" }, satellites: [
    { ...PI, release: "0.8.1" }, { ...PC, release: null }, { ...PC, name: "mac", release: null, date: null },
    { ...PC, name: "old", version: null, short: "unknown", release: null, date: null }] } }));
  const lines = rows(shown).map((row) => details(row)[0]);
  assert.equal(lines[0], "Nova 0.9.0 \u00b7 bbbbbbb, 26 Nov");
  assert.equal(lines[1], "Nova 0.8.1 \u00b7 aaaaaaa, 20 Nov");
  // It was "ccccccc, 25 Nov", which says nothing to someone who doesn't know what a commit is.
  assert.equal(lines[2], "Version not known \u00b7 ccccccc, 25 Nov");
  assert.equal(lines[3], "Version not known \u00b7 ccccccc");
  assert.equal(lines[4], "Version not known");
});

// A phone, whose app has a number of its own and says no commit.
const PHONE = { name: "phone", version: null, short: "unknown", date: null, release: null, connected: false,
                state: "new_app", reason: null, command: null, app: 1, newest: 2,
                get: "https://github.com/example/nova/releases/download/phone-2/nova-phone.apk" };
const links = (row) => all(row, "a").map((link) => `${link.textContent} ${link.attributes.href} ${link.attributes.rel}`);
const phoneRow = (shown, changes = {}) => {
  shown.context.showUpdates(updates({ versions: { brain: BRAIN, satellites: [{ ...PHONE, ...changes }] } }));
  return rows(shown)[1];
};

test("a phone with an older app has the newer one to download, and which it has", () => {
  const row = phoneRow(page());
  assert.deepEqual(details(row), ["App 1", "New app to install on the phone"]);
  assert.deepEqual(links(row), [`Download app 2 ${PHONE.get} noopener noreferrer`]);
  assert.deepEqual(commands(row), []);
});

test("a phone with the newest app is up to date, with nothing to download", () => {
  const row = phoneRow(page(), { state: "current", app: 2 });
  assert.deepEqual(details(row), ["App 2", "Up to date"]);
  assert.deepEqual(links(row), []);
  // One which hasn't said its app's number yet.
  assert.deepEqual(details(phoneRow(page(), { state: "current", app: null, newest: null, get: null })),
                   ["Version not known", "Up to date"]);
});

test("a new app with no link says why: where to open the page, or that Nova has no address for its code", () => {
  const proxied = page();
  vm.runInContext('loginState = { route: "npm" };', proxied.context);
  assert.equal(details(phoneRow(proxied, { get: null })).at(-1), "The link to it is on this page at its Tailscale address.");
  // Through a proxy which may do everything, it's this page which would have it.
  vm.runInContext('loginState = { route: "npm", everything: true };', proxied.context);
  assert.equal(details(phoneRow(proxied, { get: null })).at(-1).startsWith("There's no link to it"), true);
  for (const get of [null, "http://example.test/nova-phone.apk", "javascript:alert(1)", 7]) {
    const row = phoneRow(page(), { get });
    assert.equal(details(row).at(-1), "There's no link to it, as settings_page.repository in config.yaml isn't an https address.");
    assert.deepEqual(links(row), []);
  }
});
