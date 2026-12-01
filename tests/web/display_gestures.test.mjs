// The clock display's touch handling - see voice_assistant/web/display-gestures.js.
//
// A touch is given as the points it passed through, from the finger going down to it
// lifting, each with the milliseconds it was seen at.

import assert from "node:assert/strict";
import { createRequire } from "node:module";
import { test } from "node:test";

const require = createRequire(import.meta.url);
const { classify, isHold, isDrag, dimTo, onLight } = require("../../voice_assistant/web/display-gestures.js");

// A finger held still for a while, as {x, y, t} from start to end.
function still(ms) {
  return [{ x: 400, y: 240, t: 0 }, { x: 402, y: 241, t: ms / 2 }, { x: 401, y: 240, t: ms }];
}

// A finger moved sideways by dx pixels over ms milliseconds.
function moved(dx, ms) {
  return [{ x: 400, y: 240, t: 0 }, { x: 400 + dx / 2, y: 242, t: ms / 2 }, { x: 400 + dx, y: 243, t: ms }];
}

test("a short still touch is a tap", () => {
  assert.equal(classify(still(100)), "tap");
});

test("a long still touch is a hold, decided once it's long enough", () => {
  assert.equal(classify(still(500)), "hold");
  const down = [{ x: 400, y: 240, t: 0 }, { x: 402, y: 241, t: 100 }];
  assert.equal(isHold(down, 300), false);
  assert.equal(isHold(down, 460), true);
});

test("a quick sideways move is a swipe", () => {
  assert.equal(classify(moved(-80, 200)), "swipe-left");
  assert.equal(classify(moved(80, 200)), "swipe-right");
});

test("a short move is nothing", () => {
  assert.equal(classify(moved(30, 200)), "none");
});

test("a long touch which moved is never a hold", () => {
  const wandered = moved(40, 500);
  assert.equal(classify(wandered), "none");
  assert.equal(isHold(wandered, 500), false);
});

// A touch on a light button - the button is 250 wide from 520, as under Home's weather tile.

const BUTTON = { left: 520, width: 250 };

// A finger dragged along a button from one x to another, drifting down by dy on the way.
function dragged(from, to, dy = 3, ms = 400) {
  return [{ x: from, y: 330, t: 0 }, { x: (from + to) / 2, y: 330 + dy / 2, t: ms / 2 }, { x: to, y: 330 + dy, t: ms }];
}

test("a still touch on a light is a tap, until it's as long as a hold", () => {
  assert.equal(onLight(still(100), BUTTON, true).kind, "tap");
  assert.equal(onLight(still(440), BUTTON, true).kind, "tap");
  assert.equal(onLight(still(460), BUTTON, true).kind, "none");
  assert.equal(onLight(still(100), BUTTON, false).kind, "tap");
});

test("a drag along a light that dims sets it to where the finger lifts", () => {
  const drag = onLight(dragged(540, 645), BUTTON, true);
  assert.equal(drag.kind, "dim");
  assert.equal(drag.percent, 50);
  // However slowly - a drag isn't a swipe, which has to be quick.
  assert.equal(onLight(dragged(540, 645, 3, 3000), BUTTON, true).percent, 50);
});

test("a drag past either end stops at 1 and 100", () => {
  assert.equal(onLight(dragged(600, 400), BUTTON, true).percent, 1);
  assert.equal(onLight(dragged(600, 521), BUTTON, true).percent, 1);
  assert.equal(onLight(dragged(600, 900), BUTTON, true).percent, 100);
  assert.equal(dimTo(520, BUTTON), 1);
  assert.equal(dimTo(770, BUTTON), 100);
  assert.equal(dimTo(582.5, BUTTON), 25);
});

test("a drag along a light that only switches is nothing", () => {
  assert.equal(onLight(dragged(540, 645), BUTTON, false).kind, "none");
});

test("a drag mostly up or down is nothing", () => {
  assert.equal(isDrag(dragged(540, 560, 60)), false);
  assert.equal(onLight(dragged(540, 560, 60), BUTTON, true).kind, "none");
});

test("a finger which has barely moved isn't dragging yet", () => {
  assert.equal(isDrag(dragged(540, 550)), false);
  assert.equal(isDrag(dragged(540, 560)), true);
  assert.equal(isDrag([]), false);
});

test("no touch on a light is nothing", () => {
  assert.equal(onLight([], BUTTON, true).kind, "none");
});
