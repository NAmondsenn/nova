// The Wrapped's summary as a picture - see voice_assistant/web/wrapped_image.js.
//
// The script is run in a context of its own with no page, as plans.js is. What is pure (the file's name, fitting
// a name to its place, wrapping an album's title, where a picture is cropped, and where every word of the summary
// goes, all by a measure of text which is made-up pixels a character) is tested with nothing at all. Saving is
// tested over stand-ins for what a phone gives it: a canvas which writes down what is drawn on it, a picture which
// loads, fails or never answers, a share sheet, a document and timers which only run when a test says. Only short
// lists of strings and numbers are compared, never a stand-in itself. Every name here is made up.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const SCRIPT = readFileSync(new URL("../../voice_assistant/web/wrapped_image.js", import.meta.url), "utf8");

// The script on its own, which makes only its functions, and with the stand-ins a test gives it.
const load = (globals = {}) => {
  const context = { ...globals };
  vm.runInNewContext(SCRIPT, context);
  return context.NovaWrappedImage;
};
const shown = load();
const fileName = (...given) => shown.fileName(...given);
const fit = (...given) => shown.fit(...given);
const wrap = (...given) => shown.wrap(...given);
const cover = (...given) => shown.cover(...given);
const layout = (...given) => shown.layout(...given);

// What is made in the script's context is copied out through JSON before it is compared.
const plain = (value) => JSON.parse(JSON.stringify(value));

// Lets every promise waiting to run, run.
const settle = () => new Promise((resolve) => setImmediate(resolve));

// The picture's size and the places the brief gives for what is on it.
const WIDTH = 1080;
const HEIGHT = 1920;
const BANNER = 760;
const LISTS_AT = 860;
const FIGURES_AT = 1460;

// Text as ten pixels a character, as the brief measures it.
const tenAcharacter = (text) => Array.from(text).length * 10;

// Text in a font as half its size a character, which is near enough a bold sans-serif's: what `layout` is given.
const sizeOf = (font) => Number(/(\d+(?:\.\d+)?)px/.exec(font)[1]);
const half = (text, font) => Array.from(text).length * sizeOf(font) * 0.5;

// And as 0.6 of its size a character, for a wider face.
const wide = (text, font) => Array.from(text).length * sizeOf(font) * 0.6;

// The summary card as wrapped_story.js makes it: what the summary has on it, with whatever a test changes laid over.
const summary = (changes = {}) => ({
  kind: "summary",
  length: null,
  song: 0,
  banner: "NOVA WRAPPED · NOVEMBER 2026",
  labels: { artists: "Top artists", songs: "Top songs", others: "Your other Wrapped" },
  picture: 0,
  artists: ["Artist One", "Artist Two", "Artist Three", "Artist Four", "Artist Five"],
  songs: ["Song One", "Song Two", "Song Three (Extended Mix)", "Song Four", "Song Five"],
  stats: [
    { key: "minutes", label: "Minutes", value: "5,237" },
    { key: "album", label: "Top album", value: "Album One (Deluxe Edition)" },
    { key: "hour", label: "Peak hour", value: "9pm" },
  ],
  ...changes,
});

// A title too long for one line of any size, and one too long for the room there is.
const LONG_ALBUM = "The Very Long Album Title Which Goes On (Deluxe Anniversary Edition)";
const LONGEST_ALBUM = `${LONG_ALBUM} ${LONG_ALBUM} ${LONG_ALBUM}`;

// The words one of `layout`'s items draws, found by what they say.
const itemsOf = (card, measure = half) => plain(layout(card, measure));
const find = (items, text) => items.find((item) => item.text === text);

// The lines of a figure's value, which come below its label and above the foot.
const valueOf = (items, label) => items.filter((item) => item.y > find(items, label).y && item !== find(items, "Nova Wrapped"));

// How far down a line of an item's type goes, which is a little more than its size.
const bottomOf = (item) => item.y + item.size * 1.2;

// ---------------------------------------------------------------------------------------------------------------
// The file's name

test("the file is named for its Wrapped", () => {
  assert.equal(fileName("2026-11"), "nova-wrapped-2026-11.png");
  assert.equal(fileName("2026"), "nova-wrapped-2026.png");
});

test("whatever the key, the name is a plain file name", () => {
  for (const odd of ["", null, undefined, 7, {}, "  "]) assert.equal(fileName(odd), "nova-wrapped.png", String(odd));
  const sneaky = fileName("../../etc/passwd");
  assert.ok(/^nova-wrapped-[A-Za-z0-9-]+\.png$/.test(sneaky), sneaky);
  assert.ok(!sneaky.includes("/") && !sneaky.includes(".."), sneaky);
});

// ---------------------------------------------------------------------------------------------------------------
// Fitting a name to its place

test("text which fits stays as it is", () => {
  assert.equal(fit(tenAcharacter, "Song One", 100), "Song One");
  // Exactly as wide as the place is fits.
  assert.equal(fit(tenAcharacter, "0123456789", 100), "0123456789");
  assert.equal(fit(tenAcharacter, "", 100), "");
});

test("text which is too long is its longest start which fits, with dots", () => {
  // Cut just after a word, the dots follow the word, not the space after it.
  assert.equal(fit(tenAcharacter, "A very long song title", 100), "A very...");
  // One letter more would not fit.
  assert.equal(fit(tenAcharacter, "A very long song title", 110), "A very l...");
  assert.equal(fit(tenAcharacter, "0123456789A", 100), "0123456...");
  // However many spaces it is cut after.
  assert.equal(fit(tenAcharacter, "Song   One Two", 90), "Song...");
});

test("what comes back is never wider than the place, nor more than the text", () => {
  const text = "Song Three (Extended Mix)";
  for (let width = 0; width <= 260; width += 7) {
    const fitted = fit(tenAcharacter, text, width);
    if (width >= 30) assert.ok(tenAcharacter(fitted) <= width, `${width}: ${fitted}`);
    assert.ok(fitted === text || (fitted.endsWith("...") && text.startsWith(fitted.slice(0, -3))), `${width}: ${fitted}`);
  }
});

test("where not even the dots fit, the dots are what is left", () => {
  assert.equal(fit(tenAcharacter, "Song One Plus More", 20), "...");
  assert.equal(fit(tenAcharacter, "Song One Plus More", 0), "...");
});

test("a letter made of two halves is never cut between them", () => {
  // A measure which counts the units a phone holds text in, so that each of these takes 20 pixels, and a start
  // cut at a unit instead of at a letter would end in half of one.
  const byUnit = (text) => text.length * 10;
  const faces = "😀".repeat(10);
  assert.equal(fit(byUnit, faces, 100), `${"😀".repeat(3)}...`);
  assert.equal(fit(byUnit, faces, 120), `${"😀".repeat(4)}...`);
  const half = /[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/;
  for (let width = 30; width <= 200; width += 5) assert.ok(!half.test(fit(byUnit, faces, width)), String(width));
});

test("anything but text is no text", () => {
  for (const odd of [null, undefined, 7, {}, ["a"]]) assert.equal(fit(tenAcharacter, odd, 100), "", String(odd));
});

// ---------------------------------------------------------------------------------------------------------------
// Wrapping an album's title

test("a title wraps at its spaces, in lines no wider than the place", () => {
  assert.deepEqual(plain(wrap(tenAcharacter, "one two three four", 80)), ["one two", "three", "four"]);
  assert.deepEqual(plain(wrap(tenAcharacter, "one two", 80)), ["one two"]);
  assert.deepEqual(plain(wrap(tenAcharacter, "one two", 70)), ["one two"]);
});

test("a word wider than a line is broken where it has to be, and nothing is lost", () => {
  assert.deepEqual(plain(wrap(tenAcharacter, "abcdefghijklmnop", 50)), ["abcde", "fghij", "klmno", "p"]);
  assert.deepEqual(plain(wrap(tenAcharacter, "ab abcdefghijkl", 50)), ["ab", "abcde", "fghij", "kl"]);
  const lines = wrap(tenAcharacter, LONG_ALBUM, 200);
  assert.equal(lines.join(" "), LONG_ALBUM);
  for (const line of lines) assert.ok(tenAcharacter(line) <= 200, line);
});

test("a title with no words has no lines", () => {
  for (const odd of ["", "   ", null, undefined, 7]) assert.deepEqual(plain(wrap(tenAcharacter, odd, 100)), [], String(odd));
});

// ---------------------------------------------------------------------------------------------------------------
// Where a picture is cropped to

test("a square picture fills the banner's width and is cropped 28% down what is left", () => {
  const part = plain(cover(480, 480, WIDTH, BANNER, 0.28));
  assert.equal(part.x, 0);
  assert.equal(part.width, 480);
  // 760 of the banner's pixels are 337.78 of the picture's, of its 480: the 142.22 not shown are 28% above.
  assert.ok(Math.abs(part.height - 337.7778) < 0.001, String(part.height));
  assert.ok(Math.abs(part.y - 39.8222) < 0.001, String(part.y));
});

test("a wide picture is cropped at its sides, evenly, and not at all down", () => {
  const part = plain(cover(1600, 900, WIDTH, BANNER, 0.28));
  assert.equal(part.y, 0);
  assert.ok(Math.abs(part.height - 900) < 1e-9);
  // The banner is 1080 by 760: a picture 900 tall has a part 1278.95 wide, in the middle.
  assert.ok(Math.abs(part.width - 1278.9474) < 0.001, String(part.width));
  assert.ok(Math.abs(part.x - (1600 - part.width) / 2) < 1e-9);
});

test("a tall picture is cropped more of its foot than its head", () => {
  const part = plain(cover(400, 1200, WIDTH, BANNER, 0.28));
  assert.equal(part.x, 0);
  assert.equal(part.width, 400);
  assert.ok(Math.abs(part.y - (1200 - part.height) * 0.28) < 1e-9);
  // Its part has the banner's shape.
  assert.ok(Math.abs(part.width / part.height - WIDTH / BANNER) < 1e-9);
});

// ---------------------------------------------------------------------------------------------------------------
// Where everything goes

test("the lists start at 860, side by side, in 44 px type", () => {
  const items = itemsOf(summary());
  const artists = find(items, "Top artists");
  const songs = find(items, "Top songs");
  assert.equal(artists.y, LISTS_AT);
  assert.equal(songs.y, LISTS_AT);
  assert.ok(artists.x < WIDTH / 2 && songs.x > WIDTH / 2, "two columns");
  for (const name of ["Artist One", "Artist Five", "Song One", "Song Five"]) assert.equal(find(items, name).size, 44, name);
  // Each name is beside its place, which is the column's own, and below the heading.
  const first = find(items, "Artist One");
  assert.ok(first.y > artists.y && first.x > artists.x);
  assert.equal(find(items, "Song One").x > songs.x, true);
});

test("the places are 1 to 5 down each list, dim, and the names are white", () => {
  const items = itemsOf(summary());
  const places = items.filter((item) => /^[1-5]$/.test(item.text));
  assert.deepEqual(places.map((item) => item.text), ["1", "2", "3", "4", "5", "1", "2", "3", "4", "5"]);
  const first = places[0];
  assert.equal(first.x, find(items, "Top artists").x);
  assert.equal(first.y, find(items, "Artist One").y);
  assert.equal(first.colour, find(items, "Top artists").colour);
  assert.notEqual(find(items, "Artist One").colour, first.colour);
  // Rows come down at an even step.
  const ys = ["Artist One", "Artist Two", "Artist Three", "Artist Four", "Artist Five"].map((name) => find(items, name).y);
  const steps = ys.slice(1).map((y, at) => y - ys[at]);
  assert.ok(steps.every((step) => step === steps[0] && step > 44), String(steps));
});

test("a name too long for its column is fitted with dots, and every other is whole", () => {
  const items = itemsOf(summary());
  const long = items.find((item) => item.text.startsWith("Song Three"));
  assert.ok(long.text.endsWith("...") && "Song Three (Extended Mix)".startsWith(long.text.slice(0, -3)), long.text);
  assert.ok(long.text.length < "Song Three (Extended Mix)".length);
  for (const name of ["Artist One", "Artist Three", "Song One", "Song Four"]) assert.ok(find(items, name), name);
});

test("no name is wider than its column, whatever it is", () => {
  const names = ["W".repeat(60), "An Artist With A Very Long Name Indeed", "x", "Ünïcødé Näme ✓", "😀".repeat(30), "a b c d e f g h i j k l m n o p"];
  for (const measure of [half, wide]) {
    const items = itemsOf(summary({ artists: names.slice(0, 5), songs: names.slice(1) }), measure);
    const right = find(items, "Top songs").x;
    for (const item of items.filter((one) => one.y > LISTS_AT && one.y < FIGURES_AT && !/^[1-5]$/.test(one.text))) {
      // The first column's names end before the second begins, and the second's before the picture does.
      const edge = item.x < WIDTH / 2 ? right : WIDTH;
      assert.ok(item.x + measure(item.text, item.font) <= edge - 20, `${item.text} ${item.x}`);
    }
  }
});

test("the figures start at 1460: each its label, then its value, the minutes in green", () => {
  const items = itemsOf(summary());
  const minutes = find(items, "Minutes");
  const hour = find(items, "Peak hour");
  const album = find(items, "Top album");
  assert.equal(Math.min(minutes.y, hour.y, album.y), FIGURES_AT);
  // The minutes and the peak hour share a row, side by side, and the album's title has the width of the picture beneath.
  assert.equal(minutes.y, hour.y);
  assert.ok(minutes.x < WIDTH / 2 && hour.x > WIDTH / 2);
  assert.ok(album.y > minutes.y && album.x < minutes.x + 1);
  // A value is under its label, at the label's own x.
  for (const [label, value] of [[minutes, find(items, "5,237")], [hour, find(items, "9pm")], [album, find(items, "Album One (Deluxe Edition)")]]) {
    assert.equal(value.x, label.x);
    assert.ok(value.y > label.y);
    assert.ok(value.size > label.size);
  }
  assert.equal(find(items, "5,237").colour, "#4ade80");
  assert.notEqual(find(items, "9pm").colour, "#4ade80");
  assert.notEqual(find(items, "Album One (Deluxe Edition)").colour, "#4ade80");
  // The two in a row are the same size.
  assert.equal(find(items, "5,237").size, find(items, "9pm").size);
});

test("a figure too wide for its column makes its row's figures smaller together, never cut", () => {
  // At 0.6 of the size a character, "midnight" is wider than the column at the biggest sizes.
  const items = itemsOf(summary({ stats: [
    { key: "minutes", label: "Minutes", value: "5,237" }, { key: "hour", label: "Peak hour", value: "midnight" },
  ] }), wide);
  const minutes = find(items, "5,237");
  const hour = find(items, "midnight");
  assert.equal(minutes.size, hour.size);
  assert.ok(hour.size < 104 && hour.size >= 64, String(hour.size));
  // It fits its column: the second column starts at hour.x, and the picture ends where the first column's room does.
  assert.ok(hour.x + wide(hour.text, hour.font) <= WIDTH - 40);
  assert.ok(minutes.x + wide(minutes.text, minutes.font) <= hour.x - 20);
});

test("the top album wraps rather than being cut, in the biggest type which fits its place", () => {
  const items = itemsOf(summary({ stats: [{ key: "album", label: "Top album", value: LONG_ALBUM }] }));
  const lines = valueOf(items, "Top album");
  assert.ok(lines.length >= 2, "wrapped");
  assert.equal(lines.map((line) => line.text).join(" "), LONG_ALBUM);
  for (const line of lines) {
    assert.equal(line.x, find(items, "Top album").x);
    assert.ok(half(line.text, line.font) <= WIDTH - 2 * line.x, line.text);
  }
  const heights = lines.map((line) => line.y);
  assert.deepEqual(heights, [...heights].sort((a, b) => a - b));
  assert.equal(new Set(lines.map((line) => line.size)).size, 1);
});

test("a short album is one line, big", () => {
  const items = itemsOf(summary({ stats: [{ key: "album", label: "Top album", value: "Album One" }] }));
  const title = find(items, "Album One");
  assert.ok(title.size >= 64);
});

test("a title too long even for the room it has is wrapped as far as it goes, and ended with dots", () => {
  const items = itemsOf(summary({ stats: [{ key: "album", label: "Top album", value: LONGEST_ALBUM }] }));
  const lines = valueOf(items, "Top album");
  assert.ok(lines.length >= 2);
  const last = lines[lines.length - 1];
  assert.ok(last.text.endsWith("..."), last.text);
  assert.equal(lines.slice(0, -1).some((line) => line.text.includes("...")), false);
  // What is shown is the start of the title.
  assert.ok(LONGEST_ALBUM.startsWith(lines.map((line) => line.text).join(" ").slice(0, -3)));
  for (const line of lines) assert.ok(half(line.text, line.font) <= WIDTH - 2 * line.x, line.text);
});

test("the banner's words are bottom left of the banner, as wide as the banner allows", () => {
  const items = itemsOf(summary());
  const words = find(items, "NOVA WRAPPED · NOVEMBER 2026");
  assert.ok(words.y < BANNER && bottomOf(words) < BANNER);
  assert.ok(words.y > BANNER - 150);
  assert.equal(words.x, find(items, "Top artists").x);
  // Spaced out, which the drawing is told.
  assert.ok(words.tracking > 0);
  // Too long for the banner's width, they are fitted to it, letters spaced out and all.
  const long = itemsOf(summary({ banner: `NOVA WRAPPED · ${"WIDE ".repeat(30)}` }));
  const cut = long.find((item) => item.y < BANNER);
  assert.ok(cut.text.endsWith("..."));
  assert.ok(half(cut.text, cut.font) + cut.tracking * Array.from(cut.text).length <= WIDTH - 2 * cut.x);
});

test('"Nova Wrapped" is small and by itself at the foot', () => {
  const items = itemsOf(summary());
  const foot = find(items, "Nova Wrapped");
  assert.ok(foot.y > 1780 && bottomOf(foot) <= HEIGHT);
  assert.ok(foot.size < 44);
  assert.equal(foot.align, "center");
  assert.equal(foot.x, WIDTH / 2);
  assert.equal(items.filter((item) => item.text === "Nova Wrapped").length, 1);
});

test("what the card hasn't is left out, and the rest stays where it is", () => {
  const full = itemsOf(summary());
  // No songs: the artists are alone, in the first column, and the figures haven't moved.
  const noSongs = itemsOf(summary({ songs: [] }));
  assert.equal(find(noSongs, "Top songs"), undefined);
  assert.equal(find(noSongs, "Artist One").x, find(full, "Artist One").x);
  assert.equal(find(noSongs, "Minutes").y, FIGURES_AT);
  // No artists: the songs take the first column.
  const noArtists = itemsOf(summary({ artists: [] }));
  assert.equal(find(noArtists, "Top artists"), undefined);
  assert.equal(find(noArtists, "Song One").x, find(full, "Artist One").x);
  assert.equal(find(noArtists, "Top songs").x, find(full, "Top artists").x);
  // No album: the minutes and the peak hour are all that is in the figures.
  const noAlbum = itemsOf(summary({ stats: summary().stats.filter((stat) => stat.key !== "album") }));
  assert.equal(find(noAlbum, "Top album"), undefined);
  assert.equal(find(noAlbum, "Minutes").y, FIGURES_AT);
  // No minutes: the peak hour is first, in the first column, with the album under it.
  const noMinutes = itemsOf(summary({ stats: summary().stats.filter((stat) => stat.key !== "minutes") }));
  assert.equal(find(noMinutes, "Peak hour").x, find(full, "Minutes").x);
  assert.equal(find(noMinutes, "Peak hour").y, FIGURES_AT);
  assert.ok(find(noMinutes, "Top album").y > FIGURES_AT);
  // Only an album: it is the first thing there.
  const onlyAlbum = itemsOf(summary({ stats: [{ key: "album", label: "Top album", value: "Album One" }] }));
  assert.equal(find(onlyAlbum, "Top album").y, FIGURES_AT);
  // No banner words, no figures and no lists: the foot is all that is left.
  const bare = itemsOf(summary({ banner: null, artists: [], songs: [], stats: [] }));
  assert.deepEqual(bare.map((item) => item.text), ["Nova Wrapped"]);
  // Nothing at all of a card is no card, and still a foot.
  for (const odd of [null, undefined, {}, "summary", 7]) assert.deepEqual(plain(layout(odd, half)).map((item) => item.text), ["Nova Wrapped"], String(odd));
});

test("a list with no heading has none, and anything in a list which isn't a name is left out", () => {
  const items = itemsOf(summary({ labels: {}, artists: ["Artist One", null, "", 7, "  ", "Artist Two"], songs: "Song One" }));
  assert.equal(find(items, "Top artists"), undefined);
  assert.ok(find(items, "Artist One") && find(items, "Artist Two"));
  assert.equal(find(items, "Song One"), undefined);
  assert.deepEqual(items.filter((item) => /^[1-5]$/.test(item.text)).map((item) => item.text), ["1", "2"]);
  // And a figure with no value says nothing.
  const quiet = itemsOf(summary({ stats: [{ key: "minutes", label: "Minutes", value: "" }, { key: "hour", label: "Peak hour" }, null, "x"] }));
  assert.equal(quiet.some((item) => item.text === "Minutes" || item.text === "Peak hour"), false);
});

test("the lists end above the figures, and the figures above the foot, whatever is in them", () => {
  const cards = [
    summary(),
    summary({ artists: ["W".repeat(80), "x", "y", "z", "q"], songs: ["W".repeat(80), "x", "y", "z", "q"], stats: [
      { key: "minutes", label: "Minutes", value: "123,456" }, { key: "album", label: "Top album", value: LONGEST_ALBUM },
      { key: "hour", label: "Peak hour", value: "midnight" },
    ] }),
    summary({ stats: [{ key: "album", label: "Top album", value: LONG_ALBUM }, { key: "minutes", label: "Minutes", value: "5,237" }] }),
    summary({ artists: [], songs: [], stats: [] }),
  ];
  for (const card of cards) {
    for (const measure of [half, wide]) {
      const items = itemsOf(card, measure);
      const foot = find(items, "Nova Wrapped");
      const banner = items.filter((item) => item.y < BANNER);
      const lists = items.filter((item) => item.y >= LISTS_AT && item.y < FIGURES_AT);
      const figures = items.filter((item) => item.y >= FIGURES_AT && item !== foot);
      assert.ok(banner.every((item) => bottomOf(item) <= BANNER));
      assert.ok(lists.every((item) => bottomOf(item) <= FIGURES_AT), "lists above figures");
      assert.ok(figures.every((item) => bottomOf(item) <= foot.y), `figures above the foot: ${Math.max(...figures.map(bottomOf))} ${foot.y}`);
      assert.ok(items.every((item) => item.y >= 0 && bottomOf(item) <= HEIGHT && item.x >= 0 && item.x <= WIDTH));
    }
  }
});

// ---------------------------------------------------------------------------------------------------------------
// Saving: the stand-ins

// A phone, as far as saving asks of one, and the script made to use it. What the options say:
//   picture:  "loads", "fails", "hangs" (never answers), "empty" (loads, but is no size) or "breaks" (loads, but
//             then can't be drawn)
//   canvas:   "ok", "none" (has no 2D context), "blank" (gives no picture) or "tainted" (won't give one)
//   fonts:    "loads", "fails", "hangs" or "missing"
//   share:    "works", "cancelled" (he closed the sheet: an AbortError), "denied" (a browser which wants a tap he
//             made too long ago: a NotAllowedError), "refused" (a DataError, for a file it won't share), "nothing"
//             (a rejection which has no error in it), "cannot" (canShare says no), "throws" (canShare itself
//             breaks) or "missing" (a phone with no share at all)
//   files:    "built" or "breaks" (a browser which can't make a file from the picture)
//   click:    "works" or "throws"
//   device:   "phone" (touch first: matchMedia says a coarse pointer which can't hover), "computer" (it says
//             not), "missing" (a browser with no matchMedia) or "throws" (matchMedia itself breaks)
function phone({ picture = "loads", canvas = "ok", fonts = "loads", share = "works", files = "built", click = "works", device = "phone",
  size = [480, 480] } = {}) {
  const log = [];
  const texts = [];
  const links = [];
  const shared = [];
  const round = (number) => (typeof number === "number" ? Math.round(number * 100) / 100 : number);
  const call = (name, ...args) => log.push(`${name} ${args.map(round).join(" ")}`.trim());

  // A gradient, which says what it is when it is used.
  const gradient = (kind, args) => {
    const made = { kind, args, stops: [], addColorStop: (at, colour) => made.stops.push(`${at} ${colour}`) };
    call(`gradient ${kind}`, ...args);
    return made;
  };
  const styleOf = (style) => (typeof style === "string" ? style : `${style.kind}(${style.args.map(round).join(" ")}; ${style.stops.join(", ")})`);

  const sizeInFont = (font) => Number(/(\d+(?:\.\d+)?)px/.exec(font)[1]);
  const drawing = {
    font: "",
    fillStyle: "",
    textAlign: "",
    textBaseline: "",
    letterSpacing: "",
    imageSmoothingQuality: "",
    createRadialGradient: (...args) => gradient("radial", args),
    createLinearGradient: (...args) => gradient("linear", args),
    fillRect(...args) {
      call("fillRect", ...args);
      log.push(`  with ${styleOf(this.fillStyle)}`);
    },
    fillText(text, x, y) {
      log.push(`fillText ${text}`);
      texts.push({ text, x, y, font: this.font, style: this.fillStyle, align: this.textAlign, spacing: this.letterSpacing });
    },
    drawImage(...args) {
      if (picture === "breaks") throw new Error("broken picture");
      call("drawImage", ...args.slice(1));
    },
    measureText: (text) => ({ width: Array.from(text).length * sizeInFont(drawing.font) * 0.5 }),
  };

  const sheet = {
    width: 0,
    height: 0,
    getContext: (kind) => (canvas === "none" ? null : (call("getContext", kind), drawing)),
    toBlob(done, type) {
      call("toBlob", type);
      if (canvas === "tainted") throw new Error("Tainted canvases may not be exported.");
      done(canvas === "blank" ? null : { size: 1234, type });
    },
  };

  // A picture, which answers as the test says when its address is set, and is as big as `size` says.
  class Image {
    constructor() {
      [this.naturalWidth, this.naturalHeight] = picture === "empty" ? [0, 0] : size;
    }

    set src(address) {
      call("picture", address);
      if (picture === "hangs") return;
      setImmediate(() => (picture === "fails" ? this.onerror && this.onerror() : this.onload && this.onload()));
    }
  }

  class File {
    constructor(parts, name, options) {
      if (files === "breaks") throw new TypeError("Illegal constructor");
      this.parts = parts;
      this.name = name;
      this.type = options.type;
    }
  }

  const page = {
    createElement(tag) {
      if (tag === "canvas") return call("canvas", "made"), sheet;
      if (tag !== "a") throw new Error(`no ${tag}`);
      const link = {
        href: "",
        download: "",
        click() {
          call("click", link.download, link.href);
          if (click === "throws") throw new Error("blocked");
        },
        remove: () => call("remove link"),
      };
      links.push(link);
      return link;
    },
    body: { append: () => call("append link") },
  };
  if (fonts !== "missing") {
    page.fonts = {
      load(font) {
        call("fonts.load", font);
        if (fonts === "fails") return Promise.reject(new Error("no font"));
        if (fonts === "hangs") return new Promise(() => {});
        return Promise.resolve([]);
      },
    };
  }

  const nav = {};
  if (share !== "missing") {
    nav.canShare = (data) => {
      call("canShare", data.files.length, data.files[0].name, data.files[0].type);
      if (share === "throws") throw new TypeError("canShare broke");
      return share !== "cannot";
    };
    nav.share = (data) => {
      call("share", data.files.length, data.files[0].name);
      shared.push(data.files[0]);
      if (share === "cancelled") return Promise.reject(Object.assign(new Error("Share canceled"), { name: "AbortError" }));
      if (share === "denied") return Promise.reject(Object.assign(new Error("Must be handling a user gesture"), { name: "NotAllowedError" }));
      if (share === "refused") return Promise.reject(Object.assign(new Error("Share canceled by the browser"), { name: "DataError" }));
      if (share === "nothing") return Promise.reject(undefined);
      return Promise.resolve();
    };
  }

  const addresses = [];
  const URL = {
    createObjectURL: (blob) => {
      addresses.push(`blob:made-${addresses.length + 1}`);
      call("createObjectURL", blob.type);
      return addresses[addresses.length - 1];
    },
    revokeObjectURL: (address) => call("revokeObjectURL", address),
  };

  // Timers which run when a test says: `run()` runs each there is, once, in the order they were asked for.
  let next = 1;
  const timers = new Map();
  const clock = {
    setTimeout(call2, ms) {
      timers.set(next, { call: call2, ms });
      return next++;
    },
    clearTimeout: (id) => timers.delete(id),
    run() {
      for (const [id, one] of [...timers]) {
        timers.delete(id);
        one.call();
      }
    },
    get waits() {
      return [...timers.values()].map((one) => one.ms);
    },
  };

  // Which the device is, by its pointer and hover, as the script asks it.
  const matchMedia = (query) => {
    call("matchMedia", query);
    if (device === "throws") throw new TypeError("matchMedia broke");
    return { media: query, matches: device === "phone" && query === "(hover: none) and (pointer: coarse)" };
  };

  const globals = { document: page, navigator: nav, Image, File, URL, setTimeout: clock.setTimeout, clearTimeout: clock.clearTimeout };
  if (device !== "missing") globals.matchMedia = matchMedia;
  const image = load(globals);
  const where = (key, number) => `/pictures/${key}/${number}.png`;
  const save = (card = summary(), key = "2026-11", address = where) => image.save(card, address, key);
  return { save, log, texts, links, shared, clock, addresses, drawing, canvas: sheet };
}

// Only the lines of a log which start with a word.
const lines = (log, word) => log.filter((line) => line.startsWith(word));

// ---------------------------------------------------------------------------------------------------------------
// Saving: drawing

test("the picture is drawn 1080 by 1920, after the font has been asked for", async () => {
  const { save, log } = phone();
  assert.equal(await save(), "shared");
  assert.deepEqual(lines(log, "fonts.load"), ["fonts.load 800 44px 'Bricolage Grotesque'"]);
  const first = (word) => log.findIndex((line) => line.startsWith(word));
  assert.ok(first("fonts.load") >= 0 && first("fonts.load") < first("fillRect"));
  assert.ok(first("fonts.load") < first("fillText"));
  // The canvas, which the script made and sized.
  assert.deepEqual(lines(log, "canvas"), ["canvas made"]);
  assert.deepEqual(lines(log, "getContext"), ["getContext 2d"]);
});

test("the canvas is 1080 by 1920", async () => {
  const { save, canvas } = phone();
  await save();
  assert.deepEqual([canvas.width, canvas.height], [WIDTH, HEIGHT]);
});

test("it is black, with a green glow top left and a pink one lower right", async () => {
  const { save, log } = phone();
  await save();
  const fills = log.map((line, at) => [line, log[at + 1]]).filter(([line]) => line.startsWith("fillRect")).map(([line, style]) => [line, style.trim()]);
  // The base: the whole picture, in black.
  assert.equal(fills[0][0], `fillRect 0 0 ${WIDTH} ${HEIGHT}`);
  assert.match(fills[0][1], /^with #[0-9a-f]{6}$/);
  const base = /#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})/.exec(fills[0][1]).slice(1).map((part) => parseInt(part, 16));
  assert.ok(Math.max(...base) <= 12, `black: ${base}`);
  // Two radial gradients, as gradients over the whole picture.
  const radials = fills.filter(([, style]) => style.startsWith("with radial"));
  assert.equal(radials.length, 2);
  const [green, pink] = radials.map(([line, style]) => {
    const parsed = /radial\(([^;]*); (.*)\)$/.exec(style);
    const [x, y, , , , reach] = parsed[1].split(" ").map(Number);
    return { fill: line, x, y, reach, stops: parsed[2] };
  });
  assert.equal(green.fill, `fillRect 0 0 ${WIDTH} ${HEIGHT}`);
  assert.ok(green.x < WIDTH / 2 && green.y < HEIGHT / 2, "top left");
  assert.ok(pink.x > WIDTH / 2 && pink.y > HEIGHT / 2, "lower right");
  assert.match(green.stops, /^0 rgba\(74, 222, 128, 0\.\d+\), 1 rgba\(74, 222, 128, 0\)$/);
  assert.match(pink.stops, /^0 rgba\(255, 79, 163, 0\.\d+\), 1 rgba\(255, 79, 163, 0\)$/);
  assert.ok(green.reach > 300 && pink.reach > 300);
  // The glows go over the base, and under the picture.
  const at = (word) => log.findIndex((line) => line.startsWith(word));
  assert.ok(at("gradient radial") > at("fillRect"));
  assert.ok(at("drawImage") > log.findLastIndex((line) => line.startsWith("gradient radial")));
});

test("the banner picture fills the top 760, cropped 28% down, with the dark fade over it", async () => {
  const { save, log } = phone({ size: [480, 480] });
  await save();
  assert.deepEqual(lines(log, "picture"), ["picture /pictures/2026-11/0.png"]);
  // The part of the picture, then where it goes: all the width and 760 down.
  assert.deepEqual(lines(log, "drawImage"), [`drawImage 0 39.82 480 337.78 0 0 ${WIDTH} ${BANNER}`]);
  // The fade: a gradient from the banner's top to its foot, clear at 30% and dark at the foot, over the picture.
  const fade = log.findIndex((line) => line === `gradient linear 0 0 0 ${BANNER}`);
  assert.ok(fade > log.findIndex((line) => line.startsWith("drawImage")));
  assert.equal(log[fade + 1], `fillRect 0 0 ${WIDTH} ${BANNER}`);
  assert.match(log[fade + 2], /^ {2}with linear\(0 0 0 760; 0\.3 rgba\(5, 5, 5, 0\), 1 rgba\(5, 5, 5, 0\.\d+\)\)$/);
  // And the words come after it, so that the fade is under them.
  assert.ok(log.findIndex((line) => line === "fillText NOVA WRAPPED · NOVEMBER 2026") > fade);
});

test("the picture is asked for by its number, through the page's own function", async () => {
  const asked = [];
  const { save, log } = phone();
  await save(summary({ picture: 7 }), "2026", (key, number) => {
    asked.push([key, number]);
    return `/api/wrapped/picture?key=${key}&n=${number}`;
  });
  assert.deepEqual(asked, [["2026", 7]]);
  assert.deepEqual(lines(log, "picture"), ["picture /api/wrapped/picture?key=2026&n=7"]);
});

test("every word is drawn with fillText, and is what the card says", async () => {
  const { save, texts } = phone();
  await save();
  const drawn = texts.map((one) => one.text);
  for (const word of ["NOVA WRAPPED · NOVEMBER 2026", "Top artists", "Top songs", "Artist One", "Artist Five", "Song One", "Song Five",
    "Minutes", "5,237", "Top album", "Album One (Deluxe Edition)", "Peak hour", "9pm", "Nova Wrapped"]) {
    assert.ok(drawn.includes(word), word);
  }
  // The typeface is the page's, in the bold the figures and names are.
  assert.ok(texts.every((one) => one.font.includes("'Bricolage Grotesque'")));
  assert.equal(texts.find((one) => one.text === "5,237").style, "#4ade80");
  assert.equal(texts.find((one) => one.text === "Nova Wrapped").align, "center");
  // The words with their letters spaced out say so, and the others say not.
  assert.equal(texts.find((one) => one.text === "NOVA WRAPPED · NOVEMBER 2026").spacing.endsWith("px"), true);
  assert.equal(texts.find((one) => one.text === "Artist One").spacing, "0px");
});

test("a card's own tags are drawn as the text they are", async () => {
  const tags = "<b>Art</b> &amp;";
  const { save, texts, log } = phone();
  assert.equal(await save(summary({ artists: [tags] })), "shared");
  assert.ok(texts.some((one) => one.text === tags));
  assert.equal(lines(log, "append").length, 0);
});

test("a picture which won't load is a gradient tile in the banner's colours, and the picture is still saved", async () => {
  const { save, log } = phone({ picture: "fails" });
  assert.equal(await save(), "shared");
  assert.equal(lines(log, "drawImage").length, 0);
  // The banner's own colours, green to pink, across its 1080 by 760 on a slant.
  const tile = log.findIndex((line) => line.startsWith("gradient linear 80 -80 1000 840"));
  assert.ok(tile > 0, "a diagonal gradient");
  assert.equal(log[tile + 1], `fillRect 0 0 ${WIDTH} ${BANNER}`);
  assert.match(log[tile + 2], /rgba\(74, 222, 128, 0\.\d+\), 1 rgba\(255, 79, 163, 0\.\d+\)/);
  // The fade and the words are still there.
  assert.ok(log.includes(`gradient linear 0 0 0 ${BANNER}`));
  assert.ok(log.includes("fillText NOVA WRAPPED · NOVEMBER 2026"));
});

test("a picture of no size, or which can't be drawn, is the tile too", async () => {
  for (const picture of ["empty", "breaks"]) {
    const { save, log } = phone({ picture });
    assert.equal(await save(), "shared", picture);
    assert.equal(lines(log, "drawImage").length, 0, picture);
    assert.ok(log.some((line) => line.startsWith("gradient linear 80 -80 1000 840")), picture);
  }
});

test("a card with no picture asks for none, and draws the tile", async () => {
  for (const none of [null, undefined, -1, 1.5, "0"]) {
    const asked = [];
    const { save, log } = phone();
    assert.equal(await save(summary({ picture: none }), "2026-11", (key, number) => (asked.push(number), "/p")), "shared", String(none));
    assert.deepEqual(asked, [], String(none));
    assert.equal(lines(log, "picture").length, 0, String(none));
    assert.ok(log.some((line) => line.startsWith("gradient linear 80 -80 1000 840")), String(none));
  }
});

test("an address function which throws, or gives nothing, is no picture", async () => {
  for (const address of [() => { throw new Error("no"); }, () => null, () => "", () => 7]) {
    const { save, log } = phone();
    assert.equal(await save(summary(), "2026-11", address), "shared");
    assert.equal(lines(log, "picture").length, 0);
  }
  // Nor is a page which has no such function.
  const { save } = phone();
  assert.equal(await save(summary(), "2026-11", "not a function"), "shared");
});

test("a picture which never answers is given up on, and the picture is saved without it", async () => {
  const { save, log, clock } = phone({ picture: "hangs" });
  const result = save();
  await settle();
  // Waiting: nothing drawn yet, and the wait is a timer of a few seconds.
  assert.equal(lines(log, "fillRect").length, 0);
  assert.equal(clock.waits.length >= 1 && clock.waits.every((ms) => ms >= 5000 && ms <= 30000), true, String(clock.waits));
  clock.run();
  assert.equal(await result, "shared");
  assert.equal(lines(log, "drawImage").length, 0);
  assert.ok(log.some((line) => line.startsWith("gradient linear 80 -80 1000 840")));
});

test("a picture which does answer doesn't leave its timer running", async () => {
  const { save, clock } = phone();
  assert.equal(await save(), "shared");
  assert.deepEqual(clock.waits, []);
});

test("a font which fails, never comes or isn't there still gives a picture", async () => {
  for (const fonts of ["fails", "missing"]) {
    const { save, log } = phone({ fonts });
    assert.equal(await save(), "shared", fonts);
    assert.ok(log.includes("fillText Artist One"), fonts);
  }
  const { save, log, clock } = phone({ fonts: "hangs" });
  const result = save();
  await settle();
  assert.equal(lines(log, "fillText").length, 0);
  clock.run();
  assert.equal(await result, "shared");
  assert.ok(log.includes("fillText Artist One"));
});

// ---------------------------------------------------------------------------------------------------------------
// Saving: offering it

test("where the phone can share it, it is shared as a file named for the Wrapped", async () => {
  const { save, log, shared } = phone();
  assert.equal(await save(summary(), "2026-11"), "shared");
  assert.deepEqual(lines(log, "canShare"), ["canShare 1 nova-wrapped-2026-11.png image/png"]);
  assert.deepEqual(lines(log, "share"), ["share 1 nova-wrapped-2026-11.png"]);
  assert.equal(shared.length, 1);
  assert.equal(shared[0].type, "image/png");
  // The file's contents are the canvas's picture.
  assert.equal(shared[0].parts[0].type, "image/png");
  assert.deepEqual(lines(log, "toBlob"), ["toBlob image/png"]);
  // Shared, so not downloaded as well.
  assert.equal(lines(log, "createObjectURL").length, 0);
  assert.equal(lines(log, "click").length, 0);
});

test("the year's file is named for the year", async () => {
  const { save, log } = phone();
  assert.equal(await save(summary(), "2026"), "shared");
  assert.deepEqual(lines(log, "share"), ["share 1 nova-wrapped-2026.png"]);
});

test("a phone is known by its coarse pointer which can't hover, and shares", async () => {
  const { save, log } = phone({ device: "phone" });
  assert.equal(await save(), "shared");
  assert.deepEqual(lines(log, "matchMedia"), ["matchMedia (hover: none) and (pointer: coarse)"]);
  assert.equal(lines(log, "share ").length, 1);
});

test("a computer downloads it, though its browser says it could share the file: its share window may not save it", async () => {
  const { save, log, links, clock } = phone({ device: "computer" });
  assert.equal(await save(summary(), "2026-11"), "saved");
  assert.equal(lines(log, "share ").length, 0);
  assert.equal(links.length, 1);
  assert.equal(links[0].download, "nova-wrapped-2026-11.png");
  clock.run();
  assert.equal(lines(log, "revokeObjectURL").length, 1);
});

test("a browser which can't say what it is, with no matchMedia or one which breaks, downloads it", async () => {
  for (const device of ["missing", "throws"]) {
    const { save, log, links, clock } = phone({ device });
    assert.equal(await save(), "saved", device);
    assert.equal(lines(log, "share ").length, 0, device);
    assert.equal(links.length, 1, device);
    clock.run();
    assert.equal(lines(log, "revokeObjectURL").length, 1, device);
  }
});

test("where the phone can't share it, it is downloaded through a link with an object address, and the address is let go", async () => {
  const { save, log, links, addresses, clock } = phone({ share: "cannot" });
  assert.equal(await save(summary(), "2026-11"), "saved");
  assert.equal(lines(log, "share ").length, 0);
  assert.equal(links.length, 1);
  assert.equal(links[0].download, "nova-wrapped-2026-11.png");
  assert.equal(links[0].href, addresses[0]);
  assert.ok(addresses[0].startsWith("blob:"));
  assert.deepEqual(lines(log, "createObjectURL"), ["createObjectURL image/png"]);
  // Pressed, and taken off the page again.
  assert.deepEqual(lines(log, "click"), [`click nova-wrapped-2026-11.png ${addresses[0]}`]);
  assert.deepEqual(lines(log, "append link"), ["append link"]);
  assert.deepEqual(lines(log, "remove link"), ["remove link"]);
  // The address is revoked, but not before the browser has had time to take the file from it.
  assert.equal(lines(log, "revokeObjectURL").length, 0);
  assert.ok(clock.waits.length === 1 && clock.waits[0] >= 1000, String(clock.waits));
  clock.run();
  assert.deepEqual(lines(log, "revokeObjectURL"), [`revokeObjectURL ${addresses[0]}`]);
});

test("a share check which breaks, or a file which can't be made, still leaves the download", async () => {
  for (const options of [{ share: "throws" }, { files: "breaks" }]) {
    const { save, log, links, clock } = phone(options);
    assert.equal(await save(), "saved", JSON.stringify(options));
    assert.equal(lines(log, "share ").length, 0, JSON.stringify(options));
    assert.equal(links.length, 1, JSON.stringify(options));
    clock.run();
    assert.equal(lines(log, "revokeObjectURL").length, 1, JSON.stringify(options));
  }
});

test("a phone with no share at all downloads it", async () => {
  const { save, log, links, clock } = phone({ share: "missing" });
  assert.equal(await save(), "saved");
  assert.equal(links.length, 1);
  clock.run();
  assert.equal(lines(log, "revokeObjectURL").length, 1);
});

test("closing the share sheet is a cancel, no failure, and nothing is downloaded after it", async () => {
  const { save, log, links, clock } = phone({ share: "cancelled" });
  assert.equal(await save(), "cancelled");
  // It was asked to share, and that was all: no link, no object address to let go of, no timer left.
  assert.equal(lines(log, "share ").length, 1);
  assert.equal(links.length, 0);
  assert.equal(lines(log, "createObjectURL").length, 0);
  assert.deepEqual(clock.waits, []);
});

test("only the sheet being closed is a cancel: it is known by the error's name, not by its words", async () => {
  const closed = phone({ share: "cancelled" });
  assert.equal(await closed.save(), "cancelled");
  // An error which says "canceled" in its message, but isn't an AbortError, is not a cancel.
  const other = phone({ share: "refused" });
  assert.equal(await other.save(), "saved");
});

test("a share which the browser won't have is downloaded instead", async () => {
  const { save, log, links, clock } = phone({ share: "denied" });
  assert.equal(await save(), "saved");
  assert.equal(lines(log, "share ").length, 1);
  assert.equal(links.length, 1);
  clock.run();
  assert.equal(lines(log, "revokeObjectURL").length, 1);
});

test("a share which fails for any reason but the sheet being closed is downloaded, and fails if that fails too", async () => {
  for (const share of ["denied", "refused", "nothing"]) {
    const downloaded = phone({ share });
    assert.equal(await downloaded.save(), "saved", share);
    assert.equal(lines(downloaded.log, "share ").length, 1, share);
    assert.equal(downloaded.links.length, 1, share);
    assert.equal(downloaded.links[0].download, "nova-wrapped-2026-11.png", share);
    downloaded.clock.run();
    assert.equal(lines(downloaded.log, "revokeObjectURL").length, 1, share);
    // And where the download breaks as well, it is a failure, and not a cancel.
    const broken = phone({ share, click: "throws" });
    assert.equal(await broken.save(), "failed", share);
    broken.clock.run();
    assert.equal(lines(broken.log, "revokeObjectURL").length, 1, share);
  }
});

test("a download which can't be pressed fails, and its address is let go all the same", async () => {
  const { save, log, clock } = phone({ share: "cannot", click: "throws" });
  assert.equal(await save(), "failed");
  clock.run();
  assert.equal(lines(log, "revokeObjectURL").length, 1);
});

test("a canvas which can't be had, or gives no picture, or won't, fails, and nothing is thrown", async () => {
  for (const canvas of ["none", "blank", "tainted"]) {
    const { save, log, links } = phone({ canvas });
    assert.equal(await save(), "failed", canvas);
    assert.equal(links.length, 0, canvas);
    assert.equal(lines(log, "share").length, 0, canvas);
  }
});

test("without a card there is nothing to save, and nothing is thrown", async () => {
  for (const odd of [null, "summary", 7, false]) {
    const { save, log } = phone();
    assert.equal(await save(odd), "failed", String(odd));
    assert.equal(lines(log, "share").length, 0, String(odd));
  }
});

test("it never says anything but shared, saved, cancelled or failed", async () => {
  const seen = new Map();
  for (const share of ["works", "cancelled", "denied", "refused", "nothing", "cannot", "throws", "missing"]) {
    for (const picture of ["loads", "fails"]) {
      const result = await phone({ share, picture }).save();
      seen.set(share, new Set([...(seen.get(share) ?? []), result]));
    }
  }
  assert.deepEqual([...seen.keys()].map((share) => `${share}: ${[...seen.get(share)].join()}`), [
    "works: shared", "cancelled: cancelled", "denied: saved", "refused: saved", "nothing: saved", "cannot: saved", "throws: saved",
    "missing: saved",
  ]);
  // And a canvas which can't give a picture is the only other way to fail.
  assert.equal(await phone({ canvas: "blank" }).save(), "failed");
});

test("the script makes the parts the page and these tests use", () => {
  const parts = load();
  assert.deepEqual(Object.keys(parts).sort(), ["cover", "fileName", "fit", "layout", "save", "wrap"]);
  assert.equal(typeof parts.save, "function");
});
