// The rules of Find music on Nova's settings page - see voice_assistant/settings_page.py
// (/api/music/search and the routes beside it) and voice_assistant/web/settings.js.
//
// A search answers with up to 24 songs SoulSync found, the best match first, each a row as
// voice_assistant/music_search.py's Row.as_dict() gives it. This decides what each row says
// and offers, which rows a page of them holds, and when the page keeps asking how its Gets
// are going. It never touches the page: it is given plain rows and gives plain data back, so
// it can be tested with no page at all. It sets one global, NovaMusicSearch, and is loaded
// before settings.js.

"use strict";

(() => {
  // Rows shown at once; More results shows the next as many.
  const PAGE_ROWS = 8;

  // How often the page asks how its Gets are going while one is Getting, in milliseconds.
  const POLL_EVERY = 5000;

  // The states a row can be in, which are also what its end of the row shows.
  const ACTIONS = ["get", "getting", "in_library", "failed"];

  // A row's artists then its album, as "Artist One, Artist Two · Album One", leaving out a
  // part it hasn't got.
  const credits = (row) => {
    const artists = Array.isArray(row.artists) ? row.artists.filter(Boolean).join(", ") : "";
    return [artists, row.album || ""].filter(Boolean).join(" · ");
  };

  // What a row shows: its title, the line under it, its version label or null, whether it's the
  // best match, and its action - "get", "getting", "in_library" or "failed". A failed row's line
  // is why, when it was told; a state the page doesn't know is offered as a Get.
  const rowView = (row) => {
    const action = ACTIONS.includes(row.state) ? row.state : "get";
    const failedWhy = action === "failed" && row.reason ? String(row.reason) : "";
    return {
      title: String(row.title == null ? "" : row.title),
      sub: failedWhy || credits(row),
      label: row.label ? String(row.label) : null,
      best: Boolean(row.best),
      action,
    };
  };

  // Whether any row is Getting, for the page to keep asking how it's going.
  const needsPolling = (rows) => Array.isArray(rows) && rows.some((row) => row.state === "getting");

  // The ids of the rows which are Getting, which the page asks states for.
  const gettingIds = (rows) => rows.filter((row) => row.state === "getting").map((row) => row.id);

  // The rows a page shows, starting at `start`.
  const pageOf = (rows, start) => rows.slice(start, start + PAGE_ROWS);

  // Where More results starts the next page: eight on, or the first again after the last.
  const nextStart = (start, count) => (start + PAGE_ROWS < count ? start + PAGE_ROWS : 0);

  // Whether there's more than one page, for More results to be offered.
  const hasMore = (count) => count > PAGE_ROWS;

  // What More results says: "Back to the first" on the last page, where it wraps round, so the
  // wrap isn't a surprise; "More results" before it, and with one page, when it's hidden anyway.
  const moreLabel = (start, count) => (hasMore(count) && nextStart(start, count) === 0
    ? "Back to the first" : "More results");

  // The rows with the states asked for again laid over them: {id: {state, reason}}. An id
  // which was asked about but is absent is one the brain has forgotten - it restarted, or the
  // song dropped out of what it remembers - so nothing is being got for it, and its row is a
  // Get again, rather than Getting and asked about for ever. A row not asked about stays as it was.
  const withStates = (rows, states, asked) => rows.map((row) => {
    const now = states && Object.prototype.hasOwnProperty.call(states, row.id) ? states[row.id] : null;
    if (now) return { ...row, state: now.state, reason: now.reason == null ? null : now.reason };
    return Array.isArray(asked) && asked.includes(row.id) ? { ...row, state: "get", reason: null } : row;
  });

  // The rows with one a Get answered with in place of its own; a row of an id not here changes nothing.
  const withRow = (rows, changed) => rows.map((row) => (row.id === changed.id ? { ...changed } : row));

  globalThis.NovaMusicSearch = {
    PAGE_ROWS, POLL_EVERY, rowView, needsPolling, gettingIds, pageOf, nextStart, hasMore, moreLabel,
    withStates, withRow,
  };
})();
