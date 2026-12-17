// How every slider on the settings page sends what it's dragged to - steadily(), which a volume, a light and a
// clock's brightness each send through - and Sound and voice's volume sliders, which send to /api/volume. See
// voice_assistant/web/settings.js and settings_standin.mjs for the stand-in page, whose clock is stepped by hand.

import assert from "node:assert/strict";
import { test } from "node:test";

import { STATE, page, settle } from "./settings_standin.mjs";

// steadily() over the page's held clock, with a delivery each test answers when it likes: what was delivered,
// in order, how many were on their way at the most at once, and a way to say the oldest has arrived.
function sender(spacing = 180) {
  const shown = page();
  const delivered = [];
  const waiting = [];
  let out = 0;
  let most = 0;
  const made = shown.context.steadily(spacing, (value) => {
    delivered.push(value);
    out += 1;
    most = Math.max(most, out);
    return new Promise((done) => waiting.push(() => {
      out -= 1;
      done();
    }));
  });
  return {
    shown,
    made,
    delivered,
    most: () => most,
    // The oldest delivery answered, and what that sets going let run.
    async arrive() {
      waiting.shift()();
      await settle();
    },
  };
}

test("a slider's first value is sent at once, and nothing more while nothing new has come", async () => {
  const one = sender();
  one.made.send(30);
  assert.equal(one.delivered.join(","), "30");
  await one.arrive();
  await one.shown.advance(1000);
  assert.equal(one.delivered.join(","), "30");
});

test("while one value is on its way the next waits, and only the newest goes once it's arrived: sends never overlap", async () => {
  const one = sender();
  one.made.send(30);
  one.made.send(40);
  one.made.send(50);
  await one.shown.advance(1000);
  assert.equal(one.delivered.join(","), "30");
  await one.arrive();
  // The spacing had passed while it was on its way, so the newest goes as soon as it's arrived.
  assert.equal(one.delivered.join(","), "30,50");
  await one.arrive();
  assert.equal(one.most(), 1);
});

test("the spacing is kept between two sends, counted from when the first went, however soon it arrived", async () => {
  const one = sender(180);
  one.made.send(30);
  await one.shown.advance(10);
  await one.arrive();
  await one.shown.advance(10);
  one.made.send(40);
  await one.shown.advance(159);
  assert.equal(one.delivered.join(","), "30");
  await one.shown.advance(1);
  assert.equal(one.delivered.join(","), "30,40");
});

test("the value the other end already has, or the last one sent, is never sent again", async () => {
  const one = sender();
  // What Nova said, drawn: no need to send it back.
  one.made.settled(40);
  one.made.send(40);
  await one.shown.advance(1000);
  assert.equal(one.delivered.length, 0);
  one.made.send(41);
  await one.arrive();
  one.made.send(41);
  await one.shown.advance(1000);
  assert.equal(one.delivered.join(","), "41");
  // A value dragged away and back again before its turn came is where the other end is, so nothing goes.
  one.made.send(45);
  one.made.send(46);
  one.made.send(45);
  await one.arrive();
  await one.shown.advance(1000);
  assert.equal(one.delivered.join(","), "41,45");
});

test("a slider is busy while a value is on its way or waiting its turn, and not once all is sent", async () => {
  const one = sender(180);
  assert.equal(one.made.busy, false);
  one.made.send(30);
  assert.equal(one.made.busy, true);
  one.made.send(40);
  await one.arrive();
  // Waiting out the spacing, the newest still to go.
  assert.equal(one.made.busy, true);
  await one.shown.advance(180);
  assert.equal(one.delivered.join(","), "30,40");
  assert.equal(one.made.busy, true);
  await one.arrive();
  assert.equal(one.made.busy, false);
  assert.equal(one.shown.waiting(), 0);
});

// The page with the volumes given, as /api/state says them, and each slider's parts by its label.
async function withVolumes(volumes) {
  const shown = page({ answers: { "/api/state": { ...STATE, volumes } } });
  await shown.context.load();
  const tiles = () => shown.node("volumes").children;
  const slider = (label) => {
    const tile = tiles().find((one) => one.querySelector("label").textContent === label);
    return { tile, input: tile.querySelector("input"), output: tile.querySelector("output") };
  };
  return { shown, tiles, slider };
}

const volumesSent = (shown) => shown.sentTo("/api/volume").map((one) => `${one.category} ${one.percent}`).join("|");

test("Sound and voice has a slider for each of the satellite's volumes, named and at its level", async () => {
  const { shown, tiles, slider } = await withVolumes({ general: 60, alarm: 30, music: 45 });
  assert.equal(tiles().map((one) => one.querySelector("label").textContent).join("|"), "Voice|Timers and alarms|Music");
  assert.equal(slider("Voice").output.textContent, "60%");
  assert.equal(slider("Timers and alarms").input.value, "30");
  assert.equal(`${slider("Music").input.min}-${slider("Music").input.max}`, "0-100");
  assert.equal(shown.node("volumes-hint").hidden, false);
});

test("a volume dragged is sent to /api/volume as it goes, the newest last, and what Nova says meanwhile doesn't move it back", async () => {
  const { shown, slider } = await withVolumes({ general: 60 });
  const voice = slider("Voice");
  shown.input(voice.input, "62");
  shown.input(voice.input, "66");
  shown.input(voice.input, "70");
  assert.equal(voice.output.textContent, "70%");
  assert.equal(volumesSent(shown), "general 62");
  // A look at Nova while the finger is down shows what Nova has, which is behind it.
  shown.given["/api/state"] = { ...STATE, volumes: { general: 62 } };
  await shown.context.load();
  assert.equal(voice.output.textContent, "70%");
  await shown.advance(180);
  assert.equal(volumesSent(shown), "general 62|general 70");
  // Let go where the last went, nothing more is sent, and the next look draws what Nova has.
  await shown.change(voice.input);
  await shown.advance(180);
  assert.equal(shown.sentTo("/api/volume").length, 2);
  shown.given["/api/state"] = { ...STATE, volumes: { general: 70 } };
  await shown.context.load();
  assert.equal(voice.output.textContent, "70%");
  shown.given["/api/state"] = { ...STATE, volumes: { general: 20 } };
  await shown.context.load();
  assert.equal(voice.output.textContent, "20%");
});

test("a volume Nova refuses says why, and one it can't be reached for says that", async () => {
  const { shown, slider } = await withVolumes({ general: 60 });
  shown.given["/api/volume"] = { success: false, message: "The Pi isn't connected." };
  shown.input(slider("Voice").input, "40");
  await settle();
  assert.equal(shown.node("toast").textContent, "The Pi isn't connected.");
  assert.equal(shown.node("toast").classes.has("bad"), true);
  shown.down = true;
  await shown.advance(180);
  shown.input(slider("Voice").input, "45");
  await settle();
  assert.equal(shown.node("toast").textContent, "Couldn't reach Nova.");
});
