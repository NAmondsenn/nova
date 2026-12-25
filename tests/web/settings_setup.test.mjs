// The settings page's Set-up section: what each kind of satellite needs, the lines which fetch Nova and
// run that machine's own set-up, what the set-up then asks, and the satellite showing as connected - see
// voice_assistant/web/settings.js and settings_standin.mjs for the stand-in page. Everything is made up:
// a brain reached at brain.example.ts.net, satellites called garage and study.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { HTML, STATE, descendants, made, page } from "./settings_standin.mjs";

const STYLE = readFileSync(new URL("../../voice_assistant/web/settings.css", import.meta.url), "utf8");

// What the brain tells the section at its Tailscale address, on a release.
const RELEASED = { release: "1.0.1", tag: "v1.0.1", repository: "https://github.com/example/nova",
                   brain_address: "brain.example.ts.net:10400",
                   app: "https://github.com/example/nova/releases/download/phone-2/nova-phone.apk" };

// A satellite as /api/state gives one: added and never heard from, unless told otherwise.
const satellite = (name, fields = {}) => ({ name, spoken: name, connected: false, machine: null, ...fields });

// The page with the section drawn, for a kind of machine. `navigator` is the browser's, which the first
// kind shown is taken from.
async function setUp({ told = RELEASED, satellites = [], kind = null, answers = {}, navigator = {}, wired = false } = {}) {
  const state = { ...STATE, satellites, ...(told ? { set_up: told } : {}) };
  const shown = page({ answers: { "/api/state": state, ...answers }, navigator, wired });
  if (wired) await shown.wire();
  await shown.context.load();
  if (kind) await shown.click(chip(shown, kind));
  return shown;
}

// The chip for a kind of machine, by its words.
const chip = (shown, words) => shown.node("setup-kind").children.find((one) => one.textContent === words);

// Every command box under a node, each as its text, joined by a bar.
const boxes = (node) => node.querySelectorAll(".command").map((one) => one.querySelector("code").textContent).join("|");

// Every link under a node, as "words -> address".
const links = (node) => node.querySelectorAll("a").map((one) => `${one.textContent} -> ${one.getAttribute("href")}`).join("|");

test("the kind of machine is one of four chips, one of them always chosen, and nothing of it is kept or sent", async () => {
  const shown = await setUp();
  const chips = shown.node("setup-kind").children;
  assert.equal(chips.map((one) => one.textContent).join("|"), "Raspberry Pi|PC|Mac|Android phone");
  assert.equal(chips.map((one) => one.getAttribute("aria-pressed")).join("|"), "true|false|false|false");
  const before = shown.asked.length;
  await shown.click(chip(shown, "Mac"));
  // The same chips, not new ones: the one pressed keeps the focus.
  assert.equal(shown.node("setup-kind").children[2] === chips[2], true);
  assert.equal(chips.map((one) => one.getAttribute("aria-pressed")).join("|"), "false|false|true|false");
  assert.equal(shown.asked.length, before);
  // A look at Nova leaves the choice as it is.
  await shown.context.load();
  assert.equal(shown.node("setup-kind").children.map((one) => one.getAttribute("aria-pressed")).join("|"), "false|false|true|false");
});

test("the first kind shown is the kind of machine the page is open on, and a Raspberry Pi anywhere else", async () => {
  const first = async (userAgent) => {
    const shown = await setUp({ navigator: { userAgent } });
    return shown.node("setup-kind").children.find((one) => one.getAttribute("aria-pressed") === "true").textContent;
  };
  assert.equal(await first("Mozilla/5.0 (Windows NT 10.0; Win64; x64)"), "PC");
  assert.equal(await first("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"), "Mac");
  assert.equal(await first("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)"), "Raspberry Pi");
  assert.equal(await first("Mozilla/5.0 (X11; Linux x86_64)"), "Raspberry Pi");
  assert.equal(await first("Mozilla/5.0 (Linux; Android 10; K)"), "Android phone");
});

test("a Raspberry Pi's needs and lines, on a release: a clone at the release's tag, then its own set-up", async () => {
  const shown = await setUp({ kind: "Raspberry Pi" });
  const needs = shown.node("setup-needs");
  assert.equal(needs.children.length, 3);
  assert.equal(needs.textContent.includes("A Raspberry Pi with Raspberry Pi OS (64-bit)"), true);
  assert.equal(needs.textContent.includes("Tailscale on the Pi, signed in"), true);
  assert.equal(boxes(needs), "sudo apt install git");
  const lines = shown.node("setup-lines");
  assert.equal(lines.children[0].textContent, "These fetch Nova 1.0.1, the release this brain is on.");
  assert.equal(lines.textContent.includes("On the Pi, as its own user (not root):"), true);
  assert.equal(boxes(lines), "git clone --branch v1.0.1 https://github.com/example/nova.git|cd nova && bash setup.sh");
  assert.equal(lines.textContent.includes("git says “You are in 'detached HEAD' state”"), true);
  assert.equal(links(lines), "The wake-word guide -> https://github.com/example/nova/blob/v1.0.1/docs/wake-word.md");
  // Nothing tries a Pi's answers, so nothing says so.
  assert.equal(shown.node("setup-tries").hidden, true);
});

test("a PC's needs and lines: a download of the release's own zip, and the installer's line", async () => {
  const shown = await setUp({ kind: "PC" });
  assert.equal(boxes(shown.node("setup-needs")), "winget install -e --id Python.Python.3.13");
  const lines = shown.node("setup-lines");
  assert.equal(links(lines), "Download Nova 1.0.1 -> https://github.com/example/nova/archive/refs/tags/v1.0.1.zip");
  assert.equal(boxes(lines), "powershell -ExecutionPolicy Bypass -File scripts\\windows\\setup.ps1");
  assert.equal(lines.textContent.includes("choose Open in Terminal."), true);
  assert.equal(lines.textContent.includes("Then, in that window:"), true);
  assert.equal(lines.textContent.includes("-ExecutionPolicy Bypass lets Windows run this one script, this once."), true);
  assert.equal(shown.node("setup-tries").hidden, false);
});

test("a Mac's needs and lines: Python from python.org, Apple's tools, a clone and the installer", async () => {
  const shown = await setUp({ kind: "Mac" });
  const needs = shown.node("setup-needs");
  assert.equal(needs.children.length, 4);
  assert.equal(links(needs), "python.org's downloads for a Mac -> https://www.python.org/downloads/macos/");
  assert.equal(boxes(needs), "xcode-select --install");
  const lines = shown.node("setup-lines");
  assert.equal(boxes(lines), "git clone --branch v1.0.1 https://github.com/example/nova.git|cd nova && bash scripts/mac/setup.sh");
  assert.equal(lines.textContent.includes("In Terminal:"), true);
  assert.equal(lines.textContent.includes("“Background Items Added”"), true);
  assert.equal(shown.node("setup-tries").hidden, false);
});

// Which of the two sets of steps is shown, as "computer" or "phone".
const steps = (shown) => ["computer", "phone"].filter((one) => !shown.node(`setup-${one}`).hidden).join("|");

test("an Android phone has its own steps: Tailscale, the app's link, and Add this phone in the app", async () => {
  const shown = await setUp({ kind: "Android phone" });
  const needs = shown.node("setup-needs");
  assert.equal(needs.children.length, 2);
  assert.equal(needs.textContent.includes("An Android phone with Android 15 or later"), true);
  assert.equal(needs.textContent.includes("Tailscale on the phone, signed in"), true);
  assert.equal(boxes(needs), "");
  assert.equal(steps(shown), "phone");
  assert.equal(links(shown.node("setup-app")),
    "Download Nova's app -> https://github.com/example/nova/releases/download/phone-2/nova-phone.apk");
  assert.equal(shown.node("setup-app").textContent.endsWith("Press it on the phone itself. Android asks whether your browser "
    + "may install apps: allow it. On a Samsung, switch Auto Blocker off first."), true);
  // What is said of a computer's set-up is not said of a phone, which has none to run.
  assert.equal(`${shown.node("setup-tries").hidden}|${shown.node("setup-again").hidden}`, "true|true");
  // And a computer's steps come back with its chip.
  await shown.click(chip(shown, "PC"));
  assert.equal(steps(shown), "computer");
  assert.equal(`${shown.node("setup-tries").hidden}|${shown.node("setup-again").hidden}`, "false|false");
  assert.equal(shown.node("setup-lines").querySelectorAll(".command").length, 1);
});

test("a brain which knows of no app says so, and an address which isn't one is never a link", async () => {
  for (const app of [undefined, null, "", "http://github.com/example/nova.apk", "javascript:alert(1)", "https://github.com/a b",
                     "https://github.com/example/nova.apk?x=1", 7]) {
    const box = (await setUp({ told: { ...RELEASED, app }, kind: "Android phone" })).node("setup-app");
    assert.equal(box.querySelectorAll("a").length, 0, String(app));
    assert.equal(box.textContent, "This Nova has no address for its app. Fetch it from where the brain's code came from, and open it "
      + "on the phone.", String(app));
  }
});

test("a phone which has been added is seen to connect, and told how to try it", async () => {
  const shown = await setUp({ kind: "Android phone", satellites: [satellite("phone")] });
  assert.equal(shown.node("setup-waiting").textContent, "Phone" + "Added, not connected yet");
  // The note over the steps speaks of what a phone has: no set-up to run, and no name to give it.
  assert.equal(shown.node("setup-note").textContent, "Phone was added and hasn't connected yet. To finish adding a phone, open "
    + "Nova's app on it.");
  // What helps with one which doesn't connect is about a computer's set-up.
  assert.equal(shown.node("setup-stuck").hidden, true);
  shown.given["/api/state"] = { ...STATE, set_up: RELEASED, satellites: [satellite("phone", { connected: true, machine: "phone" })] };
  await shown.context.load();
  assert.equal(shown.node("setup-waiting").textContent.endsWith("Open Nova on it, tap the orb and speak."), true);
});

test("every link out opens a new tab and tells the other site nothing of this page", async () => {
  for (const kind of ["Raspberry Pi", "PC", "Mac", "Android phone"]) {
    const shown = await setUp({ kind });
    const found = ["setup-needs", "setup-lines", "setup-app"].flatMap((id) => descendants(shown.node(id))).filter((one) => one.tag === "a");
    assert.equal(found.length > 0, true, kind);
    for (const link of found) {
      assert.equal(`${link.getAttribute("target")}|${link.getAttribute("rel")}`, "_blank|noopener noreferrer", kind);
      assert.equal(link.getAttribute("href").startsWith("https://"), true, kind);
    }
  }
});

test("between releases the lines fetch the newest code, and say to update the brain first", async () => {
  const told = { ...RELEASED, tag: null };
  const pi = await setUp({ told, kind: "Raspberry Pi" });
  const lines = pi.node("setup-lines");
  assert.equal(lines.children[0].textContent, "This brain is between releases, so these fetch Nova's newest code. "
    + "Press Update Nova first, under Updates, so the brain isn't behind it.");
  assert.equal(boxes(lines), "git clone https://github.com/example/nova.git|cd nova && bash setup.sh");
  assert.equal(lines.textContent.includes("detached HEAD"), false);
  assert.equal(links(lines), "The wake-word guide -> https://github.com/example/nova/blob/main/docs/wake-word.md");
  const pc = await setUp({ told, kind: "PC" });
  assert.equal(links(pc.node("setup-lines")),
    "Download Nova's newest code -> https://github.com/example/nova/archive/refs/heads/main.zip");
});

test("a new install's lines fetch Nova from its own address on GitHub, into a folder called nova", async () => {
  // The default in config.yaml, as a brain with no setting of its own sends it. The repository was
  // called Home-Assistant once, and a folder by that name read as Home Assistant itself.
  const config = readFileSync(new URL("../../config.yaml", import.meta.url), "utf8");
  const repository = /^  repository: "([^"]*)"$/m.exec(config)[1];
  const lines = (await setUp({ told: { ...RELEASED, repository }, kind: "Raspberry Pi" })).node("setup-lines");
  assert.equal(boxes(lines), "git clone --branch v1.0.1 https://github.com/NAmondsenn/nova.git|cd nova && bash setup.sh");
});

test("a brain which can't tell its release says so, and its lines fetch the newest code", async () => {
  const shown = await setUp({ told: { ...RELEASED, release: null, tag: null }, kind: "Mac" });
  const lines = shown.node("setup-lines");
  assert.equal(lines.children[0].textContent, "Nova can't tell which release this brain is on, so these fetch Nova's "
    + "newest code. Press Update Nova first, under Updates, so the brain isn't behind it.");
  assert.equal(boxes(lines), "git clone https://github.com/example/nova.git|cd nova && bash scripts/mac/setup.sh");
});

test("with no address for Nova's code only the set-up's own line is given, for each kind", async () => {
  const told = { ...RELEASED, repository: null };
  const said = "This Nova has no address for its code. Fetch it from where the brain's came from, then run this in its folder.";
  for (const [kind, line] of [["Raspberry Pi", "bash setup.sh"], ["Mac", "bash scripts/mac/setup.sh"],
                              ["PC", "powershell -ExecutionPolicy Bypass -File scripts\\windows\\setup.ps1"]]) {
    const lines = (await setUp({ told, kind })).node("setup-lines");
    assert.equal(lines.children[0].textContent, said, kind);
    assert.equal(boxes(lines), line, kind);
    assert.equal(lines.querySelectorAll("a").length, 0, kind);
  }
  // Code published anywhere but GitHub has no zip the page knows the address of: a PC is told the same.
  const elsewhere = (await setUp({ told: { ...RELEASED, repository: "https://git.example.org/nova" }, kind: "PC" })).node("setup-lines");
  assert.equal(elsewhere.children[0].textContent, said);
  assert.equal(elsewhere.querySelectorAll("a").length, 0);
});

test("nothing the brain says goes into a line unless it is the shape of what it should be", async () => {
  // A brain is trusted, but a line is pasted into a terminal: anything odd is left out, not shown.
  const odd = { release: "1.0.1", tag: "v1.0.1; rm -rf ~", repository: "https://github.com/example/nova && curl evil",
                brain_address: "brain.example.ts.net:10400; id" };
  const shown = await setUp({ told: odd, kind: "Raspberry Pi" });
  assert.equal(boxes(shown.node("setup-lines")), "bash setup.sh");
  assert.equal(shown.node("setup-address").querySelectorAll(".command").length, 0);
  assert.equal(shown.holds("rm -rf"), false);
  assert.equal(shown.holds("curl evil"), false);
  // A tag which isn't this release's is no tag.
  const other = await setUp({ told: { ...RELEASED, tag: "v9.9.9" }, kind: "Raspberry Pi" });
  assert.equal(boxes(other.node("setup-lines")), "git clone https://github.com/example/nova.git|cd nova && bash setup.sh");
});

test("the brain's address is shown to copy, or said in words where the page can't know it", async () => {
  const shown = await setUp();
  const row = shown.node("setup-address");
  assert.equal(row.textContent.startsWith("The brain's address"), true);
  assert.equal(boxes(row), "brain.example.ts.net:10400");
  const unknown = (await setUp({ told: { ...RELEASED, brain_address: null } })).node("setup-address");
  assert.equal(unknown.querySelectorAll(".command").length, 0);
  assert.equal(unknown.textContent, "The brain's address" + "The brain's name in Tailscale and its port, like nova:10400. "
    + "Open this page at the brain's own Tailscale name and it is shown here.");
});

test("a box's Copy puts its line on the clipboard", async () => {
  const copied = [];
  const shown = await setUp({ kind: "Raspberry Pi", navigator: { clipboard: { writeText: async (text) => copied.push(text) } } });
  const box = shown.node("setup-lines").querySelectorAll(".command")[1];
  await shown.click(box.querySelector("button"));
  assert.equal(copied.join("|"), "cd nova && bash setup.sh");
  assert.equal(box.querySelector("button").textContent, "Copied");
});

test("what to call it is said for each kind, and shown once only one satellite waits to connect", async () => {
  const called = async (kind, satellites = []) => (await setUp({ kind, satellites })).node("setup-called");
  assert.equal((await called("Raspberry Pi")).textContent, "Its name" + "A Pi goes by its own machine name. Its set-up says "
    + "the name when it asks for the password: add it by exactly that.");
  assert.equal((await called("PC")).textContent.endsWith("The installer offers the PC's own name."), true);
  assert.equal((await called("Mac")).textContent.endsWith("The installer offers mac."), true);
  const one = await called("PC", [satellite("garage"), satellite("pc", { connected: true, machine: "pc" })]);
  assert.equal(boxes(one), "garage");
  assert.equal(one.textContent.endsWith("Added already under this name."), true);
  // With two waiting the page can't tell which is meant.
  const two = await called("PC", [satellite("garage"), satellite("study")]);
  assert.equal(two.querySelectorAll(".command").length, 0);
});

// What the brain answers when a satellite is added: its password, once - and the state from then lists it.
const PASSWORD = "made-up-made-up-made-up-made-up-123";
function adding(shown, told = RELEASED) {
  shown.given["/api/satellites/add"] = ({ body }) => {
    shown.given["/api/state"] = { ...STATE, set_up: told, satellites: [...shown.given["/api/state"].satellites, satellite(body.name)] };
    return { success: true, message: `Added ${body.name}. Its password is shown only this once.`, password: PASSWORD };
  };
}

// The name typed into the section's own box, and its form sent.
async function add(shown, name) {
  shown.input(shown.node("setup-name"), name);
  await shown.submit(shown.node("setup-add"));
}

test("a satellite is added in the section itself, and its password is shown there once, by the address and the name", async () => {
  const shown = await setUp({ wired: true, kind: "PC" });
  assert.equal(shown.node("setup-secret-how").textContent, "Add the satellite by that name, and its password is shown here once.");
  assert.equal(`${shown.node("setup-add").hidden}|${shown.node("setup-password-panel").hidden}|${shown.node("setup-to-satellites").hidden}`,
               "false|true|true");
  adding(shown);
  await add(shown, " study ");
  // Asked of Nova as Satellites asks it: the one action, once, with the name alone.
  assert.equal(shown.sentTo("/api/satellites/add").map((one) => Object.keys(one).sort().join(",") + "=" + one.name).join("|"),
               "name,path=study");
  assert.equal(shown.node("toast").textContent, "Added study. Its password is shown only this once.");
  // The three answers the installer asks for, on the one screen.
  assert.equal(boxes(shown.node("setup-address")), "brain.example.ts.net:10400");
  assert.equal(boxes(shown.node("setup-called")), "study");
  assert.equal(shown.node("setup-called").textContent.endsWith("Added just now under this name."), true);
  assert.equal(shown.node("setup-password-panel").hidden, false);
  assert.equal(shown.node("setup-password-about").textContent, "The password for study, shown only this once:");
  assert.equal(shown.node("setup-password-text").textContent, PASSWORD);
  assert.equal(shown.focused() === shown.node("setup-password-copy"), true);
  // In place of the row's own words and the box, which is empty again.
  assert.equal(`${shown.node("setup-secret-what").hidden}|${shown.node("setup-add").hidden}`, "true|true");
  assert.equal(shown.node("setup-name").value, "");
  // And under "See it connect".
  assert.equal(shown.node("setup-waiting").textContent, "Study" + "Added, not connected yet");
  // Not under Satellites too: a password is shown in the one place which made it.
  assert.equal(shown.node("password-text").textContent, "");
});

test("a password shown in the section is in its panel's text alone, and gone from the page at Done", async () => {
  const copied = [];
  const shown = await setUp({ wired: true, navigator: { clipboard: { writeText: async (text) => copied.push(text) } } });
  adding(shown);
  await add(shown, "study");
  // In no variable of the page's, nothing the browser keeps, and no other node.
  assert.equal(shown.get("JSON.stringify([setUpAdded, stateSaid, drawn])").includes(PASSWORD), false);
  assert.equal(shown.node("setup-password-text").textContent, PASSWORD);
  shown.node("setup-password-text").textContent = "";
  assert.equal(shown.holds(PASSWORD), false);
  shown.node("setup-password-text").textContent = PASSWORD;
  await shown.click(shown.node("setup-password-copy"));
  assert.equal(copied.join("|"), PASSWORD);
  assert.equal(shown.node("setup-password-copy").textContent, "Copied");
  // A look at Nova while it is on show leaves it there.
  await shown.context.load();
  assert.equal(`${shown.node("setup-password-panel").hidden}|${shown.node("setup-password-text").textContent === PASSWORD}`, "false|true");
  await shown.click(shown.node("setup-password-close"));
  assert.equal(shown.holds(PASSWORD), false);
  assert.equal(`${shown.node("setup-password-panel").hidden}|${shown.node("setup-secret-what").hidden}|${shown.node("setup-add").hidden}`,
               "true|false|false");
  // It is still to connect, under the name it was added by; its password is not asked for again here.
  assert.equal(boxes(shown.node("setup-called")), "study");
  assert.equal(shown.node("setup-called").textContent.endsWith("Added already under this name."), true);
  assert.equal(shown.node("setup-secret-how").textContent, "Study has one already, shown when it was added. "
    + "If it has gone, New password, beside Study under Satellites, gives another.");
});

test("a name the brain turns down is said as the brain says it, and no password is shown", async () => {
  const shown = await setUp({ wired: true });
  shown.given["/api/satellites/add"] = { success: false, message: "There's already a satellite called study." };
  await add(shown, "study");
  assert.equal(shown.node("toast").textContent, "There's already a satellite called study.");
  assert.equal(`${shown.node("setup-password-panel").hidden}|${shown.node("setup-add").hidden}`, "true|false");
  // What was typed is still there to put right.
  assert.equal(shown.node("setup-name").value, "study");
  // Nothing is sent for an empty box.
  shown.input(shown.node("setup-name"), "   ");
  await shown.submit(shown.node("setup-add"));
  assert.equal(shown.sentTo("/api/satellites/add").length, 1);
});

test("the page isn't reloaded for an update while a name is half typed in the section, or a password is on show", async () => {
  const shown = await setUp({ wired: true });
  // What the page hides until it's wanted, as the HTML has it, which the stand-in doesn't read.
  for (const id of ["routine-editor", "renew-panel", "password-panel", "display-key-panel", "spotify-finish", "google-finish",
                    "login"]) shown.node(id).hidden = true;
  // The box is in its form, as the HTML has it.
  shown.node("setup-add").append(made("input", { id: "setup-name", type: "text", defaultValue: "" }));
  assert.equal(shown.get("editingSomething()"), false);
  shown.input(shown.node("setup-name"), "stu");
  assert.equal(shown.get("editingSomething()"), true);
  adding(shown);
  await add(shown, "study");
  assert.equal(shown.get("editingSomething()"), true);
  await shown.click(shown.node("setup-password-close"));
  assert.equal(shown.get("editingSomething()"), false);
});

test("a satellite added under Satellites has its password shown there, as before, and not in the section", async () => {
  const shown = await setUp({ wired: true });
  adding(shown);
  shown.input(shown.node("satellite-name"), "study");
  await shown.submit(shown.node("add-satellite"));
  assert.equal(shown.node("password-text").textContent, PASSWORD);
  assert.equal(shown.node("password-about").textContent, "The password for study, shown only this once:");
  assert.equal(`${shown.node("setup-password-panel").hidden}|${shown.node("setup-password-text").textContent}`, "true|");
  // The section still knows it is to connect, by its name.
  assert.equal(boxes(shown.node("setup-called")), "study");
  assert.equal(shown.node("setup-called").textContent.endsWith("Added already under this name."), true);
});

test("one which waits to connect has its password already, and the row says where another comes from", async () => {
  const shown = await setUp({ satellites: [satellite("garage")], wired: true });
  assert.equal(shown.node("setup-secret-how").textContent, "Garage has one already, shown when it was added. "
    + "If it has gone, New password, beside Garage under Satellites, gives another.");
  const button = shown.node("setup-to-satellites");
  assert.equal(button.hidden, false);
  await shown.click(button);
  assert.equal(shown.body.dataset.open, "satellites");
  // Another can still be added from here.
  assert.equal(shown.node("setup-add").hidden, false);
});

test("the second of two added here is the one whose name is shown, though two now wait", async () => {
  const shown = await setUp({ satellites: [satellite("garage")], wired: true });
  adding(shown);
  await add(shown, "study");
  assert.equal(boxes(shown.node("setup-called")), "study");
  await shown.click(shown.node("setup-password-close"));
  // With two waiting and neither just added, the page can't tell which is meant.
  assert.equal(shown.node("setup-called").querySelectorAll(".command").length, 0);
  assert.equal(shown.node("setup-secret-how").textContent, "Add the satellite by that name, and its password is shown here once.");
});

test("the note says what a satellite is before there is one, names those which wait, and goes once all have connected", async () => {
  const note = async (satellites) => {
    const shown = await setUp({ satellites });
    const found = shown.node("setup-note");
    return found.hidden ? null : found.textContent;
  };
  assert.equal(await note([]), "Nova hears and speaks through its satellites: a Raspberry Pi with a speaker and a "
    + "microphone, or a PC, a Mac or an Android phone running Nova's app. Set the first one up here.");
  assert.equal(await note([satellite("garage")]),
    "Garage was added and hasn't connected yet. Run its set-up as below, and give it the name garage.");
  assert.equal(await note([satellite("garage"), satellite("study")]),
    "Garage and Study were added and haven't connected yet. Run each one's set-up as below, under the name it was added by.");
  assert.equal(await note([satellite("garage"), satellite("study"), satellite("hall")]),
    "Garage, Study and Hall were added and haven't connected yet. Run each one's set-up as below, under the name it was added by.");
  assert.equal(await note([satellite("pc", { spoken: "the PC", connected: true, machine: "pc" })]), null);
  // One heard from before and not connected now has been set up.
  assert.equal(await note([satellite("pc", { spoken: "the PC", machine: "pc" })]), null);
});

test("beside a phone's steps the note says nothing of a set-up to run, and beside a computer's it does again", async () => {
  const shown = await setUp({ satellites: [satellite("garage"), satellite("study")] });
  const computers = "Garage and Study were added and haven't connected yet. Run each one's set-up as below, under the name it was added by.";
  assert.equal(shown.node("setup-note").textContent, computers);
  await shown.click(chip(shown, "Android phone"));
  assert.equal(shown.node("setup-note").textContent, "Garage and Study were added and haven't connected yet. To finish adding a "
    + "phone, open Nova's app on it.");
  await shown.click(chip(shown, "PC"));
  assert.equal(shown.node("setup-note").textContent, computers);
});

test("a satellite is listed from when it's added until it connects, and stays for the visit once it has", async () => {
  const shown = await setUp();
  const waiting = shown.node("setup-waiting");
  assert.equal(waiting.textContent, "A satellite is listed here from when it's added until it connects.");
  assert.equal(shown.node("setup-stuck").hidden, true);
  shown.given["/api/state"] = { ...STATE, set_up: RELEASED, satellites: [satellite("garage")] };
  await shown.context.load();
  assert.equal(waiting.children.length, 1);
  assert.equal(waiting.textContent, "Garage" + "Added, not connected yet");
  assert.equal(waiting.children[0].querySelector(".dot").classes.has("off"), true);
  assert.equal(shown.node("setup-stuck").hidden, false);
  // It connects, and turns out to be a Pi: the brain now calls it the Pi.
  shown.given["/api/state"] = { ...STATE, set_up: RELEASED,
                                satellites: [satellite("garage", { spoken: "the Pi", connected: true, machine: "pi" })] };
  await shown.context.load();
  assert.equal(waiting.children.length, 1);
  assert.equal(waiting.textContent, "The Pi" + "Connected. Its settings are under Satellites." + "Say its wake word and ask it the time.");
  assert.equal(waiting.children[0].querySelector(".dot").classes.has("good"), true);
  assert.equal(shown.node("setup-stuck").hidden, true);
  // Removed, it goes.
  shown.given["/api/state"] = { ...STATE, set_up: RELEASED, satellites: [] };
  await shown.context.load();
  assert.equal(waiting.textContent, "A satellite is listed here from when it's added until it connects.");
});

test("a computer which connects is told how to try it, by its kind", async () => {
  const tried = async (machine) => {
    const shown = await setUp({ satellites: [satellite("study")] });
    shown.given["/api/state"] = { ...STATE, set_up: RELEASED, satellites: [satellite("study", { connected: true, machine })] };
    await shown.context.load();
    return shown.node("setup-waiting").textContent;
  };
  assert.equal((await tried("pc")).endsWith("Press Ctrl+Alt+N and speak. Nova's icon is in the system tray, behind the arrow by the clock."), true);
  assert.equal((await tried("mac")).endsWith("Press Control+Option+N and speak. Nova's icon is in the menu bar."), true);
  assert.equal((await tried("linux")).endsWith("Connected. Its settings are under Satellites."), true);
});

test("one which had connected before the page was opened is never listed", async () => {
  const shown = await setUp({ satellites: [satellite("pc", { spoken: "the PC", connected: true, machine: "pc" })] });
  assert.equal(shown.node("setup-waiting").textContent, "A satellite is listed here from when it's added until it connects.");
});

test("through the proxy the section is one sentence, with no step, no line and no address", async () => {
  // Even were the brain to say something there, which it doesn't.
  const shown = await setUp({ answers: { "/api/login-state": { route: "npm", logged_in: true, password_set: true, page: "one" } } });
  assert.equal(shown.node("setup-npm").hidden, false);
  assert.equal(shown.node("setup-body").hidden, true);
  assert.equal(shown.node("setup-kind").children.length, 0);
  assert.equal(shown.node("setup-lines").children.length, 0);
  assert.equal(shown.holds("brain.example.ts.net"), false);
  assert.equal(shown.holds("github.com"), false);
  // At the Tailscale address the sentence is not shown.
  const direct = await setUp();
  assert.equal(`${direct.node("setup-npm").hidden}|${direct.node("setup-body").hidden}`, "true|false");
});

test("through a proxy which may do everything the section has its steps, as at the Tailscale address", async () => {
  const shown = await setUp({ answers: { "/api/login-state": { route: "npm", logged_in: true, password_set: true, everything: true, page: "one" } } });
  assert.equal(`${shown.node("setup-npm").hidden}|${shown.node("setup-body").hidden}`, "true|false");
  assert.notEqual(shown.node("setup-lines").children.length, 0);
  assert.notEqual(shown.node("line-setup").textContent, "Only at the page's Tailscale address");
});

test("a brain which says nothing for the section still has its steps, with what it can't know said in words", async () => {
  const shown = await setUp({ told: null, kind: "Raspberry Pi" });
  assert.equal(boxes(shown.node("setup-lines")), "bash setup.sh");
  assert.equal(shown.node("setup-address").querySelectorAll(".command").length, 0);
});

test("what a satellite is called is drawn as text, never as markup", async () => {
  const shown = await setUp({ satellites: [satellite("garage", { spoken: "<b>garage</b>" })] });
  assert.equal(shown.node("setup-waiting").querySelectorAll("b").length, 0);
  assert.equal(shown.node("setup-note").querySelectorAll("b").length, 0);
  assert.equal(shown.node("setup-waiting").textContent.includes("<b>garage</b>"), true);
});

test("the section's own words are in the page: its head, its four steps, and the sentence for the proxy", () => {
  const section = HTML.slice(HTML.indexOf('<section id="section-setup"'), HTML.indexOf('<section id="section-approvals"'));
  for (const words of [">Set-up</h2>", "Satellites are set up only at the page's Tailscale address.", "The kind of machine",
                       "1. Before you start", "2. Get Nova and run its set-up", "3. Answer its questions", "4. See it connect",
                       "2. Get Nova's app", "3. Add the phone", "Open it and press Add this phone.",
                       "The installer tries the address, the name and the password before it finishes, and says which is wrong.",
                       'placeholder="Its machine\'s name, e.g. bedroom"', ">Add a satellite</button>", ">Open Satellites</button>",
                       "Paste it in when the set-up asks for its password: nothing shows as it's typed.", ">Done</button>",
                       "Not connecting? Its set-up's last lines say why, and Recent problems, under Status, shows what the brain saw.",
                       "To set a machine up again, run its set-up again from the same folder: its settings and its password are kept."]) {
    assert.equal(section.includes(words), true, words);
  }
  // Nothing of any install is written into the page itself, which is served before a login through the proxy.
  assert.equal(/github\.com|ts\.net|10400/.test(section), false);
});

test("a line to run keeps each word whole, and one wider than its box breaks inside itself and never scrolls", async () => {
  // On a phone the clone line's address is wider than its box. Scrolled sideways, half of it is out of
  // sight; broken at any letter, as the whole line would be without its words kept whole, "--branch" reads
  // as "-" and "-branch".
  const shown = await setUp({ kind: "Raspberry Pi" });
  const code = shown.node("setup-lines").querySelectorAll(".command")[0].querySelector("code");
  assert.equal(code.querySelectorAll("span").map((word) => word.textContent).join("|"),
               "git|clone|--branch|v1.0.1|https://github.com/example/nova.git");
  const rule = (selector) => STYLE.match(new RegExp(`\\n${selector.replace(/\./g, "\\.")} \\{([^}]*)\\}`))[1];
  assert.match(rule(".set-up .command code span"), /display: inline-block;/);
  assert.match(rule(".set-up .command code span"), /max-width: 100%;/);
  assert.match(rule(".set-up .command code span"), /overflow-wrap: anywhere;/);
  assert.doesNotMatch(rule(".set-up .command code"), /overflow-x/);
  // Copy is as tall and wide as a thumb needs, as every control of the page is.
  assert.match(rule(".set-up .command .button"), /min-height: 44px;/);
  assert.match(rule("#playlists .button,\n#satellite-choice .button,\n#setup-kind .button"), /min-height: 44px;/);
});

test("the three answers are rows at every width, and the brain's address breaks only after a dot, never inside a name", async () => {
  // Side by side on a wide screen, as three tiles a third of the section wide, the address had a box of
  // 130 px beside Copy and broke into "brain.exampl", "e.ts.net:104" and "00": the one thing here which is
  // read and typed exactly was the hardest to read. As rows it has the row's 618 px of letters.
  const own = STYLE.slice(STYLE.indexOf("/* The Set-up section:"), STYLE.indexOf(".wrapped-link {"));
  assert.equal(own.length > 500, true);
  assert.doesNotMatch(own, /@media/);
  assert.doesNotMatch(own, /grid-template-columns/);
  assert.doesNotMatch(own, /:has\(/);
  // Where even a row is too narrow for it - a long tailnet name on a phone - it goes on to the next line
  // after a dot, or before its port: each name in it is kept whole.
  const shown = await setUp({ told: { ...RELEASED, brain_address: "brain.long-tailnet-name.ts.net:10400" } });
  const code = shown.node("setup-address").querySelector("code");
  assert.equal(code.querySelectorAll("span").map((piece) => piece.textContent).join("|"), "brain.|long-tailnet-name.|ts.|net|:10400");
  // What is copied is the address whole.
  assert.equal(code.textContent, "brain.long-tailnet-name.ts.net:10400");
  // Every colour in the section's rules is one of the page's own, by name.
  assert.equal(/#[0-9a-fA-F]{3,8}\b|rgba?\(/.test(own), false);
});

test("the box to add a satellite by is the width of its row, its button as tall as a thumb needs", () => {
  const rule = (selector) => STYLE.match(new RegExp(`\\n${selector.replace(/\./g, "\\.")} \\{([^}]*)\\}`))[1];
  assert.match(rule(".set-up.answers .ask,\n.set-up.answers .password"), /flex: 1 1 100%;/);
  assert.match(rule(".set-up.answers .ask .button"), /min-height: 44px;/);
});

test("on a new brain the list's first row leads to the section, until a satellite has been heard from", async () => {
  const shown = await setUp();
  const rows = () => shown.node("attention").children.map((one) => one.textContent).join("|");
  assert.equal(rows(), "No satellite yet: set one up");
  await shown.click(shown.node("attention").children[0]);
  assert.equal(shown.body.dataset.open, "setup");
  // One added which hasn't connected is not yet one to speak to.
  // It is the default, and the one row says it: not a second, "Garage isn't connected", under it.
  shown.given["/api/state"] = { ...STATE, set_up: RELEASED, satellites: [satellite("garage", { default: true })] };
  await shown.context.load();
  assert.equal(rows(), "No satellite has connected yet: set one up");
  shown.given["/api/state"] = { ...STATE, set_up: RELEASED, satellites: [satellite("garage", { connected: true, machine: "pi" })] };
  await shown.context.load();
  assert.equal(rows(), "");
  // Never through the proxy, where none can be added.
  const proxied = await setUp({ answers: { "/api/login-state": { route: "npm", logged_in: true, password_set: true, page: "one" } } });
  assert.equal(proxied.node("attention").children.length, 0);
  assert.equal(proxied.node("line-setup").textContent, "Only at the page's Tailscale address");
});

test("a password made under Satellites leads to the steps, which open with the password still on show behind", async () => {
  // With an answer of its own, so this stands whatever else of the section is kept.
  const shown = await setUp({ wired: true, answers: { "/api/satellites/add": {
    success: true, message: "Added study. Its password is shown only this once.", password: "made-up-made-up-456" } } });
  shown.input(shown.node("satellite-name"), "study");
  await shown.submit(shown.node("add-satellite"));
  const steps = shown.node("password-steps");
  assert.equal(steps.hidden, false);
  await shown.click(steps);
  assert.equal(shown.body.dataset.open, "setup");
  assert.equal(shown.node("password-text").textContent, "made-up-made-up-456");
  assert.equal(shown.node("password-panel").hidden, false);
  // A new password is for a machine already set up, which has no steps to be shown.
  shown.context.showPassword("the PC", "made-up", false, "pc");
  assert.equal(steps.hidden, true);
  assert.equal(HTML.includes('<button type="button" class="button quiet" id="password-steps" hidden>Show the steps</button>'), true);
});
