// Clock displays on the settings page: each clock's row and its settings, sent as they're changed, and a clock
// added, whose password is shown once and taken off the page as its panel closes - see
// voice_assistant/web/settings.js and settings_standin.mjs for the stand-in page.

import assert from "node:assert/strict";
import { test } from "node:test";

import { STATE, made, page } from "./settings_standin.mjs";

const PI = { name: "bedroom-pi", spoken: "the Pi", connected: true, default: true, travels: false, machine: "pi", called: [] };
const PC = { name: "pc", spoken: "the PC", connected: true, default: false, travels: false, machine: "pc", called: [] };

// A clock as /api/state gives one.
const DESK = { id: "d1", name: "Desk", satellite: null, brightness: 50, home_after: 60 };

// The page set up as at its load, with the clocks given and served on `port`, and the add form's fields in
// it as the HTML has them, and the password's panel hidden.
async function withClocks(list, port = 8767) {
  const shown = page({ wired: true,
                       answers: { "/api/state": { ...STATE, satellites: [PI, PC], satellite: "bedroom-pi",
                                                  displays: { port, list } } } });
  shown.node("display-key-panel").hidden = true;
  shown.node("add-display").append(made("input", { id: "add-display-name", type: "text" }),
                                   made("select", { id: "add-display-satellite" }));
  await shown.wire();
  await shown.context.load();
  return shown;
}

// A clock's row, by its name, and its controls.
function rowOf(shown, name) {
  const row = shown.node("displays").children.find((one) => one.querySelector(".what").textContent === name);
  const input = (type) => row.querySelectorAll("input").find((one) => one.type === type);
  return { row, hears: row.querySelector("select"), slider: input("range"), home: input("number"),
           output: row.querySelector("output") };
}

const changes = (shown) => shown.sentTo("/api/displays/change").map((one) => `${one.id} ${JSON.stringify(one.changes)}`)
  .join("|");

test("a clock's row has its name, what it hears through, its brightness and when it goes back to Home", async () => {
  const shown = await withClocks([DESK]);
  const desk = rowOf(shown, "Desk");
  assert.equal(desk.row.querySelectorAll("label").map((one) => one.textContent).join("|"),
               "Hears through|Brightness|Back to Home after, in seconds");
  assert.equal(desk.hears.value, "");
  assert.equal(desk.output.textContent, "50%");
  assert.equal(desk.home.value, "60");
  // None added says so.
  shown.given["/api/state"] = { ...STATE, displays: { port: 8767, list: [] } };
  await shown.context.load();
  assert.equal(shown.node("displays").textContent, "No clocks have been added.");
});

test("what a clock hears through and when it goes back to Home are each sent as they're changed", async () => {
  const shown = await withClocks([DESK]);
  const desk = rowOf(shown, "Desk");
  await shown.change(desk.hears, "pc");
  await shown.change(desk.hears, "");
  await shown.change(desk.home, "120");
  assert.equal(changes(shown), 'd1 {"satellite":"pc"}|d1 {"satellite":null}|d1 {"home_after":120}');
  // Enter in the box ends the typing, as leaving it does.
  desk.home.focus();
  shown.press(desk.home, "Enter");
  assert.equal(shown.focused() === null, true);
});

test("a clock's brightness is sent as it's dragged, steadily, the newest last", async () => {
  const shown = await withClocks([DESK]);
  const desk = rowOf(shown, "Desk");
  shown.input(desk.slider, "60");
  shown.input(desk.slider, "75");
  assert.equal(desk.output.textContent, "75%");
  assert.equal(changes(shown), 'd1 {"brightness":60}');
  await shown.advance(180);
  assert.equal(changes(shown), 'd1 {"brightness":60}|d1 {"brightness":75}');
});

test("a clock added sends its name and satellite, empties the form, and shows its password once with the address it opens", async () => {
  const shown = await withClocks([]);
  shown.given["/api/displays/add"] = { success: true, message: "The Hall clock is added.", key: "made-up-key",
                                       path: "/display#key=made-up-key", display: { id: "d2", name: "Hall" } };
  shown.node("add-display-name").value = " Hall ";
  shown.node("add-display-satellite").value = "pc";
  await shown.submit(shown.node("add-display"));
  assert.equal(JSON.stringify(shown.sentTo("/api/displays/add")[0].display), '{"name":"Hall","satellite":"pc"}');
  assert.equal(shown.node("add-display-name").value, "");
  assert.equal(shown.node("display-key-panel").hidden, false);
  assert.equal(shown.node("display-key-about").textContent, "The Hall clock's password, shown only this once:");
  assert.equal(shown.node("display-key-text").textContent, "made-up-key");
  assert.equal(shown.node("display-key-how").textContent, "Open http://<the brain's address>:8767/display#key=made-up-key "
    + "in the clock's kiosk app, with the brain's address on your Wi-Fi.");
  assert.equal(shown.focused().id, "display-key-copy");
});

test("closing a clock's password panel takes the password and its address off the page", async () => {
  const shown = await withClocks([]);
  shown.given["/api/displays/add"] = { success: true, message: "The Hall clock is added.", key: "made-up-key",
                                       path: "/display#key=made-up-key", display: { id: "d2", name: "Hall" } };
  shown.node("add-display-name").value = "Hall";
  await shown.submit(shown.node("add-display"));
  assert.equal(shown.holds("made-up-key"), true);
  await shown.click(shown.node("display-key-close"));
  assert.equal(shown.node("display-key-panel").hidden, true);
  assert.equal(shown.holds("made-up-key"), false);
});

test("a clock Nova wouldn't add keeps its name in the box and shows no password", async () => {
  const shown = await withClocks([]);
  shown.given["/api/displays/add"] = { success: false, message: "There's a clock called Hall already." };
  shown.node("add-display-name").value = "Hall";
  await shown.submit(shown.node("add-display"));
  assert.equal(shown.node("toast").textContent, "There's a clock called Hall already.");
  assert.equal(shown.node("add-display-name").value, "Hall");
  assert.equal(shown.node("display-key-panel").hidden, true);
});

test("Remove under a clock asks first, and sends its id only if so", async () => {
  const shown = await withClocks([DESK]);
  const remove = rowOf(shown, "Desk").row.querySelectorAll("button").find((one) => one.textContent === "Remove");
  shown.confirming = false;
  await shown.click(remove);
  assert.equal(shown.sentTo("/api/displays/remove").length, 0);
  shown.confirming = true;
  await shown.click(remove);
  assert.equal(shown.sentTo("/api/displays/remove").map((one) => one.id).join(","), "d1");
  assert.equal(shown.questions.length, 2);
});
