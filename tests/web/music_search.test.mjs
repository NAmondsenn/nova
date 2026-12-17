// The settings page's Find music - what each song row says and does, which rows a page of
// them holds, and when the page keeps asking how its Gets are going - see
// voice_assistant/web/music_search.js.
//
// The script never touches the page, so it is run in an empty context and NovaMusicSearch
// read off it. What it gives is copied out through JSON before it is compared, as arrays and
// objects made in another context aren't equal to this one's, and only small strings, numbers
// and lists of them are compared.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const SCRIPT = readFileSync(new URL("../../voice_assistant/web/music_search.js", import.meta.url), "utf8");

const context = vm.createContext({});
vm.runInContext(SCRIPT, context, { filename: "music_search.js" });
const Search = context.NovaMusicSearch;

const plain = (value) => JSON.parse(JSON.stringify(value));

// A row as the brain's Row.as_dict() gives it, with whatever a test changes laid over it.
const row = (changes = {}) => ({
  id: "1001",
  title: "Song One",
  artists: ["Artist One"],
  album: "Album One",
  label: null,
  best: false,
  cover: true,
  state: "get",
  reason: null,
  ...changes,
});

const view = (changes) => plain(Search.rowView(row(changes)));

// Rows with ids "1" to "n".
const rows = (n) => Array.from({ length: n }, (_, at) => row({ id: String(at + 1), title: `Song ${at + 1}` }));
const ids = (list) => plain(list).map((one) => one.id);

test("a row's sub-line is its artists, then its album", () => {
  assert.equal(view({ artists: ["Artist One", "Artist Two"] }).sub, "Artist One, Artist Two · Album One");
  assert.equal(view({}).sub, "Artist One · Album One");
});

test("a row with no album, or no artists, leaves that part and its dot out", () => {
  assert.equal(view({ album: "" }).sub, "Artist One");
  assert.equal(view({ album: null }).sub, "Artist One");
  assert.equal(view({ artists: [] }).sub, "Album One");
  assert.equal(view({ artists: [], album: "" }).sub, "");
});

test("a row's title is its own", () => {
  assert.equal(view({ title: "Song Two" }).title, "Song Two");
});

test("a row with no version label has none, and one with a label keeps it", () => {
  assert.equal(view({}).label, null);
  assert.equal(view({ label: "" }).label, null);
  assert.equal(view({ label: "Live" }).label, "Live");
});

test("the best match is marked, and only it", () => {
  assert.equal(view({ best: true }).best, true);
  assert.equal(view({}).best, false);
});

test("each state is the row's action", () => {
  assert.equal(view({ state: "get" }).action, "get");
  assert.equal(view({ state: "getting" }).action, "getting");
  assert.equal(view({ state: "in_library" }).action, "in_library");
  assert.equal(view({ state: "failed" }).action, "failed");
});

test("a state the page doesn't know is offered as a Get", () => {
  assert.equal(view({ state: "something new" }).action, "get");
  assert.equal(view({ state: undefined }).action, "get");
});

test("a failed row says why in its sub-line when it was told, and its artists when it wasn't", () => {
  assert.equal(view({ state: "failed", reason: "Nothing to download." }).sub, "Nothing to download.");
  assert.equal(view({ state: "failed", reason: null }).sub, "Artist One · Album One");
  assert.equal(view({ state: "failed", reason: "" }).sub, "Artist One · Album One");
  // A reason left on a row which isn't failed any more isn't shown.
  assert.equal(view({ state: "get", reason: "Nothing to download." }).sub, "Artist One · Album One");
});

test("polling is needed only while a row is Getting", () => {
  assert.equal(Search.needsPolling([]), false);
  assert.equal(Search.needsPolling([row(), row({ state: "in_library" }), row({ state: "failed" })]), false);
  assert.equal(Search.needsPolling([row(), row({ state: "getting" })]), true);
  assert.equal(Search.needsPolling(null), false);
});

test("a page holds eight rows from where it starts", () => {
  assert.equal(Search.PAGE_ROWS, 8);
  assert.deepEqual(ids(Search.pageOf(rows(19), 0)), ["1", "2", "3", "4", "5", "6", "7", "8"]);
  assert.deepEqual(ids(Search.pageOf(rows(19), 16)), ["17", "18", "19"]);
  assert.deepEqual(ids(Search.pageOf(rows(3), 0)), ["1", "2", "3"]);
});

test("More results goes on eight, and back to the first after the last", () => {
  assert.equal(Search.nextStart(0, 19), 8);
  assert.equal(Search.nextStart(8, 19), 16);
  assert.equal(Search.nextStart(16, 19), 0);
  assert.equal(Search.nextStart(16, 24), 0);
  assert.equal(Search.nextStart(0, 8), 0);
});

test("More results is offered only with more rows than a page", () => {
  assert.equal(Search.hasMore(8), false);
  assert.equal(Search.hasMore(9), true);
  assert.equal(Search.hasMore(0), false);
});

test("More results says Back to the first on the last page, and More results before it", () => {
  assert.equal(Search.moreLabel(0, 19), "More results");
  assert.equal(Search.moreLabel(8, 19), "More results");
  assert.equal(Search.moreLabel(16, 19), "Back to the first");
  assert.equal(Search.moreLabel(16, 24), "Back to the first");
  assert.equal(Search.moreLabel(8, 16), "Back to the first");
});

test("with one page, which hides the button, the label stays More results", () => {
  assert.equal(Search.moreLabel(0, 8), "More results");
  assert.equal(Search.moreLabel(0, 3), "More results");
  assert.equal(Search.moreLabel(0, 0), "More results");
});

test("states asked for again change only the rows they name", () => {
  const before = [row({ id: "1", state: "getting" }), row({ id: "2", state: "getting" }), row({ id: "3" })];
  const after = plain(Search.withStates(before, {
    "1": { state: "in_library", reason: null },
    "2": { state: "failed", reason: "Nothing to download." },
  }, ["1", "2"]));
  assert.deepEqual(after.map((one) => one.state), ["in_library", "failed", "get"]);
  assert.deepEqual(after.map((one) => one.reason), [null, "Nothing to download.", null]);
  assert.deepEqual(after.map((one) => one.title), ["Song One", "Song One", "Song One"]);
  // The rows given aren't changed.
  assert.equal(before[0].state, "getting");
});

test("a row asked about which the brain has forgotten is a Get again, and polling stops", () => {
  // Song 1 is still being got; song 2 the brain no longer knows (a restart); song 3 turned
  // Getting after the page asked, so it wasn't asked about and stays Getting.
  const before = [row({ id: "1", state: "getting" }), row({ id: "2", state: "getting", reason: "Old." }),
    row({ id: "3", state: "getting" })];
  const after = plain(Search.withStates(before, { "1": { state: "getting", reason: null } }, ["1", "2"]));
  assert.deepEqual(after.map((one) => one.state), ["getting", "get", "getting"]);
  assert.equal(after[1].reason, null);
  // With every row the brain forgot a Get, nothing is left to ask about.
  const forgotten = plain(Search.withStates([row({ id: "2", state: "getting" })], {}, ["2"]));
  assert.equal(Search.needsPolling(forgotten), false);
  assert.equal(before[1].state, "getting");
});

test("a row a Get answered with takes its place, and a row of no id here changes nothing", () => {
  const before = rows(3);
  const after = plain(Search.withRow(before, row({ id: "2", title: "Song 2", state: "getting" })));
  assert.deepEqual(after.map((one) => one.state), ["get", "getting", "get"]);
  assert.deepEqual(ids(Search.withRow(before, row({ id: "9", state: "getting" }))), ["1", "2", "3"]);
  assert.equal(before[1].state, "get");
});

test("the ids to ask states for are the Getting rows'", () => {
  const list = [row({ id: "1" }), row({ id: "2", state: "getting" }), row({ id: "3", state: "getting" })];
  assert.deepEqual(plain(Search.gettingIds(list)), ["2", "3"]);
});
