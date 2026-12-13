// The Wrapped's sound - see voice_assistant/web/wrapped_sound.js.
//
// The script is run in a context of its own with no page, as plans.js is, and is given all it touches: a
// stand-in for the audio element, which writes down what is done to it in order as small strings, and
// timers which only run when a test says. Only those lists, numbers and booleans are compared, never the
// stand-ins themselves. Every song is a made-up place number, and every clip an address made of it.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const SCRIPT = readFileSync(new URL("../../voice_assistant/web/wrapped_sound.js", import.meta.url), "utf8");

const context = {};
vm.runInNewContext(SCRIPT, context);

// Lets every promise waiting to run, run.
const settle = () => new Promise((resolve) => setImmediate(resolve));

// A stand-in for the audio element. `answer` is what play() gives: "plays" (a promise which is kept), "refuses"
// (one which is broken, as a browser's is for a clip it can't play or may not yet), or "waits" (one which stays
// open until a test answers it, in `waiting`). `fire` sends the element's events, as `error` and `ended`.
function audioElement(answer = "plays") {
  const log = [];
  const listeners = new Map();
  const waiting = [];
  let volume = 1;
  let source = "";
  const audio = {
    log,
    waiting,
    answer,
    get volume() {
      return volume;
    },
    set volume(value) {
      volume = value;
      log.push(`volume ${value}`);
    },
    get src() {
      return source;
    },
    set src(value) {
      source = value;
      log.push(`src ${value}`);
    },
    play() {
      log.push("play");
      if (audio.answer === "refuses") return Promise.reject(new Error("blocked"));
      if (audio.answer === "waits") return new Promise((resolve, reject) => waiting.push({ resolve, reject }));
      return Promise.resolve();
    },
    pause() {
      log.push("pause");
    },
    addEventListener(type, listener) {
      listeners.set(type, [...(listeners.get(type) ?? []), listener]);
    },
    fire(type) {
      for (const listener of listeners.get(type) ?? []) listener({ type });
    },
  };
  return audio;
}

// Timers which run when a test says: `tick(n)` runs each timer there is, n times over, as n intervals going by.
function timers() {
  const running = new Map();
  let next = 1;
  return {
    every(call, ms) {
      const id = next++;
      running.set(id, { call, ms });
      return id;
    },
    stop(id) {
      running.delete(id);
    },
    tick(times = 1) {
      for (let at = 0; at < times; at++) for (const { call } of [...running.values()]) call();
    },
    // How many are running, and how long each waits.
    get running() {
      return running.size;
    },
    get intervals() {
      return [...running.values()].map((one) => one.ms);
    },
  };
}

// A stand-in for localStorage, which remembers what it is asked.
function storageOf(items = {}) {
  const kept = new Map(Object.entries(items));
  const calls = [];
  return {
    kept,
    calls,
    getItem(key) {
      calls.push(`get ${key}`);
      return kept.has(key) ? kept.get(key) : null;
    },
    setItem(key, value) {
      calls.push(`set ${key} ${value}`);
      kept.set(key, String(value));
    },
    removeItem(key) {
      calls.push(`remove ${key}`);
      kept.delete(key);
    },
  };
}

// Storage which is there but refuses everything, as a private window's or a blocked one does.
const brokenStorage = {
  getItem() {
    throw new Error("blocked");
  },
  setItem() {
    throw new Error("blocked");
  },
  removeItem() {
    throw new Error("blocked");
  },
};

// A sound over a stand-in audio element and timers, started unless a test says otherwise, with the places the
// chip is told as they come.
function make({ answer, storage = null, started = true } = {}) {
  const audio = audioElement(answer);
  const clock = timers();
  const told = [];
  const sound = context.NovaWrappedSound.create({
    audio,
    address: (place) => `clip-${place}`,
    storage,
    every: clock.every,
    stop: clock.stop,
  });
  sound.onSong((place) => told.push(place));
  if (started) sound.start();
  return { sound, audio, clock, told };
}

// The volumes a log says were set, in order.
const volumes = (log) => log.filter((line) => line.startsWith("volume ")).map((line) => Number(line.slice(7)));

// The steps of a fade, as the volumes it sets: 0.1 to 0.9 up, 0.8 to 0 down.
const UP = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9];
const DOWN = [0.8, 0.7, 0.6, 0.5, 0.4, 0.3, 0.2, 0.1, 0];

// A song playing at full volume, with the log cleared, ready for a test to do something to it.
async function playing(place = 1, options = {}) {
  const made = make(options);
  made.sound.play(place);
  await settle();
  made.clock.tick(9);
  made.audio.log.length = 0;
  made.told.length = 0;
  return made;
}

test("it makes the sound's seven parts and nothing else", () => {
  const { sound } = make();
  assert.deepEqual(Object.keys(sound).sort(), ["muted", "onSong", "pause", "play", "resume", "setMuted", "start"]);
});

test("a pause before the first tap, which the page never resumes, doesn't keep the visit silent", async () => {
  const { sound, audio, told } = make({ started: false });
  sound.pause();
  assert.deepEqual(audio.log, []);
  sound.start();
  sound.play(1);
  await settle();
  assert.deepEqual(audio.log, ["src clip-1", "volume 0", "play"]);
  assert.deepEqual(told, [1]);
});

test("nothing plays before the first tap", async () => {
  const { sound, audio, clock, told } = make({ started: false });
  sound.play(1);
  sound.play(2);
  sound.resume();
  await settle();
  clock.tick(20);
  assert.deepEqual(audio.log, []);
  assert.deepEqual(told, []);
  assert.equal(clock.running, 0);
});

test("the song asked for before the first tap sounds at it, and starting twice is once", async () => {
  const { sound, audio, told } = make({ started: false });
  sound.play(1);
  sound.start();
  sound.start();
  await settle();
  assert.deepEqual(audio.log, ["src clip-1", "volume 0", "play"]);
  assert.deepEqual(told, [1]);
});

test("a song starts silent and fades in to 0.9 in nine steps of 50 milliseconds", async () => {
  const { sound, audio, clock, told } = make();
  sound.play(1);
  // The clip is asked for at once, inside the tap which asked, as a phone only lets it be then.
  assert.deepEqual(audio.log, ["src clip-1", "volume 0", "play"]);
  assert.equal(clock.running, 0);
  await settle();
  assert.deepEqual(told, [1]);
  assert.deepEqual(clock.intervals, [50]);
  clock.tick(1);
  assert.equal(audio.volume, 0.1);
  clock.tick(8);
  assert.deepEqual(volumes(audio.log), [0, ...UP]);
  assert.equal(clock.running, 0);
  clock.tick(5);
  assert.equal(audio.volume, 0.9);
});

test("the same song carries on across cards", async () => {
  const { sound, audio, clock, told } = await playing(1);
  const before = audio.log.length;
  sound.play(1);
  sound.play(1);
  await settle();
  clock.tick(4);
  assert.equal(audio.log.length, before);
  assert.equal(audio.volume, 0.9);
  assert.equal(clock.running, 0);
  assert.deepEqual(told, []);
});

test("the same song asked for while it fades in carries on fading in", async () => {
  const { sound, audio, clock } = make();
  sound.play(1);
  await settle();
  clock.tick(4);
  sound.play(1);
  await settle();
  clock.tick(5);
  assert.deepEqual(volumes(audio.log), [0, ...UP]);
  assert.deepEqual(audio.log.filter((line) => line.startsWith("src ") || line === "play" || line === "pause"), ["src clip-1", "play"]);
});

test("a new song fades the old one out, then in", async () => {
  const { sound, audio, clock, told } = await playing(1);
  sound.play(2);
  // Nothing yet: the old song goes on, and starts to fade at the first step.
  assert.deepEqual(audio.log, []);
  assert.equal(audio.src, "clip-1");
  clock.tick(8);
  assert.deepEqual(audio.log, DOWN.slice(0, 8).map((step) => `volume ${step}`));
  assert.equal(audio.src, "clip-1");
  assert.equal(audio.volume, 0.1);
  clock.tick(1);
  // Silent, then stopped, then the next clip, silent, asked for, and only then louder.
  assert.deepEqual(audio.log.slice(8), ["volume 0", "pause", "src clip-2", "volume 0", "play"]);
  await settle();
  assert.deepEqual(told, [2]);
  audio.log.length = 0;
  clock.tick(9);
  assert.deepEqual(audio.log, UP.map((step) => `volume ${step}`));
  assert.equal(audio.src, "clip-2");
});

test("the chip goes from the old song to the new without a gap in between", async () => {
  const { sound, clock, told } = await playing(1);
  sound.play(2);
  clock.tick(9);
  await settle();
  assert.deepEqual(told, [2]);
});

test("a song asked for in the middle of a fade-out is the one which follows it", async () => {
  const { sound, audio, clock, told } = await playing(1);
  sound.play(2);
  clock.tick(3);
  sound.play(3);
  clock.tick(6);
  await settle();
  clock.tick(9);
  // The clip of the second was never asked for: the fade-out, begun for it, ended in the third.
  assert.deepEqual(audio.log.filter((line) => line.startsWith("src ")), ["src clip-3"]);
  assert.equal(audio.volume, 0.9);
  assert.deepEqual(told, [3]);
});

test("the old song asked for again in the middle of its fade-out fades back up and carries on", async () => {
  const { sound, audio, clock, told } = await playing(1);
  sound.play(2);
  clock.tick(4);
  assert.equal(audio.volume, 0.5);
  sound.play(1);
  clock.tick(10);
  await settle();
  assert.equal(audio.volume, 0.9);
  assert.equal(audio.src, "clip-1");
  assert.deepEqual(audio.log.filter((line) => line === "pause" || line.startsWith("src ")), []);
  assert.deepEqual(told, []);
  assert.equal(clock.running, 0);
});

test("null fades the song out, stops it and tells the chip there is nothing", async () => {
  const { sound, audio, clock, told } = await playing(1);
  sound.play(null);
  clock.tick(9);
  assert.deepEqual(audio.log, [...DOWN.map((step) => `volume ${step}`), "pause"]);
  assert.deepEqual(told, [null]);
  assert.equal(clock.running, 0);
  // And what comes after the nothing is a song in its own right, from silence.
  audio.log.length = 0;
  sound.play(2);
  assert.deepEqual(audio.log, ["src clip-2", "volume 0", "play"]);
});

test("the same song after a nothing carries on from where the fade left it", async () => {
  const { sound, audio, clock, told } = await playing(1);
  sound.play(null);
  clock.tick(9);
  audio.log.length = 0;
  sound.play(1);
  await settle();
  clock.tick(9);
  assert.deepEqual(audio.log, ["play", ...UP.map((step) => `volume ${step}`)]);
  assert.deepEqual(told, [null, 1]);
});

test("a place which is not a whole place from 0 is nothing", async () => {
  for (const place of [undefined, -1, 1.5, "2", Number.NaN, Infinity, {}]) {
    const { sound, audio, clock, told } = await playing(1);
    sound.play(place);
    clock.tick(9);
    assert.equal(audio.volume, 0, String(place));
    assert.deepEqual(told, [null], String(place));
  }
});

test("mute is remembered, and storage that throws changes nothing else", async () => {
  const storage = storageOf();
  const first = await playing(1, { storage });
  assert.equal(first.sound.muted(), false);
  first.sound.setMuted(true);
  assert.equal(first.sound.muted(), true);
  assert.deepEqual(storage.kept.get("nova-wrapped-muted"), "1");
  // Another visit finds it as he left it, and is silent from the start.
  const next = make({ storage });
  assert.equal(next.sound.muted(), true);
  next.sound.play(1);
  await settle();
  next.clock.tick(20);
  assert.deepEqual(next.audio.log, []);
  next.sound.setMuted(false);
  assert.equal(next.sound.muted(), false);
  // Not muted is nothing kept, rather than "0".
  assert.equal(storage.kept.has("nova-wrapped-muted"), false);
  assert.deepEqual(storage.calls.filter((call) => call.startsWith("set ") || call.startsWith("remove ")),
    ["set nova-wrapped-muted 1", "remove nova-wrapped-muted"]);

  // Where the storage is blocked, or isn't there, it is muted for this visit and everything else works.
  for (const blocked of [brokenStorage, null]) {
    const { sound, audio, clock, told } = await playing(1, { storage: blocked });
    assert.equal(sound.muted(), false);
    sound.setMuted(true);
    assert.equal(sound.muted(), true);
    clock.tick(9);
    assert.deepEqual(told, [null]);
    assert.equal(audio.volume, 0);
    sound.setMuted(false);
    assert.equal(sound.muted(), false);
  }
});

test("a stored mute is read as exactly 1", async () => {
  for (const [kept, muted] of [["1", true], ["0", false], ["", false], ["true", false]]) {
    assert.equal(make({ storage: storageOf({ "nova-wrapped-muted": kept }) }).sound.muted(), muted, kept);
  }
});

test("muting fades the song out and stops it, and unmuting carries the same song on", async () => {
  const { sound, audio, clock, told } = await playing(1, { storage: storageOf() });
  sound.setMuted(true);
  clock.tick(9);
  assert.deepEqual(audio.log, [...DOWN.map((step) => `volume ${step}`), "pause"]);
  assert.deepEqual(told, [null]);
  audio.log.length = 0;
  sound.setMuted(false);
  await settle();
  clock.tick(9);
  assert.deepEqual(audio.log, ["play", ...UP.map((step) => `volume ${step}`)]);
  assert.deepEqual(told, [null, 1]);
});

test("what a card asks for while muted is not played, but is what unmuting brings", async () => {
  const { sound, audio, clock, told } = await playing(1, { storage: storageOf() });
  sound.setMuted(true);
  clock.tick(9);
  audio.log.length = 0;
  sound.play(2);
  sound.play(3);
  await settle();
  clock.tick(20);
  assert.deepEqual(audio.log, []);
  sound.setMuted(false);
  await settle();
  clock.tick(9);
  assert.deepEqual(audio.log.filter((line) => line.startsWith("src ")), ["src clip-3"]);
  assert.equal(audio.volume, 0.9);
  assert.deepEqual(told, [null, 3]);
});

test("muting before the song has begun leaves it silent", async () => {
  const { sound, audio, clock, told } = make({ storage: storageOf() });
  sound.play(1);
  sound.setMuted(true);
  await settle();
  clock.tick(20);
  assert.equal(audio.volume, 0);
  assert.equal(audio.log.at(-1), "pause");
  assert.deepEqual(told, []);
});

test("pause stops it at once, and resume carries on", async () => {
  const { sound, audio, clock, told } = await playing(1);
  sound.pause();
  // At once: no step of a fade, no wait for a timer.
  assert.deepEqual(audio.log, ["pause"]);
  assert.equal(clock.running, 0);
  assert.equal(audio.volume, 0.9);
  sound.resume();
  await settle();
  clock.tick(5);
  assert.deepEqual(audio.log, ["pause", "play"]);
  assert.equal(audio.volume, 0.9);
  // The chip never lost the song: a story paused still has its song.
  assert.deepEqual(told, []);
});

test("the page's resume asks for the song again first, which is the song it already has", async () => {
  const { sound, audio, clock } = await playing(1);
  sound.pause();
  sound.play(1);
  assert.deepEqual(audio.log, ["pause"]);
  sound.resume();
  await settle();
  clock.tick(5);
  assert.deepEqual(audio.log, ["pause", "play"]);
});

test("a pause in the middle of a fade-in goes on from where it was", async () => {
  const { sound, audio, clock } = make();
  sound.play(1);
  await settle();
  clock.tick(4);
  sound.pause();
  assert.equal(clock.running, 0);
  clock.tick(10);
  assert.equal(audio.volume, 0.4);
  sound.resume();
  await settle();
  clock.tick(10);
  assert.deepEqual(volumes(audio.log), [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]);
});

test("muting a paused story takes the chip away, and unmuting it brings the song back at resume", async () => {
  const { sound, audio, clock, told } = await playing(1, { storage: storageOf() });
  sound.pause();
  audio.log.length = 0;
  sound.setMuted(true);
  assert.deepEqual(told, [null]);
  assert.deepEqual(audio.log, []);
  sound.setMuted(false);
  sound.play(1);
  assert.deepEqual(told, [null]);
  sound.resume();
  await settle();
  clock.tick(9);
  assert.deepEqual(told, [null, 1]);
  assert.deepEqual(audio.log, ["play"]);
});

test("a song asked for while paused sounds at resume, with no fade of the one it replaces", async () => {
  const { sound, audio, clock, told } = await playing(1);
  sound.pause();
  audio.log.length = 0;
  sound.play(3);
  sound.play(4);
  await settle();
  clock.tick(10);
  assert.deepEqual(audio.log, []);
  sound.resume();
  assert.deepEqual(audio.log, ["src clip-4", "volume 0", "play"]);
  await settle();
  clock.tick(9);
  assert.equal(audio.volume, 0.9);
  assert.deepEqual(told, [4]);
});

test("a pause in the middle of a fade-out forgets the fade, and resume goes to the song wanted", async () => {
  const { sound, audio, clock } = await playing(1);
  sound.play(2);
  clock.tick(3);
  sound.pause();
  audio.log.length = 0;
  clock.tick(20);
  assert.deepEqual(audio.log, []);
  sound.play(2);
  sound.resume();
  assert.deepEqual(audio.log, ["src clip-2", "volume 0", "play"]);
});

test("a pause in the middle of a mute's fade-out takes the song from the chip, and unmuting fades it in from silence", async () => {
  const { sound, audio, clock, told } = await playing(1, { storage: storageOf() });
  sound.setMuted(true);
  // 150 of the fade's 450 milliseconds: the song is at 0.6 on its way out when the story is paused.
  clock.tick(3);
  sound.pause();
  assert.deepEqual(told, [null]);
  assert.equal(clock.running, 0);
  assert.equal(audio.volume, 0);
  audio.log.length = 0;
  // Unmuted, then resumed as the page does it: the song comes back from silence, not from where its fade was cut.
  sound.setMuted(false);
  sound.play(1);
  sound.resume();
  await settle();
  clock.tick(9);
  assert.deepEqual(audio.log, ["play", ...UP.map((step) => `volume ${step}`)]);
  assert.deepEqual(told, [null, 1]);
});

test("a pause in the middle of a fade-out to nothing or to another song takes the song from the chip too", async () => {
  const asks = [
    ["nothing", (sound) => sound.play(null)],
    ["another song", (sound) => sound.play(2)],
  ];
  for (const [what, ask] of asks) {
    const { sound, audio, clock, told } = await playing(1);
    ask(sound);
    clock.tick(3);
    sound.pause();
    assert.deepEqual(told, [null], what);
    assert.equal(audio.volume, 0, what);
    // Back on the first song's card by the time it is resumed: that song fades in from silence.
    audio.log.length = 0;
    sound.play(1);
    sound.resume();
    await settle();
    clock.tick(9);
    assert.deepEqual(audio.log, ["play", ...UP.map((step) => `volume ${step}`)], what);
    assert.deepEqual(told, [null, 1], what);
  }
});

test("pausing a story which has nothing playing still pauses the element, and does no harm", async () => {
  const { sound, audio, clock } = make();
  sound.pause();
  assert.deepEqual(audio.log, ["pause"]);
  sound.resume();
  await settle();
  clock.tick(5);
  assert.deepEqual(audio.log, ["pause"]);
});

test("a clip that fails tells the chip there is nothing, and leaves the story alone", async () => {
  const { sound, audio, clock, told } = await playing(1);
  audio.fire("error");
  assert.deepEqual(told, [null]);
  assert.equal(clock.running, 0);
  // The next song is asked for as ever.
  audio.log.length = 0;
  sound.play(2);
  await settle();
  clock.tick(9);
  assert.deepEqual(audio.log.filter((line) => line.startsWith("src ")), ["src clip-2"]);
  assert.deepEqual(told, [null, 2]);
});

test("a clip that ends tells the chip there is nothing too", async () => {
  const { sound, audio, clock, told } = await playing(1);
  audio.fire("ended");
  assert.deepEqual(told, [null]);
  assert.equal(clock.running, 0);
  // Asked for again by the card it is still on: it is over, and doesn't start again by itself.
  audio.log.length = 0;
  sound.play(1);
  await settle();
  clock.tick(9);
  assert.deepEqual(audio.log, []);
  assert.deepEqual(told, [null]);
});

test("a clip that the browser won't play tells the chip there is nothing", async () => {
  const { sound, audio, clock, told } = make({ answer: "refuses" });
  sound.play(1);
  await settle();
  assert.deepEqual(told, [null]);
  assert.equal(clock.running, 0);
  assert.equal(audio.volume, 0);
  // Not asked for again by the next card with the same song, but the next song is.
  audio.log.length = 0;
  sound.play(1);
  await settle();
  assert.deepEqual(audio.log, []);
  audio.answer = "plays";
  sound.play(2);
  await settle();
  clock.tick(9);
  assert.deepEqual(told, [null, 2]);
  assert.equal(audio.volume, 0.9);
});

test("a clip that fails while its song is being swapped for another leaves the other to come", async () => {
  const { sound, audio, clock, told } = await playing(1);
  sound.play(2);
  clock.tick(3);
  audio.fire("error");
  clock.tick(6);
  await settle();
  clock.tick(9);
  assert.equal(audio.src, "clip-2");
  assert.equal(audio.volume, 0.9);
  assert.deepEqual(told, [null, 2]);
});

test("one failure tells the chip once, though the browser says it twice", async () => {
  const { sound, audio, told } = make({ answer: "refuses" });
  sound.play(1);
  await settle();
  audio.fire("error");
  audio.fire("error");
  assert.deepEqual(told, [null]);
});

test("a play which was replaced before it answered is let go, whatever it answers", async () => {
  const { sound, audio, clock, told } = make({ answer: "waits" });
  sound.play(1);
  sound.play(2);
  assert.deepEqual(audio.log, ["src clip-1", "volume 0", "play", "pause", "src clip-2", "volume 0", "play"]);
  // The first is broken by the browser, as one is when it is stopped before it begins, and the second is kept.
  audio.waiting[0].reject(new Error("The play() request was interrupted"));
  audio.waiting[1].resolve();
  await settle();
  clock.tick(9);
  assert.deepEqual(told, [2]);
  assert.equal(audio.volume, 0.9);
});

test("a play which answers after a pause doesn't sound", async () => {
  const { sound, audio, clock, told } = make({ answer: "waits" });
  sound.play(1);
  sound.pause();
  audio.waiting[0].resolve();
  await settle();
  clock.tick(9);
  assert.deepEqual(told, []);
  assert.equal(audio.volume, 0);
});

test("a play which has not begun can be muted away, and begins nothing", async () => {
  const { sound, audio, clock, told } = make({ answer: "waits", storage: storageOf() });
  sound.play(1);
  sound.setMuted(true);
  audio.waiting[0].resolve();
  await settle();
  clock.tick(9);
  assert.deepEqual(told, []);
  assert.equal(audio.volume, 0);
  assert.equal(audio.log.at(-1), "pause");
});

test("a mute, a nothing or another song asked for while a resumed clip's play() is unanswered is not undone by its answer", async () => {
  const asks = [
    ["muted", (sound) => sound.setMuted(true)],
    ["nothing", (sound) => sound.play(null)],
    ["another song", (sound) => sound.play(2)],
  ];
  for (const [what, ask] of asks) {
    const { sound, audio, clock, told } = make({ answer: "waits", storage: storageOf() });
    sound.play(1);
    audio.waiting[0].resolve();
    await settle();
    clock.tick(9);
    // Paused and resumed as the page does it, with the browser slow to answer the play() which resumes it, so the
    // song is at full volume with its play() open when the mute, the nothing or the other song comes.
    sound.pause();
    sound.play(1);
    sound.resume();
    assert.equal(audio.waiting.length, 2, what);
    const mark = audio.log.length;
    ask(sound);
    clock.tick(3);
    audio.waiting[1].resolve();
    await settle();
    clock.tick(20);
    // The fade out goes on down from where it was, through the answer, and the old song never comes back up.
    assert.deepEqual(volumes(audio.log.slice(mark)), what === "another song" ? [...DOWN, 0] : DOWN, what);
    assert.equal(audio.volume, 0, what);
    if (what === "another song") {
      assert.equal(audio.src, "clip-2");
      assert.deepEqual(told, [1]);
      audio.waiting[2].resolve();
      await settle();
      clock.tick(9);
      assert.equal(audio.volume, 0.9);
      assert.deepEqual(told, [1, 2]);
    } else {
      assert.equal(audio.log.at(-1), "pause", what);
      assert.deepEqual(told, [1, null], what);
    }
  }
});

test("the chip is not told of a resumed clip which begins when it is already on its way out", async () => {
  const { sound, audio, clock, told } = make({ answer: "waits", storage: storageOf() });
  sound.play(1);
  audio.waiting[0].resolve();
  await settle();
  clock.tick(9);
  // Muted while paused takes the chip away (nothing will sound at resume), and then it is unmuted and resumed, its
  // play() open, when another song is asked for.
  sound.pause();
  sound.setMuted(true);
  sound.setMuted(false);
  sound.play(1);
  sound.resume();
  sound.play(2);
  clock.tick(3);
  audio.waiting[1].resolve();
  await settle();
  assert.deepEqual(told, [1, null]);
  clock.tick(20);
  audio.waiting[2].resolve();
  await settle();
  clock.tick(9);
  assert.deepEqual(told, [1, null, 2]);
  assert.equal(audio.src, "clip-2");
  assert.equal(audio.volume, 0.9);
});

test("a resumed clip which began on its way out, and is wanted again before it has gone, is the chip's again", async () => {
  const { sound, audio, clock, told } = make({ answer: "waits", storage: storageOf() });
  sound.play(1);
  audio.waiting[0].resolve();
  await settle();
  clock.tick(9);
  // As in the test before: muted while paused, then unmuted and resumed, its play() open, when another song is asked
  // for, and its play() answered while it fades out. The chip has had the song taken away.
  sound.pause();
  sound.setMuted(true);
  sound.setMuted(false);
  sound.play(1);
  sound.resume();
  sound.play(2);
  clock.tick(3);
  audio.waiting[1].resolve();
  await settle();
  assert.deepEqual(told, [1, null]);
  // Back to the first song before it has faded out: it fades back up, and the chip names it again.
  sound.play(1);
  clock.tick(9);
  assert.equal(audio.src, "clip-1");
  assert.equal(audio.volume, 0.9);
  assert.equal(audio.log.lastIndexOf("play") > audio.log.lastIndexOf("pause"), true);
  assert.deepEqual(told, [1, null, 1]);
});

test("a chip which throws costs the song nothing", async () => {
  const { sound, audio, clock } = make();
  sound.onSong(() => {
    throw new Error("the chip broke");
  });
  sound.play(1);
  await settle();
  clock.tick(9);
  assert.equal(audio.volume, 0.9);
  sound.play(2);
  clock.tick(9);
  await settle();
  clock.tick(9);
  assert.equal(audio.src, "clip-2");
  assert.equal(audio.volume, 0.9);
});

test("a clip address which can't be made is a clip which fails", async () => {
  const audio = audioElement();
  const clock = timers();
  const told = [];
  const sound = context.NovaWrappedSound.create({
    audio,
    address() {
      throw new Error("no address");
    },
    storage: null,
    every: clock.every,
    stop: clock.stop,
  });
  sound.onSong((place) => told.push(place));
  sound.start();
  sound.play(1);
  await settle();
  assert.deepEqual(told, [null]);
  assert.deepEqual(audio.log, []);
});

test("an element whose play() gives no promise is taken to have begun", async () => {
  const { sound, audio, clock, told } = make();
  audio.play = () => {
    audio.log.push("play");
  };
  sound.play(1);
  assert.deepEqual(told, [1]);
  clock.tick(9);
  assert.equal(audio.volume, 0.9);
});

test("with no timers given, it uses the page's own", async () => {
  const calls = [];
  const own = {
    setInterval(call, ms) {
      calls.push(["every", ms]);
      own.call = call;
      return 7;
    },
    clearInterval(id) {
      calls.push(["stop", id]);
    },
  };
  vm.runInNewContext(SCRIPT, own);
  const audio = audioElement();
  const sound = own.NovaWrappedSound.create({ audio, address: (place) => `clip-${place}` });
  sound.start();
  sound.play(1);
  await settle();
  assert.deepEqual(calls, [["every", 50]]);
  for (let step = 0; step < 9; step++) own.call();
  assert.equal(audio.volume, 0.9);
  assert.deepEqual(calls, [["every", 50], ["stop", 7]]);
  assert.equal(sound.muted(), false);
});

// A long run of what a story does, in an order made by a small generator with a fixed seed: songs and nothing,
// pauses and resumes, mutes, failures and the passing of time. The browser is slow to answer play(), so steps are
// taken while one is still open: in every other run an open play() is answered a few steps after it was asked,
// in the order they come due (so one may be answered after it has been replaced), and in the others the answers
// come at the next step which lets them, which two in three do. Every dozen steps, and at the end, every open
// answer is given and the time goes by until nothing is left to happen, and what the element is doing is checked
// against what the story's state says: this is where a state which the next call would have put right shows.
// Throughout: no clip, volume or play comes before the first touch, nor a play or a new clip while paused; the
// volume stays between silence and 0.9 in steps of a tenth; a clip is only ever begun silent; no more than one
// timer runs; a song the story has stopped wanting is always on its way out, and one it wants is held or on its way
// in; the chip is only ever told a song which is wanted, and at any still point it has the song which is heard (see
// the end of each step).
test("whatever the order, the volume stays within bounds and the element ends up as the story left it", async () => {
  let seed = 20261211;
  const random = (below) => {
    seed = (seed * 1664525 + 1013904223) % 4294967296;
    return Math.floor(seed / 65536) % below;
  };
  for (let run = 0; run < 100; run++) {
    const slow = run % 2 === 1;
    const { sound, audio, clock, told } = make({ answer: slow ? "waits" : "plays", started: false, storage: storageOf() });
    const due = new Map();
    // What the chip is told is checked against what the story wants at that moment, and the faults kept to be asserted
    // after the step: an assertion in the listener itself would be swallowed, as the sound leaves a chip's faults to it.
    const unwanted = [];
    sound.onSong((place) => {
      told.push(place);
      if (place !== null && (muted || place !== wanted)) unwanted.push(`${place} (muted ${muted}, wanted ${wanted})`);
    });
    const clips = () => audio.log.filter((line) => line.startsWith("src ")).length;
    let started = false;
    let paused = false;
    let muted = false;
    let wanted = null;
    // How many clips had been set when the one held was made to fail, to know whether it is still the one held.
    let failedAt = -1;

    // Every open answer is given and the time goes by, until nothing is left to happen: a swap takes a fade out, a
    // clip, its answer and a fade in. Then the element is checked against the story's state.
    const settled = async (when) => {
      for (let round = 0; round < 10; round++) {
        for (const open of audio.waiting.splice(0)) open.resolve();
        await settle();
        clock.tick(30);
      }
      assert.equal(clock.running, 0, when);
      assert.equal(audio.waiting.length, 0, when);
      // The clip held is over if it was made to fail and no other has been set since.
      const over = failedAt === clips() && audio.src !== "";
      const heard = started && !paused && !muted && wanted !== null && !(over && audio.src === `clip-${wanted}`);
      const lastPlay = audio.log.lastIndexOf("play");
      const lastPause = audio.log.lastIndexOf("pause");
      const state = `run ${run} ${when}: muted ${muted}, wanted ${wanted}, paused ${paused}, held ${audio.src}`;
      if (heard) {
        assert.equal(audio.src, `clip-${wanted}`, state);
        assert.equal(audio.volume, 0.9, state);
        assert.ok(lastPlay > lastPause, `not playing: ${state}`);
        assert.equal(told.at(-1), wanted, state);
      } else {
        assert.ok(lastPause >= lastPlay, `still playing: ${state}`);
        if (started && !paused && (muted || wanted === null)) {
          assert.ok(told.at(-1) === null || told.length === 0, `the chip still has a song: ${state}`);
        }
      }
    };

    for (let step = 0; step < 60; step++) {
      const before = audio.log.length;
      const what = random(14);
      let resumed = false;
      if (what === 0 && !started) {
        started = true;
        sound.start();
      } else if (what <= 3) {
        wanted = random(4) === 0 ? null : random(3);
        sound.play(wanted);
      } else if (what === 4) {
        // Before the first touch there is nothing to pause, and it is left out.
        if (started) paused = true;
        sound.pause();
      } else if (what === 5) {
        // As the page does it: the song asked for again, then resumed.
        paused = false;
        resumed = true;
        sound.play(wanted);
        sound.resume();
      } else if (what <= 7) {
        // A page hidden and shown again, in one step: paused, and at once resumed, the song asked for first.
        sound.pause();
        paused = false;
        resumed = true;
        sound.play(wanted);
        sound.resume();
      } else if (what <= 9) {
        muted = !muted;
        sound.setMuted(muted);
      } else if (what === 10 && audio.src) {
        failedAt = clips();
        audio.fire(random(2) === 0 ? "error" : "ended");
      } else {
        clock.tick(1 + random(6));
      }
      if (slow) {
        // The plays asked for come due a few steps on, the oldest first.
        for (const open of audio.waiting) if (!due.has(open)) due.set(open, 1 + random(4));
        for (const open of [...audio.waiting]) {
          due.set(open, due.get(open) - 1);
          if (due.get(open) > 0) continue;
          audio.waiting.splice(audio.waiting.indexOf(open), 1);
          open.resolve();
        }
      }
      const waited = slow || random(3) !== 0;
      if (waited) await settle();
      const done = audio.log.slice(before);
      // Stopping an element which was never playing is harmless: it is sound, and a clip, which must wait.
      if (!started) assert.deepEqual(done.filter((line) => line !== "pause"), [], "sound before the first touch");
      if (paused && !resumed) {
        assert.deepEqual(done.filter((line) => line === "play" || line.startsWith("src ")), [], "sound while paused");
      }
      assert.ok(clock.running <= 1, "more than one timer");
      // Time passing alone must never leave a song up which the story no longer wants: if what is wanted is not the
      // clip being played, or is nothing, and it is audible, it is on its way out, and a step of time lowers it.
      // This is the check which sees an answer to a play() turn a fade round, as the next call would put it right.
      const held = audio.src === "" ? null : Number(audio.src.slice(5));
      const audible = audio.log.lastIndexOf("play") > audio.log.lastIndexOf("pause") && audio.volume > 0;
      const goal = muted ? null : wanted;
      if (started && !paused && audible && goal !== held) {
        const was = audio.volume;
        clock.tick(1);
        assert.ok(audio.volume < was, `run ${run} step ${step}: a song nobody wants stayed at ${was} (muted ${muted}, wanted ${wanted}, held ${held})`);
      }
      // And the other way: a song which is wanted and isn't the one held is on its way in, behind the fade out of the
      // one held, which is still audible, or it is held already (then loading or begun).
      if (started && !paused && goal !== null && goal !== held) {
        assert.ok(audible, `run ${run} step ${step}: the song wanted, ${wanted}, was left unloaded (held ${held}, nothing audible)`);
      }
      // At a still point, with no fade going, no play() open and every answer heard, the song wanted and heard is the
      // chip's: a race which turns a fade round could leave the chip without it, and the next call might hide that.
      const still = waited && clock.running === 0 && audio.waiting.length === 0;
      if (still && started && !paused && goal !== null && held === goal && audible && audio.volume === 0.9) {
        assert.equal(told.at(-1), wanted, `run ${run} step ${step}: the chip hasn't the song heard (wanted ${wanted}, held ${held})`);
      }
      assert.deepEqual(unwanted, [], `run ${run} step ${step}: the chip was told a song which wasn't wanted`);
      if (step % 12 === 11) await settled(`at step ${step}`);
    }
    await settled("at the end");
    for (const volume of volumes(audio.log)) {
      assert.ok(volume >= 0 && volume <= 0.9 && Math.abs(volume * 10 - Math.round(volume * 10)) < 1e-9, `volume ${volume}`);
    }
    // A clip is set silent, and only then played.
    audio.log.forEach((line, at) => {
      if (line.startsWith("src ")) assert.deepEqual(audio.log.slice(at + 1, at + 3), ["volume 0", "play"], audio.log.join(","));
    });
  }
});
