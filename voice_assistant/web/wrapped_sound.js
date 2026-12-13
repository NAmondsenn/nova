// The Wrapped's sound - see wrapped.js, which makes it for a Wrapped with songs and tells it which song each
// card wants, and voice_assistant/settings_page.py, which serves the clips.
//
// One audio element plays the clip of a song, a song being its place in the Wrapped's top songs, from 0.
// wrapped.js says which place the card shown wants, or null for none, and this sees that it is heard: a song
// which is already playing carries on across cards, and another fades the one playing out and then fades in,
// so that they run into each other and never cut. Nothing sounds before start(), which is called at his first
// touch of the page, as a phone allows no sound before one; pause() stops it at once, for the story's own
// pause; and he can mute it, which is kept on this device where storage allows.
//
// A clip which fails, or ends, or which the browser won't play, leaves its song silent and the story alone:
// the chip, which onSong() tells which song is audible, is only told there is none. A song which is over
// isn't asked for again by the cards which follow it with the same song, but the next song is.
//
// It sets one global, NovaWrappedSound, and touches nothing of the page but the audio element it is given and
// the storage and timers it is given or finds, so it can be tested with no page.

"use strict";

(() => {
  // Where his mute is kept, on this device only: "1" when muted, and nothing kept when not.
  const MUTED = "nova-wrapped-muted";

  // How loud a song plays, from 0 to 1.
  const LOUD = 0.9;

  // A fade is this many steps of this many milliseconds, from silence to LOUD or back: 450 in all.
  const STEPS = 9;
  const STEP_MS = 50;

  // The volume of a step of a fade, from 0 (silence) to STEPS (LOUD). Rounded, so that a step is 0.3 and not
  // 0.30000000000000004.
  const volumeAt = (step) => Math.round((LOUD * step * 1000) / STEPS) / 1000;

  // A place as a whole number from 0, or null for anything else: nothing.
  const placeOf = (value) => (Number.isInteger(value) && value >= 0 ? value : null);

  // The sound of one Wrapped. `audio` is its element, `address(place)` the address of a clip, `storage`
  // localStorage or null, and `every(call, ms)` and `stop(id)` the timers fades are made with, which a test
  // passes its own of.
  function create({ audio, address, storage = null, every = (call, ms) => setInterval(call, ms), stop = (id) => clearInterval(id) }) {
    // Whether his first touch has come, whether he has muted it, and whether the story is paused.
    let started = false;
    let isMuted = false;
    let isPaused = false;

    // The place the card shown wants, from 0, or null for none.
    let wanted = null;

    // The place whose clip the element holds, if any, and whether that clip is over, having failed or ended.
    let loaded = null;
    let finished = false;

    // Whether the element has been told to play, and whether it has begun.
    let sounding = false;
    let playing = false;

    // The fade: the step the volume is at, the step it is going to, what is done on getting there, and the
    // timer which takes the steps.
    let level = 0;
    let aim = 0;
    let arrived = null;
    let timer = null;

    // Each time the element is told to play, or stopped, so that a play() which has since been replaced has its
    // answer let go, as a browser breaks one which is stopped before it begins.
    let asked = 0;

    // The place the chip was last told, and the function which tells it.
    let told = null;
    let listener = null;

    try {
      isMuted = Boolean(storage) && storage.getItem(MUTED) === "1";
    } catch {
      // Storage which won't answer is no mute.
    }

    // Tells the chip which place is audible, when that has changed, or whenever for nothing after a clip has
    // gone wrong, so that the chip is always told then.
    function tell(place, always = false) {
      if (place === told && !always) return;
      told = place;
      if (!listener) return;
      try {
        listener(place);
      } catch {
        // The chip's fault is its own, and the song goes on.
      }
    }

    // The fade

    function stopTimer() {
      if (timer === null) return;
      stop(timer);
      timer = null;
    }

    function setLevel(step) {
      level = step;
      audio.volume = volumeAt(level);
    }

    function arrive() {
      stopTimer();
      const next = arrived;
      arrived = null;
      if (next) next();
    }

    function onStep() {
      if (level === aim) {
        arrive();
        return;
      }
      setLevel(level + (level < aim ? 1 : -1));
      if (level === aim) arrive();
    }

    // Takes the volume to a step, from where it is, a step at a time, and then does `then`. A fade already
    // going is turned round or carried on to the new step.
    function fade(to, then = null) {
      aim = to;
      arrived = then;
      if (level === aim) arrive();
      else if (timer === null) timer = every(onStep, STEP_MS);
    }

    // The element

    // Forgets what the element was told: no fade, no waiting play(), nothing sounding.
    function halt() {
      asked++;
      stopTimer();
      arrived = null;
      sounding = false;
      playing = false;
    }

    // Stops the element at once, if it was playing.
    function silence() {
      const was = sounding;
      halt();
      if (was) audio.pause();
    }

    // The clip held is over, or won't play: it is let be, silent, and the chip is told there is nothing. If
    // another song was wanted meanwhile, which this had been fading out for, it comes now.
    function lost() {
      if (loaded === null || finished) return;
      finished = true;
      silence();
      tell(null, true);
      settle();
    }

    // What the story wants heard now: the song the card wants, unless he has muted it.
    const goalOf = () => (isMuted ? null : wanted);

    // Tells the element to play what it holds. The song is audible, and the chip told, once the browser says
    // it has begun, and it fades in then, if it is still wanted.
    function begin() {
      const mine = ++asked;
      sounding = true;
      playing = false;
      let answer;
      try {
        answer = audio.play();
      } catch {
        lost();
        return;
      }
      if (answer && typeof answer.then === "function") {
        answer.then(() => began(mine), () => {
          if (mine === asked) lost();
        });
      } else {
        began(mine);
      }
    }

    // The browser has begun the clip, and settle() does what is wanted now. That may have changed while it took to
    // answer, by a mute, a nothing or another song, which settle() began to fade this clip out for (a clip resumed
    // is at its volume already): then it is a song on its way out, not the chip's, and the fade carries on.
    // Otherwise it fades in, and the chip is told.
    function began(mine) {
      if (mine !== asked) return;
      playing = true;
      settle();
    }

    // Has the element hold the clip of a place, silent, and begin it. The play comes in the same turn as the
    // call which asked, which a phone wants of the first one, as it comes from his tap.
    function load(place) {
      loaded = place;
      finished = false;
      try {
        audio.src = address(place);
        setLevel(0);
      } catch {
        lost();
        return;
      }
      begin();
    }

    // Brings the element to what is wanted, which is the song the card wants unless he has muted it. Nothing is
    // done before the first touch, or while paused: start() and resume() come back to this. A paused story holds
    // its song and the chip with it, but a muted one has no song to hold, nor has one paused while its song was on
    // its way out (see pause()).
    function settle() {
      if (!started) return;
      if (isPaused) {
        if (isMuted) tell(null);
        return;
      }
      const goal = goalOf();
      if (goal !== null && goal === loaded) {
        // Its own song is held: it carries on, unless it is over.
        if (finished) return;
        if (!sounding) {
          begin();
        } else if (playing) {
          // Audible, or about to be, and the chip's: it may have been on its way out, and told nothing since.
          tell(loaded);
          fade(STEPS);
        }
        return;
      }
      // Another song or none: what is heard is faded out first, and then this is done again.
      if (sounding && level > 0) {
        fade(0, () => {
          silence();
          settle();
        });
        return;
      }
      silence();
      if (goal !== null) load(goal);
      else tell(null);
    }

    // What the page calls

    function start() {
      started = true;
      settle();
    }

    function play(place) {
      wanted = placeOf(place);
      settle();
    }

    function pause() {
      // Nothing sounds before the first touch, so there is nothing to pause, and wrapped.js only resumes what it
      // paused after one: a pause held on to from before would keep the whole visit silent.
      if (!started) return;
      isPaused = true;
      // A song on its way out (muted, or another or none wanted) is gone with the pause, as its fade's end would
      // have had it: silent, so that it fades in from silence if it is wanted again, and not the chip's.
      const leaving = sounding && goalOf() !== loaded;
      halt();
      audio.pause();
      if (leaving) {
        setLevel(0);
        tell(null);
      }
    }

    function resume() {
      isPaused = false;
      settle();
    }

    function setMuted(on) {
      isMuted = Boolean(on);
      try {
        if (storage) {
          if (isMuted) storage.setItem(MUTED, "1");
          else storage.removeItem(MUTED);
        }
      } catch {
        // Storage which won't take it: muted for this visit only.
      }
      settle();
    }

    function onSong(call) {
      listener = typeof call === "function" ? call : null;
    }

    audio.addEventListener("error", lost);
    audio.addEventListener("ended", lost);

    return { start, play, pause, resume, muted: () => isMuted, setMuted, onSong };
  }

  globalThis.NovaWrappedSound = { create };
})();
