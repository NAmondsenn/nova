// Routines on the settings page: each of the user's own routines with Run and its editor, which saves, removes
// and says which satellite it runs on, through /api/routines - see voice_assistant/web/settings.js and
// settings_standin.mjs for the stand-in page.

import assert from "node:assert/strict";
import { test } from "node:test";

import { STATE, page } from "./settings_standin.mjs";

// A Pi and a PC, as /api/state gives them.
const PI = { name: "bedroom-pi", spoken: "the Pi", connected: true, default: true, travels: false, machine: "pi", called: [] };
const PC = { name: "pc", spoken: "the PC", connected: true, default: false, travels: false, machine: "pc", called: [] };

// A routine as /api/state gives one.
const MORNING = { id: "r1", name: "Good morning", phrases: ["good morning", "morning"], at: "07:00", repeat: "weekdays",
                  steps: ["what's the weather", "what's on today"], satellite: "pc" };

// The page set up as at its load, with the routines and satellites given.
async function withRoutines(routines, satellites = [PI, PC]) {
  const shown = page({ wired: true, answers: { "/api/state": { ...STATE, routines, satellites, satellite: "bedroom-pi" } } });
  await shown.wire();
  await shown.context.load();
  return shown;
}

const rowOf = (shown, name) => shown.node("own-routines").children
  .find((one) => one.querySelector(".routine-name") && one.querySelector(".routine-name").textContent === name);
const button = (row, label) => row.querySelectorAll("button").find((one) => one.getAttribute("aria-label") === label);
const editorOpen = (shown) => !shown.node("routine-editor").hidden;

test("a routine's row says how it starts, and Run sends it and can be pressed again once Nova has answered", async () => {
  const shown = await withRoutines([MORNING, { ...MORNING, id: "r2", name: "Lights out", phrases: [], at: "", steps: [] }]);
  const morning = rowOf(shown, "Good morning");
  assert.equal(morning.querySelector(".detail").textContent, "Say “good morning” or “morning”, or weekdays at 07:00");
  assert.equal(rowOf(shown, "Lights out").querySelector(".detail").textContent, "Run from here");
  const run = button(morning, "Run Good morning");
  const before = shown.asked.length;
  const pressed = shown.click(run);
  assert.equal(run.disabled, true);
  await pressed;
  assert.equal(shown.since(before), "POST /api/routines/run|GET /api/login-state|GET /api/state");
  assert.equal(shown.sentTo("/api/routines/run").map((one) => one.id).join(","), "r1");
  assert.equal(run.disabled, false);
});

test("New routine opens an empty editor at the default satellite, and Save sends what was typed, then closes it", async () => {
  const shown = await withRoutines([]);
  await shown.click(shown.node("new-routine"));
  assert.equal(editorOpen(shown), true);
  assert.equal(shown.node("new-routine").hidden, true);
  assert.equal(shown.node("editor-title").textContent, "New routine");
  assert.equal(shown.node("delete-routine").hidden, true);
  assert.equal(shown.focused().id, "routine-name");
  // "Runs on" offers each satellite by the name it's said by, the default first.
  assert.equal(shown.node("routine-satellite-field").hidden, false);
  assert.equal(shown.node("routine-satellite").children.map((one) => one.textContent).join("|"),
               "The default (the Pi)|The Pi|The PC");
  assert.equal(shown.node("routine-satellite").value, "");
  shown.node("routine-name").value = "Bedtime";
  shown.node("routine-phrases").value = "bedtime, night night";
  shown.node("routine-steps").value = "turn off the lights\nset an alarm for 7";
  await shown.submit(shown.node("routine-editor"));
  const [sent] = shown.sentTo("/api/routines");
  assert.equal(JSON.stringify(sent.routine), JSON.stringify({ name: "Bedtime", phrases: "bedtime, night night", at: "",
                                                             repeat: "daily", steps: "turn off the lights\nset an alarm for 7",
                                                             satellite: "" }));
  assert.equal(editorOpen(shown), false);
  assert.equal(shown.node("new-routine").hidden, false);
});

test("a routine's editor holds what it has, and Save sends it with its id and the satellite chosen to run on", async () => {
  const shown = await withRoutines([MORNING]);
  await shown.click(button(rowOf(shown, "Good morning"), "Change Good morning"));
  assert.equal(shown.node("editor-title").textContent, "Change Good morning");
  assert.equal(shown.node("routine-phrases").value, "good morning, morning");
  assert.equal(shown.node("routine-at").value, "07:00");
  assert.equal(shown.node("routine-repeat").value, "weekdays");
  assert.equal(shown.node("routine-steps").value, "what's the weather\nwhat's on today");
  assert.equal(shown.node("routine-satellite").value, "pc");
  assert.equal(shown.node("delete-routine").hidden, false);
  shown.node("routine-satellite").value = "bedroom-pi";
  await shown.submit(shown.node("routine-editor"));
  const { routine } = shown.sentTo("/api/routines")[0];
  assert.equal(`${routine.id} ${routine.name} ${routine.satellite}`, "r1 Good morning bedroom-pi");
  assert.equal(editorOpen(shown), false);
});

test("with one satellite there's no Runs on to choose from, and a routine is saved with the satellite it had", async () => {
  const shown = await withRoutines([MORNING], [PC]);
  shown.context.openEditor(MORNING);
  assert.equal(shown.node("routine-satellite-field").hidden, true);
  await shown.submit(shown.node("routine-editor"));
  assert.equal(shown.sentTo("/api/routines")[0].routine.satellite, "pc");
});

test("a save Nova refuses says why and leaves the editor open with what was typed", async () => {
  const shown = await withRoutines([]);
  shown.given["/api/routines"] = { success: false, message: "A routine needs a name." };
  shown.context.openEditor(null);
  shown.node("routine-steps").value = "what's on today";
  await shown.submit(shown.node("routine-editor"));
  assert.equal(shown.node("toast").textContent, "A routine needs a name.");
  assert.equal(editorOpen(shown), true);
  assert.equal(shown.node("routine-steps").value, "what's on today");
});

test("Remove in the editor asks first and sends nothing if not, and if so removes the routine and closes the editor", async () => {
  const shown = await withRoutines([MORNING]);
  shown.context.openEditor(MORNING);
  shown.confirming = false;
  await shown.click(shown.node("delete-routine"));
  assert.equal(shown.questions.length, 1);
  assert.equal(shown.sentTo("/api/routines/remove").length, 0);
  assert.equal(editorOpen(shown), true);
  shown.confirming = true;
  await shown.click(shown.node("delete-routine"));
  assert.equal(shown.sentTo("/api/routines/remove").map((one) => one.id).join(","), "r1");
  assert.equal(editorOpen(shown), false);
  // Cancel closes an editor with nothing sent.
  shown.context.openEditor(MORNING);
  const before = shown.asked.length;
  await shown.click(shown.node("cancel-routine"));
  assert.equal(editorOpen(shown), false);
  assert.equal(shown.since(before), "");
});
