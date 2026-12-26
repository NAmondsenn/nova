// The settings page's Helper section: how the helper stands and what it has spent today, its key's tile, and the
// way to the Jobs page - see voice_assistant/web/settings.js, settings.html and settings_standin.mjs.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { HTML, STATE, page } from "./settings_standin.mjs";

const KEYS = [{ name: "ANTHROPIC_API_KEY", label: "Claude", set: true }, { name: "HELPER_KEY", label: "Your helper's key", set: false }];

async function withHelper(said, keys = KEYS) {
  const shown = page({ answers: { "/api/state": { ...STATE, keys }, "/api/jobs?spent=1": said } });
  await shown.context.load();
  await shown.context.loadHelper();
  return shown;
}

const reaching = (more = {}) => ({ set_up: true, reachable: true, jobs: [], spent_today: 0.45, spent_month: 2, ...more });

test("the Helper section says Working with what it has spent today", async () => {
  const shown = await withHelper(reaching());
  assert.equal(shown.node("helper-status").textContent, "Working · spent 45p today");
  assert.equal(shown.node("helper-status").classes.has("warn"), false);
});

test("what was spent is said in pence, under 1p, or pounds", async () => {
  for (const [spent, words] of [[0, "0p"], [0.004, "under 1p"], [1.5, "£1.50"]]) {
    const shown = await withHelper(reaching({ spent_today: spent }));
    assert.equal(shown.node("helper-status").textContent, `Working · spent ${words} today`);
  }
});

test("a helper which is set up but not answering says Can't reach it, as a warning, with no sum", async () => {
  const shown = await withHelper(reaching({ reachable: false, spent_today: 0 }));
  assert.equal(shown.node("helper-status").textContent, "Can't reach it");
  assert.equal(shown.node("helper-status").classes.has("warn"), true);
});

test("a helper with no address or key says Not set up", async () => {
  const shown = await withHelper({ set_up: false, reachable: false, jobs: [], spent_today: null, spent_month: null });
  assert.equal(shown.node("helper-status").textContent, "Not set up");
});

test("the helper's key has its tile in the Helper section, and not under Keys", async () => {
  const shown = await withHelper(reaching());
  const tiles = (id) => shown.node(id).children.map((one) => one.querySelector("label").textContent);
  assert.deepEqual(tiles("helper-key"), ["Your helper's key"]);
  assert.deepEqual(tiles("keys"), ["Claude"]);
  const tile = shown.node("helper-key").children[0];
  assert.equal(tile.querySelector(".state").textContent, "Not set");
  await shown.click(tile.querySelectorAll("button")[0]);
  shown.input(tile.querySelector("input"), "made-up-helper-key");
  await shown.submit(tile);
  assert.equal(shown.sentTo("/api/keys").map((one) => `${one.name}=${one.value}`).join("|"), "HELPER_KEY=made-up-helper-key");
  assert.equal(shown.holds("made-up-helper-key"), false);
});

test("the Helper list row follows how the helper stands, and the row is not there before it has answered", async () => {
  const shown = page({ answers: { "/api/state": { ...STATE, keys: KEYS }, "/api/jobs?spent=1": reaching() } });
  await shown.context.load();
  assert.equal(shown.get("currentView().helper"), null);
  await shown.context.loadHelper();
  assert.equal(shown.get("currentView().helper.stands"), "working");
});

test("jobs which need him are counted, over the way to the Jobs page and in the list, and no others are", async () => {
  const job = (status, kind) => ({ id: "x", status, change: true, needs: kind ? { kind, n: 1 } : null });
  const others = [job("running"), job("waiting", "limit"), job("waiting"), job("done"), { id: "y", status: "running" }];
  for (const [jobs, words] of [[others, ""], [[...others, job("waiting", "card")], " · 1 job needs you"],
    [[job("waiting", "question"), ...others, job("waiting", "card")], " · 2 jobs need you"]]) {
    const shown = await withHelper(reaching({ jobs }));
    assert.equal(shown.node("helper-status").textContent, `Working${words} · spent 45p today`);
    assert.equal(shown.get("currentView().helper.needs"), jobs.length - others.length || 0);
  }
  // One which can't be reached has nothing to say of its jobs.
  const gone = await withHelper(reaching({ reachable: false, jobs: [job("waiting", "card")] }));
  assert.equal(gone.node("helper-status").textContent, "Can't reach it");
});

test("the section has a button to the Jobs page, between its heading and its settings", () => {
  const section = HTML.slice(HTML.indexOf('id="section-helper"'), HTML.indexOf('id="section-conversation"'));
  assert.ok(section.includes('<a class="button quiet" href="/jobs">Open the jobs</a>'));
  assert.ok(section.indexOf('href="/jobs"') < section.indexOf('data-settings="helper"'));
  assert.ok(HTML.indexOf('id="section-claude"') < HTML.indexOf('id="section-helper"'));
});

test("what was spent is the helper's own figure, asked for with it, and no figure leaves the words at Working", async () => {
  const shown = await withHelper(reaching({ spent_today: null, spent_month: null }));
  assert.equal(shown.node("helper-status").textContent, "Working");
  assert.ok(shown.asked.includes("GET /api/jobs?spent=1"));
});

test("nearly a pound is said as a pound, by the one function both pages load", async () => {
  for (const [spent, words] of [[0.995, "£1.00"], [0.999, "£1.00"], [0.994, "99p"]]) {
    const shown = await withHelper(reaching({ spent_today: spent }));
    assert.equal(shown.node("helper-status").textContent, `Working · spent ${words} today`);
  }
  const script = readFileSync(new URL("../../voice_assistant/web/settings.js", import.meta.url), "utf8");
  assert.equal(/function poundsSaid|function money/.test(script), false);
  assert.ok(HTML.indexOf('<script src="pounds.js"') > 0 && HTML.indexOf('<script src="pounds.js"') < HTML.indexOf('<script src="settings.js"'));
});

test("the helper key's button is spoken as the key it is, not with its name said twice", async () => {
  const shown = await withHelper(reaching());
  const opener = shown.node("helper-key").children[0].querySelectorAll("button")[0];
  assert.equal(opener.getAttribute("aria-label"), "Add your helper's key");
  await shown.click(opener);
  assert.equal(opener.getAttribute("aria-label"), "Cancel changing your helper's key");
});

test("fewer pounds to the dollar needs his OK only with a helper set up, as it makes its limits more dollars", async () => {
  const input = (value, saved) => ({ name: "usage.pounds_per_dollar", value, dataset: { saved } });
  const withOne = (await withHelper(reaching())).context.needsOk;
  assert.equal(withOne(input("0.5", "0.79")), true);
  assert.equal(withOne(input("0.9", "0.79")), false);
  const without = (await withHelper(reaching({ set_up: false }))).context.needsOk;
  assert.equal(without(input("0.5", "0.79")), false);
});
