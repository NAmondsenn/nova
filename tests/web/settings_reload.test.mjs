// A settings page left open across an update: a new version of the page's files reloads it at once when
// nothing is being edited, and is held back with a notice ("Nova has been updated") while something is -
// a setting changed, a password on show, an editor open - see reloadWhenReady and editingSomething in
// voice_assistant/web/settings.js, and settings_standin.mjs for the stand-in page.

import assert from "node:assert/strict";
import { test } from "node:test";

import { DIRECT, STATE, page, settle } from "./settings_standin.mjs";

// The least time between two reloads, counted first from the page's load: settings.js's RELOAD_GAP.
const RELOAD_GAP = 60000;

// What the page hides until it's wanted, as the HTML has it: what editingSomething() counts as open.
const PANELS = ["routine-editor", "renew-panel", "password-panel", "display-key-panel", "spotify-finish", "google-finish",
                "login"];

// The page as it was loaded, with the page's files at version "one", and what Nova says given. Claude's block
// for its settings is in it, as the HTML has it, for a setting to be drawn into.
async function loaded(state = {}) {
  const shown = page({ answers: { "/api/state": { ...STATE, ...state } } });
  for (const id of PANELS) shown.node(id).hidden = true;
  shown.node("claude-settings").setAttribute("data-settings", "claude");
  await shown.context.load();
  return shown;
}

// Nova updated, its page's files now at version "two", a minute or more after the page was loaded unless
// `soon`; then a look at Nova, as the page makes every few seconds.
async function updated(shown, { soon = false } = {}) {
  if (!soon) shown.clock.now += RELOAD_GAP;
  shown.given["/api/login-state"] = { ...DIRECT, page: "two" };
  shown.given["/api/state"] = { ...shown.given["/api/state"], page: "two" };
  await shown.context.load();
  await settle();
}

// The quick look at what Nova is doing, every second and a half, which tries a held-back reload again; and
// what it sets going without waiting for, let run.
async function look(shown) {
  await shown.context.live();
  await settle();
}

// The notice that Nova has been updated, if it's shown, in words.
const notice = (shown) => shown.node("undos").children.map((one) => one.textContent).join("|");
const NOTICE = "Nova has been updated - reload when you're ready" + "Reload";

test("a new version of the page reloads it at once when nothing is being edited", async () => {
  const shown = await loaded();
  await look(shown);
  assert.equal(shown.reloads.length, 0);
  await updated(shown);
  assert.equal(shown.reloads.length, 1);
});

test("within a minute of the page's load an update waits, with its notice, and reloads at the first look after", async () => {
  // So a brain in a crash loop, or its version flipping mid-update, can't reload the page over and over.
  const shown = await loaded();
  shown.clock.now += 10000;
  await updated(shown, { soon: true });
  assert.equal(shown.reloads.length, 0);
  assert.equal(notice(shown), NOTICE);
  shown.clock.now += RELOAD_GAP;
  await look(shown);
  assert.equal(shown.reloads.length, 1);
});

test("a setting changed holds the reload back, with one notice whose Reload reloads, until it's put back", async () => {
  const shown = await loaded({ settings: [{ key: "web_search.enabled", label: "Search the web when asked to",
                                            used: "Used straight away", kind: "yes/no", value: true }] });
  const box = shown.node("setting-web_search.enabled");
  assert.equal(box.type, "checkbox");
  box.checked = false;
  await updated(shown);
  await look(shown);
  await look(shown);
  assert.equal(shown.reloads.length, 0);
  assert.equal(notice(shown), NOTICE);
  // Reloaded when he says.
  await shown.click(shown.node("undos").children[0].querySelector("button"));
  assert.equal(shown.reloads.length, 1);
  // Or once there's nothing to lose.
  box.checked = true;
  shown.clock.now += RELOAD_GAP;
  await look(shown);
  assert.equal(shown.reloads.length, 2);
});

test("a satellite's or a clock's password on show holds the reload back until its panel is closed", async () => {
  const shown = await loaded();
  shown.context.showPassword("pc", "made-up-password", true);
  await updated(shown);
  await look(shown);
  assert.equal(shown.reloads.length, 0);
  shown.context.closePassword();
  shown.context.showDisplayKey("Desk", { key: "made-up-key", path: "/display#key=made-up-key" }, true);
  await look(shown);
  assert.equal(shown.reloads.length, 0);
  shown.context.closeDisplayKey();
  // And one made by adding a satellite under Set-up, which has a panel of its own.
  shown.context.showSetUpPassword("study", "made-up-password");
  await look(shown);
  assert.equal(shown.reloads.length, 0);
  shown.context.closeSetUpPassword();
  await look(shown);
  assert.equal(shown.reloads.length, 1);
});

test("a routine's editor open, or a key being put in, holds the reload back until it's closed", async () => {
  const shown = await loaded({ keys: [{ name: "tfl_app_key", label: "TfL", set: false }] });
  shown.context.openEditor(null);
  await updated(shown);
  await look(shown);
  assert.equal(shown.reloads.length, 0);
  shown.context.closeEditor();
  const tile = shown.node("keys").children[0];
  await shown.click(tile.querySelector("button"));
  // Half put in, with the focus gone elsewhere since.
  const field = tile.querySelector("input");
  shown.input(field, "made-up-half");
  field.blur();
  await look(shown);
  assert.equal(shown.reloads.length, 0);
  field.focus();
  shown.press(field, "Escape");
  await look(shown);
  assert.equal(shown.reloads.length, 1);
});

test("the notice goes, with no reload, if the page's files go back to the version it has", async () => {
  const shown = await loaded();
  shown.context.openEditor(null);
  await updated(shown);
  assert.equal(notice(shown), NOTICE);
  shown.given["/api/login-state"] = DIRECT;
  shown.given["/api/state"] = { ...shown.given["/api/state"], page: "one" };
  await shown.context.load();
  assert.equal(notice(shown), "");
  shown.context.closeEditor();
  await look(shown);
  assert.equal(shown.reloads.length, 0);
});
