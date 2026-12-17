// Undo and Restart on the settings page: a timer, an alarm or a fact removed is answered with a toast of its
// own and Undo, for ten seconds; and Nova is restarted only once its question is answered yes - see
// voice_assistant/web/settings.js and settings_standin.mjs for the stand-in page. A followed team's Undo is
// in settings_rows.test.mjs.

import assert from "node:assert/strict";
import { test } from "node:test";

import { STATE, page } from "./settings_standin.mjs";

// The page with a timer, an alarm and a fact, each removal answered with an Undo carrying a made-up token.
async function withThings(answers = {}) {
  const shown = page({ answers: {
    "/api/remove": ({ body }) => ({ success: true, message: `Removed the ${body.kind}.`, undo: `token-${body.id}` }),
    "/api/forget": ({ body }) => ({ success: true, message: `Forgotten: ${body.fact}.`, undo: "token-fact" }),
    ...answers,
  } });
  const due = Math.round(shown.clock.now / 1000) + 600;
  shown.given["/api/state"] = { ...STATE, memories: ["likes tea"],
                                clock: { timers: [{ id: "t1", name: "pasta timer", due_at: due }],
                                         alarms: [{ id: "a1", name: "7:00 alarm", due_at: due + 3600 }] } };
  await shown.context.load();
  return shown;
}

// The button in a list with the label given.
const labelled = (shown, list, label) => shown.node(list).querySelectorAll("button")
  .find((one) => one.getAttribute("aria-label") === label);
const undos = (shown) => shown.node("undos").children;
const undoOf = (toast) => toast.querySelector("button");

test("a timer cancelled is said in a toast of its own with Undo, which sends its token back and goes once it's worked", async () => {
  const shown = await withThings({ "/api/undo": { success: true, message: "The pasta timer is back." } });
  await shown.click(labelled(shown, "clock", "Cancel the pasta timer"));
  assert.equal(JSON.stringify(shown.sentTo("/api/remove")[0]), '{"path":"/api/remove","kind":"timer","id":"t1"}');
  assert.equal(undos(shown).length, 1);
  assert.equal(undos(shown)[0].textContent, "Removed the timer.Undo");
  assert.equal(undos(shown)[0].classes.has("show"), true);
  assert.equal(shown.node("toast").textContent, "");
  const before = shown.asked.length;
  await shown.click(undoOf(undos(shown)[0]));
  assert.equal(shown.since(before), "POST /api/undo|GET /api/login-state|GET /api/state");
  assert.equal(shown.sentTo("/api/undo")[0].token, "token-t1");
  assert.equal(undos(shown).length, 0);
  assert.equal(shown.node("toast").textContent, "The pasta timer is back.");
});

test("an alarm removed and a fact forgotten each have an Undo of their own, the second not taking the first's away", async () => {
  const shown = await withThings();
  await shown.click(labelled(shown, "clock", "Remove the 7:00 alarm"));
  await shown.click(labelled(shown, "memories", "Forget “likes tea”"));
  assert.equal(shown.sentTo("/api/remove").map((one) => `${one.kind} ${one.id}`).join("|"), "alarm a1");
  assert.equal(shown.sentTo("/api/forget").map((one) => one.fact).join("|"), "likes tea");
  assert.equal(undos(shown).map((one) => one.textContent).join("|"), "Removed the alarm.Undo|Forgotten: likes tea.Undo");
  // The first's Undo still sends its own token.
  await shown.click(undoOf(undos(shown)[0]));
  assert.equal(shown.sentTo("/api/undo").map((one) => one.token).join("|"), "token-a1");
  assert.equal(undos(shown).map((one) => one.textContent).join("|"), "Forgotten: likes tea.Undo");
});

test("Undo is offered for ten seconds, then goes", async () => {
  const shown = await withThings();
  await shown.click(labelled(shown, "clock", "Cancel the pasta timer"));
  await shown.advance(9999);
  assert.equal(undos(shown).length, 1);
  await shown.advance(1);
  assert.equal(undos(shown).length, 0);
});

test("an Undo Nova refuses says why, and stays to be tried again until it works", async () => {
  const shown = await withThings({ "/api/undo": { success: false, message: "There's an alarm at 7:00 already." } });
  await shown.click(labelled(shown, "clock", "Remove the 7:00 alarm"));
  const undo = undoOf(undos(shown)[0]);
  await shown.click(undo);
  assert.equal(shown.node("toast").textContent, "There's an alarm at 7:00 already.");
  assert.equal(shown.node("toast").classes.has("bad"), true);
  assert.equal(undos(shown).length, 1);
  assert.equal(undo.disabled, false);
  shown.given["/api/undo"] = { success: true, message: "The 7:00 alarm is back." };
  await shown.click(undo);
  assert.equal(shown.sentTo("/api/undo").length, 2);
  assert.equal(undos(shown).length, 0);
});

test("a removal with no Undo in Nova's answer is said in the one toast, as any change is", async () => {
  const shown = await withThings({ "/api/forget": { success: false, message: "That isn't remembered." } });
  await shown.click(labelled(shown, "memories", "Forget “likes tea”"));
  assert.equal(undos(shown).length, 0);
  assert.equal(shown.node("toast").textContent, "That isn't remembered.");
});

test("Restart Nova, in Status and in the save bar, asks first and sends the restart only if so", async () => {
  const shown = page({ wired: true });
  await shown.wire();
  shown.confirming = false;
  await shown.click(shown.node("restart-button"));
  await shown.click(shown.node("restart-now"));
  assert.equal(shown.questions.join("|"), "Restart Nova now? It takes about half a minute.|"
    + "Restart Nova now? It takes about half a minute.");
  assert.equal(shown.sentTo("/api/restart").length, 0);
  shown.confirming = true;
  shown.given["/api/restart"] = { success: true, message: "Restarting Nova." };
  await shown.click(shown.node("restart-button"));
  await shown.click(shown.node("restart-now"));
  assert.equal(shown.sentTo("/api/restart").length, 2);
  assert.equal(shown.node("toast").textContent, "Restarting Nova.");
});
