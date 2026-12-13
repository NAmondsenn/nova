// The Wrapped's story as words - see voice_assistant/web/wrapped_story.js.
//
// The script never touches the page, so it is run in a context of its own with none, as plans.js
// is, and NovaWrappedStory read off it. What it gives is copied out through JSON before it is
// compared, as arrays made in another context aren't equal to this one's, and only small arrays of
// strings and numbers are compared, never whole cards. Every name here is made up.

// Set before anything makes a Date: a zone well behind UTC, where a date read as midnight in UTC
// would be the evening of the day before.
process.env.TZ = "America/Los_Angeles";

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const SCRIPT = readFileSync(new URL("../../voice_assistant/web/wrapped_story.js", import.meta.url), "utf8");

const context = {};
vm.runInNewContext(SCRIPT, context);
const { story, minutesSaid, hourSaid, dateSaid, periodSaid, oneInEvery, choicesFor, songFor } = context.NovaWrappedStory;

const plain = (value) => JSON.parse(JSON.stringify(value));

// A story's cards by kind, and in order.
const kinds = (made) => made.cards.map((card) => card.kind);
const cardOf = (made, kind) => made.cards.find((card) => card.kind === kind);

// A made-up Wrapped as wrapped.py saves it, with whatever a test changes laid over it.

const ARTISTS = [
  { name: "Artist One", plays: 150, picture: 0 },
  { name: "Artist Two", plays: 120, picture: 1 },
  { name: "Artist Three", plays: 90, picture: 2 },
  { name: "Artist Four", plays: 60, picture: 3 },
  { name: "Artist Five", plays: 30, picture: 4 },
];
const NAMES = ARTISTS.map((one) => one.name);

// The top song is another artist's than the top artist's, as it is for most people. The top artist's
// best is the second, and the top album's is the fifth.
const SONGS = [
  { name: "Song One", artist: "Artist Two", plays: 40, album: "Album Two", song: "s1", picture: 5 },
  { name: "Song Two", artist: "Artist One", plays: 33, album: "Album Six", song: "s2", picture: 6 },
  { name: "Song Three", artist: "Artist Three", plays: 28, album: "Album Three", song: "s3", picture: 7 },
  { name: "Song Four", artist: "Artist Four", plays: 21, album: "Album Four", song: "s4", picture: 8 },
  { name: "Song Five", artist: "Artist One", plays: 15, album: "Album One", song: "s5", picture: 9 },
];

// The fifth song is on the first album, and so has its cover.
const ALBUMS = [
  { name: "Album One", artist: "Artist One", plays: 70, picture: 9 },
  { name: "Album Two", artist: "Artist Two", plays: 55, picture: 10 },
  { name: "Album Three", artist: "Artist Three", plays: 41, picture: 11 },
  { name: "Album Four", artist: "Artist Four", plays: 30, picture: 12 },
  { name: "Album Five", artist: "Artist Five", plays: 22, picture: 13 },
];

// The year's months, oldest first, each with its minutes and its top artist.
const MONTHS = [
  ["Dec 2025", 210, null], ["Jan 2026", 340, "Artist Two"], ["Feb 2026", 280, "Artist One"], ["Mar 2026", 300, null],
  ["Apr 2026", 450, "Artist One"], ["May 2026", 520, "Artist One"], ["Jun 2026", 610, "Artist Three"],
  ["Jul 2026", 480, "Artist One"], ["Aug 2026", 700, "Artist Two"], ["Sep 2026", 800, "Artist One"],
  ["Oct 2026", 1250, "Artist One"], ["Nov 2026", 900, "Artist Two"],
];

const copies = (list) => list.map((one) => ({ ...one }));

const pad = (number) => String(number).padStart(2, "0");

// SoulSync's days for one month, e.g. ("2026-11", 1, 30, (day) => 5): an entry for each from the first to the last.
const daysOf = (prefix, first, last, plays) => {
  const days = [];
  for (let day = first; day <= last; day++) days.push({ date: `${prefix}-${pad(day)}`, plays: plays(day) });
  return days;
};

// 24 counts, midnight first, with one tall hour.
const hoursPeaking = (peak, top) => Array.from({ length: 24 }, (_, hour) => (hour === peak ? top : 10 + hour));

// November 2026 begins on a Sunday, and its 19th is the busiest day.
const month = (changes = {}) => ({
  key: "2026-11",
  kind: "month",
  period: { start: "2026-11-01", end: "2026-11-30" },
  minutes: 5237,
  plays: 1482,
  artists: 14,
  albums: 18,
  tracks: 60,
  active_days: 30,
  longest_streak: 30,
  time_of_day: "an evening listener",
  peak_hour: 21,
  busiest_day: { date: "2026-11-19", plays: 90 },
  // There is no genre card: the Wrapped still has one, and the story leaves it be.
  top_genre: { name: "Genre One", percentage: 70 },
  top_artists: copies(ARTISTS),
  top_tracks: copies(SONGS),
  top_albums: copies(ALBUMS),
  days: daysOf("2026-11", 1, 30, (day) => (day === 19 ? 90 : 3 + (day % 4))),
  hours: hoursPeaking(21, 120),
  ...changes,
});

// A month with these days and, as wrapped.py names it, the busiest of them: the earliest with the most plays.
const withDays = (days, changes = {}) => {
  const most = Math.max(...days.map((day) => day.plays));
  const busiest = most > 0 ? days.find((day) => day.plays === most) : null;
  return month({ days, busiest_day: busiest && { date: busiest.date, plays: busiest.plays }, ...changes });
};

const year = (changes = {}) => ({
  key: "2026",
  kind: "year",
  period: { start: "2025-12-01", end: "2026-11-15" },
  minutes: 3000,
  plays: 900,
  artists: 30,
  albums: 40,
  tracks: 200,
  active_days: 90,
  longest_streak: 31,
  time_of_day: "an evening listener",
  peak_hour: 18,
  busiest_day: { date: "2026-11-13", plays: 30 },
  top_artists: copies(ARTISTS),
  top_tracks: copies(SONGS),
  top_albums: copies(ALBUMS),
  months: MONTHS.map(([label, minutes, top_artist]) => ({ label, minutes, top_artist })),
  discoveries: ["Six", "Seven", "Eight", "Nine", "Ten", "Eleven"].map((number, at) => ({ name: `Artist ${number}`, plays: 20 - at, picture: 14 + at })),
  hours: hoursPeaking(18, 300),
  ...changes,
});

// The same Wrapped as one saved before the story was redesigned: no days or hours, no song ids, and
// no covers for its songs and albums.
const old = (wrapped) => {
  const { days, hours, ...rest } = wrapped;
  return {
    ...rest,
    top_tracks: wrapped.top_tracks.map(({ name, artist, plays }) => ({ name, artist, plays })),
    top_albums: wrapped.top_albums.map(({ name, artist, plays }) => ({ name, artist, plays })),
  };
};

// The cards of a month and of a year, in order, and those of a month but for some.
const MONTH_CARDS = ["intro", "minutes", "days", "guess", "songs", "artist", "five", "album", "hour", "summary"];
const YEAR_CARDS = ["intro", "minutes", "months", "guess", "songs", "artist", "five", "new", "album", "hour", "summary"];
const allBut = (cards, ...gone) => cards.filter((kind) => !gone.includes(kind));

// The top songs, some with no id.
const without = (...places) => month({ top_tracks: SONGS.map((one, at) => (places.includes(at) ? { ...one, song: null } : { ...one })) });

// Top artists with these plays, named in order.
const artistsWith = (...plays) => plays.map((count, at) => ({ name: NAMES[at], plays: count, picture: at }));

// The top song with something changed, and the rest as they are.
const topSong = (changes) => month({ top_tracks: [{ ...SONGS[0], ...changes }, ...copies(SONGS.slice(1))] });

test("it only makes its functions: there's no page to touch", () => {
  assert.deepEqual(plain(Object.keys(context.NovaWrappedStory).sort()),
    ["choicesFor", "dateSaid", "hourSaid", "minutesSaid", "oneInEvery", "periodSaid", "songFor", "story"]);
});

test("a month has its ten cards in order", () => {
  const made = story(month(), ["2026-11"]);
  assert.deepEqual(plain(kinds(made)), MONTH_CARDS);
  assert.equal(made.key, "2026-11");
  assert.equal(made.kind, "month");
  assert.equal(made.label, "November 2026");
  assert.equal(made.hasSound, true);
});

test("a year has months instead of days, and new to you", () => {
  const made = story(year(), ["2026"]);
  assert.deepEqual(plain(kinds(made)), YEAR_CARDS);
  assert.equal(made.key, "2026");
  assert.equal(made.kind, "year");
  assert.equal(made.label, "2026");
  assert.equal(cardOf(made, "intro").pill, "2026");
  assert.equal(cardOf(made, "intro").line, "Your year in music. Tap to start.");
  assert.equal(cardOf(made, "summary").banner, "NOVA WRAPPED · 2026");
});

test("a month's cards are its own whatever else its Wrapped holds", () => {
  const made = story(month({ months: year().months, discoveries: year().discoveries }), []);
  assert.deepEqual(plain(kinds(made)), MONTH_CARDS);
  assert.deepEqual(plain(kinds(story(year({ days: month().days }), []))), YEAR_CARDS);
});

test("each card is shown for the time it is given, or waits", () => {
  const lengths = (made) => Object.fromEntries(made.cards.map((card) => [card.kind, card.length]));
  assert.deepEqual(lengths(story(month(), [])), {
    intro: null, minutes: 6500, days: 7000, guess: null, songs: 7500, artist: 8500, five: 7500, album: 7500, hour: 6500, summary: null,
  });
  assert.deepEqual(lengths(story(year(), [])), {
    intro: null, minutes: 6500, months: 7000, guess: null, songs: 7500, artist: 8500, five: 7500, new: 7000, album: 7500, hour: 6500, summary: null,
  });
});

test("a Wrapped saved before the change has no days card, no hour bars and no sound", () => {
  const made = story(old(month()), ["2026-11"]);
  assert.deepEqual(plain(kinds(made)), allBut(MONTH_CARDS, "days"));
  assert.equal(made.hasSound, false);
  assert.ok(made.cards.every((card) => card.song === null));
  assert.equal(cardOf(made, "guess").afterAnswer, null);
  // It still names its hour, with no bars to show it by and nothing to say of them.
  const hour = cardOf(made, "hour");
  assert.equal(hour.hour, "9pm");
  assert.equal(hour.bars, null);
  assert.equal(hour.line, null);
  // Its songs and albums have no covers.
  assert.ok(cardOf(made, "guess").choices.every((choice) => choice.picture === null));
  assert.deepEqual(plain(cardOf(made, "album").pictures), [null, null, null]);
  assert.deepEqual(plain(cardOf(made, "intro").covers), []);
  // A year from before the change plays through too.
  const oldYear = story(old(year()), ["2026"]);
  assert.deepEqual(plain(kinds(oldYear)), YEAR_CARDS);
  assert.equal(oldYear.hasSound, false);
  assert.equal(cardOf(oldYear, "hour").bars, null);
});

test("a Wrapped with almost nothing in it still has an intro and a summary", () => {
  assert.deepEqual(plain(kinds(story({ key: "2026-11", kind: "month" }, []))), ["intro", "summary"]);
  assert.deepEqual(plain(kinds(story({}, undefined))), ["intro", "summary"]);
  assert.deepEqual(plain(kinds(story(null, null))), ["intro", "summary"]);
  const summary = cardOf(story({ key: "2026", kind: "year" }, []), "summary");
  assert.deepEqual(plain([summary.artists, summary.songs, summary.stats]), [[], [], []]);
  // A key which isn't a month is its own label.
  assert.equal(story({ key: "2026-13", kind: "month" }, []).label, "2026-13");
  assert.equal(story({}, []).label, "");
});

test("a card whose figures aren't there is left out", () => {
  const left = (wrapped) => plain(kinds(story(wrapped, [])));
  assert.deepEqual(left(month({ minutes: null })), allBut(MONTH_CARDS, "minutes"));
  assert.deepEqual(left(month({ minutes: 0 })), allBut(MONTH_CARDS, "minutes"));
  assert.deepEqual(left(month({ minutes: undefined })), allBut(MONTH_CARDS, "minutes"));
  assert.deepEqual(left(month({ days: undefined })), allBut(MONTH_CARDS, "days"));
  assert.deepEqual(left(month({ days: [] })), allBut(MONTH_CARDS, "days"));
  assert.deepEqual(left(month({ top_tracks: [] })), allBut(MONTH_CARDS, "songs", "guess"));
  assert.deepEqual(left(month({ top_artists: [] })), allBut(MONTH_CARDS, "artist", "five"));
  assert.deepEqual(left(month({ top_albums: [] })), allBut(MONTH_CARDS, "album"));
  // One artist has a card of their own, and no top five.
  assert.deepEqual(left(month({ top_artists: copies(ARTISTS).slice(0, 1) })), allBut(MONTH_CARDS, "five"));
  assert.deepEqual(left(month({ peak_hour: null })), allBut(MONTH_CARDS, "hour"));
  assert.deepEqual(left(month({ peak_hour: undefined })), allBut(MONTH_CARDS, "hour"));
  // The year's own.
  assert.deepEqual(left(year({ months: undefined })), allBut(YEAR_CARDS, "months"));
  assert.deepEqual(left(year({ months: [] })), allBut(YEAR_CARDS, "months"));
  assert.deepEqual(left(year({ discoveries: [] })), allBut(YEAR_CARDS, "new"));
  assert.deepEqual(left(year({ discoveries: undefined })), allBut(YEAR_CARDS, "new"));
});

test("an hour outside 0 to 23, or not a whole number, leaves out the hour card", () => {
  for (const peak of [24, -1, 1.5, "21", true, NaN]) {
    assert.equal(kinds(story(month({ peak_hour: peak }), [])).includes("hour"), false, String(peak));
  }
  // Midnight is an hour, though 0 is falsy.
  assert.equal(cardOf(story(month({ peak_hour: 0 }), []), "hour").hour, "midnight");
});

test("junk in the lists is left out, and doesn't throw", () => {
  const made = story(month({
    top_tracks: [null, 5, "x", {}, { name: "Song One", plays: 3 }],
    top_artists: [null, 7, { name: "" }, { name: "Artist One", plays: 5 }],
    top_albums: [undefined, { name: "Album One" }],
    days: [null, 3, { date: "nonsense", plays: 4 }, { date: "2026-11-05", plays: "four" }, { date: "2026-02-30", plays: 4 }],
    hours: [1, 2, 3],
  }), ["2026-11", null, 7]);
  assert.deepEqual(plain(kinds(made)), ["intro", "minutes", "artist", "album", "hour", "summary"]);
  assert.equal(cardOf(made, "artist").name, "Artist One");
  const album = cardOf(made, "album");
  assert.equal(album.title, "Album One");
  assert.equal(album.line, null);
  assert.equal(album.panel, null);
  assert.equal(cardOf(made, "hour").bars, null);
});

test("the story doesn't change the Wrapped it is given", () => {
  const frozen = (value) => {
    if (value && typeof value === "object") Object.values(value).forEach(frozen);
    return Object.freeze(value);
  };
  assert.equal(story(frozen(month()), frozen(["2026-11", "2026-10"])).cards.length, 10);
  assert.equal(story(frozen(year()), frozen(["2026"])).cards.length, 11);
});

test("minutes are said in days, hours and minutes, the zero parts left out", () => {
  assert.equal(minutesSaid(5237), "That's 3 days, 15 hours and 17 minutes, back to back.");
  assert.equal(minutesSaid(917), "That's 15 hours and 17 minutes, back to back.");
  assert.equal(minutesSaid(1500), "That's 1 day and 1 hour, back to back.");
  assert.equal(minutesSaid(59), null);
  assert.equal(minutesSaid(60), "That's 1 hour, back to back.");
  assert.equal(minutesSaid(61), "That's 1 hour and 1 minute, back to back.");
  assert.equal(minutesSaid(1440), "That's 1 day, back to back.");
  assert.equal(minutesSaid(1441), "That's 1 day and 1 minute, back to back.");
  assert.equal(minutesSaid(3000), "That's 2 days and 2 hours, back to back.");
  assert.equal(minutesSaid(2881), "That's 2 days and 1 minute, back to back.");
  // A figure which isn't whole is rounded first.
  assert.equal(minutesSaid(59.6), "That's 1 hour, back to back.");
  assert.equal(minutesSaid(59.4), null);
  for (const nothing of [null, undefined, NaN, -5, "600", {}]) assert.equal(minutesSaid(nothing), null);
});

test("hours are said as people say them", () => {
  assert.deepEqual(plain([0, 1, 9, 11, 12, 13, 16, 23].map((hour) => hourSaid(hour))),
    ["midnight", "1am", "9am", "11am", "noon", "1pm", "4pm", "11pm"]);
  for (const outside of [24, -1, 1.5, "9", null, undefined]) assert.equal(hourSaid(outside), null);
});

test("dates are said with their weekday, whatever zone the phone is in", () => {
  assert.equal(dateSaid("2026-11-22"), "Sunday 22 November");
  assert.equal(dateSaid("2026-11-13"), "Friday 13 November");
  assert.equal(dateSaid("2026-01-01"), "Thursday 1 January");
  assert.equal(dateSaid("2026-12-31"), "Thursday 31 December");
  assert.equal(dateSaid("2028-02-29"), "Tuesday 29 February");
  // A day which isn't one, or isn't a date as the Wrapped writes it.
  for (const not of ["2026-02-30", "2027-02-29", "2026-13-01", "2026-11-5", "5 November", "", null, undefined, 20261105]) {
    assert.equal(dateSaid(not), null, String(not));
  }
});

test("a period is said as one month, as two, or as a year", () => {
  assert.equal(periodSaid({ start: "2026-11-01", end: "2026-11-30" }), "1 to 30 November");
  assert.equal(periodSaid({ start: "2026-11-03", end: "2026-12-02" }), "3 November to 2 December");
  // Thirty days which run on into the next year don't say it.
  assert.equal(periodSaid({ start: "2026-12-03", end: "2027-01-01" }), "3 December to 1 January");
  assert.equal(periodSaid({ start: "2026-01-31", end: "2026-03-01" }), "31 January to 1 March");
  // A year says its year, once if it's the same.
  assert.equal(periodSaid({ start: "2026-01-01", end: "2026-11-30" }), "1 January to 30 November 2026");
  assert.equal(periodSaid({ start: "2025-12-01", end: "2026-11-15" }), "1 December 2025 to 15 November 2026");
  for (const not of [null, undefined, {}, { start: "2026-11-01" }, { end: "2026-11-30" }, { start: "x", end: "2026-11-30" }]) {
    assert.equal(periodSaid(not), null);
  }
});

test("by a mile only at twice the second artist's plays", () => {
  const lines = (...plays) => plain(cardOf(story(month({ top_artists: artistsWith(...plays) }), []), "guess").lines);
  const rest = "But your top song was someone else's. Can you guess it?";
  assert.deepEqual(lines(100, 50, 40, 30, 20), ["Artist One was your top artist by a mile.", rest]);
  assert.deepEqual(lines(100, 51, 40, 30, 20), ["Artist One was your top artist.", rest]);
  assert.deepEqual(lines(101, 50), ["Artist One was your top artist by a mile.", rest]);
  // With no second artist there is nothing to be a mile ahead of.
  assert.deepEqual(lines(100), ["Artist One was your top artist.", rest]);
});

test("the top song is the top artist's when it names them among others", () => {
  const lines = (artist) => plain(cardOf(story(topSong({ artist }), []), "guess").lines);
  assert.deepEqual(lines("Artist One"), ["Can you guess your top song?"]);
  assert.deepEqual(lines("Artist Two, Artist One"), ["Can you guess your top song?"]);
  assert.deepEqual(lines("ARTIST ONE feat. Artist Two"), ["Can you guess your top song?"]);
  // Someone else's, as the song's own artist is there to say so.
  const someoneElse = ["Artist One was your top artist.", "But your top song was someone else's. Can you guess it?"];
  assert.deepEqual(lines("Artist Two"), someoneElse);
  assert.deepEqual(lines("Artist Three & Artist Four"), someoneElse);
  // A song with no artist saved is neither theirs nor known to be someone else's, so nothing is said of whose it is.
  assert.deepEqual(lines(null), ["Can you guess your top song?"]);
  assert.deepEqual(lines(undefined), ["Can you guess your top song?"]);
  assert.deepEqual(lines("  "), ["Can you guess your top song?"]);
  const { artist, ...unsigned } = SONGS[0];
  const guess = cardOf(story(month({ top_tracks: [unsigned, ...copies(SONGS).slice(1)] }), []), "guess");
  assert.deepEqual(plain(guess.lines), ["Can you guess your top song?"]);
  // It is still a guess, with its three choices.
  assert.equal(guess.choices.length, 3);
  // And with no top artist there is nobody to say it was someone else's.
  assert.deepEqual(plain(cardOf(story(month({ top_artists: [] }), []), "guess").lines), ["Can you guess your top song?"]);
});

test("the guess is left out for a tie at the top, or fewer than three songs", () => {
  const has = (tracks) => kinds(story(month({ top_tracks: tracks }), [])).includes("guess");
  assert.equal(has(copies(SONGS)), true);
  assert.equal(has(copies(SONGS).slice(0, 3)), true);
  assert.equal(has(copies(SONGS).slice(0, 2)), false);
  assert.equal(has(copies(SONGS).slice(0, 1)), false);
  assert.equal(has([]), false);
  // Two songs with the most plays have no one right answer.
  assert.equal(has([{ ...SONGS[0], plays: 33 }, ...copies(SONGS).slice(1)]), false);
  // A tie lower down is no matter.
  assert.equal(has([SONGS[0], SONGS[1], { ...SONGS[2], plays: 33 }, ...copies(SONGS).slice(3)]), true);
  assert.equal(choicesFor(month({ top_tracks: copies(SONGS).slice(0, 2) })), null);
  assert.equal(choicesFor(month({ top_tracks: [{ ...SONGS[0], plays: 33 }, ...copies(SONGS).slice(1)] })), null);
  // Three songs, one of which can't be shown, are two.
  assert.equal(choicesFor(month({ top_tracks: [SONGS[0], SONGS[1], { ...SONGS[2], name: null }] })), null);
});

test("the guess's choices are fixed by the key and always hold the right one", () => {
  const titles = (key) => plain(choicesFor(month({ key })).map((choice) => choice.title));
  // The sum of the key's character codes, mod 3, is where the right one goes: 345 gives 0, 344 gives 2, 202 gives 1.
  assert.deepEqual(titles("2026-11"), ["Song One", "Song Two", "Song Three"]);
  assert.deepEqual(titles("2026-10"), ["Song Two", "Song Three", "Song One"]);
  assert.deepEqual(titles("2026"), ["Song Two", "Song One", "Song Three"]);
  assert.deepEqual(titles("2026-11"), titles("2026-11"));
  for (const key of ["2026-11", "2026-10", "2026", "2025-12", "2027-01", "2026-02", ""]) {
    const choices = choicesFor(month({ key }));
    assert.equal(choices.length, 3, key);
    assert.equal(choices.filter((choice) => choice.right).length, 1, key);
    assert.equal(choices.find((choice) => choice.right).title, "Song One", key);
  }
  // Each choice has its title, artist and cover.
  assert.deepEqual(plain(choicesFor(month())[0]), { title: "Song One", artist: "Artist Two", picture: 5, right: true });
  assert.deepEqual(plain(choicesFor(month())[1]), { title: "Song Two", artist: "Artist One", picture: 6, right: false });
  // The card holds the same.
  assert.deepEqual(plain(cardOf(story(month(), []), "guess").choices.map((choice) => choice.title)), titles("2026-11"));
});

test("the guess's wrong choices are other artists' songs first, then in rank order", () => {
  const by = (...artists) => artists.map((artist, at) => ({ ...SONGS[at], artist }));
  const titles = (tracks) => plain(choicesFor(month({ top_tracks: tracks })).map((choice) => choice.title));
  // Only the fourth is by someone else than the top song's artist: it is picked first, and shown after the second.
  assert.deepEqual(titles(by("Artist One", "Artist One", "Artist One", "Artist Two", "Artist One")),
    ["Song One", "Song Two", "Song Four"]);
  // Case and spaces round a name make no other artist.
  assert.deepEqual(titles(by("Artist One", " artist one ", "ARTIST ONE", "Artist Two", "Artist One")),
    ["Song One", "Song Two", "Song Four"]);
  // Two other artists' songs are the two, the third and fourth here, and not the second, which is the top song's artist's.
  assert.deepEqual(titles(by("Artist One", "Artist One", "Artist Two", "Artist Three", "Artist Four")),
    ["Song One", "Song Three", "Song Four"]);
  // With nobody else's, the first two in rank order.
  assert.deepEqual(titles(by("Artist One", "Artist One", "Artist One", "Artist One", "Artist One")),
    ["Song One", "Song Two", "Song Three"]);
  // A song without an artist is nobody's, so another artist's.
  assert.deepEqual(titles(by("Artist One", "Artist One", "Artist One", null, "Artist One")),
    ["Song One", "Song Two", "Song Four"]);
});

test("the guess card has its question, verdicts and answer", () => {
  const guess = cardOf(story(month(), []), "guess");
  assert.equal(guess.pill, "Quick question");
  assert.deepEqual(plain(guess.lines), ["Artist One was your top artist.", "But your top song was someone else's. Can you guess it?"]);
  assert.deepEqual(plain(guess.verdicts), { right: "Nailed it.", wrong: "Close, but no." });
  assert.equal(guess.reveal, "Song One, 40 plays.");
  // What it says while it waits.
  assert.equal(guess.hint, "Tap your guess");
  assert.equal(guess.length, null);
  // Its song waits for the answer.
  assert.equal(guess.song, null);
  assert.equal(guess.afterAnswer, 0);
  assert.equal(cardOf(story(topSong({ plays: 1000 }), []), "guess").reveal, "Song One, 1,000 plays.");
});

test("one in every n only when it is nearly exact", () => {
  assert.equal(oneInEvery(1482, 150), "150 plays. One in every 10 songs you played.");
  assert.equal(oneInEvery(1000, 300), "300 plays, 30% of everything you played.");
  // Within 5% of a whole number of 2 or more: 2.1 is, and 1.9 and 2.2 are not.
  assert.equal(oneInEvery(210, 100), "100 plays. One in every 2 songs you played.");
  assert.equal(oneInEvery(190, 100), "100 plays, 53% of everything you played.");
  assert.equal(oneInEvery(220, 100), "100 plays, 45% of everything you played.");
  // Never "one in every 1".
  assert.equal(oneInEvery(300, 300), "300 plays, 100% of everything you played.");
  assert.equal(oneInEvery(140, 100), "100 plays, 71% of everything you played.");
  // Long runs of songs are said as figures are.
  assert.equal(oneInEvery(25000, 10), "10 plays. One in every 2,500 songs you played.");
  // Without a total, or one which can't be as there are more plays than it, only the plays.
  assert.equal(oneInEvery(null, 300), "300 plays.");
  assert.equal(oneInEvery(undefined, 300), "300 plays.");
  assert.equal(oneInEvery(0, 300), "300 plays.");
  assert.equal(oneInEvery(200, 300), "300 plays.");
  assert.equal(oneInEvery(null, 1), "1 play.");
  assert.equal(oneInEvery(1000, 1), "1 play. One in every 1,000 songs you played.");
  // Nothing to say without the plays.
  assert.equal(oneInEvery(1000, null), null);
  assert.equal(oneInEvery(1000, undefined), null);
});

test("the top artist card says how much of everything they played", () => {
  const artist = cardOf(story(month(), []), "artist");
  assert.equal(artist.tease, "Your top artist is...");
  assert.equal(artist.kicker, "Your top artist");
  assert.equal(artist.name, "Artist One");
  assert.equal(artist.line, "150 plays. One in every 10 songs you played.");
  assert.equal(artist.picture, 0);
  assert.equal(cardOf(story(month({ plays: undefined }), []), "artist").line, "150 plays.");
  assert.equal(cardOf(story(month({ plays: 800 }), []), "artist").line, "150 plays, 19% of everything you played.");
});

test("then everyone else only when the top artist beats the other four together", () => {
  const five = (...plays) => cardOf(story(month({ top_artists: artistsWith(...plays) }), []), "five");
  assert.equal(five(301, 120, 90, 60, 30).headline, "Artist One, then everyone else.");
  assert.equal(five(301, 120, 90, 60, 30).kicker, "Your top five");
  // As many as the rest is not more.
  assert.equal(five(300, 120, 90, 60, 30).headline, "Your top five");
  assert.equal(five(300, 120, 90, 60, 30).kicker, null);
  assert.equal(five(150, 120, 90, 60, 30).headline, "Your top five");
  // With fewer than five, the rest of them.
  assert.equal(five(50, 10).headline, "Artist One, then everyone else.");
  assert.equal(five(50, 49, 1).headline, "Your top five");
});

test("the top five says nothing of an artist whose plays it doesn't have", () => {
  const five = (...plays) => cardOf(story(month({ top_artists: artistsWith(...plays) }), []), "five");
  const hasFive = (...plays) => kinds(story(month({ top_artists: artistsWith(...plays) }), [])).includes("five");
  const drawn = (card) => plain(card.bubbles.map((bubble) => bubble.name));
  // With every artist's plays there, the top artist can be said to beat the rest, and all five are circles.
  assert.equal(five(301, 120, 90, 60, 30).headline, "Artist One, then everyone else.");
  assert.deepEqual(drawn(five(301, 120, 90, 60, 30)), NAMES);
  // With one missing, whichever it is, they can't be said to beat everyone: it isn't known they did. That one has
  // no circle either, and every circle there is has a size which is more than nothing and no more than the top's.
  for (const missing of [1, 2, 3, 4]) {
    const plays = [301, 120, 90, 60, 30];
    plays[missing] = null;
    const card = five(...plays);
    assert.equal(card.headline, "Your top five", String(missing));
    assert.equal(card.kicker, null, String(missing));
    assert.deepEqual(drawn(card), NAMES.filter((name, at) => at !== missing), String(missing));
    assert.ok(card.bubbles.every((bubble) => bubble.size > 0 && bubble.size <= 1), String(missing));
  }
  // Plays which aren't a count are not there, either.
  for (const odd of [undefined, "120", -5, NaN]) {
    const card = five(301, odd, 90, 60, 30);
    assert.equal(card.headline, "Your top five", String(odd));
    assert.equal(card.bubbles.length, 4, String(odd));
  }
  // An artist known to have played nothing leaves the name line true, but has no circle to be sized.
  const quiet = five(100, 50, 0);
  assert.equal(quiet.headline, "Artist One, then everyone else.");
  assert.deepEqual(drawn(quiet), ["Artist One", "Artist Two"]);
  assert.ok(quiet.bubbles.every((bubble) => bubble.size > 0));
  // The circles are sized against the top artist's plays: without them there is nothing to size by, so no card.
  assert.equal(hasFive(null, 120, 90, 60, 30), false);
  assert.equal(hasFive(undefined, 120, 90, 60, 30), false);
  assert.equal(hasFive(0, 0, 0), false);
  // Nor is there one with fewer than two circles to draw; with two there is.
  assert.equal(hasFive(100, null, null), false);
  assert.equal(hasFive(100, null), false);
  assert.equal(hasFive(100, 0), false);
  assert.equal(hasFive(100, 5), true);
  assert.equal(hasFive(100, null, 5), true);
  // The top artist still has their own card: their plays are only the circles' reference.
  assert.ok(kinds(story(month({ top_artists: artistsWith(null, 120, 90, 60, 30) }), [])).includes("artist"));
});

test("the top five are bubbles sized by the square root of their plays", () => {
  const five = cardOf(story(month(), []), "five");
  assert.equal(five.caption, "Circles sized by plays");
  assert.deepEqual(plain(five.bubbles.map((bubble) => [bubble.name, bubble.plays, bubble.picture])),
    ARTISTS.map((one) => [one.name, one.plays, one.picture]));
  assert.equal(five.bubbles[0].size, 1);
  ARTISTS.forEach((one, at) => assert.ok(Math.abs(five.bubbles[at].size - Math.sqrt(one.plays / ARTISTS[0].plays)) < 1e-12, one.name));
  // Two artists are enough, and the card holds only those there, and no more than five.
  assert.equal(cardOf(story(month({ top_artists: copies(ARTISTS).slice(0, 2) }), []), "five").bubbles.length, 2);
  assert.equal(cardOf(story(month({ top_artists: [...copies(ARTISTS), ...copies(ARTISTS)] }), []), "five").bubbles.length, 5);
});

test("the top songs are headed as the top songs, or the top song when there is one", () => {
  assert.equal(cardOf(story(month(), []), "songs").heading, "Your top songs");
  assert.equal(cardOf(story(month({ top_tracks: copies(SONGS).slice(0, 2) }), []), "songs").heading, "Your top songs");
  assert.equal(cardOf(story(month({ top_tracks: copies(SONGS).slice(0, 1) }), []), "songs").heading, "Your top song");
  // A song without a name isn't one of them to be counted.
  assert.equal(cardOf(story(month({ top_tracks: [{ ...SONGS[0] }, { ...SONGS[1], name: " " }] }), []), "songs").heading, "Your top song");
});

test("each of the top five says its plays, as a figure and in words", () => {
  const five = cardOf(story(month(), []), "five");
  assert.deepEqual(plain(five.bubbles.map((bubble) => bubble.figure)), ["150", "120", "90", "60", "30"]);
  assert.deepEqual(plain(five.bubbles.map((bubble) => bubble.said)), ["150 plays", "120 plays", "90 plays", "60 plays", "30 plays"]);
  // Thousands with their comma, and one play as one.
  const big = cardOf(story(month({ top_artists: artistsWith(2310, 1) }), []), "five");
  assert.deepEqual(plain(big.bubbles.map((bubble) => [bubble.figure, bubble.said])), [["2,310", "2,310 plays"], ["1", "1 play"]]);
});

test("the top songs: number one, a fan with it last, and the rest", () => {
  const songs = cardOf(story(month(), []), "songs");
  assert.equal(songs.kicker, "Number one");
  assert.equal(songs.title, "Song One");
  assert.equal(songs.line, "Artist Two · 40 plays");
  assert.equal(songs.picture, 5);
  assert.deepEqual(plain(songs.fan), [9, 8, 7, 6, 5]);
  assert.deepEqual(plain(songs.rest.map((one) => [one.place, one.title, one.line])), [
    [2, "Song Two", "Artist One · 33"], [3, "Song Three", "Artist Three · 28"],
    [4, "Song Four", "Artist Four · 21"], [5, "Song Five", "Artist One · 15"],
  ]);
  // With only two, only two. One play is one play.
  const two = cardOf(story(month({ top_tracks: [{ ...SONGS[0], plays: 1 }, SONGS[1]] }), []), "songs");
  assert.equal(two.line, "Artist Two · 1 play");
  assert.deepEqual(plain(two.fan), [6, 5]);
  assert.equal(two.rest.length, 1);
  // A song without an artist or plays has what it has; a title is text as it comes, never escaped here.
  const bare = cardOf(story(month({ top_tracks: [{ name: "<b>Song One</b>", plays: 4 }] }), []), "songs");
  assert.equal(bare.title, "<b>Song One</b>");
  assert.equal(bare.line, "4 plays");
  assert.equal(cardOf(story(month({ top_tracks: [{ name: "Song One", artist: "Artist One" }] }), []), "songs").line, "Artist One");
  assert.equal(cardOf(story(month({ top_tracks: [{ name: "Song One" }] }), []), "songs").line, null);
});

test("the top album's card, and the next two with their plays", () => {
  const album = cardOf(story(month(), []), "album");
  assert.equal(album.kicker, "Your top album");
  assert.equal(album.title, "Album One");
  assert.equal(album.line, "Artist One · 70 plays");
  assert.deepEqual(plain(album.pictures), [9, 10, 11]);
  assert.equal(album.panel, "Then Album Two, 55 plays, and Album Three, 41 plays.");
});

test("the top three albums by one artist, else the next two with their plays", () => {
  const panel = (albums) => cardOf(story(month({ top_albums: albums }), []), "album").panel;
  const by = (...artists) => artists.map((artist, at) => ({ ...ALBUMS[at], artist }));
  assert.equal(panel(by("Artist One", "Artist One", "Artist One")), "Artist One took your top three albums.");
  // Equal ignoring case and spaces, and said as the first has it.
  assert.equal(panel(by("Artist One", "artist one", " ARTIST  ONE ")), "Artist One took your top three albums.");
  // The fourth and fifth are no matter.
  assert.equal(panel([...by("Artist One", "Artist One", "Artist One"), ...copies(ALBUMS).slice(3)]), "Artist One took your top three albums.");
  assert.equal(panel(by("Artist One", "Artist One", "Artist Two")), "Then Album Two, 55 plays, and Album Three, 41 plays.");
  assert.equal(panel(by("Artist One", "Artist Two", "Artist One")), "Then Album Two, 55 plays, and Album Three, 41 plays.");
  assert.equal(panel(copies(ALBUMS)), "Then Album Two, 55 plays, and Album Three, 41 plays.");
  // Albums with no artist aren't by one.
  assert.equal(panel(by(null, null, null)), "Then Album Two, 55 plays, and Album Three, 41 plays.");
  // With fewer than three albums, only those there; two by one artist aren't the top three.
  assert.equal(panel(copies(ALBUMS).slice(0, 2)), "Then Album Two, 55 plays.");
  assert.equal(panel(by("Artist One", "Artist One")), "Then Album Two, 55 plays.");
  assert.equal(panel(copies(ALBUMS).slice(0, 1)), null);
  assert.deepEqual(plain(cardOf(story(month({ top_albums: copies(ALBUMS).slice(0, 2) }), []), "album").pictures), [9, 10]);
  assert.deepEqual(plain(cardOf(story(month({ top_albums: copies(ALBUMS).slice(0, 1) }), []), "album").pictures), [9]);
  // The plays of one which hasn't any aren't made up.
  assert.equal(panel([ALBUMS[0], { name: "Album Two", artist: "Artist Two" }, { name: "Album Three", artist: "Artist Three" }]),
    "Then Album Two and Album Three.");
  assert.equal(panel([ALBUMS[0], { name: "Album Two", artist: "Artist Two" }]), "Then Album Two.");
});

test("days: not one day off, or n of m; levels 1 to 5; days outside the window are not counted", () => {
  const days = (wrapped) => cardOf(story(wrapped, []), "days");
  const tiles = (card) => card.cells.filter((cell) => !cell.blank);
  assert.equal(days(month()).headline, "Not one day off.");
  // Said over it only then: a month with a day off wasn't every single day.
  assert.equal(days(month()).kicker, "Every single day");
  // The calendar's heads, Monday first.
  assert.deepEqual(plain(days(month()).weekdays), ["M", "T", "W", "T", "F", "S", "S"]);
  // Three days with no plays: 27 of 30.
  assert.equal(days(withDays(daysOf("2026-11", 1, 30, (day) => (day % 10 === 0 ? 0 : 4)))).headline, "27 of 30 days with music.");
  assert.equal(days(withDays(daysOf("2026-11", 1, 30, (day) => (day % 10 === 0 ? 0 : 4)))).kicker, null);
  // Made late, its window starts on the 3rd: the 1st and 2nd are not counted, so they are not days off.
  const late = days(withDays(daysOf("2026-11", 3, 30, () => 4), { period: { start: "2026-11-03", end: "2026-12-02" } }));
  assert.equal(late.headline, "Not one day off.");
  assert.equal(late.kicker, "Every single day");
  assert.deepEqual(plain(tiles(late).slice(0, 4).map((cell) => cell.level)), [null, null, 5, 5]);
  assert.equal(tiles(late).length, 30);
  assert.equal(days(withDays(daysOf("2026-11", 3, 30, (day) => (day === 9 ? 0 : 4)))).headline, "27 of 28 days with music.");
  assert.equal(days(withDays(daysOf("2026-11", 29, 30, (day) => (day === 29 ? 0 : 4)))).headline, "1 of 2 days with music.");
  assert.equal(days(withDays(daysOf("2026-11", 30, 30, () => 0))).headline, "0 of 1 day with music.");
  // Five steps from the busiest day down, rounded up; none is none.
  const levels = tiles(days(withDays(daysOf("2026-11", 1, 11, (day) => 11 - day)))).map((cell) => cell.level);
  assert.deepEqual(plain(levels.slice(0, 11)), [5, 5, 4, 4, 3, 3, 2, 2, 1, 1, 0]);
  // And the days of the month it has no days for are not counted.
  assert.ok(levels.slice(11).every((level) => level === null));
  assert.equal(levels.length, 30);
});

test("the busiest day is ringed and said, and only if it is one of the tiles", () => {
  const days = (wrapped) => cardOf(story(wrapped, []), "days");
  const ringed = (card) => plain(card.cells.filter((cell) => cell.biggest).map((cell) => cell.day));
  const busy = days(month());
  assert.deepEqual(ringed(busy), [19]);
  assert.equal(busy.biggest, "90 plays on Thursday 19 November, your biggest day.");
  // The same, as its figure and the words after it, which the card sets apart.
  assert.deepEqual(plain(busy.biggestParts), { figure: "90", words: "plays on Thursday 19 November, your biggest day." });
  const thousand = days(withDays(daysOf("2026-11", 1, 30, (day) => (day === 19 ? 1200 : 3))));
  assert.deepEqual(plain(thousand.biggestParts), { figure: "1,200", words: "plays on Thursday 19 November, your biggest day." });
  assert.ok(busy.cells.filter((cell) => !cell.blank).every((cell) => typeof cell.biggest === "boolean"));
  // A month whose days all had none has no busiest day: no ring and nothing said.
  const quiet = days(withDays(daysOf("2026-11", 1, 30, () => 0)));
  assert.deepEqual(ringed(quiet), []);
  assert.equal(quiet.biggest, null);
  assert.equal(quiet.biggestParts, null);
  assert.equal(quiet.headline, "0 of 30 days with music.");
  // A day which isn't one of the tiles isn't ringed, nor said.
  const outside = days(month({ busiest_day: { date: "2026-12-01", plays: 90 } }));
  assert.deepEqual(ringed(outside), []);
  assert.equal(outside.biggest, null);
  assert.equal(outside.biggestParts, null);
  assert.equal(days(month({ busiest_day: null })).biggest, null);
  assert.equal(days(month({ busiest_day: null })).biggestParts, null);
  assert.equal(days(month({ busiest_day: undefined })).biggest, null);
  // Ringed, but with no plays saved for it: nothing said of it, whole or in parts.
  const unsaid = days(month({ busiest_day: { date: "2026-11-19" } }));
  assert.deepEqual(ringed(unsaid), [19]);
  assert.equal(unsaid.biggest, null);
  assert.equal(unsaid.biggestParts, null);
  // One play is said as one.
  const one = days(withDays(daysOf("2026-11", 1, 30, (day) => (day === 2 ? 1 : 0))));
  assert.equal(one.biggest, "1 play on Monday 2 November, your biggest day.");
  assert.deepEqual(plain(one.biggestParts), { figure: "1", words: "play on Monday 2 November, your biggest day." });
});

test("a month starting on a Sunday opens with six blanks", () => {
  const cells = (key, last) => cardOf(story(month({ key, days: daysOf(key, 1, last, () => 3) }), []), "days").cells;
  const blanks = (list) => list.findIndex((cell) => !cell.blank);
  const numbers = (list) => plain(list.filter((cell) => !cell.blank).map((cell) => cell.day));
  const november = cells("2026-11", 30);
  assert.equal(blanks(november), 6);
  assert.equal(november.length, 36);
  assert.deepEqual(plain(november[0]), { blank: true });
  assert.deepEqual(plain(november[6]), { day: 1, level: 5, biggest: false });
  assert.equal(numbers(november).length, 30);
  // June 2026 starts on a Monday, February 2026 on a Sunday, February 2028 on a Tuesday, and January 2026 on a Thursday.
  assert.equal(blanks(cells("2026-06", 30)), 0);
  assert.equal(blanks(cells("2026-02", 28)), 6);
  assert.equal(cells("2026-02", 28).length, 34);
  assert.equal(blanks(cells("2028-02", 29)), 1);
  assert.deepEqual([numbers(cells("2028-02", 29))[0], numbers(cells("2028-02", 29)).length], [1, 29]);
  assert.equal(blanks(cells("2026-01", 31)), 3);
  assert.equal(numbers(cells("2026-01", 31)).length, 31);
  // A month is as long as it is: the 30th of February isn't a tile, whatever the days say.
  assert.equal(numbers(cells("2026-02", 31)).length, 28);
});

test("days of other months, or not a date, are not the month's", () => {
  const made = story(month({ days: [...daysOf("2026-10", 25, 31, () => 9), ...daysOf("2026-11", 1, 3, () => 2),
    { date: "2026-11-04" }, { date: "2026-11-05", plays: -1 }, ...daysOf("2026-12", 1, 3, () => 9)] }), []);
  const days = cardOf(made, "days");
  assert.deepEqual(plain(days.cells.filter((cell) => !cell.blank).slice(0, 5).map((cell) => cell.level)), [5, 5, 5, null, null]);
  assert.equal(days.headline, "Not one day off.");
  // A key which isn't a month has no calendar to put them in.
  assert.equal(kinds(story(month({ key: "2026" }), [])).includes("days"), false);
});

test("the months card has a bar for each month, the biggest bright", () => {
  const months = cardOf(story(year(), []), "months");
  assert.equal(months.bars.length, 12);
  assert.deepEqual(plain(months.bars.slice(0, 2).map((bar) => [bar.label, bar.minutes, bar.artist, bar.biggest])),
    [["Dec 2025", 210, null, false], ["Jan 2026", 340, "Artist Two", false]]);
  assert.equal(months.bars.filter((bar) => bar.biggest).length, 1);
  assert.equal(months.bars.find((bar) => bar.biggest).label, "Oct 2026");
  assert.equal(months.biggest, "Your biggest month: Oct 2026, 1,250 minutes.");
  assert.equal(months.day, "Your biggest day: Friday 13 November, 30 plays.");
  // What it says over the bars, and each bar's minutes as they are said.
  assert.equal(months.kicker, "Month by month");
  assert.deepEqual(plain(months.bars.map((bar) => bar.said).slice(9)), ["800 minutes", "1,250 minutes", "900 minutes"]);
  const single = cardOf(story(year({ months: [{ label: "Oct 2026", minutes: 1 }, { label: "Nov 2026", minutes: 0 }] }), []), "months");
  assert.deepEqual(plain(single.bars.map((bar) => bar.said)), ["1 minute", "0 minutes"]);
  // The earliest of a tie is the biggest.
  const tied = cardOf(story(year({ months: [{ label: "Oct 2026", minutes: 5 }, { label: "Nov 2026", minutes: 5 }] }), []), "months");
  assert.deepEqual(plain(tied.bars.map((bar) => bar.biggest)), [true, false]);
  assert.equal(tied.biggest, "Your biggest month: Oct 2026, 5 minutes.");
  assert.equal(cardOf(story(year({ months: [{ label: "Oct 2026", minutes: 1 }] }), []), "months").biggest, "Your biggest month: Oct 2026, 1 minute.");
  // No month with any minutes has no biggest, nor says one; the bars are still there, a month of none is 0, and
  // one with no label isn't there.
  const none = cardOf(story(year({ months: [{ label: "Oct 2026", minutes: 0 }, { label: "Nov 2026", minutes: 0 }, { minutes: 9 }] }), []), "months");
  assert.deepEqual(plain(none.bars.map((bar) => bar.minutes)), [0, 0]);
  assert.equal(none.biggest, null);
  assert.ok(none.bars.every((bar) => bar.biggest === false));
  // No busiest day, or no plays for it, no sentence of it.
  assert.equal(cardOf(story(year({ busiest_day: null }), []), "months").day, null);
  assert.equal(cardOf(story(year({ busiest_day: { date: "2026-11-13" } }), []), "months").day, null);
  assert.equal(cardOf(story(year({ busiest_day: { date: "nonsense", plays: 4 } }), []), "months").day, null);
});

test("a month whose minutes aren't there is not a month of none, and no biggest month is said without it", () => {
  const months = (list) => cardOf(story(year({ months: list }), []), "months");
  // Every month's minutes there: the biggest is said and bright, and a month of 0 is one of them.
  const full = months([{ label: "Oct 2026", minutes: 700 }, { label: "Nov 2026", minutes: 0 }, { label: "Dec 2026", minutes: 300 }]);
  assert.deepEqual(plain(full.bars.map((bar) => bar.minutes)), [700, 0, 300]);
  assert.deepEqual(plain(full.bars.map((bar) => bar.biggest)), [true, false, false]);
  assert.equal(full.biggest, "Your biggest month: Oct 2026, 700 minutes.");
  // One missing, whichever it is, whatever it is instead: its bar keeps null, which is not 0, and no month can be said
  // to be the biggest, or made bright, as the one without its minutes may be.
  for (const missing of [undefined, null, "700", -1, NaN]) {
    for (const at of [0, 1, 2]) {
      const list = [{ label: "Oct 2026", minutes: 700 }, { label: "Nov 2026", minutes: 500 }, { label: "Dec 2026", minutes: 300 }];
      list[at] = { ...list[at], minutes: missing };
      const gap = months(list);
      assert.equal(gap.bars.length, 3);
      assert.equal(gap.bars[at].minutes, null, `${at} ${String(missing)}`);
      assert.equal(gap.biggest, null, `${at} ${String(missing)}`);
      assert.ok(gap.bars.every((bar) => bar.biggest === false), `${at} ${String(missing)}`);
      // The others keep what they have.
      assert.deepEqual(plain(gap.bars.filter((bar, other) => other !== at).map((bar) => bar.minutes)),
        [700, 500, 300].filter((minutes, other) => other !== at));
    }
  }
  // None of them there.
  const bare = months([{ label: "Oct 2026" }, { label: "Nov 2026" }]);
  assert.deepEqual(plain(bare.bars.map((bar) => bar.label)), ["Oct 2026", "Nov 2026"]);
  assert.equal(bare.bars[0].minutes, null);
  assert.equal(bare.bars[1].minutes, null);
  // Nothing is said of minutes which aren't there.
  assert.equal(bare.bars[0].said, null);
  assert.equal(bare.biggest, null);
  // The busiest day doesn't depend on them.
  assert.equal(bare.day, "Your biggest day: Friday 13 November, 30 plays.");
});

test("new to you has up to five of the year's discoveries", () => {
  const found = cardOf(story(year(), []), "new");
  assert.equal(found.headline, "New to you this year");
  assert.equal(found.artists.length, 5);
  assert.deepEqual(plain(found.artists[0]), { name: "Artist Six", plays: 20, picture: 14, said: "20 plays" });
  const thin = cardOf(story(year({ discoveries: [{ name: "Artist Six" }, { plays: 4 }] }), []), "new");
  assert.deepEqual(plain(thin.artists), [{ name: "Artist Six", plays: null, picture: null, said: null }]);
  // Their plays said as figures are, and one as one.
  const said = cardOf(story(year({ discoveries: [{ name: "Artist Six", plays: 1250 }, { name: "Artist Seven", plays: 1 }] }), []), "new");
  assert.deepEqual(plain(said.artists.map((one) => one.said)), ["1,250 plays", "1 play"]);
});

test("the intro names the month, its real dates and up to eight distinct covers", () => {
  const intro = cardOf(story(month(), []), "intro");
  assert.equal(intro.pill, "November 2026");
  assert.equal(intro.dates, "1 to 30 November");
  assert.equal(intro.line, "Your month in music. Tap to start.");
  // The name of it, a word to a line.
  assert.deepEqual(plain(intro.title), ["Nova", "Wrapped"]);
  assert.deepEqual(plain(cardOf(story(year(), []), "intro").title), ["Nova", "Wrapped"]);
  // The songs' first, then the albums', each cover once: the fifth song is on the first album.
  assert.deepEqual(plain(intro.covers), [5, 6, 7, 8, 9, 10, 11, 12]);
  assert.equal(cardOf(story(month({ period: { start: "2026-11-03", end: "2026-12-02" } }), []), "intro").dates, "3 November to 2 December");
  assert.equal(cardOf(story(month({ period: null }), []), "intro").dates, null);
  assert.equal(cardOf(story(year(), []), "intro").dates, "1 December 2025 to 15 November 2026");
  // Fewer covers than eight are as many as there are.
  const few = story(month({ top_tracks: copies(SONGS).slice(0, 1), top_albums: copies(ALBUMS).slice(0, 2) }), []);
  assert.deepEqual(plain(cardOf(few, "intro").covers), [5, 9, 10]);
});

test("the minutes card says the figure, the sentence and three tiles", () => {
  const minutes = cardOf(story(month(), []), "minutes");
  // Said over the figure, of the month or the year.
  assert.equal(minutes.kicker, "This month you played");
  assert.equal(cardOf(story(year(), []), "minutes").kicker, "This year you played");
  assert.equal(minutes.figure, "5,237");
  assert.equal(minutes.label, "minutes of music");
  assert.equal(minutes.sentence, "That's 3 days, 15 hours and 17 minutes, back to back.");
  assert.deepEqual(plain(minutes.tiles), [{ figure: "1,482", label: "plays" }, { figure: "60", label: "songs" }, { figure: "14", label: "artists" }]);
  // One of each.
  const one = cardOf(story(month({ plays: 1, tracks: 1, artists: 1 }), []), "minutes");
  assert.deepEqual(plain(one.tiles.map((tile) => `${tile.figure} ${tile.label}`)), ["1 play", "1 song", "1 artist"]);
  // Under an hour has no sentence, and a figure which isn't there has no tile.
  const short = cardOf(story(month({ minutes: 45, artists: undefined, tracks: null }), []), "minutes");
  assert.equal(short.figure, "45");
  assert.equal(short.sentence, null);
  assert.deepEqual(plain(short.tiles.map((tile) => tile.label)), ["plays"]);
  assert.equal(cardOf(story(month({ minutes: 1 }), []), "minutes").label, "minute of music");
});

test("the hour card says the hour and the listener, with a bar for each hour", () => {
  const hour = cardOf(story(month(), []), "hour");
  assert.equal(hour.kicker, "Your music peaked at");
  assert.equal(hour.hour, "9pm");
  assert.equal(hour.listener, "An evening listener.");
  assert.equal(hour.line, "That's the hour you pressed play the most.");
  assert.equal(hour.bars.length, 24);
  // The peak hour is the tallest bar, the others by their share of it.
  assert.deepEqual(plain(hour.bars.map((bar, at) => (bar.peak ? at : -1)).filter((at) => at >= 0)), [21]);
  assert.equal(hour.bars[21].height, 1);
  assert.equal(hour.bars[0].height, 10 / 120);
  assert.equal(hour.bars[23].height, 33 / 120);
  // Other times of day, said as they come; midday is noon.
  const owl = cardOf(story(month({ time_of_day: "a night owl", peak_hour: 12 }), []), "hour");
  assert.equal(owl.listener, "A night owl.");
  assert.equal(owl.hour, "noon");
  assert.equal(cardOf(story(month({ time_of_day: undefined }), []), "hour").listener, null);
  assert.equal(cardOf(story(month({ time_of_day: "  " }), []), "hour").listener, null);
  assert.equal(cardOf(story(month({ time_of_day: 5 }), []), "hour").listener, null);
  // Hours which aren't 24 counts are no bars, and nothing said of them.
  for (const hours of [[1, 2, 3], undefined, null, hoursPeaking(21, 120).slice(1), hoursPeaking(21, 120).map(String), "x"]) {
    const bare = cardOf(story(month({ hours }), []), "hour");
    assert.equal(bare.bars, null);
    assert.equal(bare.line, null);
    assert.equal(bare.hour, "9pm");
  }
  // A week of no plays at all is bars of no height, not of NaN.
  const flat = cardOf(story(month({ hours: new Array(24).fill(0) }), []), "hour");
  assert.deepEqual(plain(flat.bars.map((bar) => bar.height)), new Array(24).fill(0));
});

test("the hour's bars say what they show, and only when there are bars", () => {
  assert.equal(cardOf(story(month(), []), "hour").barsLabel, "Plays in each hour of the day, from midnight");
  assert.equal(cardOf(story(month({ hours: undefined }), []), "hour").barsLabel, null);
  assert.equal(cardOf(story(old(year()), []), "hour").barsLabel, null);
});

test("the summary has the banner, the top five of each, and the figures which are there", () => {
  const summary = cardOf(story(month(), []), "summary");
  assert.equal(summary.banner, "NOVA WRAPPED · NOVEMBER 2026");
  assert.equal(summary.picture, 0);
  assert.deepEqual(plain(summary.artists), NAMES);
  assert.deepEqual(plain(summary.songs), ["Song One", "Song Two", "Song Three", "Song Four", "Song Five"]);
  assert.deepEqual(plain(summary.stats), [
    { key: "minutes", label: "Minutes", value: "5,237" }, { key: "album", label: "Top album", value: "Album One" },
    { key: "hour", label: "Peak hour", value: "9pm" },
  ]);
  // Each only when it is there.
  const bare = cardOf(story(month({ minutes: null, top_albums: [], peak_hour: null }), []), "summary");
  assert.deepEqual(plain(bare.stats), []);
  assert.deepEqual(plain(cardOf(story(month({ top_albums: [] }), []), "summary").stats.map((stat) => stat.label)), ["Minutes", "Peak hour"]);
  assert.equal(cardOf(story(month({ peak_hour: 0 }), []), "summary").stats[2].value, "midnight");
  assert.equal(cardOf(story(year(), []), "summary").banner, "NOVA WRAPPED · 2026");
});

test("the summary's lists and its links to the others are headed, and each figure says which it is", () => {
  const summary = cardOf(story(month(), []), "summary");
  assert.deepEqual(plain(summary.labels), { artists: "Top artists", songs: "Top songs", others: "Your other Wrapped" });
  // A figure keeps its key when another is left out, so that the page knows which it is drawing.
  const keys = (wrapped) => plain(cardOf(story(wrapped, []), "summary").stats.map((stat) => stat.key));
  assert.deepEqual(keys(month({ top_albums: [] })), ["minutes", "hour"]);
  assert.deepEqual(keys(month({ minutes: null })), ["album", "hour"]);
  assert.deepEqual(keys(month({ peak_hour: null })), ["minutes", "album"]);
});

test("each card's song follows the table, and a song without an id falls to the next", () => {
  const places = (wrapped) => Object.fromEntries(story(wrapped, []).cards.map((card) => [card.kind, card.song]));
  // The top artist's best is the second song, and the top album's the fifth.
  assert.deepEqual(places(month()), {
    intro: 1, minutes: 1, days: 1, guess: null, songs: 0, artist: 1, five: 2, album: 4, hour: 4, summary: 0,
  });
  assert.deepEqual(places(year()), {
    intro: 1, minutes: 1, months: 1, guess: null, songs: 0, artist: 1, five: 2, new: 2, album: 4, hour: 4, summary: 0,
  });
  // The guess's is for after the answer.
  assert.equal(songFor("guess", month()), 0);
  assert.equal(cardOf(story(month(), []), "guess").afterAnswer, 0);
  assert.equal(songFor("intro", month()), 1);
  assert.equal(songFor("nonsense", month()), null);
  assert.equal(songFor("constructor", month()), null);
  // A song with no id isn't played: the next place with one, and round again after the last.
  assert.equal(songFor("intro", without(1)), 2);
  assert.equal(songFor("intro", without(1, 2)), 3);
  assert.equal(songFor("intro", without(1, 2, 3)), 4);
  assert.equal(songFor("intro", without(1, 2, 3, 4)), 0);
  assert.equal(songFor("hour", without(4)), 0);
  assert.equal(songFor("hour", without(4, 0)), 1);
  assert.equal(songFor("songs", without(0)), 1);
  assert.equal(songFor("summary", without(0, 1, 2, 3)), 4);
  assert.equal(songFor("five", without(2, 3, 4, 0)), 1);
  assert.deepEqual(plain(Object.values(places(without(0, 1)))), [2, 2, 2, null, 2, 4, 2, 4, 4, 2]);
  // None has an id: no sound at all.
  const silent = without(0, 1, 2, 3, 4);
  assert.equal(story(silent, []).hasSound, false);
  for (const kind of ["intro", "minutes", "days", "months", "guess", "songs", "artist", "five", "new", "album", "hour", "summary"]) {
    assert.equal(songFor(kind, silent), null, kind);
  }
  // One is enough for the sound, and every card plays it.
  const one = without(0, 1, 3, 4);
  assert.equal(story(one, []).hasSound, true);
  assert.ok(story(one, []).cards.every((card) => card.kind === "guess" || card.song === 2));
  // An id which is empty, or isn't there, isn't one.
  assert.equal(story(month({ top_tracks: SONGS.map((one) => ({ ...one, song: "" })) }), []).hasSound, false);
  assert.equal(story(month({ top_tracks: SONGS.map(({ name, artist, plays }) => ({ name, artist, plays })) }), []).hasSound, false);
});

test("the artist's song is the first with an id which names them, else the third", () => {
  // The second song is the top artist's, and the fifth too: the first with an id.
  assert.equal(songFor("artist", month()), 1);
  assert.equal(songFor("artist", without(1)), 4);
  // None names them: the third song, or the next with an id.
  assert.equal(songFor("artist", without(1, 4)), 2);
  assert.equal(songFor("artist", without(1, 2, 4)), 3);
  assert.equal(songFor("artist", without(1, 2, 3, 4)), 0);
  // Naming them among others counts, as it does for the guess, and case doesn't matter.
  const among = month({ top_tracks: [{ ...SONGS[0] }, { ...SONGS[1], artist: "Artist Two" }, { ...SONGS[2], artist: "artist THREE, ARTIST one" },
    { ...SONGS[3] }, { ...SONGS[4], artist: "Artist Five" }] });
  assert.equal(songFor("artist", among), 2);
  // With no top artist to look for: the third.
  assert.equal(songFor("artist", month({ top_artists: [] })), 2);
});

test("the album's song is the first with an id on the top album, else the fourth", () => {
  assert.equal(songFor("album", month()), 4);
  assert.equal(songFor("album", without(4)), 3);
  assert.equal(songFor("album", without(3, 4)), 0);
  const named = (album, topName) => month({ top_albums: [{ ...ALBUMS[0], name: topName }, ...copies(ALBUMS).slice(1)],
    top_tracks: SONGS.map((one, at) => ({ ...one, album: at === 1 ? album : one.album })) });
  // Case doesn't matter, and the first such is the one.
  assert.equal(songFor("album", named("ALBUM one", "Album One")), 1);
  assert.equal(songFor("album", named("Album One", "album ONE")), 1);
  assert.equal(songFor("album", named("Album Seven", "Album One")), 4);
  // Not a part of the name: an album is the album.
  assert.equal(songFor("album", named("Album", "Album One")), 4);
  assert.equal(songFor("album", month({ top_albums: [] })), 3);
  // A song with no album is on none.
  assert.equal(songFor("album", month({ top_tracks: SONGS.map(({ album, ...rest }) => rest) })), 3);
  // With fewer songs than five, the fourth and fifth go round to the first.
  const three = month({ top_tracks: copies(SONGS).slice(0, 3) });
  assert.equal(songFor("album", three), 0);
  assert.equal(songFor("hour", three), 0);
  assert.equal(songFor("five", three), 2);
});

test("an artist or album without a picture keeps its card, with picture null", () => {
  const bare = month({
    top_artists: ARTISTS.map((one) => ({ ...one, picture: null })),
    top_albums: ALBUMS.map((one) => ({ ...one, picture: null })),
    top_tracks: SONGS.map((one) => ({ ...one, picture: null })),
  });
  const made = story(bare, ["2026-11"]);
  assert.deepEqual(plain(kinds(made)), MONTH_CARDS);
  assert.equal(cardOf(made, "artist").picture, null);
  assert.ok(cardOf(made, "five").bubbles.every((bubble) => bubble.picture === null));
  assert.deepEqual(plain(cardOf(made, "album").pictures), [null, null, null]);
  assert.deepEqual(plain(cardOf(made, "songs").fan), [null, null, null, null, null]);
  assert.equal(cardOf(made, "songs").picture, null);
  assert.equal(cardOf(made, "summary").picture, null);
  assert.deepEqual(plain(cardOf(made, "intro").covers), []);
  assert.ok(cardOf(made, "guess").choices.every((choice) => choice.picture === null));
  // Which numbers aren't pictures: not there, text, below 0, a fraction, a truth.
  for (const odd of [undefined, "1", -1, 1.5, true, NaN, {}]) {
    const some = story(month({ top_artists: ARTISTS.map((one) => ({ ...one, picture: odd })) }), []);
    assert.equal(cardOf(some, "artist").picture, null, String(odd));
    assert.equal(cardOf(some, "summary").picture, null, String(odd));
  }
  // The number 0 is a picture, the first.
  assert.equal(cardOf(story(month(), []), "artist").picture, 0);
  assert.equal(cardOf(story(month(), []), "summary").picture, 0);
  assert.equal(cardOf(story(month(), []), "five").bubbles[0].picture, 0);
  // A missing cover in the middle keeps its place in the fan and the albums.
  const gap = story(month({ top_tracks: SONGS.map((one, at) => ({ ...one, picture: at === 1 ? null : one.picture })),
    top_albums: ALBUMS.map((one, at) => ({ ...one, picture: at === 0 ? null : one.picture })) }), []);
  assert.deepEqual(plain(cardOf(gap, "songs").fan), [9, 8, 7, null, 5]);
  assert.deepEqual(plain(cardOf(gap, "album").pictures), [null, 10, 11]);
});

test("the summary lists the other Wrapped by name", () => {
  const made = story(month(), ["2026-11", "2026-10", "2025-12", "2026", "2025"]);
  assert.deepEqual(plain(made.others), [
    { key: "2026-10", label: "October 2026" }, { key: "2025-12", label: "December 2025" },
    { key: "2026", label: "2026" }, { key: "2025", label: "2025" },
  ]);
  assert.deepEqual(plain(story(year(), ["2026", "2026-11"]).others), [{ key: "2026-11", label: "November 2026" }]);
  // Not itself, and nothing which isn't a Wrapped's key, as it goes into an address.
  assert.deepEqual(plain(story(month(), ["2026-11"]).others), []);
  assert.deepEqual(plain(story(month(), ["2026-11", "../x", 5, null, "2026-1", "2026-11?x=1", "", " 2026", "2026-10\n"]).others), []);
  assert.deepEqual(plain(story(month(), undefined).others), []);
  assert.deepEqual(plain(story(month(), "2026-10").others), []);
  assert.deepEqual(plain(story(month(), null).others), []);
});
