// Devices' lights on the settings page: a row for each light Home Assistant has, its switch, how bright it
// is and its colour, each sent to /api/light as it's changed - see voice_assistant/web/settings.js (lightRow)
// and settings_standin.mjs for the stand-in page.

import assert from "node:assert/strict";
import { test } from "node:test";

import { page } from "./settings_standin.mjs";

// A light as /api/home gives one, off, in the Bedroom, which only switches.
const light = (id, name, more = {}) => ({ id, name, area: "Bedroom", on: false, reachable: true, dimmable: false,
                                          brightness: null, colour_modes: ["onoff"], hue: null, saturation: null,
                                          kelvin: null, min_kelvin: null, max_kelvin: null, aliases: [], ...more });
const HOME = (...lights) => ({ available: true, success: true, lights, routines: [] });

// The page with Home Assistant's lights drawn.
async function withLights(...lights) {
  const shown = page({ answers: { "/api/home": HOME(...lights) } });
  await shown.context.loadHome();
  return shown;
}

// A light's row, by the name it's labelled with, and its parts.
function rowOf(shown, name) {
  const row = shown.node("lights").children.find((one) => one.querySelector("label.what")
    && one.querySelector("label.what").textContent === name);
  return {
    row,
    toggle: row.querySelector("input[role=\"switch\"]"),
    state: row.querySelector(".state"),
    level: row.querySelector(".level"),
    slider: row.querySelector(".level").querySelector("input"),
    output: row.querySelector("output"),
    tones: row.querySelector(".tones"),
  };
}

// What was sent for the lights, each as its fields in words.
const lightsSent = (shown) => shown.sentTo("/api/light").map(({ path, ...body }) => JSON.stringify(body)).join("|");

test("each light has a row under its room, and one which only switches has a switch and nothing more", async () => {
  const shown = await withLights(light("light.lamp", "Lamp"), light("light.hall", "Hall light", { area: null }));
  const said = (one) => (one.classes.has("area") ? `[${one.textContent}]` : one.querySelector("label.what").textContent);
  assert.equal(shown.node("lights").children.map(said).join(" "), "[Bedroom] Lamp [No room] Hall light");
  const lamp = rowOf(shown, "Lamp");
  assert.equal(lamp.toggle.type, "checkbox");
  assert.equal(lamp.toggle.checked, false);
  assert.equal(lamp.toggle.hidden, false);
  assert.equal(lamp.state.hidden, true);
  assert.equal(lamp.level.hidden, true);
  assert.equal(lamp.tones.hidden, true);
  assert.equal(lamp.tones.childElementCount, 0);
});

test("a tap on a light's switch sends it on at once, and looks again once Home Assistant has caught up", async () => {
  const shown = await withLights(light("light.lamp", "Lamp"));
  const lamp = rowOf(shown, "Lamp");
  await shown.change(lamp.toggle, true);
  assert.equal(lightsSent(shown), '{"id":"light.lamp","on":true}');
  assert.equal(lamp.row.classes.has("on"), true);
  const before = shown.asked.length;
  await shown.advance(699);
  assert.equal(shown.since(before), "");
  await shown.advance(1);
  assert.equal(shown.since(before), "GET /api/home");
});

test("a switch Nova couldn't change is put back as Home Assistant has it, and says why", async () => {
  const shown = await withLights(light("light.lamp", "Lamp"));
  shown.given["/api/light"] = { success: false, message: "Home Assistant didn't answer." };
  const lamp = rowOf(shown, "Lamp");
  await shown.change(lamp.toggle, true);
  assert.equal(lamp.toggle.checked, false);
  assert.equal(shown.node("toast").textContent, "Home Assistant didn't answer.");
  assert.equal(shown.node("toast").classes.has("bad"), true);
});

// A fault found by these tests, left for the fix round: the switch is put back, but the row stays lit (its "on"
// class, which the stylesheet draws it by) until the next look at Home Assistant, 0.7 seconds on - or for good
// while Nova can't be reached, as that look fails too.
test("a switch Nova couldn't change leaves its row unlit at once, as the switch is", {
  todo: "the row keeps its on look until the next look at Home Assistant",
}, async () => {
  const shown = await withLights(light("light.lamp", "Lamp"));
  shown.down = true;
  const lamp = rowOf(shown, "Lamp");
  await shown.change(lamp.toggle, true);
  assert.equal(lamp.toggle.checked, false);
  assert.equal(lamp.row.classes.has("on"), false);
});

test("a light which dims shows how bright it is while it's on, and nothing of it while it's off", async () => {
  const shown = await withLights(light("light.lamp", "Lamp", { on: true, dimmable: true, brightness: 40,
                                                              colour_modes: ["brightness"] }));
  const lamp = rowOf(shown, "Lamp");
  assert.equal(lamp.level.hidden, false);
  assert.equal(lamp.output.textContent, "40%");
  assert.equal(lamp.slider.value, "40");
  assert.equal(lamp.slider.getAttribute("aria-label"), "How bright Lamp is");
  shown.given["/api/home"] = HOME(light("light.lamp", "Lamp", { on: false, dimmable: true, brightness: null,
                                                                 colour_modes: ["brightness"] }));
  await shown.context.loadHome();
  assert.equal(lamp.level.hidden, true);
});

test("a brightness dragged is sent as it goes, one at a time and in order, the newest last, then looked at again", async () => {
  const shown = await withLights(light("light.lamp", "Lamp", { on: true, dimmable: true, brightness: 40,
                                                              colour_modes: ["brightness"] }));
  const lamp = rowOf(shown, "Lamp");
  // Three steps of a finger, faster than Home Assistant is asked: the first goes, the third waits its turn,
  // and the second, overtaken, never goes.
  shown.input(lamp.slider, "50");
  shown.input(lamp.slider, "60");
  shown.input(lamp.slider, "70");
  assert.equal(lamp.output.textContent, "70%");
  assert.equal(lightsSent(shown), '{"id":"light.lamp","brightness":50}');
  // What Home Assistant says meanwhile doesn't move the slider back under the finger.
  shown.given["/api/home"] = HOME(light("light.lamp", "Lamp", { on: true, dimmable: true, brightness: 50,
                                                                 colour_modes: ["brightness"] }));
  await shown.context.loadHome();
  assert.equal(lamp.output.textContent, "70%");
  await shown.advance(250);
  assert.equal(lightsSent(shown), '{"id":"light.lamp","brightness":50}|{"id":"light.lamp","brightness":70}');
  // Let go of where the last was sent, nothing more goes; Home Assistant is asked again a moment on.
  await shown.change(lamp.slider);
  await shown.advance(250);
  assert.equal(shown.sentTo("/api/light").length, 2);
  const before = shown.asked.length;
  await shown.advance(900);
  assert.equal(shown.since(before), "GET /api/home");
});

test("a light with colour offers eight swatches and a hue, and one chosen sends its hue and saturation and tints the row", async () => {
  const shown = await withLights(light("light.strip", "Strip", { on: true, dimmable: true, brightness: 80,
                                                                colour_modes: ["hs", "color_temp"], hue: 30,
                                                                saturation: 60, min_kelvin: 2000, max_kelvin: 6500 }));
  const strip = rowOf(shown, "Strip");
  assert.equal(strip.tones.hidden, false);
  const swatches = strip.tones.querySelectorAll("button.swatch");
  assert.equal(swatches.map((one) => one.title).join(","), "Red,Orange,Yellow,Green,Cyan,Blue,Purple,Pink");
  assert.equal(strip.row.style.properties.get("--tint"), "hsl(30, 100%, 70%)");
  const blue = swatches.find((one) => one.getAttribute("aria-label") === "Make Strip blue");
  await shown.click(blue);
  assert.equal(lightsSent(shown), '{"id":"light.strip","hue":240,"saturation":100}');
  assert.equal(strip.row.style.properties.get("--tint"), "hsl(240, 100%, 50%)");
  // Its hue slider keeps the light's own saturation as it's dragged, and its white has a slider of its own.
  const hue = strip.tones.querySelector("input.hue");
  shown.input(hue, "120");
  assert.equal(shown.sentTo("/api/light").length, 2);
  assert.equal(lightsSent(shown).split("|")[1], '{"id":"light.strip","hue":120,"saturation":60}');
  const warmth = strip.tones.querySelector("input.warmth");
  assert.equal(`${warmth.min}-${warmth.max}`, "2000-6500");
});

test("an unavailable light says so in place of its switch, and offers nothing to change", async () => {
  const shown = await withLights(light("light.porch", "Porch", { reachable: false, on: true, dimmable: true,
                                                                brightness: 30, colour_modes: ["hs"] }));
  const porch = rowOf(shown, "Porch");
  assert.equal(porch.state.textContent, "Unavailable");
  assert.equal(porch.state.hidden, false);
  assert.equal(porch.toggle.hidden, true);
  assert.equal(porch.row.classes.has("unreachable"), true);
  assert.equal(porch.level.hidden, true);
  assert.equal(porch.tones.hidden, true);
  // Back again, it is a light like any other.
  shown.given["/api/home"] = HOME(light("light.porch", "Porch", { reachable: true, on: true, dimmable: true,
                                                                   brightness: 30, colour_modes: ["hs"] }));
  await shown.context.loadHome();
  assert.equal(porch.state.hidden, true);
  assert.equal(porch.toggle.hidden, false);
  assert.equal(porch.row.classes.has("unreachable"), false);
  assert.equal(porch.level.hidden, false);
});
