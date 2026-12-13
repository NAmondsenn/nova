// The Wrapped's story page - see voice_assistant/wrapped.py, which makes and keeps each Wrapped, and
// settings_page.py, which serves it.
//
// The Wrapped asked for in the address (/wrapped?key=2026-11), or the newest, is asked for once from
// /api/wrapped, and wrapped_story.js turns it into the cards of its story and every word on them. This
// plays that story: it has wrapped_cards.js draw each card as it comes up, slides it over the last, and
// goes on after the card's own time - but for the intro, which waits for a tap, the guess, which waits
// for an answer, and the summary, where it stops. A tap on the right 70% below the top row goes on, a
// tap on the left 30% goes back, and so does a swipe, and so do the arrow keys; the space bar pauses.
// Pausing stops the clock and the sound, and a page which is hidden pauses itself.
//
// Sound and saving the summary as a picture are the work of wrapped_sound.js and wrapped_image.js, and
// the story plays without either. Where there is NovaWrappedSound, a Wrapped with songs has `sound`,
// which is told to start at his first touch of the page and then what to play as each card comes up:
// nothing sounds before that touch. It tells which song is audible, and the chip at the foot of the
// stage names it. The sound is an extra: if any call of it fails, it is dropped, with its button and
// chip, and the story goes on without.
//
// ?card=<n> opens at card n, from 0, or at the first of a kind ("?card=hour"), paused and silent, which is
// how the page is looked at without waiting for it.
//
// Everything from the Wrapped is put on the page as text, never as markup, and styles only ever set
// through the CSSOM, as the page's Content-Security-Policy allows nothing inline.
//
// Through NPM, /api/wrapped needs the settings page's login, which this page hasn't a form for:
// refused, it says so and links to the settings page to log in there.

"use strict";

// Where the Wrapped, its pictures and its songs' clips are asked for.
const WRAPPED = "/api/wrapped";
const PICTURE = "/api/wrapped/picture";
const CLIP = "/api/wrapped/clip";

// How far a finger must move across, in pixels, for a swipe rather than a tap.
const SWIPE = 40;

// How long after a swipe the click it can end in is ignored, in milliseconds - lifted over
// one of the halves, it would otherwise move a second card.
const AFTER_SWIPE = 500;

// How long the guess's answer is shown before the story goes on, in milliseconds.
const ANSWER_SHOWN = 5000;

// How long a card which has gone stays on the page after the latest tap, in milliseconds: it takes 0.8 seconds to
// shrink back, and each tap starts the wait again, so that it stays under the cards which follow (see dropLater).
const LEAVING = 1000;

// How long one let go of early, from under the others, takes to fade away, in milliseconds: see letGo(). The fade's
// own length is set in wrapped.css (card-let-go), which this must match.
const LET_GO = 200;

// The most one frame can move a card's clock on, in milliseconds: a phone which has been busy elsewhere
// shouldn't skip the card it comes back to.
const LONGEST_STEP = 100;

// How long the Save image button says how it went, in milliseconds.
const SAVED_SHOWN = 2000;

// The keys which go on and back by a card.
const KEYS = new Map([["ArrowRight", 1], ["ArrowLeft", -1], ["PageDown", 1], ["PageUp", -1]]);

// Whether he has asked for less motion. A browser which can't say is taken to have been asked for none.
const reducedMotion = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };

// The Wrapped as it was saved, which the chip names its songs from: the story's cards don't carry the
// artist of the songs they play.
let saved = null;

// The story, its cards, and the one shown: its number, from 0 (-1 before the first), and its element.
let story = null;
let cards = [];
let shown = -1;
let current = null;

// What each card is drawn with: see wrapped_cards.js.
let context = { picture: () => null, reduced: false, others: [] };

// The cards which have gone, oldest first, until each has finished going: each with the timer which then takes it off
// the page.
const leaving = new Map();

// The segments along the top, one for each card.
let bars = [];

// The clock of the card shown: how long it has been up, in milliseconds, and the next frame asked for (0
// if none) and the time of the last (null if the clock has just been started).
let elapsed = 0;
let frame = 0;
let frameAt = null;

// Paused by him or, if only by the page being hidden, to go on when it is shown again.
let paused = false;
let pausedByHiding = false;

// Whether the guess has been answered in this showing of it.
let answered = false;

// Whether he has touched the page yet, which a phone wants before it plays any sound.
let touched = false;

// The sound, if the page has it, and until when a click is a swipe's.
let sound = null;
let ignoreClicksUntil = 0;

// Whether the summary is being saved as a picture.
let saving = false;

const stage = document.getElementById("stage");
const holder = document.getElementById("cards");

// Addresses. The page preview has no brain to ask, and replaces these two.

// A picture of the Wrapped's, by its number.
function pictureAddress(key, number) {
  return `${PICTURE}?key=${encodeURIComponent(key)}&n=${encodeURIComponent(number)}`;
}

// A song's clip, by its place in the Wrapped's top songs, from 0.
function clipAddress(key, place) {
  return `${CLIP}?key=${encodeURIComponent(key)}&n=${encodeURIComponent(place)}`;
}

// Helpers

function element(tag, text, className) {
  const made = document.createElement(tag);
  if (text !== undefined && text !== null) made.textContent = String(text);
  if (className) made.className = className;
  return made;
}

// A name or a title, or null if it is missing or only spaces.
function plain(value) {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

// The browser's own storage, or null where it won't give it (a private window, or blocked).
function browserStorage() {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

// The card's time

// How long the card is shown, in milliseconds, or null while it waits for something: the intro for a tap,
// the guess for an answer, and the summary for good. The guess's own time starts with its answer.
function lengthOf(card) {
  if (card.kind === "guess") return answered ? ANSWER_SHOWN : null;
  return typeof card.length === "number" ? card.length : null;
}

// The place of the song a card plays now, or null. The guess plays none until it is answered.
function songOf(card) {
  const place = card.kind === "guess" ? (answered ? card.afterAnswer : null) : card.song;
  return Number.isInteger(place) ? place : null;
}

// How full the segment of the card at `at` is, from 0 to 1: full for those shown and none for those to
// come, and for the card shown by how much of its time has gone. A card which waits is empty, but for the
// summary, which has nothing after it.
function fillOf(at) {
  if (at < shown) return 1;
  if (at > shown) return 0;
  const length = lengthOf(cards[at]);
  if (length === null) return at === cards.length - 1 ? 1 : 0;
  return Math.min(1, elapsed / length);
}

function paintBar(at) {
  bars[at].style.setProperty("--fill", fillOf(at).toFixed(4));
}

function paintBars() {
  bars.forEach((bar, at) => paintBar(at));
}

// Whether the clock runs: not while paused, nor on a card which waits.
function running() {
  return !paused && shown >= 0 && lengthOf(cards[shown]) !== null;
}

function schedule() {
  if (!frame && running()) frame = requestAnimationFrame(tick);
}

function tick(now) {
  frame = 0;
  if (!running()) return;
  if (frameAt !== null) elapsed += Math.max(0, Math.min(now - frameAt, LONGEST_STEP));
  frameAt = now;
  if (elapsed >= lengthOf(cards[shown])) {
    go(shown + 1, true);
    return;
  }
  paintBar(shown);
  schedule();
}

// Moving between cards

// Takes a card which has gone off the page.
function drop(card) {
  clearTimeout(leaving.get(card));
  leaving.delete(card);
  card.remove();
}

// Takes a card which is on its way out off the page once it has gone, LEAVING from now, however long it had already.
function dropLater(card) {
  clearTimeout(leaving.get(card));
  leaving.set(card, setTimeout(() => drop(card), LEAVING));
}

// Lets the oldest card on its way out go early, as a third quick tap does. It fades from where it is and as dim as it
// is, rather than vanish from under the one over it, which may be part of the way through dimming itself. With motion
// turned down there is nothing to see under that one, and it goes at once.
function letGo(card) {
  if (stage.classList.contains("still")) {
    drop(card);
    return;
  }
  clearTimeout(leaving.get(card));
  leaving.delete(card);
  const now = getComputedStyle(card);
  card.style.setProperty("--held", now.transform && now.transform !== "none" ? now.transform : "none");
  card.style.setProperty("--dimmed", now.opacity);
  card.classList.add("let-go");
  // A little after the fade has ended: a frame late in starting it would leave the card still faintly there.
  setTimeout(() => card.remove(), LET_GO + 100);
}

// Draws a card. One which can't be drawn is an empty one, so that a fault in it holds up no more than itself.
function draw(card) {
  try {
    const made = NovaWrappedCards.make(card, context);
    if (!(made instanceof Element)) throw new TypeError("A card isn't an element.");
    return made;
  } catch (error) {
    console.error("Wrapped: a card couldn't be drawn:", error && error.name);
    return element("section", null, `card card-${card.kind}`);
  }
}

// Shows the card at `index`, which slides up over the one shown if it is `forward` (by default, if it is
// later) and down if it isn't, and starts its clock and its song. The first card is simply there.
function go(index, forward) {
  if (!cards.length || !Number.isFinite(index)) return;
  const target = Math.max(0, Math.min(cards.length - 1, index));
  if (target === shown) return;
  const onward = typeof forward === "boolean" ? forward : target > shown;
  const previous = current;
  const fresh = draw(cards[target]);
  if (previous) fresh.classList.add(onward ? "in" : "back");
  // Two cards at most are on their way out, so that one tapped past while it is still sliding in keeps the one before
  // it under it, rather than black; a third quick tap lets the oldest go early. With motion turned down, one, as
  // nothing shows under it.
  const most = stage.classList.contains("still") ? 1 : 2;
  while (leaving.size >= most) letGo(leaving.keys().next().value);
  if (previous) {
    // It shrinks back from wherever it is: one tapped past while it is still sliding in would otherwise jump to its
    // place first.
    const now = getComputedStyle(previous).transform;
    previous.style.setProperty("--from", now && now !== "none" ? now : "none");
    previous.classList.remove("in", "back");
    previous.classList.add("out");
    previous.inert = true;
    previous.setAttribute("aria-hidden", "true");
    // Any still on its way out goes with it, once the next card has been in, whole, for a moment: taken off sooner, it
    // could vanish from under this one as it dims, where the next hasn't reached yet.
    for (const card of leaving.keys()) dropLater(card);
    dropLater(previous);
  }
  holder.append(fresh);
  current = fresh;
  shown = target;
  answered = false;
  elapsed = 0;
  frameAt = null;
  paintBars();
  // The clock before the sound, so that nothing the sound does holds the story up.
  schedule();
  // Not while paused: resume() sees to it, for whichever card he is on by then.
  if (touched && !paused) withSound((made) => made.play(songOf(cards[shown])));
}

function paintPause() {
  stage.classList.toggle("paused", paused);
  document.getElementById("pause").setAttribute("aria-label", paused ? "Play" : "Pause");
}

// Stops the clock and the sound, at once.
function pause() {
  if (paused) return;
  paused = true;
  paintPause();
  if (frame) cancelAnimationFrame(frame);
  frame = 0;
  frameAt = null;
  withSound((made) => made.pause());
}

// Starts them again where they were.
function resume() {
  if (!paused) return;
  paused = false;
  paintPause();
  frameAt = null;
  schedule();
  // He may have moved on while it was paused, which left the sound where it was.
  if (touched && shown >= 0) {
    withSound((made) => {
      made.play(songOf(cards[shown]));
      made.resume();
    });
  }
}

// What he does

// His first touch of the page, which is where sound starts and nowhere earlier.
function unlock() {
  if (touched) return;
  touched = true;
  withSound((made) => made.start());
}

// On a phone, the tap which starts the story also asks for the whole screen, so the browser's bars are
// out of the way; the phone's back gesture leaves it, and the story carries on. A computer's window is
// left as it is. Only a tap may ask, and a refusal (an iPhone's browser has no full screen) changes nothing.
function fillScreen() {
  const page = document.documentElement;
  if (document.fullscreenElement || typeof page.requestFullscreen !== "function") return;
  if (typeof globalThis.matchMedia !== "function" || !globalThis.matchMedia("(hover: none) and (pointer: coarse)").matches) return;
  page.requestFullscreen({ navigationUI: "hide" }).catch(() => {});
}

// A tap on a half of the story: on the right goes on, on the left goes back. The intro says "Tap to
// start", and there is nowhere back from it, so a tap on either half goes on.
function tapped(side) {
  const onIntro = cards[shown].kind === "intro";
  if (onIntro) fillScreen();
  unlock();
  if (side > 0 || onIntro) go(shown + 1, true);
  else go(shown - 1, false);
}

// A swipe or a key, which goes on or back by one card.
function moved(by) {
  unlock();
  go(shown + by, by > 0);
}

// A choice of the guess, from 0. Answered once, and then its own time runs and its song plays.
function choose(index) {
  if (shown < 0 || cards[shown].kind !== "guess" || answered) return;
  unlock();
  answered = true;
  elapsed = 0;
  frameAt = null;
  try {
    NovaWrappedCards.answer(current, index);
  } catch (error) {
    console.error("Wrapped: the answer couldn't be shown:", error && error.name);
  }
  paintBar(shown);
  schedule();
  if (touched && !paused) withSound((made) => made.play(songOf(cards[shown])));
}

// Saves the summary as a picture, if the page has the means, and says how it went for a moment: but not if he
// closed the share sheet, which is no news.
async function saveImage(button) {
  const summary = cards.find((card) => card.kind === "summary");
  const saver = globalThis.NovaWrappedImage;
  if (saving || !summary || !saver || typeof saver.save !== "function") return;
  saving = true;
  let result = "failed";
  try {
    result = await saver.save(summary, pictureAddress, story.key);
  } catch {
    result = "failed";
  }
  // He closed the share sheet: nothing went wrong, so nothing is said, the button is as it was, and he may press
  // it again.
  if (result === "cancelled") {
    button.textContent = "Save image";
    saving = false;
    return;
  }
  // "Shared" for the share sheet, which may have sent it anywhere, and "Saved" for a download.
  button.textContent = result === "shared" ? "Shared" : result === "saved" ? "Saved" : "Couldn't save it";
  setTimeout(() => {
    button.textContent = "Save image";
    saving = false;
  }, SAVED_SHOWN);
}

// The sound

// The sound for a Wrapped with songs, or null if the page has none. A sound which can tell which song is
// audible gets the chip to say it.
function makeSound(key) {
  const made = globalThis.NovaWrappedSound;
  if (!made || typeof made.create !== "function") return null;
  try {
    const one = made.create({ audio: new Audio(), address: (place) => clipAddress(key, place), storage: browserStorage() });
    if (one && typeof one.onSong === "function") one.onSong(paintChip);
    return one || null;
  } catch {
    return null;
  }
}

// Every call of the sound goes through here. The story must always go on, so one which fails drops the sound
// for good - its button and chip with it - and says only what kind of fault it was.
function withSound(call) {
  if (!sound) return;
  try {
    call(sound);
  } catch (error) {
    console.error("Wrapped: the sound failed, and the story goes on without it:", error && error.name);
    dropSound();
  }
}

// Lets the sound go, stopped if it will stop, and takes down the button and the chip which went with it.
function dropSound() {
  const gone = sound;
  sound = null;
  try {
    gone.pause();
  } catch {
    // It is no longer asked for anything, whether it stopped or not.
  }
  paintSound();
  paintChip(null);
}

// The sound button, there for a Wrapped with sound, and showing whether it is off.
function paintSound() {
  const button = document.getElementById("sound");
  let muted = false;
  withSound((made) => {
    muted = Boolean(made.muted());
  });
  button.hidden = !sound;
  button.classList.toggle("muted", muted);
  button.setAttribute("aria-label", muted ? "Unmute" : "Mute");
}

// The song chip: the title and artist of the song at `place` in the Wrapped's top songs, or hidden for none, for
// a song without a title, and for a page whose sound has gone. A song without an artist is its title alone.
function paintChip(place) {
  const song = Number.isInteger(place) && saved && Array.isArray(saved.top_tracks) ? saved.top_tracks[place] : null;
  const title = song ? plain(song.name) : null;
  const artist = song ? plain(song.artist) : null;
  document.getElementById("chip").hidden = title === null || !sound;
  if (title !== null) document.getElementById("chip-text").textContent = artist ? `${title} · ${artist}` : title;
}

// Listening for him

// Whether a key pressed on this is its own: a button, link or the like takes the space bar itself, but the
// halves of the story are only there to be tapped, and a space bar on one pauses.
function takesSpace(target) {
  if (!(target instanceof Element)) return false;
  return target.closest("button, a, summary") !== null && !target.classList.contains("tap");
}

function listen() {
  for (const [id, side] of [["back", -1], ["next", 1]]) {
    document.getElementById(id).addEventListener("click", () => {
      if (Date.now() >= ignoreClicksUntil) tapped(side);
    });
  }
  document.getElementById("pause").addEventListener("click", () => (paused ? resume() : pause()));
  document.getElementById("sound").addEventListener("click", () => {
    if (!sound) return;
    unlock();
    withSound((made) => made.setMuted(!made.muted()));
    paintSound();
  });

  // What's on a card which takes taps of its own: a choice of the guess, and the summary's two buttons.
  holder.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    const choice = target && target.closest("[data-choice]");
    const action = target && target.closest("[data-action]");
    if (choice) {
      choose(Number(choice.dataset.choice));
    } else if (action && action.dataset.action === "save") {
      saveImage(action);
    } else if (action && action.dataset.action === "again") {
      unlock();
      go(0, true);
    }
  });

  let down = null;
  stage.addEventListener("pointerdown", (event) => {
    down = event.isPrimary ? { x: event.clientX, y: event.clientY } : null;
  });
  stage.addEventListener("pointercancel", () => { down = null; });
  stage.addEventListener("pointerup", (event) => {
    if (!down || !event.isPrimary) return;
    const across = event.clientX - down.x;
    const upAndDown = event.clientY - down.y;
    down = null;
    if (Math.abs(across) >= SWIPE && Math.abs(across) > Math.abs(upAndDown)) {
      ignoreClicksUntil = Date.now() + AFTER_SWIPE;
      moved(across < 0 ? 1 : -1);
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const by = KEYS.get(event.key);
    if (by) {
      event.preventDefault();
      moved(by);
    } else if (event.key === "Home" || event.key === "End") {
      event.preventDefault();
      unlock();
      if (event.key === "Home") go(0, false);
      else go(cards.length - 1, true);
    } else if (event.key === " " && !takesSpace(event.target)) {
      event.preventDefault();
      // Held down, it repeats, which must not pause and play it again at the keyboard's pace.
      if (event.repeat) return;
      if (paused) resume();
      else pause();
    }
  });
  // Some browsers press a button on the space bar's release, whatever its press did.
  document.addEventListener("keyup", (event) => {
    const onAHalf = event.target instanceof Element && event.target.classList.contains("tap");
    if (event.key === " " && onAHalf) event.preventDefault();
  });

  // A page which is hidden - another app, a locked phone - is paused, sound and all, and goes on when it is
  // shown again, unless he had paused it himself.
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      if (!paused) {
        pausedByHiding = true;
        pause();
      }
    } else if (pausedByHiding) {
      pausedByHiding = false;
      resume();
    }
  });

  if (typeof reducedMotion.addEventListener === "function") {
    reducedMotion.addEventListener("change", () => {
      stage.classList.toggle("still", reducedMotion.matches);
      context.reduced = reducedMotion.matches;
    });
  }
}

// Making the story

// Where ?card= says to open: a card's number from 0 (the last, if it is further), or the first card of a
// kind. Null for anything else, and for no ?card= at all.
function openAt(wanted) {
  if (wanted === null) return null;
  if (/^\d{1,3}$/.test(wanted)) return Math.min(Number(wanted), cards.length - 1);
  const at = cards.findIndex((card) => card.kind === wanted);
  return at < 0 ? null : at;
}

function build(wrapped, keys, openingCard) {
  // The cards' script is the page's own, and a story can't be told without it.
  if (!globalThis.NovaWrappedCards || typeof globalThis.NovaWrappedCards.make !== "function") {
    throw new Error("The script which draws the cards isn't there.");
  }
  const made = NovaWrappedStory.story(wrapped, keys);
  saved = wrapped;
  story = made;
  cards = made.cards;
  context = {
    picture: (number) => (Number.isInteger(number) && number >= 0 ? pictureAddress(made.key, number) : null),
    reduced: reducedMotion.matches,
    others: made.others,
  };
  const startAt = openAt(openingCard);

  const track = document.getElementById("bars");
  bars = cards.map(() => {
    const bar = element("div", null, "bar");
    bar.append(element("span", null, "fill"));
    track.append(bar);
    return bar;
  });

  // The preview opens paused and silent: no sound is made for it at all.
  sound = made.hasSound && startAt === null ? makeSound(made.key) : null;
  paused = startAt !== null;
  stage.classList.toggle("still", reducedMotion.matches);
  document.title = `${made.label} Wrapped`;
  document.getElementById("message").hidden = true;
  stage.hidden = false;
  listen();
  paintPause();
  paintSound();
  go(startAt === null ? 0 : startAt, true);
}

// Says why there's no story, with a link onwards if there's somewhere to go.
function say(text, link, linkText) {
  document.getElementById("said").textContent = text;
  const onwards = document.getElementById("message-link");
  if (link) {
    onwards.href = link;
    onwards.textContent = linkText;
    onwards.hidden = false;
  }
}

async function start() {
  const params = new URLSearchParams(window.location.search);
  const key = params.get("key");
  let response;
  try {
    response = await fetch(key ? `${WRAPPED}?key=${encodeURIComponent(key)}` : WRAPPED,
      { cache: "no-store", credentials: "same-origin" });
  } catch {
    say("Nova can't be reached just now. Try again in a moment.");
    return;
  }
  // 401 through NPM without a login, 403 on the tailnet for a login not let in.
  if (response.status === 401 || response.status === 403) {
    say("Log in to Nova's page first, then open your Wrapped again.", "/", "Log in");
    return;
  }
  if (response.status === 404) {
    say("There's no Wrapped by that name.", "/wrapped", "See your newest");
    return;
  }
  let found = null;
  try {
    found = response.ok ? await response.json() : null;
  } catch {
    found = null;
  }
  if (!found) {
    say("Nova couldn't open your Wrapped just now. Try again in a moment.");
  } else if (!found.wrapped || typeof found.wrapped.key !== "string") {
    say("Your first Wrapped is made on the 1st of next month.");
  } else {
    try {
      build(found.wrapped, Array.isArray(found.keys) ? found.keys : [], params.get("card"));
    } catch (error) {
      // A script which didn't load, or a Wrapped which the story can't make anything of.
      console.error("Wrapped: the story couldn't be made:", error && error.name);
      stage.hidden = true;
      document.getElementById("message").hidden = false;
      say("Nova couldn't open your Wrapped just now. Try again in a moment.");
    }
  }
}

// Once every script of the page has run, and not while they are loading: the last of them may swap the
// two address functions above for its own, which has to be done before the first picture is asked for.
if (document.readyState === "complete") start();
else document.addEventListener("DOMContentLoaded", start);
