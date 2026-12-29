// Nova's settings page - see voice_assistant/settings_page.py.
//
// Everything shown comes from /api/state, and what Nova's doing right now from
// /api/live, each asked for again every so often while the page is in view. Every
// change is sent with the X-Nova header, which the page only accepts changes with.
// Anything from Nova - a fact it remembers, a line from its log - is put on the page
// as text, never as HTML, and styles are only ever set through the CSSOM, since the
// page's Content-Security-Policy allows nothing inline.
//
// Through NPM the page needs its own password: /api/login-state is asked first, and
// until there's a login only the login form is shown and nothing else is asked for.
// Any API refused later for want of one - a login which ended meanwhile - brings the
// form back.

"use strict";

// How often what Nova's doing, and everything else, is asked for while the page is
// in view, in milliseconds.
const LIVE_EVERY = 1500;
const STATE_EVERY = 20000;

// What's playing, and Home Assistant's lights and scripts and scenes, are asked for
// apart from the rest, as either can be slow - the music more often, as it changes
// more, in milliseconds.
const MUSIC_EVERY = 5000;
const HOME_EVERY = 15000;

// The batteries change slowly, and every look asks Home Assistant, so once a minute.
const BATTERIES_EVERY = 60000;

// The followed teams change only when one is followed or removed, here or in Home
// Assistant, and every look asks it, so once a minute too.
const FOOTBALL_EVERY = 60000;
// How often the Helper section asks how the helper is, and what it has spent today.
const HELPER_EVERY = 30000;

// How long after a team is followed or removed the teams are asked for again, in
// milliseconds: Home Assistant runs its sensor again within about five seconds of its box
// changing, and until then the sensor still shows the team as it was. Eight, for margin.
const FOOTBALL_SETTLES = 8000;

// The kinds of announcement a followed team has a switch for, as the brain names them
// and as the page labels them, in the order they are said in a match.
const FOOTBALL_SWITCHES = [
  ["starting", "Starting"],
  ["goals", "Goals"],
  ["half_time", "Half time"],
  ["second_half", "Second half"],
  ["full_time", "Full time"],
];

// How the library check for clean songs is going. A song takes about half a minute to
// hear, with no GPU, so every ten seconds shows each one it's on while a check runs; with
// none running, once a minute is enough to see a download's swap listed. See docs/decisions/0022.
const CLEAN_RUNNING_EVERY = 10000;
const CLEAN_EVERY = 60000;

// The library check's lists, as the brain names them and as the page heads them.
const CLEAN_LISTS = [
  ["swapped", "Clean and swapped"],
  ["only_clean", "Left out"],
  ["unsure", "Unsure"],
  ["couldnt", "Couldn't swap"],
];

// The calendars' sign-in changes only when it's done here or removed in Google, and
// Nova reads Google's list of them every five minutes at most, so once a minute too.
const CALENDARS_EVERY = 60000;

// What Home Assistant has to choose from changes when something is added to it, and every
// look asks it, so once a minute too.
const HOME_CHOICES_EVERY = 60000;
// How often the Approvals section asks Nova for the passkeys, who can approve and the recent
// approvals - and so how soon an approval given elsewhere is listed.
const APPROVALS_EVERY = 20000;
// How long the phone's passkey prompt may wait for him while a passkey is added, as the
// approval page's does.
const PASSKEY_WAIT = 120000;
// The most passkeys Nova keeps, as passkeys.py has it.
const MOST_PASSKEYS = 3;
// Where a passkey can be added, as Nova says it when one is begun elsewhere (settings_page.py's NOT_HTTPS).
const NOT_HTTPS = "Passkeys can only be added at the page's https address: https:// and the brain's name on your "
  + "tailnet, once HTTPS certificates are on in Tailscale's admin page.";

// How long the page waits for Nova to begin answering, in milliseconds, before it gives
// up on a request. Without it one that hangs holds up what asks next for good, as each
// of every()'s runs waits for the one before. A change is given longer than a look, as
// some wait on Google or Home Assistant.
const LOOK_WITHIN = 30000;
const CHANGE_WITHIN = 60000;

// The least time between volume changes sent while a slider's dragged, in
// milliseconds - often enough for the beep to keep up with the finger, without
// asking for every step - and between a light's, which take Home Assistant longer.
const VOLUME_EVERY = 180;
const LIGHT_EVERY = 250;
// And between a battery's marks as they're stepped, each save of which asks Home Assistant first.
const MARK_EVERY = 250;

// How long Undo is offered once something's removed, in milliseconds. Nova keeps what
// was removed a little longer - see voice_assistant/undo.py.
const UNDO_SHOWN = 10000;

// The least time between two reloads for an update, the first counted from when the page
// was loaded, in milliseconds - so a brain in a crash loop, or its version flipping
// mid-update, makes the page reload no more than once a minute.
const RELOAD_GAP = 60000;

// What can be typed in, so a reload would lose it - a tapped switch or slider keeps the
// focus in Chromium, but nothing half-done goes with it, as each sends its change at once.
const TYPED = new Set(["text", "password", "number", "time", "url", "search", "email", "tel", "textarea"]);

// The forms always on show, which empty themselves once sent - so anything in one which
// differs from how the page drew it is half done, wherever the focus has gone since: a
// time picked for an alarm, then its Repeats tapped, say.
const ALWAYS_SHOWN = ["add-alarm", "add-satellite", "setup-add", "add-display", "play-something", "follow-team", "add-passkey"];

// The colours offered as swatches on a light which can be set to one, as a hue in
// degrees and a saturation in percent.
const SWATCHES = [
  { name: "Red", hue: 0, saturation: 100 },
  { name: "Orange", hue: 28, saturation: 100 },
  { name: "Yellow", hue: 52, saturation: 100 },
  { name: "Green", hue: 120, saturation: 100 },
  { name: "Cyan", hue: 180, saturation: 100 },
  { name: "Blue", hue: 240, saturation: 100 },
  { name: "Purple", hue: 275, saturation: 100 },
  { name: "Pink", hue: 325, saturation: 70 },
];

// The warmest and coolest white a light's icon is tinted as, in red, green and blue.
const WARM_WHITE = [255, 177, 90];
const COOL_WHITE = [214, 230, 255];

// How many playlists are offered before the rest are tucked behind a button.
const MOST_PLAYLISTS = 12;

// How many of the recent problems are shown, each cut to two lines, before "Show all" -
// enough to see whether anything's wrong without scrolling past eight on a phone.
const FEWEST_PROBLEMS = 3;

// Said in the Music section when there's no player and Nova doesn't say why.
const NO_PLAYER = "Music needs a music player, which isn't set up. Choose Navidrome or Spotify below.";
// Said where Home Assistant is needed, with no answer of Nova's to say instead - settings_page.py's
// NO_HOME, word for word.
const NO_HOME = "This needs Home Assistant, which isn't set up. Add its address under Everything else, and its token under Keys.";

// Said in a line kept in view while Nova can't be reached, as the masthead may be scrolled away.
const UNREACHABLE = "Can't reach Nova: showing what it last said";

// What a part of the page says until its first answer: while it's awaited, and once a look has failed.
const ASKING = "Asking Nova…";
const UNANSWERED = "Nova didn't answer for this. It will be tried again.";

// Where each look's row goes until its first answer, by the part of the page it draws - see awaited. A
// place is a list, which the row is the one row of, or a note of its own in the page, with what is
// shown (`shows`) and hidden (`hides`) meanwhile: an add form under a list, a player that would say
// nothing plays. What's hidden is shown again at the first answer, before the part is drawn, which
// may hide it again.
const AWAITED = {
  state: [
    { note: "status-awaiting", hides: ["problems-title", "problems"] },
    { list: "satellites", hides: ["add-satellite", "mute-list"] },
    { note: "setup-awaiting", hides: ["setup-body"] },
    { note: "sound-awaiting", hides: ["volumes-hint"] },
    { list: "clock", hides: ["add-alarm"] },
    { list: "displays", hides: ["add-display"] },
    { list: "memories" },
    { note: "keys-awaiting" },
    { list: "own-routines", hides: ["new-routine"] },
    { list: "updates-machines", hides: ["update-now"] },
    // The sections which hold only settings.
    ...["journeys", "news", "article", "claude", "helper", "conversation", "phone", "plans", "notifications", "else"].map((id) => ({ note: `${id}-awaiting` })),
  ],
  music: [{ note: "music-awaiting", hides: ["music"] }],
  clean: [{ note: "clean-awaiting", shows: ["clean-title"] }],
  home: [{ list: "lights" }],
  homeChoices: [{ list: "lists", shows: ["lists-title"] }],
  batteries: [{ list: "batteries" }],
  football: [{ list: "football" }],
  // The section's own note for why there are none, kept for it to say once it has an answer.
  calendars: [{ note: "calendars-missing", kept: true }],
  approvals: [{ list: "passkeys", hides: ["add-passkey", "recent-approvals-title", "recent-approvals"] }],
};

// What Nova's doing, in words. While it waits, what it waits for is the looked-after satellite's:
// see waitingFor.
const DOING = { listening: "Listening", thinking: "Thinking", speaking: "Speaking", offline: "Can't reach Nova" };

// A satellite which isn't connected, and a push-to-talk computer waiting, as its row in Satellites says
// it - and the masthead too, for the one looked after.
const NOT_CONNECTED = "Not connected";
const KEY_PRESS = "Waiting for a press";
// The phone has no key to press: it is tapped.
const TAP = "Waiting for a tap";
// What a push-to-talk satellite waits for: a press of its key, or a tap on a phone.
function pressWait(satellite) {
  return satellite.machine === "phone" ? TAP : KEY_PRESS;
}
// What the masthead and Sound and voice say before any satellite has been added, and what the masthead says
// while those added have never connected: where the list's own row for it leads, in the same words.
const NO_SATELLITE = "No satellite yet: set one up under Set-up";
const NONE_HEARD_FROM = "No satellite has connected yet: set one up under Set-up";
// Sound and voice's note for a satellite not connected, which has no volumes to show.
const NO_VOLUMES = "This satellite isn't connected, so its volumes can't be changed.";

const VOLUMES = {
  general: { label: "Voice", icon: "i-voice" },
  alarm: { label: "Timers and alarms", icon: "i-alarm" },
  music: { label: "Music", icon: "i-music" },
};

// Every setting's input or select, wherever it is drawn: each is part of the one settings
// form by its form attribute, so this is what that form holds - its events don't reach it
// from outside it, and an input outside it isn't found from it by a selector.
const SETTING_INPUTS = 'input[form="settings"], select[form="settings"]';

// The night's two settings - quiet hours, which there are none of while they're the same.
const NIGHT = ["ntfy.quiet_from", "ntfy.quiet_until"];

// What Nova says of a setting used at once, which the page leaves unsaid: only a setting which
// waits for a restart says so under its label (the words of NOW in settings_page.py).
const USED_NOW = "Used straight away";

// How long a setting or control found by a search stays marked after it is opened to, in
// milliseconds.
const FOUND_FOR = 2000;

// What is said under a section's settings, by the section's id.
const SETTINGS_HINTS = {
  journeys: "Places are your zones in Home Assistant.",
  phone: "For Nova's app on your phone. Your car and your fingerprint are on your phone's row, under Satellites.",
};

// The words a choice is shown in, by its setting and then its word in config.yaml, which is
// still what is saved. A choice not here reads well as its word with a capital ("Navidrome").
const CHOICE_WORDS = {
  "conversation.talk_over": {
    voice_at_computers: "Your voice, with headphones",
    voice: "Your voice, anywhere",
    wake_word_or_press: "The wake word or a press",
  },
  "conversation.bigger_model": { "claude-sonnet-5-5": "Sonnet 5.5", "claude-opus-5-5": "Opus 5.5" },
  "computer.search_site": { duckduckgo: "DuckDuckGo" },
  "helper.code_pays": { plan: "Your Claude plan", key: "Your Claude key" },
  "journeys.distance_unit": { km: "Kilometres" },
  "updates.follow": { every_change: "Every change" },
};

const DAY = 24 * 60 * 60 * 1000;

// The screens wide enough for the list and a section side by side, as settings.css has them.
const WIDE = "(min-width: 1180px)";

// This load of the page, made afresh by each: the mark on every history entry it makes. An entry
// with no mark, or another load's, may have under it an entry of a document gone before - after a
// reload, say - which Back would load afresh, losing what's unsaved, rather than tell this one of.
// Not a secret, so Math.random will do.
const PAGE_LOAD = Math.random().toString(16).slice(2, 10);

let activity = "idle";
let wakeWord = "Hey Nova";
// Whether the microphone's muted, as /api/state last said - Home Assistant can change it too.
let muted = false;

// The satellites, as /api/state last said, and the one the user has chosen to look
// after - or null for the default. The choice is only offered when there's more than one.
let satellites = [];
let chosen = null;
// The looked-after satellite's own row in what /api/state last said, for what the masthead and the mute
// row say: null when none has been added, and undefined while the satellites' file can't be read, which
// leaves no telling. `satelliteSaid` is whether /api/state has said, for the one looked after now.
let lookedAfter;
let satelliteSaid = false;

// The port the brain serves the clock displays on, as /api/state last said - 0 while it
// doesn't - for the address a clock's new password is opened at.
let displaysPort = 0;

// The timers on the page, ticked down every second, as [where it's shown, when it's due].
let counting = [];

// What each list on the page was last drawn from, so it's only drawn again when that
// changes - rather than every time, sweeping away a button that's been tabbed to.
const drawn = {};

// Each volume's slider, and each light, kept rather than drawn again, so one being
// dragged isn't replaced from under the finger.
const sliders = {};
const lights = {};

// What /api/music last said, and when, for how far through the song is meanwhile -
// and whether every playlist is shown.
let music = null;
let musicAt = 0;
// When Nova was found out of reach, while it is, or null: the song's bar stops there, as nothing says it played on.
let unreachableSince = null;
let allPlaylists = false;

// Find music: the rows of the latest search, as /api/music/search gave them; where the page of
// them shown starts; which search is the latest, so an answer to one since replaced is dropped;
// and the wait before states are asked for again, and whether they're being asked now.
let foundSongs = [];
let songsStart = 0;
let songsSearch = 0;
let songsTimer = null;
let songsAsking = false;

// The recent problems, newest first, as /api/state last said - and whether all of them are
// shown, whole.
let recentProblems = [];
let allProblems = false;
// Whether the problems are to be measured again once the web font is there.
let measuringAgain = false;

// What /api/home last said.
let home = null;

// What /api/batteries last said.
let batteries = null;

// What /api/football last said.
let football = null;
// What /api/jobs last said, for the Helper section: whether the helper is set up and answering, what it has
// spent today, and how many of its jobs need him. The jobs themselves are the Jobs page's.
let helper = null;
// What /api/clean last said.
let cleanSongs = null;

// What /api/calendars said last.
let calendars = null;

// What /api/home-choices said last.
let homeChoices = null;

// What /api/approvals said last, and whether a passkey's being added - from Add a passkey
// until Nova has answered, the phone's own prompt in between.
let approvals = null;
let passkeyComing = false;

// What /api/state last said of why Nova's saved settings can't be read, or "" when they can,
// and the paragraphs which say it, one at the top of each section's settings.
let settingsProblem = "";
let problemLines = [];

// What /api/state said the last time it was asked, or null before it has answered and after
// a try which failed. A failed load leaves each part of the page as it was drawn, but the
// list's lines and its attention rows are never an old value shown as now, so they are made
// from this and from `worked`, not from what the page still shows.
let stateSaid = null;

// What /api/state last said at all, for the list while Nova is out of reach: the page then says
// that what it shows is what Nova last said, dims it, and the list is that too - see currentView.
let stateKept = null;

// The parts of the list ("state", and those of `worked`) still showing what Nova last said before
// it went out of reach: all of them from when it is found gone, each until its own look next ends
// with Nova back, so that a line neither empties while Nova is gone nor blinks empty as it returns.
const lastSaid = new Set();

// Whether the last try of each of the other loads worked. Several swallow a failure and keep
// what they held before it, which is then from the past.
const worked = { music: false, home: false, batteries: false, football: false, helper: false, calendars: false, approvals: false };

// Each part of the page's first answer, by the part, as AWAITED has them: true once one has come and the
// part has been drawn from it, false while its last look failed before then, "asking" while one is awaited.
const firstAnswers = {};

// Whether the save bar offers to restart Nova rather than to save - once a save has
// something which waits for a restart, while nothing else is waiting to be saved - and
// what that save said, which names what waits.
let offerRestart = false;
let restartSaid = "";

// Whether the page is waiting for a login, as it is through NPM without one - when
// nothing is asked for, as Nova would refuse it all - and what /api/login-state said
// last: which route the page was reached by, whether that route may do everything the page does,
// and whether the page password is set.
let locked = true;
let loginState = null;

// Whether login-state has been read since load() last looked - so the first load, straight
// after the look at start-up, doesn't ask again - and whether the page has looked at all
// yet, as only the first look moves the focus to the password, never one mid-use.
let loginFresh = false;
let firstLook = true;

// Each of every()'s runs, to be started again once the page is unlocked.
const runners = [];

// The version of the page's own files the brain had when the page first asked, whether
// a later answer has said another - the brain's been updated since, and the page is out
// of date - and when the page last loaded or reloaded, for RELOAD_GAP. Also the notice
// shown while it waits to reload, if it is.
let pageVersion = null;
let updated = false;
let reloadedAt = Date.now();
let updateNotice = null;

// Whether the brain's being asked if it's up, just before a reload.
let reloadChecking = false;

// Making things

function element(tag, text, className) {
  const made = document.createElement(tag);
  if (text !== undefined) made.textContent = text;
  if (className) made.className = className;
  return made;
}

// One of the icons in the page's sprite.
function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#${name}`);
  svg.append(use);
  return svg;
}

// A coloured dot for how something's doing: "good", "bad", "warning" or "off". What it
// means is always said in words beside it too.
function dot(mood) {
  const made = element("span", undefined, `dot ${mood}`);
  made.setAttribute("aria-hidden", "true");
  return made;
}

function emptyRow(text, mood) {
  const row = element("li", undefined, "empty");
  if (mood) row.append(dot(mood));
  row.append(element("span", text, "what"));
  return row;
}

// The question asked before something is removed which no Undo puts back - a satellite, a clock, a passkey,
// a routine - each the same way: what goes, that it's for good, and what is lost with it. What has an Undo
// - a timer, an alarm, a fact, a followed team - goes at once and isn't asked about.
function removalQuestion(what, lost) {
  return `Remove ${what}? This can't be undone. ${lost}`;
}

function removeButton(label, onClick) {
  const button = element("button", undefined, "icon-button danger");
  button.type = "button";
  button.title = label;
  button.setAttribute("aria-label", label);
  button.append(icon("i-close"));
  button.addEventListener("click", onClick);
  return button;
}

function capitalised(text) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// One name for a satellite, wherever the page says one: the name Nova says it by - "the PC", or the
// first name given it under "Also called" - which the brain sends as `spoken`, and which is its machine
// name where two would be said alike. The machine name is otherwise only for what is typed: into its
// set-up, and to go ahead with a new password.

// A machine name which is only the kind of machine, in its usual case, for a satellite the brain has
// no other word for yet: one added and not yet heard from.
const MACHINE_NAMES = { pc: "PC", pi: "Pi", mac: "Mac", phone: "Phone" };

// How a satellite is said in the middle of a line: "the PC", "Desk".
function spokenOf(satellite) {
  const spoken = satellite.spoken || satellite.name;
  return spoken === satellite.name && MACHINE_NAMES[spoken] ? MACHINE_NAMES[spoken] : spoken;
}

// The same for one known here only by its machine name - in the updates' list, or as a clock's or a
// routine's satellite - from the satellites /api/state last gave. One it doesn't have, removed since,
// is its machine name.
function spokenByName(name) {
  return spokenOf(satellites.find((one) => one.name === name) || { name });
}

// The same where it starts a line or heads a row: "The PC", "Desk".
function nameOf(satellite) {
  return capitalised(spokenOf(satellite));
}

function counted(count, one, many) {
  return `${count} ${count === 1 ? one : many}`;
}

// Times

function clockTime(date) {
  return date.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
}

// Today, tomorrow, yesterday, a day this week, or a date.
function dayOf(date) {
  const midnight = (day) => new Date(day.getFullYear(), day.getMonth(), day.getDate());
  const days = Math.round((midnight(date) - midnight(new Date())) / DAY);
  if (days === 0) return "Today";
  if (days === 1) return "Tomorrow";
  if (days === -1) return "Yesterday";
  if (Math.abs(days) < 7) return date.toLocaleDateString("en-GB", { weekday: "long" });
  return date.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

function since(date) {
  const day = dayOf(date);
  return day === "Today" ? `Since ${clockTime(date)}` : `Since ${day === "Yesterday" ? "yesterday" : day}`;
}

// How long something's been going, roughly.
function duration(seconds) {
  const minutes = Math.floor(seconds / 60);
  if (minutes < 1) return "Just started";
  if (minutes < 60) return counted(minutes, "minute", "minutes");
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return counted(hours, "hour", "hours");
  const days = Math.floor(hours / 24);
  const left = hours % 24;
  return left ? `${counted(days, "day", "days")} ${counted(left, "hour", "hours")}` : counted(days, "day", "days");
}

// How long a timer has left, as a kitchen timer shows it.
function countdown(dueAt) {
  const left = Math.max(0, Math.round(dueAt - Date.now() / 1000));
  if (!left) return "Now";
  const pad = (number) => String(number).padStart(2, "0");
  if (left >= 3600) return `${Math.floor(left / 3600)}:${pad(Math.floor((left % 3600) / 60))}:${pad(left % 60)}`;
  return `${Math.floor(left / 60)}:${pad(left % 60)}`;
}

// When a problem was logged, from the log's own "2026-10-20 17:02" - its time if it was
// today, and otherwise just its day.
function loggedAt(text) {
  const [date, time] = text.split(" ");
  const [year, month, day] = date.split("-").map(Number);
  const [hour, minute] = time.split(":").map(Number);
  const when = dayOf(new Date(year, month - 1, day, hour, minute));
  return when === "Today" ? time : when;
}

// The time, and the timers, every second.
function tick() {
  const now = new Date();
  document.getElementById("time").textContent = clockTime(now);
  document.getElementById("date-long").textContent =
    now.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });
  document.getElementById("date-short").textContent =
    now.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
  for (const [shown, dueAt] of counting) shown.textContent = countdown(dueAt);
  drawProgress();
  // One that's just gone off is asked about again, to show whether it's still ringing.
  if (counting.some(([, dueAt]) => dueAt * 1000 <= now)) {
    counting = counting.filter(([, dueAt]) => dueAt * 1000 > now);
    load();
  }
  setTimeout(tick, 1000 - (Date.now() % 1000) + 20);
}

// Talking to Nova

// Says how a change went, for a few seconds.
function toast(message, ok) {
  const shown = document.getElementById("toast");
  shown.textContent = message;
  shown.classList.toggle("bad", ok === false);
  shown.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => shown.classList.remove("show"), 4000);
}

// Says something was removed, with Undo, which sends back the token Nova answered
// with. Each removal has a toast of its own, stacked above the one for everything
// else, so a second removal doesn't take away the first's Undo. It goes once it's
// worked, or after UNDO_SHOWN - one refused, as it would clash with an alarm set
// since, can be tried again meanwhile. `reload` shows the part of the page the
// removal was in, as it did for the removal, once it's put back.
function undoToast(message, token, reload) {
  const shown = element("div", message, "toast undoable");
  shown.setAttribute("role", "status");
  const button = element("button", "Undo", "button quiet");
  button.type = "button";
  let timer;
  const gone = () => {
    clearTimeout(timer);
    shown.remove();
  };
  button.addEventListener("click", async () => {
    button.disabled = true;
    const result = await change("/api/undo", { token }, reload);
    if (result.success) gone();
    else button.disabled = false;
  });
  shown.append(button);
  document.getElementById("undos").append(shown);
  // Shown a frame after it's in the page, so it can fade in as the other toast does.
  requestAnimationFrame(() => shown.classList.add("show"));
  timer = setTimeout(gone, UNDO_SHOWN);
}

// A path which asks after the chosen satellite, if there is one.
function forChosen(path) {
  if (!chosen) return path;
  return `${path}${path.includes("?") ? "&" : "?"}satellite=${encodeURIComponent(chosen)}`;
}

// fetch, giving up with an AbortError if Nova hasn't begun to answer in time - which
// leaves out the answer's body, small and sent with its start.
function fetchWithin(path, options = {}, within = LOOK_WITHIN) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), within);
  return fetch(path, { ...options, signal: controller.signal }).finally(() => clearTimeout(timer));
}

// What Nova answered - and, refused for want of a login, the login form instead of
// the page. Through NPM that's a login which ended since the page was shown: 30 days
// on, or Log out everywhere on another device.
function answered(response) {
  if (response.status === 401) lockAgain();
  return response;
}

// Sends Nova a change, answering with what it said - for the chosen satellite, which
// only the changes to its own volumes, music, lights, mute and alarms look at. `within` is how
// long Nova is given to begin answering: longer for a change which waits for his OK.
async function send(path, body, within = CHANGE_WITHIN) {
  let response;
  try {
    response = answered(await fetchWithin(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Nova": "page" },
      body: JSON.stringify(chosen ? { ...body, satellite: chosen } : body || {}),
    }, within));
  } catch (error) {
    // Said as that rather than as unreachable: Nova got it, and may have done it.
    if (error.name === "AbortError") {
      return { success: false, message: "Nova didn't answer in time, so that may or may not have worked." };
    }
    throw error;
  }
  return response.json().catch(() => ({ success: false, message: "Nova didn't answer properly." }));
}

// Sends a change, says how it went, and shows the page as it is now - or, as reload,
// the part of it which changed. `within` is as send's. `toasted` says whether the answer is said in a
// toast, given the result: not where the caller says it in a place which stays, as the save bar does.
async function change(path, body, reload = load, within = CHANGE_WITHIN, toasted = () => true) {
  let result;
  try {
    result = await send(path, body, within);
  } catch (error) {
    result = { success: false, message: "Couldn't reach Nova." };
  }
  const message = result.message || (result.success ? "Done." : "That didn't work.");
  if (result.undo) undoToast(message, result.undo, reload);
  else if (toasted(result)) toast(message, result.success);
  await reload();
  return result;
}

// Says where a part of the page is drawn that its first answer is awaited - as a look begins, with `ok`
// left out - or that the look failed (false), and takes it away as the first answer comes (true), just
// before the part is drawn from it. Before then the part has nothing to show, or the page's own
// placeholder, which says nothing plays, say. Only until the first answer: once drawn, a part keeps
// what it showed through a failed look, and a failure is said until there's an answer, not "Asking"
// again at each try.
function awaited(part, ok) {
  const was = firstAnswers[part];
  if (was === true || (ok === undefined && was !== undefined) || (ok === false && was === false)) return;
  firstAnswers[part] = ok === undefined ? "asking" : ok;
  for (const place of AWAITED[part]) {
    const row = document.getElementById(place.list || place.note);
    if (ok) {
      for (const id of place.hides || []) document.getElementById(id).hidden = false;
      // Emptied for the part to draw into. A note of its own goes; the section's own is the part's to say.
      if (place.list) row.replaceChildren();
      else if (!place.kept) {
        row.hidden = true;
        row.textContent = "";
      }
      continue;
    }
    for (const id of place.shows || []) document.getElementById(id).hidden = false;
    for (const id of place.hides || []) document.getElementById(id).hidden = true;
    const words = ok === false ? UNANSWERED : ASKING;
    row.hidden = false;
    if (place.list) {
      const said = emptyRow(words);
      said.classList.add("awaiting");
      row.replaceChildren(said);
    } else {
      row.textContent = words;
    }
  }
}

async function load() {
  // Whether the page password is set may have changed on another device.
  if (loginFresh) loginFresh = false;
  else await checkLogin();
  if (locked) return;
  awaited("state");
  let state;
  try {
    const response = answered(await fetchWithin(forChosen("/api/state")));
    if (!response.ok) throw new Error(await response.text());
    state = await response.json();
  } catch (error) {
    // What's shown stays, and the star says Nova can't be reached. The list says nothing of
    // what it can't know, rather than what it last knew - but for what it keeps, dimmed, while
    // Nova is found out of reach (see lastSaid).
    stateSaid = null;
    if (unreachableSince === null) lastSaid.delete("state");
    awaited("state", false);
    drawList();
    return;
  }
  stateSaid = state;
  stateKept = state;
  lastSaid.delete("state");
  wakeWord = state.wake_word || wakeWord;
  muted = Boolean(state.muted);
  satellites = state.satellites;
  // The one looked after was removed on another device. Nova answered with the default's,
  // so the page goes back to it too, rather than keep a name no chip is lit for. Not when
  // the file can't be read, which leaves no list to tell it by.
  if (chosen && !state.satellites_unreadable && !satellites.some((satellite) => satellite.name === chosen)) {
    choose(null);
    return;
  }
  // Nova names the one it answered for, which is the default's unless another is chosen.
  lookedAfter = state.satellites_unreadable ? undefined
    : satellites.find((satellite) => satellite.name === state.satellite)
      || satellites.find((satellite) => satellite.default) || satellites[0] || null;
  satelliteSaid = true;
  awaited("state", true);
  showActivity();
  showStatus(state.status);
  showSatellites(state);
  showSetUp(state);
  showMuted();
  showVolumes(state.volumes, state.satellite);
  drawIfChanged("clock", state.clock, showClock);
  drawIfChanged("memories", [state.memories, state.memory_limit], () => showMemories(state.memories, state.memory_limit));
  drawIfChanged("own-routines", state.routines, showOwnRoutines);
  displaysPort = state.displays.port;
  // Drawn again as satellites come and go, or are given a name, too, for each clock's "Hears through".
  drawIfChanged("displays", [state.displays.list,
                             satellites.map((satellite) => [satellite.name, spokenOf(satellite), satellite.default])],
    () => showDisplays(state.displays.list));
  drawIfChanged("keys", state.keys, showKeys);
  drawIfChanged("helper-key", state.keys, showHelperKey);
  drawIfChanged("updates", state.updates, showUpdates);
  showUpdateBrings(((state.settings || []).find((one) => one.key === "updates.follow") || {}).value);
  drawIfChanged("settings", state.settings, showSettings);
  showSettingsProblem(state.settings_problem);
  document.getElementById("restart").hidden = !state.restart_needed;
  // Restarted since, or the saved settings put back as they're running.
  if (offerRestart && !state.restart_needed) {
    offerRestart = false;
    countChanges();
  }
  noticeVersion(state.page);
  drawList();
  askThisPhone();
}

// Updates

// How often the state is asked for, in milliseconds: soon again while an update runs, so the
// button and the rows follow it, and otherwise as STATE_EVERY says.
const UPDATING_EVERY = 3000;

// Whether an update is thought to be going on that the page hasn't yet told him the end of: it
// saw one run, or started one. Kept across failed looks, as a brain which restarts for an
// update isn't there for a while, so the end is told once it is.
let updateUnsaid = false;
// When the outcome the page last saw was kept, to tell a newer one from it.
let updateSeenAt = null;

// Whether the last look found an update going on.
let updatesRunning = false;

function stateEvery() {
  return updatesRunning ? UPDATING_EVERY : STATE_EVERY;
}

// What each state of a machine's update is called, and the colour of the dot beside it.
const UPDATE_STATES = {
  current: ["Up to date", "good"],
  behind: ["Behind", "warning"],
  updating: ["Updating", "warning"],
  failed: ["Failed", "bad"],
  needs_you: ["Needs you", "bad"],
  // One whose code takes no update - from before satellites could update themselves, or a Mac's run from a
  // checkout - until it is set up again. Update Nova passes it by.
  old: ["Too old to update itself: set it up again once", "off"],
  // A phone whose app has a newer one: Android asks him about every app, so only he can install it.
  new_app: ["New app to install on the phone", "warning"],
  // The brain's last update, which never began as Nova was busy.
  busy: ["Didn't start", "warning"],
};

// A commit's date, "2026-11-20", as "20 Nov", or "" if it isn't one.
function commitDate(text) {
  const parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(text || ""));
  if (!parts) return "";
  const date = new Date(Number(parts[1]), Number(parts[2]) - 1, Number(parts[3]));
  return date.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

// The brain's state, from whether an update runs and how the last one went: its own code is
// the newest there is, so it is never "behind".
function brainUpdateState(updates) {
  if (updates.running) return { state: "updating", reason: null, commands: [], waiting: updateWaiting(updates.waiting) };
  const last = updates.last || {};
  const needs = Array.isArray(last.needs_you) ? last.needs_you : [];
  // Anything left for him is his to do, even after an update which worked and restarted Nova.
  if (needs.length || last.state === "failed" || last.state === "needs_you") {
    const commands = needs.length ? needs.map((one) => one.command) : [last.command];
    return { state: needs.length ? "needs_you" : last.state, reason: last.reason || (needs[0] && needs[0].why) || null, commands: commands.filter(Boolean) };
  }
  if (last.state === "busy") return { state: "busy", reason: last.reason, commands: [] };
  return { state: "current", reason: null, commands: [] };
}

// What a running brain update waits for, in words - "Waiting for Nova to be free: talking at the
// Pi" - or null if it isn't waiting. A satellite is named as the rest of the page names one.
function updateWaiting(waiting) {
  if (!waiting || typeof waiting.what !== "string" || !waiting.what) return null;
  const where = typeof waiting.satellite === "string" && waiting.satellite ? ` at ${spokenByName(waiting.satellite)}` : "";
  return `Waiting for Nova to be free: ${waiting.what}${where}`;
}

// Every machine's update state, the brain first, as the list reads it.
function updateMachines(updates) {
  const brain = brainUpdateState(updates);
  return [{ name: "brain", spoken: "the brain", state: brain.state },
          ...(updates.versions.satellites || []).map((one) => ({
            name: one.name, spoken: spokenByName(one.name), state: one.state }))];
}

// A command to run, in a line of its own with a Copy button. Copied from the line's own text, as
// the password is - and where the browser gives no clipboard, which it only does over HTTPS, it is
// selected, to be copied from there. Each word is a span the stylesheet keeps whole, so a command
// breaks only at a space: a browser would otherwise break it after a hyphen, and "-Confirm" read
// as "- Confirm". `pieces` is where it may break, for a line which isn't words: an address.
function commandLine(command, pieces = /(\s+)/) {
  const line = element("div", undefined, "command");
  const code = element("code");
  for (const piece of command.split(pieces)) {
    if (piece) code.append(/\s/.test(piece) ? piece : element("span", piece));
  }
  const copy = element("button", "Copy", "button quiet");
  copy.type = "button";
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(code.textContent);
      copy.textContent = "Copied";
    } catch (error) {
      const range = document.createRange();
      range.selectNodeContents(code);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      toast("Couldn't copy it, so it's selected - copy it from there.", false);
    }
  });
  line.append(code, copy);
  return line;
}

// Where a row's commands are run, said over the first of them: a command alone doesn't say which machine
// it is typed on, and there may be four. On the brain it is root's, and the commands carry no sudo, so a
// brain set up by a user with sudo is told so here, once, rather than in every reason.
const RUN_ON = {
  brain: "On the brain, as root, or with sudo in front",
  pi: "On that Pi, as its own user",
  linux: "On that computer, as its own user",
  pc: "On that PC",
  mac: "On that Mac",
};

// The line over a row's commands. `where` is "brain" or the kind of machine the row's satellite is. A PC's
// or a Mac's installer is named by where it is in Nova's code, so is run from the folder that is in.
function runWhere(where, commands) {
  const place = RUN_ON[where] || "On that machine";
  const inFolder = (where === "pc" || where === "mac") && commands.some((command) => /(^|\s)scripts[\\/]/.test(command));
  return `${place}${inFolder ? ", in the folder Nova's code is in" : ""}:`;
}

// What a reason may end with which says only where its command is run: the brain's own closing sentence
// (brain_update.py's ON_THE_BRAIN, and update_brain.sh's) and a satellite's (update.sh). The line over the
// command says the same and more, so under that line it is not said twice. Matched whole, at the end only;
// a test holds both to the sentences as the brain and the scripts have them.
const SAYS_WHERE = [" Run this on the brain, as root.", " Run this on the satellite, as its own user."];

// Where a row's commands are run, to say once: `said` is the reason as it is shown, and `over` the line over
// the first command, or null for none. A reason which names the machine itself - "on that PC, in the folder
// Nova's code is in" - has said it, and is left whole with no line; any other gets the line, and loses a
// closing sentence which says no more than the line does.
function saidOnce(machine) {
  const reason = machine.reason || "";
  if (!machine.commands.length) return { said: reason, over: null };
  const place = RUN_ON[machine.where];
  if ((machine.where === "pc" || machine.where === "mac") && reason.toLowerCase().includes(place.toLowerCase())) {
    return { said: reason, over: null };
  }
  const closing = SAYS_WHERE.find((sentence) => reason.endsWith(sentence));
  return { said: closing ? reason.slice(0, -closing.length) : reason, over: runWhere(machine.where, machine.commands) };
}

// What a PC or a Mac on code from before its installer asks to be run: the owner's own deploy scripts, which
// run only from a third machine set up for them, and never on the machine the row is for. What mends the
// same things now is that machine's installer, so its line is shown in their place - for exactly these two
// lines and nothing like them. The sentence beside it is the satellite's own, shown as sent. (The installers'
// lines are named with the Set-up section, further down, so each is looked up when it is asked for.)
const OLD_DEPLOYS = new Map([["bash scripts/deploy_pc.sh", () => PC_INSTALLER], ["bash scripts/deploy_mac.sh", () => MAC_INSTALLER]]);

// One machine's row: its name, Nova's release with its commit and date, and its state in words - with,
// for one which needs him, why, where its commands are run and each command. Everything a satellite sent
// goes in as text.
function updateRow(machine) {
  const [word, mood] = UPDATE_STATES[machine.state] || ["Unknown", "off"];
  const row = element("li");
  const what = element("span", undefined, "what");
  what.append(machine.name);
  // Never "Away", which is where a computer is and not whether the brain has it.
  if (machine.offline) what.append(element("span", "Not connected", "badge"));
  // Never a commit's id alone, which says nothing to someone who doesn't know what one is: Nova's release
  // leads, or that it isn't known, as it isn't for a commit the brain's own copy of the code doesn't have.
  const commit = [machine.short, commitDate(machine.date)].filter(Boolean).join(", ");
  const release = machine.release ? `Nova ${machine.release}` : "Version not known";
  // A phone's app has a number of its own, and no commit.
  const known = machine.app ? `App ${machine.app}` : machine.version ? `${release} \u00b7 ${commit}` : null;
  const version = known || "Version not known";
  what.append(element("span", version, "detail version"));
  const state = element("span", undefined, "detail state");
  state.append(dot(mood));
  state.append(word);
  what.append(state);
  // Why, on the line beneath the state - not run on after it.
  const { said, over } = saidOnce(machine);
  if (["failed", "busy", "needs_you"].includes(machine.state) && said) {
    what.append(element("span", said, "detail"));
  }
  // What an update waits for, beneath "Updating", so a long wait isn't taken for stuck.
  if (machine.state === "updating" && machine.waiting) what.append(element("span", machine.waiting, "detail"));
  if (over) what.append(element("span", over, "detail where"));
  for (const command of machine.commands) what.append(commandLine(command));
  if (machine.state === "new_app") what.append(newApp(machine));
  row.append(what);
  return row;
}

// What a phone's newer app is downloaded by, or why there is nothing to: on a limited page Nova names nowhere
// its code comes from, and an install can have an address of its own which no link can be made with.
function newApp(machine) {
  if (typeof machine.get === "string" && machine.get.startsWith("https://")) return linkOut(`Download app ${machine.newest}`, machine.get);
  return element("span", limited() ? "The link to it is on this page at its Tailscale address."
    : "There's no link to it, as settings_page.repository in config.yaml isn't an https address.", "detail");
}

// Says how an update ended, once, when the page has seen one run (or begun one) and an outcome
// newer than the one it knew is there. The page can't hear what Nova says, so the outcome
// carries it.
function sayUpdateEnd(updates) {
  if (!updates) return;
  if (updates.running) {
    updateUnsaid = true;
    return;
  }
  const last = updates.last || {};
  const at = last.at || null;
  if (updateUnsaid && at && at !== updateSeenAt) {
    updateUnsaid = false;
    if (typeof last.message === "string" && last.message) toast(last.message, last.state === "done" || last.state === "current");
  }
  updateSeenAt = at;
}

// The Updates section, from what the state says of it: each machine, when the last update was and
// the button, which is off while one runs. Nothing is shown of a brain which has not said.
// What Update Nova brings, said under the button, by what the install follows - "Updates follow",
// as saved, which is what the update scripts read. An install with no line of its own follows
// every change, and so does a page which can't tell.
const UPDATE_BRINGS = {
  releases: "Brings the brain and every satellite to the newest release. Nova waits until it is free, so it never cuts in on you.",
  every_change: "Brings the brain and every satellite to the newest code. Nova waits until it is free, so it never cuts in on you.",
};

function showUpdateBrings(follow) {
  document.getElementById("updates-how").textContent = UPDATE_BRINGS[follow] || UPDATE_BRINGS.every_change;
}

function showUpdates(updates) {
  updatesRunning = Boolean(updates && updates.running);
  sayUpdateEnd(updates);
  const button = document.getElementById("updates-button");
  const last = document.getElementById("updates-last");
  if (!updates) {
    document.getElementById("updates-machines").replaceChildren();
    button.disabled = true;
    last.hidden = true;
    last.textContent = "";
    return;
  }
  const brain = brainUpdateState(updates);
  const machines = [{ name: "The brain", state: brain.state, reason: brain.reason, commands: brain.commands, waiting: brain.waiting,
                      version: updates.versions.brain.version, short: updates.versions.brain.short, date: updates.versions.brain.date,
                      release: updates.versions.brain.release, offline: false, where: "brain" }];
  for (const one of updates.versions.satellites || []) {
    const command = OLD_DEPLOYS.has(one.command) ? OLD_DEPLOYS.get(one.command)() : one.command;
    machines.push({ name: capitalised(spokenByName(one.name)), state: one.state, reason: one.reason, commands: command ? [command] : [],
                    version: one.version, short: one.short, date: one.date, release: one.release, offline: !one.connected,
                    // Only a phone has these.
                    app: one.app, newest: one.newest, get: one.get,
                    // The kind of machine it is, as the brain last heard it say.
                    where: (satellites.find((satellite) => satellite.name === one.name) || {}).machine });
  }
  document.getElementById("updates-machines").replaceChildren(...machines.map(updateRow));
  button.disabled = Boolean(updates.running);
  button.textContent = updates.running ? "Updating..." : "Update Nova";
  const at = updates.last && updates.last.at ? new Date(updates.last.at) : null;
  const known = at && !Number.isNaN(at.getTime());
  last.hidden = !known;
  if (known) {
    const day = dayOf(at);
    // Only an update which went through is "updated"; one which failed, didn't start or waits for him was tried.
    const went = updates.last.state === "done";
    const when = `${day === "Today" || day === "Yesterday" ? day.toLowerCase() : day} at ${clockTime(at)}`;
    // A check which found nothing to install is not an update, so it isn't called one.
    // Unless satellites were offered it: the brain was current but they were not.
    const offered = Array.isArray(updates.last.updating) ? updates.last.updating : [];
    if (updates.last.state === "current" && offered.length) {
      const names = offered.map(spokenByName);
      const said = names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : names[0];
      last.textContent = `Last checked ${when}, updating ${said}`;
    } else if (updates.last.state === "current" && updates.last.no_release === true) {
      // An install which follows releases, where there is none yet: nothing to be up to date with.
      last.textContent = `Last checked ${when}, no release yet`;
    } else if (updates.last.state === "current") last.textContent = `Last checked ${when}, already up to date`;
    else last.textContent = `Last ${went ? "updated" : "tried"} ${when}`;
  } else {
    last.textContent = "";
  }
}

// Update Nova: sent, said as the other buttons say theirs, and the page looked at again.
function setUpUpdates() {
  document.getElementById("updates-button").addEventListener("click", async () => {
    const result = await change("/api/update", {});
    // Begun here, so its end is told even if the page never sees it running - but not
    // if the press didn't work, as nothing then ends.
    if (result && result.success) updateUnsaid = true;
    return result;
  });
}

// Whether Stop's been pressed and the brain's not yet answered. The quick check can
// land in that time, while what rings still does, and would show Stop again.
let stopping = false;

async function live() {
  let now = "offline";
  let stoppable = false;
  try {
    const response = answered(await fetchWithin(forChosen("/api/live")));
    if (response.ok) {
      const said = await response.json();
      now = said.activity;
      stoppable = Boolean(said.stoppable);
    }
  } catch (error) {
    // Out of reach, then.
  }
  // Stop is there only while there's something to stop, on any satellite.
  document.getElementById("stop").hidden = !stoppable || stopping;
  if ((now === "offline") !== (activity === "offline")) showReach(now !== "offline");
  // Back after a restart, or being out of reach - so anything else may have changed too.
  if (activity === "offline" && now !== "offline") {
    load();
    loadMusic();
    loadHome();
    loadBatteries();
    loadFootball();
    loadHelper();
    loadClean();
    loadCalendars();
    loadHomeChoices();
    loadApprovals();
  }
  activity = now;
  showActivity();
  // Asked for often, so a reload held back by editing happens soon after it ends.
  reloadWhenReady();
}

// Whether Nova can be reached, as live() has just found. While it can't, the page says so in a line kept in view,
// the body is marked for the stylesheet, and the song's bar stops: what's shown is what Nova last said. What
// isn't saved stays as it is.
function showReach(reached) {
  document.body.classList.toggle("offline", !reached);
  const line = document.getElementById("unreachable");
  line.textContent = UNREACHABLE;
  line.hidden = reached;
  unreachableSince = reached ? null : Date.now();
  // The list keeps what Nova last said while it is gone, each line until its own look is answered again.
  if (!reached) {
    for (const part of ["state", ...Object.keys(worked)]) lastSaid.add(part);
    drawList();
  }
}

// Runs work now, and again every so often while the page is in view - never two at
// once, and not at all while it's hidden, so a phone left on the page isn't kept busy.
// milliseconds can be a function, asked before each wait, for a pace which changes.
function every(milliseconds, work) {
  let timer = null;
  let running = false;
  async function run() {
    clearTimeout(timer);
    timer = null;
    if (running || document.hidden || locked) return;
    running = true;
    try {
      await work();
    } finally {
      running = false;
      const wait = typeof milliseconds === "function" ? milliseconds() : milliseconds;
      if (!document.hidden) timer = setTimeout(run, wait);
    }
  }
  document.addEventListener("visibilitychange", run);
  runners.push(run);
  run();
}

// Logging in, through NPM

// Whether the page was opened through NPM on an install which keeps approvals, satellites and Set-up to
// its Tailscale address - see settings_page.py's PROXY_EVERYTHING.
function limited() {
  return Boolean(loginState && loginState.route === "npm" && !loginState.everything);
}

// Asks whether the page needs a login, and shows the page or the login form as it
// says. Out of reach, what's shown stays - or, the first time, the page is shown, and
// a 401 from anything it asks for brings the form.
//
// Returns:
//   Whether Nova said.
async function checkLogin() {
  const first = firstLook;
  firstLook = false;
  try {
    const response = await fetchWithin("/api/login-state");
    if (!response.ok) throw new Error(await response.text());
    loginState = await response.json();
  } catch (error) {
    if (!loginState) unlock();
    return false;
  }
  loginFresh = true;
  document.getElementById("log-out").hidden = loginState.route !== "npm";
  drawIfChanged("page-password", { route: loginState.route, set: loginState.password_set }, showPagePassword);
  if (loginState.route === "npm" && !loginState.logged_in) lock(first);
  else unlock();
  noticeVersion(loginState.page);
  return true;
}

// Only the login form - or, with no page password yet, where to set one. Nothing's
// asked for until it's sent, so a page left locked asks Nova nothing at all.
function lock(focus) {
  locked = true;
  document.body.classList.add("locked");
  const form = document.getElementById("login");
  const opening = form.hidden;
  form.hidden = !loginState.password_set;
  document.getElementById("login-first").hidden = loginState.password_set;
  if (focus && opening && !form.hidden) document.getElementById("login-password").focus();
}

// A 401: the login has ended, so the form is shown again - once, however many of the
// page's asks were refused. Only NPM's route ever says 401, so the form is shown even
// if login-state couldn't be read at start-up, taking the page password as set - or
// failing to read it would unlock the page, whose asks would be refused again, round
// and round as fast as Nova answers.
function lockAgain() {
  if (locked) return;
  loginState = loginState || { route: "npm", password_set: true, logged_in: false };
  lock(false);
  checkLogin();
}

// The page, and everything it asks for started again.
function unlock() {
  document.getElementById("login").hidden = true;
  document.getElementById("login-first").hidden = true;
  document.getElementById("login-said").hidden = true;
  if (!locked) return;
  locked = false;
  document.body.classList.remove("locked");
  // The section the address names, which couldn't be opened while locked.
  showAddress("load");
  for (const run of runners) run();
}

// Logs this device out, and reloads the page rather than only locking it, so nothing the page
// showed stays in it - Log out is for a shared or lost device, whose browser someone else might
// look into. At once, with nothing asked first: what wasn't saved goes with the login, and a
// "Stay" would leave a logged-out page showing.
async function logOut() {
  const result = await change("/api/logout", {}, async () => {});
  if (!result.success) {
    await checkLogin();
    return;
  }
  askBeforeLeaving(false);
  location.reload();
}

// Sends what was typed, which is gone from the field as it's sent - the field is the
// only place it's ever kept - and shows Nova's answer if it's refused.
async function logIn(event) {
  event.preventDefault();
  const field = document.getElementById("login-password");
  const said = document.getElementById("login-said");
  const button = event.target.querySelector("button");
  if (!field.value) return;
  button.disabled = true;
  // The body is made as send is called, so the field can be emptied straight after.
  const sent = send("/api/login", { password: field.value });
  field.value = "";
  let result;
  try {
    result = await sent;
  } catch (error) {
    result = { success: false, message: "Couldn't reach Nova." };
  }
  button.disabled = false;
  if (result.success) {
    const told = await checkLogin();
    // Logged in, yet the page can't be shown: Nova out of reach as it's asked, or the
    // browser didn't send the login back.
    if (!told) result = { message: "Logged in, but Nova couldn't be reached to show the page - try again in a moment." };
    else if (!locked) return;
    else result = { message: "Logged in, but this browser didn't keep it - check it's the https:// address, with cookies allowed." };
  }
  said.textContent = result.message || "That didn't work.";
  said.hidden = false;
  field.focus();
}

// A page left open across an update

// Notes the version of the page's files Nova says it has: the first is the page's own,
// and any other means it's out of date.
function noticeVersion(version) {
  if (!version) return;
  pageVersion = pageVersion || version;
  updated = version !== pageVersion;
  reloadWhenReady();
}

// Reloads an out-of-date page - straight away unless something's being edited, which a
// reload would lose, or it reloaded less than RELOAD_GAP ago. Meanwhile it says so, with
// a button to reload when the user's ready.
async function reloadWhenReady() {
  if (updated && await readyToReload()) {
    reloadedAt = Date.now();
    location.reload();
    return;
  }
  if (!updated) {
    if (updateNotice) updateNotice.remove();
    updateNotice = null;
    return;
  }
  if (updateNotice) return;
  // As an Undo's toast, so it stays until it's used - here, until the page reloads.
  updateNotice = element("div", "Nova has been updated - reload when you're ready", "toast undoable");
  updateNotice.setAttribute("role", "status");
  const button = element("button", "Reload", "button quiet");
  button.type = "button";
  button.addEventListener("click", () => location.reload());
  updateNotice.append(button);
  document.getElementById("undos").append(updateNotice);
  const shown = updateNotice;
  requestAnimationFrame(() => shown.classList.add("show"));
}

// Whether the page may reload now: nothing's being edited, RELOAD_GAP has passed, and the
// brain answers with the new version just before - as in a crash loop it can be down
// again by then, and a reload onto a brain that's down leaves the browser's own error
// page, with nothing left to try again. Not answering, it waits for live() to hear
// from Nova again, and asks then.
async function readyToReload() {
  if (reloadChecking || activity === "offline" || editingSomething() || Date.now() - reloadedAt < RELOAD_GAP) {
    return false;
  }
  reloadChecking = true;
  let said = null;
  try {
    const response = await fetchWithin("/api/login-state");
    if (response.ok) said = await response.json();
  } catch (error) {
    // Down again, then.
  } finally {
    reloadChecking = false;
  }
  if (!said || !said.page) return false;
  // Back to the page's own files, or something begun while it was asked.
  updated = said.page !== pageVersion;
  return updated && !editingSomething();
}

// Whether a field in one of the forms always on show differs from how the page drew it -
// only what can be typed in or chosen from, as a button has no defaultValue to compare.
function changedField(field) {
  if (field.type === "select-one") {
    const options = [...field.options];
    // With none marked as chosen in the HTML, a select starts on its first option.
    const first = options.find((option) => option.defaultSelected) || options[0];
    return Boolean(first) && field.value !== first.value;
  }
  return TYPED.has(field.type) && field.value !== field.defaultValue;
}

// Whether anything's being typed or changed which a reload would lose: a field with the
// focus, anything in a form always on show, an editor or question open, a sign-in half
// done, a key or the page password half put in, settings not yet saved, the login form -
// or a satellite's or a clock's password, each shown only the once, on its way or on show.
function editingSomething() {
  if (passwordComing || displayKeyComing || passkeyComing) return true;
  if (TYPED.has(document.activeElement && document.activeElement.type)) return true;
  if (ALWAYS_SHOWN.some((id) => [...document.getElementById(id).elements].some(changedField))) return true;
  const open = ["routine-editor", "renew-panel", "password-panel", "setup-password-panel", "display-key-panel",
                "spotify-finish", "google-finish", "login"];
  if (open.some((id) => !document.getElementById(id).hidden)) return true;
  return Boolean(document.getElementById("keys").querySelector(".key.open")
    || document.getElementById("page-password").querySelector(".key.open")
    || settingsChanged());
}

// Draws part of the page again if what it's drawn from has changed - unless drawing
// it says not now, by giving false, when it's tried again next time.
function drawIfChanged(part, data, draw) {
  const now = JSON.stringify(data);
  if (drawn[part] !== now && draw(data) !== false) drawn[part] = now;
}

// What it shows

function showActivity() {
  document.getElementById("star").dataset.activity = activity in DOING ? activity : "idle";
  document.getElementById("doing").textContent = DOING[activity] || waitingFor();
}

// A satellite which isn't connected, by the name it's said by: "The PC isn't connected".
function notConnected(satellite) {
  return `${nameOf(satellite)} isn't connected`;
}

// What the looked-after satellite waits for, for the masthead while it does nothing else: nothing
// before Nova has said, as a satellite not yet known may hear nothing at all; a press at a
// push-to-talk computer; its wake word, or its being muted, at one which listens for one. Nova says
// "idle" for no satellite and for one not connected too, which are said as that.
function waitingFor() {
  if (!satelliteSaid) return "";
  if (lookedAfter === null) return NO_SATELLITE;
  // One never heard from is not yet a satellite which is away: its set-up is still to run.
  if (lookedAfter && satellites.every(neverHeardFrom)) return NONE_HEARD_FROM;
  if (lookedAfter && !lookedAfter.connected) return notConnected(lookedAfter);
  if (lookedAfter && lookedAfter.push_to_talk) return pressWait(lookedAfter);
  return muted ? "Microphone muted" : `Waiting for “${wakeWord}”`;
}

function tile(about) {
  const made = element("div", undefined, "tile");
  made.append(icon(about.icon));
  if (about.mood) made.append(dot(about.mood));
  made.append(element("span", about.label, "label"), element("span", about.value, "value"));
  if (about.detail) made.append(element("p", about.detail, "detail"));
  return made;
}

// Where what's said is turned into text.
function hearing(speechToText) {
  // How it is, as the other tiles say - with the model's name, Nemotron, on the brain, which hears every
  // satellite, as its small line.
  const about = { icon: "i-server", label: "Speech to text", detail: "Nemotron, on the brain" };
  if (speechToText === "ready") return { ...about, value: "Ready", mood: "good" };
  return { ...about, value: "Missing", mood: "bad", words: "Speech to text is missing" };
}

function notifications(ntfy) {
  const about = { icon: "i-bell", label: "Notifications" };
  if (ntfy === null) return { ...about, value: "Off", detail: "ntfy isn't set up" };
  if (ntfy === "listening") return { ...about, value: "Listening", detail: "For alerts on ntfy", mood: "good" };
  // Set up only to send, with no alert topics to listen to: nothing to be connected for.
  if (ntfy === "sending") return { ...about, value: "On", detail: "Sends to your phone; no alert topics to read out", mood: "good" };
  return { ...about, value: "Not connected", detail: "Can't reach ntfy", mood: "bad", words: "Can't reach ntfy" };
}

// Status's tiles, in the order they are shown. A tile which isn't good has mood "bad" and the
// `words` the list says for it.
function statusTiles(status) {
  // From when the user stops talking to the reply being ready.
  const reply = status.reply_ms === null
    ? { icon: "i-reply", label: "Typical reply", value: "Not timed yet", detail: "Ask Nova something" }
    : { icon: "i-reply", label: "Typical reply", value: `${(status.reply_ms / 1000).toFixed(1)}s`,
        detail: `Over ${counted(status.replies, "reply", "replies")}` };
  return [
    { icon: "i-star", label: "Running", value: duration(Date.now() / 1000 - status.started),
      detail: since(new Date(status.started * 1000)) },
    reply,
    hearing(status.speech_to_text),
    notifications(status.ntfy),
  ];
}

function showStatus(status) {
  document.getElementById("status").replaceChildren(...statusTiles(status).map(tile));

  recentProblems = status.problems;
  statusDrawn = true;
  showProblems();
}

// The latest few problems, each cut to two lines, or all of them whole. "Show all" is
// offered while any are left out or cut short - so one long problem can still be read.
function showProblems() {
  const shown = allProblems ? recentProblems : recentProblems.slice(0, FEWEST_PROBLEMS);
  const problems = shown.map((problem) => {
    const serious = problem.level !== "warning";
    const row = element("li");
    const what = element("span", undefined, "what");
    what.append(element("span", serious ? "Problem: " : "Warning: ", "visually-hidden"), problem.message);
    const when = element("span", loggedAt(problem.time), "when");
    when.title = problem.time;
    row.append(dot(serious ? "bad" : "warning"), what, when);
    return row;
  });
  const list = document.getElementById("problems");
  list.replaceChildren(...(problems.length ? problems : [emptyRow("No problems lately.", "good")]));
  // Measured as they'd be cut, even while all are shown, so that once nothing's left out
  // or cut short any more there's no "Show fewer" that would change nothing.
  list.classList.add("clamped");
  const cut = [...list.querySelectorAll(".what")].some((what) => what.scrollHeight > what.clientHeight);
  if (recentProblems.length <= FEWEST_PROBLEMS && !cut) allProblems = false;
  list.classList.toggle("clamped", !allProblems);
  const all = document.getElementById("problems-all");
  all.hidden = !allProblems && recentProblems.length <= FEWEST_PROBLEMS && !cut;
  all.textContent = allProblems ? "Show fewer" : "Show all";
  all.setAttribute("aria-expanded", String(allProblems));
  // Measured in whatever font the browser had by now. The web font, still on its way on a
  // slow line, sets the text wider or narrower, so "Show all" would be wrong until the
  // next poll - measured again as soon as it's there instead.
  if (!measuringAgain && document.fonts && document.fonts.status === "loading") {
    measuringAgain = true;
    document.fonts.ready.then(() => {
      measuringAgain = false;
      showProblems();
    });
  }
}

// What a satellite says it runs on, in words. A Linux computer which isn't a Pi, and one which
// doesn't say, have none: there's no word for what it is that would help.
const MACHINES = { pi: "Raspberry Pi", pc: "PC", mac: "Mac" };

// What a satellite says is wrong with its microphone, by the kind it sends, in words with what to do.
const MIC_PROBLEMS = {
  mic_refused: "Not allowed to use the microphone: on that Mac, allow Nova in System Settings, Privacy and Security, Microphone",
  mic_silent: "No sound from its microphone: check it's connected and switched on",
};

// Where a satellite's new password goes, by the kind of machine it is, each said after "On a PC, " or
// "until you ". What is between backticks is shown as code. Every kind's own set-up takes it: a Pi's has a
// way in for just that, and a PC's and a Mac's installer, run again, keeps everything and asks whether to -
// the "y" and the "n" are the answers to their own questions (scripts/windows/setup.ps1, scripts/mac/
// setup.sh). Nobody is sent to a file. A Linux computer which isn't a Pi is set up as a Pi is.
const PASSWORD_GOES = {
  pi: {
    kind: "a Raspberry Pi",
    again: "run `bash setup.sh --new-password` there and paste it in",
  },
  pc: {
    kind: "a PC",
    again: "run Nova's installer again there (`scripts\\windows\\setup.ps1`), type `y` when it offers to take its settings "
      + "again, and paste it in at the password",
  },
  mac: {
    kind: "a Mac",
    again: "run Nova's installer again there (`bash scripts/mac/setup.sh`), answer `n` when it asks whether to keep its "
      + "password, and paste it in",
  },
  // A phone has no box for it: its app has Nova make it another, and saves that itself. The button there has
  // its machine name, which goes in place of NAME.
  phone: {
    again: "open Nova's settings on it and press “Use NAME again”",
    besides: "The password shown isn't needed for that.",
  },
};
PASSWORD_GOES.linux = PASSWORD_GOES.pi;

// What is said after "until you ", to the end, of a satellite by its machine name and where its password goes.
function untilYou(goes, name) {
  return `${goes.again.replace("NAME", name)}.${goes.besides ? ` ${goes.besides}` : ""}`;
}

// Under a password just made by adding a satellite, whose kind of machine isn't known yet: every kind's
// set-up asks for it, and Set-up has each kind's steps.
const PASSWORD_FIRST = "Paste it in when the set-up on that machine asks for its password. The steps for a Raspberry Pi, a "
  + "PC and a Mac are under Set-up.";

// A sentence as the pieces the page is given, with what is between backticks as code.
function withCode(sentence) {
  return sentence.split("`").map((piece, at) => (at % 2 ? element("code", piece) : piece)).filter((piece) => piece !== "");
}

// Where a new password goes on each kind of machine, a line each, for a satellite whose kind isn't known:
// one the brain has never heard from.
function passwordGoesByKind() {
  return [PASSWORD_GOES.pi, PASSWORD_GOES.pc, PASSWORD_GOES.mac].flatMap((goes, at) =>
    [...(at ? [element("br")] : []), ...withCode(`On ${goes.kind}, ${goes.again}.`)]);
}

// Each satellite, which is the default, what machine it is and whether it saves notes,
// and whether it's connected - with the other names he gives it, a way to give it a new
// password, and a choice of which to look after below, when there's more than one.
function showSatellites(state) {
  const buttons = new Map();
  const rows = satellites.map((satellite) => {
    const row = element("li");
    const what = element("span", undefined, "what");
    what.append(nameOf(satellite));
    // Its machine name small beside it, here alone, as it is what is typed into its set-up and for a new
    // password - unless it would only say the name over again.
    if (spokenOf(satellite).toLowerCase() !== satellite.name.toLowerCase()) {
      what.append(" ", element("small", satellite.name, "machine"));
    }
    if (MACHINES[satellite.machine]) what.append(element("span", MACHINES[satellite.machine], "badge"));
    // A phone is tapped rather than pressed, so it says that instead - and in the car it's neither.
    if (satellite.machine === "phone" && satellite.push_to_talk) what.append(element("span", "tap to talk", "badge"));
    else if (satellite.push_to_talk) what.append(element("span", "push-to-talk", "badge"));
    // What belongs to no satellite - ntfy's alerts, say - goes to this one.
    if (satellite.default) what.append(element("span", "Default", "badge"));
    // Its own wake word, as it said: one satellite's may be "Hey Nova" and another's a stock one.
    // An older satellite doesn't say.
    const listening = satellite.wake_word ? `Listening for “${satellite.wake_word}”` : "Listening for its wake word";
    what.append(element("span",
      satellite.connected ? (DOING[satellite.activity] || (satellite.muted ? "Microphone muted"
        : satellite.push_to_talk ? pressWait(satellite) : listening))
        : NOT_CONNECTED, "detail"));
    // Said whatever it's doing, as saying the wake word it was set up with does nothing there.
    if (satellite.wake_word && satellite.wake_stand_in) {
      what.append(element("span", `“${satellite.wake_word}” is standing in, as this satellite has no model for the `
        + "wake word it was set up with. Add its model or choose a stock wake word: the wake-word guide says how.",
        "detail"));
    }
    // What it said is wrong with its microphone, with what to do: it looks connected and ready, and can't hear.
    if (satellite.connected && MIC_PROBLEMS[satellite.microphone]) {
      what.append(element("span", MIC_PROBLEMS[satellite.microphone], "detail"));
    }
    // Where the brain takes a computer which goes out of the house to be, as that decides where its timers ring.
    if (satellite.away) what.append(element("span", "Away from home: timers and alarms set at it ring on it", "detail"));
    if (satellite.spotify_speaker) what.append(element("span", `Spotify plays on ${satellite.spotify_speaker}`, "detail"));
    if (satellite.saves_notes) what.append(element("span", "Saves notes to its Downloads", "detail"));
    // Without a room it's a room of its own: what a timer, the lights or a film near it go by.
    if (satellite.area === null) {
      what.append(element("span", "Room not known: Nova gets it from Home Assistant, which needs MQTT, an "
        + "administrator's token and its device in an area there.", "detail"));
    }
    if (satellite.opens) what.append(element("span", `Found ${satellite.apps_found} apps and games.`, "detail"));
    const actions = element("span", undefined, "actions");
    // What else it's called, as one line of names apart by commas, which the brain trims and checks. The
    // label holds the box, as it holds the switch below. Sent as it's left, and the rows drawn again
    // whatever the data says, as a refused or unsaved change would otherwise stay in the box as typed.
    const called = element("label", undefined, "choice called");
    const calledBox = element("input");
    Object.assign(calledBox, { type: "text", value: (satellite.called || []).join(", "), autocomplete: "off",
                               spellcheck: false, placeholder: "e.g. Desk, Study" });
    calledBox.addEventListener("change", () =>
      change("/api/satellites/called", { name: satellite.name, called: calledBox.value }, () => {
        delete drawn.satellites;
        return load();
      }));
    // Enter ends the typing, as leaving the box does, as a battery's mark does.
    calledBox.addEventListener("keydown", (event) => {
      if (event.key === "Enter") calledBox.blur();
    });
    called.append(element("span", "Also called"), calledBox);
    actions.append(called);
    // Whether it plays a sound once it has started and is ready, on every satellite as any can. On unless he
    // turned it off. Sent as it's changed, and the rows drawn again whatever the brain says.
    // Not on a phone, which has no ready sound of its own to switch.
    if (satellite.machine !== "phone") {
      const readySound = element("label", undefined, "choice");
      const readySoundBox = element("input");
      Object.assign(readySoundBox, { type: "checkbox", checked: satellite.ready_sound !== false });
      readySoundBox.setAttribute("role", "switch");
      readySoundBox.addEventListener("change", () =>
        change("/api/satellites/ready-sound", { name: satellite.name, on: readySoundBox.checked }, () => {
          delete drawn.satellites;
          return load();
        }));
      readySound.append(element("span", "Sound when it's ready"), readySoundBox);
      actions.append(readySound);
    }
    // Where a computer plays Nova's music, when its app can drive Feishin and Navidrome is the player, or it is set to
    // Feishin already: the brain says so, and says why not for a connected one whose app can't, beside the choice when
    // it's set to Feishin, so there's always a way back to Nova. Sent as it's changed, and the rows drawn again
    // whatever it says.
    if (satellite.music_in_offered) {
      const musicIn = element("label", undefined, "choice");
      const wrap = element("span", undefined, "select");
      const select = element("select");
      for (const [value, words] of [["nova", "Nova"], ["feishin", "Feishin"]]) {
        const option = element("option", words);
        option.value = value;
        select.append(option);
      }
      select.value = satellite.music_in === "feishin" ? "feishin" : "nova";
      select.addEventListener("change", () =>
        change("/api/satellites/music-in", { name: satellite.name, value: select.value }, () => {
          delete drawn.satellites;
          return load();
        }));
      wrap.append(select, icon("i-chevron"));
      musicIn.append(element("span", "Play music in"), wrap);
      actions.append(musicIn);
    }
    if (satellite.music_in_missing) {
      actions.append(element("span",
        "Feishin needs its remote control turned on and its password in Nova's .env on that computer.", "detail"));
    }
    // Which of the devices a phone is paired with is the car, which hands-free listens in. Nothing to choose
    // from until its app has said them. One chosen which it's no longer paired with is still the one chosen.
    const paired = satellite.bluetooth || [];
    if (paired.length || satellite.car) {
      const car = element("label", undefined, "choice");
      const wrap = element("span", undefined, "select");
      const select = element("select");
      for (const each of [{ id: "", name: "Not chosen" }, ...paired]) {
        const option = element("option", each.name);
        option.value = each.id;
        select.append(option);
      }
      if (satellite.car && !paired.some((each) => each.id === satellite.car)) {
        const gone = element("option", "No longer paired");
        gone.value = satellite.car;
        gone.disabled = true;
        select.append(gone);
      }
      select.value = satellite.car || "";
      select.addEventListener("change", () =>
        change("/api/satellites/car", { name: satellite.name, device: select.value }, () => {
          delete drawn.satellites;
          return load();
        }));
      wrap.append(select, icon("i-chevron"));
      car.append(element("span", "Your car"), wrap);
      actions.append(car);
    }
    // The keys a push-to-talk computer listens on, typed as "Ctrl+Alt+N" and sent as it's left, as the
    // names are: the brain says why if it isn't one, and the rows are drawn again whatever it says. An
    // empty box is none. A wake-word satellite has no keys to press, so none is drawn for it, nor for a phone.
    if (satellite.push_to_talk && satellite.machine !== "phone") {
      const shortcut = element("label", undefined, "choice called");
      const shortcutBox = element("input");
      Object.assign(shortcutBox, { type: "text", value: satellite.shortcut || "", autocomplete: "off",
                                   spellcheck: false, placeholder: "none" });
      shortcutBox.addEventListener("change", () =>
        change("/api/satellites/shortcut", { name: satellite.name, text: shortcutBox.value }, () => {
          delete drawn.satellites;
          return load();
        }));
      shortcutBox.addEventListener("keydown", (event) => {
        if (event.key === "Enter") shortcutBox.blur();
      });
      shortcut.append(element("span", "Shortcut to listen"), shortcutBox);
      actions.append(shortcut);
      // Said by the computer, which is the one to find out, so only while it's connected. Windows keeps
      // some for itself (Win+L, Win+D), which a stranger would otherwise look for another program holding.
      const holder = satellite.machine === "mac" ? "another program" : "Windows or another program";
      if (satellite.shortcut_taken) actions.append(element("span", `In use by ${holder} on that computer.`, "detail"));
    }
    // Only for one which has said it opens things. The same as the names above: sent as the text is
    // left, which the brain checks against the apps it found, and the rows drawn again whatever
    // it says. The names are shown as they're kept, in lower case without marks.
    if (satellite.opens) {
      const opens = element("label", undefined, "choice");
      const opensBox = element("input");
      Object.assign(opensBox, { type: "checkbox", checked: Boolean(satellite.opens_on) });
      opensBox.setAttribute("role", "switch");
      opensBox.addEventListener("change", () =>
        change("/api/satellites/opens", { name: satellite.name, on: opensBox.checked }, () => {
          delete drawn.satellites;
          return load();
        }));
      opens.append(element("span", "Opens apps and pages"), opensBox);
      actions.append(opens);
      const appNames = element("label", undefined, "choice called");
      const appNamesBox = element("input");
      Object.assign(appNamesBox, {
        type: "text", autocomplete: "off", spellcheck: false, placeholder: "GTA = Grand Theft Auto V Enhanced",
        value: Object.entries(satellite.app_names || {}).map(([alias, app]) => `${alias} = ${app}`).join(", "),
      });
      appNamesBox.addEventListener("change", () =>
        change("/api/satellites/app-names", { name: satellite.name, text: appNamesBox.value }, () => {
          delete drawn.satellites;
          return load();
        }));
      appNamesBox.addEventListener("keydown", (event) => {
        if (event.key === "Enter") appNamesBox.blur();
      });
      appNames.append(element("span", "Apps also called"), appNamesBox);
      actions.append(appNames);
      // Which HASS.Agent PC it is, only when Home Assistant has more than one: with one, it is that one. Only
      // a PC is asked: the brain uses the answer for a PC alone (whether it is off, which one a power word
      // sleeps, whose headphones are on), and a Mac, which opens things too, is none of Home Assistant's PCs.
      const pcs = satellite.machine === "pc" ? satellitePcs() : [];
      if (pcs.length > 1) {
        const pc = element("label", undefined, "choice");
        const wrap = element("span", undefined, "select");
        const select = element("select");
        const none = element("option", "Not chosen");
        none.value = "";
        none.disabled = true;
        select.append(none);
        for (const each of pcs) {
          const option = element("option", each.name);
          option.value = each.device;
          select.append(option);
        }
        select.value = pcs.some((each) => each.device === satellite.pc_device) ? satellite.pc_device : "";
        select.addEventListener("change", () =>
          change("/api/satellites/pc", { name: satellite.name, device: select.value }, () => {
            delete drawn.satellites;
            return load();
          }));
        wrap.append(select, icon("i-chevron"));
        pc.append(element("span", "Which PC in Home Assistant"), wrap);
        actions.append(pc);
      }
    }
    // Whether its journeys start from where he is, as a phone's and a Mac's do until this is off. The label holds the switch, so
    // no id is needed to join them, as a satellite's name may have a space in it.
    const travels = element("label", undefined, "choice");
    travels.title = satellite.phone ? "Journeys start from where this phone is." : "Journeys are worked out from where your phone is.";
    const travelsBox = element("input");
    Object.assign(travelsBox, { type: "checkbox", checked: Boolean(satellite.travels) });
    travelsBox.setAttribute("role", "switch");
    // The rows are drawn again whatever the data says, as a switch which failed to save is
    // still showing what wasn't saved.
    travelsBox.addEventListener("change", () =>
      change("/api/satellites/travels", { name: satellite.name, on: travelsBox.checked }, () => {
        delete drawn.satellites;
        return load();
      }));
    travels.append(element("span", "Travels with me"), travelsBox);
    actions.append(travels);
    if (!satellite.default) {
      const makeDefault = element("button", "Make default", "button quiet");
      makeDefault.type = "button";
      makeDefault.setAttribute("aria-label", `Make ${spokenOf(satellite)} the default`);
      makeDefault.addEventListener("click", () => change("/api/satellites/default", { name: satellite.name }));
      actions.append(makeDefault);
    }
    if (satellite.fingerprint) {
      const forget = element("button", "Forget its fingerprint", "button quiet");
      forget.type = "button";
      forget.setAttribute("aria-label", `Forget the fingerprint on ${spokenOf(satellite)}`);
      forget.addEventListener("click", () => {
        if (confirm(`Forget ${spokenOf(satellite)}'s fingerprint? Full access stays off in hands-free until you let it in again.`)) {
          return change("/api/satellites/forget-fingerprint", { name: satellite.name });
        }
        return undefined;
      });
      actions.append(forget);
    }
    const renew = element("button", "New password", "button quiet");
    renew.type = "button";
    renew.setAttribute("aria-label", `Give ${spokenOf(satellite)} a new password`);
    renew.addEventListener("click", () => newPassword(satellite));
    buttons.set(satellite.name, renew);
    const remove = element("button", "Remove", "button quiet danger");
    remove.type = "button";
    remove.setAttribute("aria-label", `Remove ${spokenOf(satellite)}`);
    remove.addEventListener("click", () => removeSatellite(satellite));
    actions.append(renew, remove);
    row.append(dot(satellite.connected ? "good" : "off"), what, actions);
    return row;
  });
  // A broken satellites file is said as that, not taken for there being none.
  const none = state.satellites_unreadable
    ? "The satellites' file can't be read, so they can't be shown or changed - see the brain's log."
    : "No satellites have been added.";
  drawIfChanged("satellites", [satellites, none, satellitePcs()], () => {
    // Not while a switch or button is held down: the row drawn again under the pointer
    // loses the click, if it's slow enough to land just after a satellite's state changed.
    // Nor while names are being typed, which a satellite starting to speak would wipe.
    // Nothing is marked as drawn then, so the next look tries again.
    const typing = document.activeElement;
    if (typing && typing.type === "text" && document.getElementById("satellites").contains(typing)) return false;
    if (document.getElementById("satellites").querySelector(":active")) return false;
    document.getElementById("satellites").replaceChildren(...(rows.length ? rows : [emptyRow(none)]));
    renewButtons = buttons;
  });
  // Its satellite removed - here or on another device - the question has nothing left to
  // ask about, and left open it would hold back an update reload for good.
  if (renewing !== null && !satellites.some((satellite) => satellite.name === renewing)) {
    const panel = document.getElementById("renew-panel");
    if (panel.contains(document.activeElement)) cancelRenew();
    else closeRenew();
  }

  // With more than one, the one looked after is named at the top, and over the sections
  // which are its own: "Nova · the PC", "Sound and voice · the PC". The dot's held to the name, so
  // a line too narrow for both breaks before it, not after.
  const whose = satellites.length > 1 && state.satellite ? ` ·\u00a0${spokenByName(state.satellite)}` : "";
  for (const shown of document.querySelectorAll(".whose")) {
    shown.textContent = whose;
    shown.hidden = !whose;
  }

  const choice = document.getElementById("satellite-choice");
  choice.hidden = satellites.length < 2;
  document.getElementById("satellite-choice-title").hidden = choice.hidden;
  drawIfChanged("satellite-choice", [satellites.map((satellite) => [satellite.name, spokenOf(satellite)]), state.satellite], () => {
    choice.replaceChildren(...satellites.map((satellite) => {
      const chip = element("button", nameOf(satellite), "button quiet");
      chip.type = "button";
      chip.setAttribute("aria-pressed", String(satellite.name === state.satellite));
      chip.addEventListener("click", () => choose(satellite.name));
      return chip;
    }));
  });

  // The routine editor's "Runs on" too, while it's open, as satellites come and go -
  // keeping the choice made if it's still offered. Closed, it's drawn as it opens.
  drawIfChanged("runs-on", satellites.map((satellite) => [satellite.name, spokenOf(satellite), satellite.default]), () => {
    if (document.getElementById("routine-editor").hidden) return false;
    showRunsOn(document.getElementById("routine-satellite").value);
  });
}

// Asks before giving a satellite a new password, as it's let go until its setup has the
// new one - and a "Cancel / OK" was once clicked through, which shut a Pi out for an hour.
// So its name has to be typed first: the button waits for exactly that, and Cancel is
// not an answer until then.
let renewing = null;
// Each satellite's "New password" button as drawn, by its name - for the focus to go back to.
let renewButtons = new Map();
// Whether a new password's been asked for and not yet shown - the question's closed by
// then, so without this the page counts as not being edited, and an update reload could
// land between the two and lose the password for good.
let passwordComing = false;

function newPassword(satellite) {
  // Its machine name is what is typed to go ahead, and what the brain is asked by.
  const name = satellite.name;
  const spoken = spokenOf(satellite);
  const goes = PASSWORD_GOES[satellite.machine];
  renewing = name;
  document.getElementById("renew-about").replaceChildren(...(goes
    ? withCode(`Give ${spoken} a new password? It is shown next, and Nova stops answering on ${spoken} until you `
               + untilYou(goes, name))
    : [`Give ${spoken} a new password? It is shown next, and Nova stops answering on ${spoken} until it has it.`]));
  document.getElementById("renew-label").textContent = `Type ${name} to go ahead`;
  const field = document.getElementById("renew-name");
  field.value = "";
  document.getElementById("renew-go").disabled = true;
  closePassword();
  document.getElementById("renew-panel").hidden = false;
  field.focus();
}

function closeRenew() {
  renewing = null;
  document.getElementById("renew-name").value = "";
  document.getElementById("renew-go").disabled = true;
  document.getElementById("renew-panel").hidden = true;
}

// Closes the question with the focus back where it was asked from - its satellite's
// "New password" button, or the satellites' heading once that row's gone - so a keyboard
// isn't dropped back at the top of the page.
function cancelRenew() {
  const button = renewButtons.get(renewing);
  closeRenew();
  (button || document.getElementById("satellites-title")).focus();
}

// Sent once, and only with the name typed exactly - the button's disabled otherwise, but
// Enter in the field submits the form all the same.
async function giveNewPassword() {
  const name = renewing;
  if (name === null || document.getElementById("renew-name").value !== name) return;
  // As it was said in the question, and the kind of machine it was then, whatever the look that follows
  // the change says of it.
  const spoken = spokenByName(name);
  const machine = (satellites.find((one) => one.name === name) || {}).machine;
  closeRenew();
  passwordComing = true;
  try {
    const result = await change("/api/satellites/password", { name });
    if (result.success && result.password) showPassword(spoken, result.password, false, machine, name);
  } finally {
    passwordComing = false;
  }
}

// Removes a satellite, once the user's sure - asked with what happens to what was
// its, from what the page knows: where its timers and alarms go, whether the default
// moves, and whether it's away with a copy of its alarms nothing here can empty.
// Asked from Nova's state afresh, not the last look's, which can be twenty seconds
// old - long enough to have shut the Pi down since. Gone in the moment between,
// Nova's answer says it still has its copy.
async function removeSatellite(shown) {
  const name = shown.name;
  await load();
  const satellite = satellites.find((other) => other.name === name);
  if (!satellite) return;
  const others = satellites.filter((other) => other.name !== name);
  const next = satellite.default ? others[0] : satellites.find((other) => other.default);
  let question = removalQuestion(spokenOf(satellite), "It's let go now, and can't connect again until it's added again.");
  question += next
    ? ` Its timers and alarms move to ${spokenOf(next)}, and routines that ran on it run there instead.`
    : " Its timers and alarms go to the next satellite added.";
  if (satellite.default && next) question += ` ${nameOf(next)} becomes the default.`;
  if (!satellite.connected) {
    question += " It still has a copy of its alarms for the next week. If it's switched on before then, it'll ring"
      + " them too, so wipe it or connect it first.";
  }
  if (!confirm(question)) return;
  // Looking after it, the page goes back to the default.
  await change("/api/satellites/remove", { name }, async () => (chosen === name ? choose(null) : load()));
}

// A satellite's password, just made. It's put straight into the panel's text and
// kept nowhere else once this returns - in no variable, nor anything the browser
// keeps - and closing the panel takes it off the page. One just added is named by its
// machine name, as it was typed, which is all that is known of it - so where its password
// goes is said for each kind of machine; one given a new password is named as it is said,
// with where it goes on the kind of machine it is (`machine`), if the brain knows, by its
// machine name (`called`).
function showPassword(name, password, added, machine, called) {
  closeRenew();
  document.getElementById("password-about").textContent = added
    ? `The password for ${name}, shown only this once:`
    : `${capitalised(name)}'s new password, shown only this once:`;
  document.getElementById("password-text").textContent = password;
  const goes = PASSWORD_GOES[machine];
  let how;
  if (added) how = [PASSWORD_FIRST];
  else if (goes) how = withCode(`Nova stops answering on ${name} until you ${untilYou(goes, called)}`);
  else how = [`Nova stops answering on ${name} until it has this password.`, element("br"), ...passwordGoesByKind()];
  document.getElementById("password-how").replaceChildren(...how);
  // Only one just added has steps still to do.
  document.getElementById("password-steps").hidden = !added;
  const copy = document.getElementById("password-copy");
  copy.textContent = "Copy";
  document.getElementById("password-panel").hidden = false;
  copy.focus();
}

function closePassword() {
  document.getElementById("password-text").textContent = "";
  document.getElementById("password-panel").hidden = true;
}

// This phone, in Nova's own app

// The app's window alone has window.novaPhone, which it talks to the app by - so in a browser nothing here
// does anything. The app says which satellite this phone is as often as it's asked, and is given a new
// one's password straight from Nova's answer: the page never shows it, and keeps it nowhere. What is
// offered, and the words, are phone_app.js's.

// What the app said of this phone, as NovaPhone.heard gives it - and undefined until it has said.
let thisPhone;
// Whether the button has been pressed and it isn't yet done: it's off, and the app is asked nothing.
let phoneBusy = false;
// The name being added, from when Nova is asked until the app says it has it; and the one it was added by
// since the page was opened, which it goes on saying while that satellite is there.
let phoneComing = null;
let phoneAdded = null;

function tellApp(message) {
  window.novaPhone.postMessage(JSON.stringify(message));
}

// Asks the app which satellite this phone is, as the page has just heard from Nova which there are. Its
// answer is what draws the notice. Not while it saves a password: until that is done it would say what the
// phone was before, and the page would take that for the end of it.
function askThisPhone() {
  if (window.novaPhone && !phoneBusy && phoneComing === null) tellApp({ type: "ready" });
}

function heardFromApp(event) {
  const said = NovaPhone.heard(event.data);
  if (said === undefined) return;
  thisPhone = said;
  if (phoneComing !== null && !phoneBusy) {
    if (said.name === phoneComing) phoneAdded = said.name;
    else toast("This phone couldn't save its password, so press it again.", false);
    phoneComing = null;
  }
  showThisPhone();
}

function showThisPhone() {
  // Nothing is offered on a guess: not before the app has said, nor while Nova can't read its satellites.
  const known = thisPhone !== undefined && stateKept && !stateKept.satellites_unreadable;
  let words = null;
  if (phoneComing !== null) words = NovaPhone.ADDING;
  else if (known && phoneAdded !== null && !thisPhone.refused && satellites.some((one) => one.name === phoneAdded)) {
    words = NovaPhone.ADDED;
  } else if (known) words = NovaPhone.words(NovaPhone.offer(satellites, thisPhone));
  document.getElementById("this-phone").hidden = !words;
  if (!words) return;
  document.getElementById("this-phone-said").textContent = words.said;
  const button = document.getElementById("this-phone-go");
  button.hidden = !words.button;
  button.textContent = words.button || "";
  button.disabled = phoneBusy;
}

// Adds this phone, or gives the satellite it was another password, whichever is offered from what Nova says
// now rather than from what the button was drawn from: a satellite of that name may have been added since.
async function addThisPhone() {
  if (phoneBusy) return;
  let sent = false;
  phoneBusy = true;
  passwordComing = true;
  phoneAdded = null;
  showThisPhone();
  try {
    await load();
    if (!stateSaid) {
      toast("Couldn't reach Nova.", false);
      return;
    }
    const offered = NovaPhone.offer(satellites, thisPhone);
    if (offered.do === "none") return;
    if (offered.do === "again" && !confirm(NovaPhone.question(offered.name))) return;
    phoneComing = offered.name;
    showThisPhone();
    // Nova's own words for one which worked are of a password shown, and this one isn't.
    const result = await change(offered.do === "again" ? "/api/satellites/password" : "/api/satellites/add",
                                { name: offered.name }, load, CHANGE_WITHIN, (answer) => !answer.success);
    if (!result.success) return;
    tellApp({ type: "paired", name: offered.name, password: result.password });
    sent = true;
  } finally {
    // The app has a word to say only of a password it was sent.
    if (!sent) phoneComing = null;
    phoneBusy = false;
    passwordComing = false;
    showThisPhone();
  }
}

// Set-up

// The Set-up section: for a new satellite, in the order it is done - the kind of machine, what it needs
// first, the lines which fetch Nova and run that machine's own set-up, what the set-up then asks, and
// the satellite showing as connected. An Android phone has Nova's app to fetch in place of a set-up, and is
// added in the app. Drawn from what /api/state says for it (`set_up`: the brain's release, its tag where the
// brain is on exactly that release, where Nova's code is published, the address a satellite reaches the brain
// at, and where the phone's app is), which the brain says at its Tailscale address only, and from the
// satellites the page already has. Nothing here is kept beyond the visit or sent anywhere: not
// the kind chosen, not which satellites it has watched connect.

// The kinds of machine, in the order of their chips, each with its chip's words - MACHINES' own.
const SET_UP_KINDS = [["pi", "Raspberry Pi"], ["pc", "PC"], ["mac", "Mac"], ["phone", "Android phone"]];

// The kind whose steps are shown, or null until the section is first drawn. The page's own, for this
// visit: the brain is never told, and nothing remembers it.
let setUpKind = null;

// The name of the satellite added in this section whose password is on show in it, or null. Its name and
// no more: the password is in the panel's text alone.
let setUpAdded = null;

// The satellites seen here while they had never been heard from, by name: each is listed under "See it
// connect" until the page is closed, so it is still there to be seen once it has connected.
const setUpWatched = new Set();

// The set-up's own line on each kind of machine, run from the folder Nova's code is in. A test holds the
// PC's and the Mac's equal to what the brain itself calls them (update_install.py), and all three to files
// which are there.
const PI_SET_UP = "bash setup.sh";
const PC_INSTALLER = "powershell -ExecutionPolicy Bypass -File scripts\\windows\\setup.ps1";
const MAC_INSTALLER = "bash scripts/mac/setup.sh";

const SAME_TAILNET = "On the same tailnet as the brain";

// What each kind needs before its set-up is run, a row each: what, a small line on it, and for some a
// line to run (`command`) or somewhere to fetch it from (`link`: its words and its address).
const SET_UP_NEEDS = {
  pi: [
    { what: "A Raspberry Pi with Raspberry Pi OS (64-bit)",
      detail: "With a USB speaker and a USB microphone, or one USB speakerphone. Not the Pi's own HDMI or headphone output." },
    { what: "Tailscale on the Pi, signed in", detail: SAME_TAILNET },
    { what: "git", detail: "Raspberry Pi OS has it. On Raspberry Pi OS Lite, install it with this line.",
      command: "sudo apt install git" },
  ],
  pc: [
    { what: "A PC with Windows 11",
      detail: "Nova installs for the Windows account you're logged in to, and needs no administrator" },
    { what: "Tailscale on the PC, signed in", detail: SAME_TAILNET },
    { what: "Python 3.13 (64-bit)",
      detail: "From python.org, or with this line in PowerShell. A newer Python beside it is fine.",
      command: "winget install -e --id Python.Python.3.13" },
  ],
  mac: [
    { what: "A Mac with Apple silicon (an M1 or later)", detail: "Tried on macOS 26 only" },
    { what: "Tailscale on the Mac, signed in", detail: SAME_TAILNET },
    { what: "Python 3.13 from python.org", detail: "3.13 itself, not a newer one",
      link: ["python.org's downloads for a Mac", "https://www.python.org/downloads/macos/"] },
    { what: "Apple's Command Line Tools", detail: "This line in Terminal opens their installer. Wait for it to finish.",
      command: "xcode-select --install" },
  ],
  phone: [
    { what: "An Android phone with Android 15 or later", detail: "Nova has no app for an iPhone" },
    { what: "Tailscale on the phone, signed in", detail: SAME_TAILNET },
  ],
};

// What step 2 opens with: what its lines fetch, and - only where they may fetch something newer than the
// brain has - that the brain is updated first, as a newer satellite is otherwise moved back to the brain's.
const UPDATE_FIRST = "Press Update Nova first, under Updates, so the brain isn't behind it.";
const FETCHES_NEWEST = `This brain is between releases, so these fetch Nova's newest code. ${UPDATE_FIRST}`;
const RELEASE_UNKNOWN = `Nova can't tell which release this brain is on, so these fetch Nova's newest code. ${UPDATE_FIRST}`;
const NO_REPOSITORY = "This Nova has no address for its code. Fetch it from where the brain's came from, then run this in its folder.";
// git's own paragraph after a clone at a tag, which reads as something gone wrong.
const DETACHED = "git says “You are in 'detached HEAD' state”, which is how fetching a release looks: nothing is wrong.";

// What step 2 is for a phone, once its app is known of and before.
const APP_HOW = "Press it on the phone itself. Android asks whether your browser may install apps: allow it. "
  + "On a Samsung, switch Auto Blocker off first.";
const NO_APP = "This Nova has no address for its app. Fetch it from where the brain's code came from, and open it on the phone.";

// Where the wake-word guide is in the repository, opened at the release the lines fetch.
const WAKE_WORD_GUIDE = "docs/wake-word.md";

// How step 3 says what to call each kind, while the page doesn't know the name itself. A phone is named by
// its app.
const A_FREE_NAME = "A name no other machine of yours has, in lower-case letters, digits and hyphens.";
const SET_UP_NAMES = {
  pi: "A Pi goes by its own machine name. Its set-up says the name when it asks for the password: add it by exactly that.",
  pc: `${A_FREE_NAME} The installer offers the PC's own name.`,
  mac: `${A_FREE_NAME} The installer offers mac.`,
};

// How to try one which has just connected, by the kind of machine it turned out to be.
const SET_UP_TRY = {
  pi: "Say its wake word and ask it the time.",
  pc: "Press Ctrl+Alt+N and speak. Nova's icon is in the system tray, behind the arrow by the clock.",
  mac: "Press Control+Option+N and speak. Nova's icon is in the menu bar.",
  phone: "Open Nova on it, tap the orb and speak.",
};

// Whether the brain has never heard from a satellite: it isn't connected, and the brain doesn't know what
// kind of machine it is, which it learns from a satellite's first hello and keeps.
function neverHeardFrom(satellite) {
  return !satellite.connected && !satellite.machine;
}

// The kind first shown: the kind of machine this page is open on, which is most likely the one being
// set up, and a Raspberry Pi anywhere else. An iPhone says "like Mac OS X", and is no Mac.
function firstSetUpKind() {
  const agent = String((typeof navigator === "object" && navigator && navigator.userAgent) || "");
  if (/Windows/.test(agent)) return "pc";
  if (/Android/.test(agent)) return "phone";
  return /Macintosh/.test(agent) ? "mac" : "pi";
}

// What the brain said for the section, each thing kept only if it is the shape of what it should be: the
// lines made from them are pasted into a terminal, so anything else is left out rather than shown. The
// brain checks the same before it sends them.
function setUpFacts(told) {
  const said = told && typeof told === "object" ? told : {};
  const shaped = (value, shape) => (typeof value === "string" && shape.test(value) ? value : null);
  const release = shaped(said.release, /^\d+\.\d+\.\d+$/);
  const address = /^https:\/\/[A-Za-z0-9.-]+(?:\/[A-Za-z0-9_-][A-Za-z0-9._-]*)+$/;
  return {
    release,
    // Only this release's own tag: the lines which name it say they fetch this release.
    tag: release && said.tag === `v${release}` ? said.tag : null,
    repository: shaped(said.repository, address),
    app: shaped(said.app, address),
    address: shaped(said.brain_address, /^[a-z0-9.-]+:\d{1,5}$/),
  };
}

// Step 2 for a kind of machine, from the facts, as plain words: what it opens with (`first`), a download
// (`download`: its words and address) and what to do with it (`unpack`), where the lines are run
// (`where`), the lines (`commands`) and the small print under them (`small`: each a sentence, or the
// pieces of one, a piece being words or a link's words and address).
function setUpLines(kind, facts) {
  const { release, tag, repository } = facts;
  // GitHub alone is known to give a zip of a tag or a branch at an address made from its name.
  const github = Boolean(repository) && repository.startsWith("https://github.com/");
  const fetched = kind === "pc" ? github : Boolean(repository);
  const first = !fetched ? NO_REPOSITORY
    : tag ? `These fetch Nova ${release}, the release this brain is on.` : release ? FETCHES_NEWEST : RELEASE_UNKNOWN;
  const folder = fetched ? repository.slice(repository.lastIndexOf("/") + 1) : null;
  const clone = fetched ? `git clone ${tag ? `--branch ${tag} ` : ""}${repository}.git` : null;
  const detached = fetched && tag ? [DETACHED] : [];
  if (kind === "pc") {
    return {
      first,
      download: fetched ? [tag ? `Download Nova ${release}` : "Download Nova's newest code",
                           `${repository}/archive/refs/${tag ? `tags/${tag}` : "heads/main"}.zip`] : null,
      unpack: fetched ? "Unpack all of it (right-click the zip, Extract All), open the folder that has satellite.py in it, "
        + "right-click an empty part of it and choose Open in Terminal." : null,
      where: fetched ? "Then, in that window:" : null,
      commands: [PC_INSTALLER],
      small: ["Your browser may ask whether to keep the zip: keep it. -ExecutionPolicy Bypass lets Windows run this one "
        + "script, this once. Use an ordinary window, not one run as administrator."],
    };
  }
  if (kind === "mac") {
    return {
      first, download: null, unpack: null, where: "In Terminal:",
      commands: fetched ? [clone, `cd ${folder} && ${MAC_INSTALLER}`] : [MAC_INSTALLER],
      small: [...detached, "macOS then asks whether Nova may use the microphone: allow it. It also says “Background Items "
        + "Added”: leave Nova's switched on."],
    };
  }
  const guide = github ? [["The wake-word guide", `${repository}/blob/${tag || "main"}/${WAKE_WORD_GUIDE}`], " says how to make one."]
    : ["The wake-word guide says how to make one."];
  return {
    first, download: null, unpack: null, where: "On the Pi, as its own user (not root):",
    commands: fetched ? [clone, `cd ${folder} && ${PI_SET_UP}`] : [PI_SET_UP],
    small: ["Set-up asks for sudo itself where it needs it.", ...detached,
            ["It asks which wake word this Pi listens for: a stock one, such as “Hey Jarvis”, or a model of your own. ", ...guide]],
  };
}

// A link out of the page, as one of its buttons: in a new tab, and telling the other site nothing of
// where it was opened from. The page itself fetches nothing from anywhere but Nova.
function linkOut(words, address, className = "button quiet") {
  const link = element("a", words, className);
  link.setAttribute("href", address);
  link.setAttribute("target", "_blank");
  link.setAttribute("rel", "noopener noreferrer");
  return link;
}

// What a row of the section's lists says: what, and under it each small line, line to run or link given.
function setUpWhat(what, ...under) {
  const held = element("span", undefined, "what");
  held.append(what, ...under);
  return held;
}

// A row of the section's lists, with a dot before it if one is given.
function setUpRow(what, under, before) {
  const row = element("li");
  row.append(...(before ? [before] : []), setUpWhat(what, ...under));
  return row;
}

// Names as a sentence lists them: "Garage", "Garage and Study", "Garage, Study and Hall".
function listed(names) {
  return names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
}

// The note over the steps: what a satellite is, before there is one; then which were added and haven't
// connected, by the name each was added by, which is what its set-up is given - or, beside a phone's steps
// (`phone`), what finishes one, as a phone has no set-up and its app knows its name. Nothing once all have.
function setUpNote(waiting, none, phone) {
  if (none) {
    return "Nova hears and speaks through its satellites: a Raspberry Pi with a speaker and a microphone, or a PC, a Mac "
      + "or an Android phone running Nova's app. Set the first one up here.";
  }
  if (phone && waiting.length) {
    return `${listed(waiting.map(nameOf))} ${waiting.length === 1 ? "was added and hasn't" : "were added and haven't"} connected yet. `
      + "To finish adding a phone, open Nova's app on it.";
  }
  if (waiting.length === 1) {
    return `${nameOf(waiting[0])} was added and hasn't connected yet. Run its set-up as below, and give it the name ${waiting[0].name}.`;
  }
  if (waiting.length) {
    return `${listed(waiting.map(nameOf))} were added and haven't connected yet. Run each one's set-up as below, under the `
      + "name it was added by.";
  }
  return "";
}

// Chooses the kind whose steps are shown, and draws them.
function chooseSetUpKind(kind) {
  setUpKind = kind;
  if (stateSaid) showSetUp(stateSaid);
}

// Draws the section from what Nova last said. On a limited page it is one sentence: a satellite can't be
// added there, and the brain says nothing for the section there either.
function showSetUp(state) {
  document.getElementById("setup-npm").hidden = !limited();
  document.getElementById("setup-body").hidden = limited();
  if (limited()) return;
  if (!setUpKind) setUpKind = firstSetUpKind();
  const kind = setUpKind;
  const facts = setUpFacts(state.set_up);
  // With the satellites' file unreadable nothing is known of them, which Satellites says.
  const known = state.satellites_unreadable ? [] : satellites;
  const waiting = known.filter(neverHeardFrom);
  for (const satellite of waiting) setUpWatched.add(satellite.name);
  for (const name of [...setUpWatched]) if (!known.some((one) => one.name === name)) setUpWatched.delete(name);
  const watched = known.filter((one) => setUpWatched.has(one.name));
  // The one name the page can be sure is meant: the one just added here, or the only satellite still to connect.
  const added = waiting.find((one) => one.name === setUpAdded) || null;
  const only = added || (waiting.length === 1 ? waiting[0] : null);

  const phone = kind === "phone";
  drawIfChanged("setup-note", [waiting.map((one) => [one.name, spokenOf(one)]), known.length, state.satellites_unreadable, phone], () => {
    const note = document.getElementById("setup-note");
    const said = setUpNote(waiting, !known.length && !state.satellites_unreadable, phone);
    note.hidden = !said;
    note.textContent = said;
  });

  drawIfChanged("setup-kind", kind, () => {
    // The chips are made once and kept, so the one pressed keeps the focus as the steps change under it.
    const chips = document.getElementById("setup-kind");
    if (!chips.children.length) {
      chips.replaceChildren(...SET_UP_KINDS.map(([id, words]) => {
        const chip = element("button", words, "button quiet");
        chip.type = "button";
        chip.addEventListener("click", () => chooseSetUpKind(id));
        return chip;
      }));
    }
    SET_UP_KINDS.forEach(([id], at) => chips.children[at].setAttribute("aria-pressed", String(id === kind)));
    document.getElementById("setup-needs").replaceChildren(...SET_UP_NEEDS[kind].map((need) => setUpRow(need.what, [
      element("span", need.detail, "detail"),
      ...(need.command ? [commandLine(need.command)] : []), ...(need.link ? [linkOut(...need.link)] : [])])));
    document.getElementById("setup-phone").hidden = kind !== "phone";
    document.getElementById("setup-computer").hidden = kind === "phone";
    document.getElementById("setup-again").hidden = kind === "phone";
    // Only a PC's installer and a Mac's try what they were given: a Pi's set-up doesn't, and a phone has none.
    document.getElementById("setup-tries").hidden = kind === "pi" || kind === "phone";
  });

  drawIfChanged("setup-app", facts.app, () => {
    document.getElementById("setup-app").replaceChildren(...(facts.app
      ? [linkOut("Download Nova's app", facts.app), element("p", APP_HOW, "how")] : [element("p", NO_APP, "about")]));
  });

  drawIfChanged("setup-lines", [kind, facts], () => {
    if (kind === "phone") return;
    const lines = setUpLines(kind, facts);
    // A link in a sentence is a link, not a button.
    const small = (pieces) => {
      const line = element("p", undefined, "how");
      line.append(...[].concat(pieces).map((piece) => (Array.isArray(piece) ? linkOut(piece[0], piece[1], "") : piece)));
      return line;
    };
    document.getElementById("setup-lines").replaceChildren(
      element("p", lines.first, "about"),
      ...(lines.download ? [linkOut(...lines.download)] : []),
      ...(lines.unpack ? [small(lines.unpack)] : []),
      ...(lines.where ? [small(lines.where)] : []),
      ...lines.commands.map((command) => commandLine(command)),
      ...lines.small.map(small));
  });

  drawIfChanged("setup-address", facts.address, () => {
    // Kept whole name by name: where it can't be on one line it goes on after a dot, or before its port.
    document.getElementById("setup-address").replaceChildren(setUpWhat("The brain's address", facts.address
      ? commandLine(facts.address, /([^.:]+\.)|(?=:)/)
      : element("span", "The brain's name in Tailscale and its port, like nova:10400. Open this page at the brain's own "
        + "Tailscale name and it is shown here.", "detail")));
  });

  drawIfChanged("setup-called", [kind, only && only.name, Boolean(added)], () => {
    document.getElementById("setup-called").replaceChildren(setUpWhat("Its name", ...(only
      ? [commandLine(only.name), element("span", `Added ${added ? "just now" : "already"} under this name.`, "detail")]
      : [element("span", SET_UP_NAMES[kind], "detail")])));
  });

  // Its password: the box to add it by, which is Satellites' own - or, for the only one still to connect, that
  // it has one, and where another comes from. While one just made here is on show, the panel has the row.
  const showing = setUpAdded !== null;
  document.getElementById("setup-secret-what").hidden = showing;
  document.getElementById("setup-add").hidden = showing;
  document.getElementById("setup-password-panel").hidden = !showing;
  document.getElementById("setup-to-satellites").hidden = showing || !only;
  drawIfChanged("setup-secret", only && [only.name, spokenOf(only)], () => {
    document.getElementById("setup-secret-how").textContent = only
      ? `${nameOf(only)} has one already, shown when it was added. If it has gone, New password, beside ${nameOf(only)} `
        + "under Satellites, gives another."
      : "Add the satellite by that name, and its password is shown here once.";
  });

  drawIfChanged("setup-waiting", watched.map((one) => [one.name, spokenOf(one), neverHeardFrom(one), one.machine]), () => {
    const rows = watched.map((satellite) => {
      const heard = !neverHeardFrom(satellite);
      return setUpRow(nameOf(satellite), [
        element("span", heard ? "Connected. Its settings are under Satellites." : "Added, not connected yet", "detail"),
        ...(heard && SET_UP_TRY[satellite.machine] ? [element("span", SET_UP_TRY[satellite.machine], "detail")] : [])],
        dot(heard ? "good" : "off"));
    });
    document.getElementById("setup-waiting").replaceChildren(...(rows.length ? rows
      : [emptyRow("A satellite is listed here from when it's added until it connects.")]));
  });
  document.getElementById("setup-stuck").hidden = !waiting.length || kind === "phone";
}

// A satellite's password, just made by adding it in this section: as Satellites' own panel has one (see
// showPassword), put straight into the panel's text and kept nowhere else once this returns, and taken off
// the page as the panel is closed. Only its name is kept meanwhile, to show beside it.
function showSetUpPassword(name, password) {
  setUpAdded = name;
  document.getElementById("setup-password-about").textContent = `The password for ${name}, shown only this once:`;
  document.getElementById("setup-password-text").textContent = password;
  const copy = document.getElementById("setup-password-copy");
  copy.textContent = "Copy";
  if (stateSaid) showSetUp(stateSaid);
  document.getElementById("setup-password-panel").hidden = false;
  copy.focus();
}

function closeSetUpPassword() {
  document.getElementById("setup-password-text").textContent = "";
  document.getElementById("setup-password-panel").hidden = true;
  setUpAdded = null;
  if (stateSaid) showSetUp(stateSaid);
}

// The clock displays

// Each clock's brightness slider as last drawn - for whether one has a step on its way,
// which a redraw would set back.
let displaySenders = [];
// Whether a clock's password's been asked for and not yet shown - as passwordComing. What the page calls a
// clock's password is its `key` in what Nova answers and in the address the clock opens, "#key=": those
// names stay as they are.
let displayKeyComing = false;

// The satellites a clock can hear through, as a select's options: the default first, as
// "", which is what a clock keeps while it has none of its own - and one since removed,
// for a clock still set to it, so it isn't shown as the default's when it isn't.
function displaySatelliteOptions(current) {
  const fallback = satellites.find((satellite) => satellite.default);
  const options = [new Option(fallback ? `The default (${spokenOf(fallback)})` : "The default", ""),
                   ...satellites.map((satellite) => new Option(nameOf(satellite), satellite.name))];
  if (current && !satellites.some((satellite) => satellite.name === current)) {
    options.push(new Option(`${capitalised(spokenByName(current))} (removed)`, current));
  }
  return options;
}

function showDisplays(displays) {
  const list = document.getElementById("displays");
  // Not while a number is being typed, nor a slider held or one of its steps on its way,
  // which a redraw would set back - tried again next time.
  const typing = document.activeElement;
  if (typing && typing.type === "number" && list.contains(typing)) return false;
  if (list.querySelector(":active") || displaySenders.some((sender) => sender.busy)) return false;
  displaySenders = [];
  list.replaceChildren(...(displays.length ? displays.map(displayRow) : [emptyRow("No clocks have been added.")]));
  // The add form's choice is kept while it's still offered.
  const select = document.getElementById("add-display-satellite");
  const kept = select.value;
  select.replaceChildren(...displaySatelliteOptions(null));
  select.value = satellites.some((satellite) => satellite.name === kept) ? kept : "";
  return true;
}

// A clock: its name, "New password" and "Remove", then the satellite it hears through, its
// brightness and how soon it goes back to Home - each sent as it's changed.
function displayRow(display) {
  const row = element("li");
  const top = element("div", undefined, "top");
  const what = element("span", display.name, "what");
  const actions = element("span", undefined, "actions");
  const renew = element("button", "New password", "button quiet");
  renew.type = "button";
  renew.setAttribute("aria-label", `Give the ${display.name} clock a new password`);
  renew.addEventListener("click", () => newDisplayKey(display));
  const remove = element("button", "Remove", "button quiet danger");
  remove.type = "button";
  remove.setAttribute("aria-label", `Remove the ${display.name} clock`);
  remove.addEventListener("click", () => removeDisplay(display));
  actions.append(renew, remove);
  top.append(icon("i-display"), what, actions);

  const hears = element("div", undefined, "choice");
  const hearsLabel = element("label", "Hears through");
  hearsLabel.htmlFor = `display-satellite-${display.id}`;
  const holder = element("span", undefined, "select");
  const select = element("select");
  select.id = hearsLabel.htmlFor;
  select.replaceChildren(...displaySatelliteOptions(display.satellite));
  select.value = display.satellite || "";
  select.addEventListener("change", () => change("/api/displays/change",
    { id: display.id, changes: { satellite: select.value || null } }));
  holder.append(select, icon("i-chevron"));
  hears.append(hearsLabel, holder);

  // Sent as it's dragged, as a volume is, so the clock's screen follows the finger.
  const level = element("div", undefined, "level");
  const levelLabel = element("label", "Brightness");
  levelLabel.htmlFor = `display-brightness-${display.id}`;
  const output = element("output", undefined, "value");
  output.setAttribute("for", levelLabel.htmlFor);
  const slider = element("input");
  Object.assign(slider, { type: "range", id: levelLabel.htmlFor, min: 0, max: 100, step: 1 });
  drawLevel(slider, output, display.brightness);
  const sender = steadily(VOLUME_EVERY, (brightness) => send("/api/displays/change",
    { id: display.id, changes: { brightness } })
    .then((result) => {
      if (!result.success) toast(result.message || "Couldn't change the brightness.", false);
    })
    .catch(() => toast("Couldn't reach Nova.", false)));
  sender.settled(display.brightness);
  slider.addEventListener("input", () => {
    drawLevel(slider, output, Number(slider.value));
    sender.send(Number(slider.value));
  });
  displaySenders.push(sender);
  level.append(levelLabel, output, slider);

  const home = element("div", undefined, "choice");
  const homeLabel = element("label", "Back to Home after, in seconds");
  homeLabel.htmlFor = `display-home-${display.id}`;
  const box = element("input");
  Object.assign(box, { type: "number", id: homeLabel.htmlFor, min: 10, max: 3600, step: 1, value: display.home_after });
  box.inputMode = "numeric";
  box.addEventListener("change", () => change("/api/displays/change",
    { id: display.id, changes: { home_after: Number(box.value) } }));
  // Enter ends the typing, as leaving the box does, as a battery's mark does.
  box.addEventListener("keydown", (event) => {
    if (event.key === "Enter") box.blur();
  });
  home.append(homeLabel, box);

  row.append(top, hears, level, home);
  return row;
}

// The old password stops working at once, so the clock shows nothing until its kiosk app
// opens the new address - asked first, as a tap too many would leave it blank.
async function newDisplayKey(display) {
  if (!confirm(`Give the ${display.name} clock a new password? Its old one stops working now, so it shows nothing `
    + "until its kiosk app opens the new address.")) return;
  displayKeyComing = true;
  try {
    const result = await change("/api/displays/key", { id: display.id });
    if (result.success && result.key) showDisplayKey(display.name, result, false);
  } finally {
    displayKeyComing = false;
  }
}

async function removeDisplay(display) {
  if (!confirm(removalQuestion(`the ${display.name} clock`, "It stops working now, and can't until it's added again."))) return;
  await change("/api/displays/remove", { id: display.id });
}

// A clock's password, just made, and the address its kiosk app opens, which holds it - as a
// satellite's, put straight into the panel's text and kept nowhere else, the password and the
// address both taken off the page as the panel's closed. The brain's address on the
// Wi-Fi isn't one the page can know, so it's said in words.
function showDisplayKey(name, result, added) {
  document.getElementById("display-key-about").textContent = added
    ? `The ${name} clock's password, shown only this once:`
    : `The ${name} clock's new password, shown only this once:`;
  document.getElementById("display-key-text").textContent = result.key;
  document.getElementById("display-key-how").replaceChildren(...(displaysPort
    ? ["Open ", element("code", `http://<the brain's address>:${displaysPort}${result.path}`),
       " in the clock's kiosk app, with the brain's address on your Wi-Fi."]
    : ["Nova isn't serving the clocks - their port is off, or another program has it, which the brain's log says. "
       + "Set “Port the clock displays connect on” below and restart Nova, then open ", element("code", `http://<the brain's address>:<that port>${result.path}`),
       " in the clock's kiosk app."]));
  const copy = document.getElementById("display-key-copy");
  copy.textContent = "Copy";
  document.getElementById("display-key-panel").hidden = false;
  copy.focus();
}

function closeDisplayKey() {
  document.getElementById("display-key-text").textContent = "";
  document.getElementById("display-key-how").replaceChildren();
  document.getElementById("display-key-panel").hidden = true;
}

// Looks after another satellite, showing what's its own from the start.
function choose(name) {
  chosen = name;
  // The masthead says nothing of what it waits for until Nova has said of this one.
  satelliteSaid = false;
  showActivity();
  for (const part of ["satellite-choice", "clock", "lights", "routines"]) delete drawn[part];
  for (const category of Object.keys(sliders)) {
    sliders[category].remove();
    delete sliders[category];
  }
  music = null;
  home = null;
  // What the list holds of the clock, the volume and the satellites was the old one's, and is
  // not shown as the new one's while it is read.
  stateSaid = null;
  stateKept = null;
  drawList();
  load();
  live();
  loadMusic();
  loadHome();
}

// Why the looked-after satellite can't be muted, or null when it can: there's none, it isn't connected,
// or it's a push-to-talk computer, which a press makes listen whatever the mute.
function cantMute() {
  if (lookedAfter === null) return "No satellite to mute yet";
  if (lookedAfter && !lookedAfter.connected) return notConnected(lookedAfter);
  if (lookedAfter && lookedAfter.push_to_talk) {
    const how = lookedAfter.machine === "phone" ? "you tap it" : "its shortcut is pressed";
    return `${nameOf(lookedAfter)} only listens when ${how}, so there's nothing to mute`;
  }
  return null;
}

function showMuted() {
  const why = satelliteSaid ? cantMute() : null;
  const mute = document.getElementById("mute");
  mute.checked = muted;
  // Off too with no volumes, which a satellite whose file can't be read has none of either.
  if (stateSaid) mute.disabled = why !== null || Object.keys(stateSaid.volumes).length === 0;
  document.getElementById("microphone").classList.toggle("muted", muted);
  document.getElementById("mute-detail").textContent = why !== null ? why : muted
    ? `Not listening for “${wakeWord}”. Alarms and timers still ring.`
    : `Listening for “${wakeWord}”`;
}

// The volumes of the satellite named, which is the default's unless another is looked after.
function showVolumes(volumes, name) {
  const none = Object.keys(volumes).length === 0;
  // A satellite which isn't connected has no volumes to show. It's said by its being
  // connected, so the note never blames the connection for volumes missing for another
  // reason; with no satellite to ask after, there being no volumes is all there is to go on.
  const shown = satellites.find((satellite) => satellite.name === name);
  const missing = document.getElementById("volumes-missing");
  missing.hidden = shown ? shown.connected : !none;
  missing.textContent = lookedAfter === null ? `${NO_SATELLITE}.` : NO_VOLUMES;
  // Nothing to drag without a slider.
  document.getElementById("volumes-hint").hidden = none;
  if (none) {
    for (const category of Object.keys(sliders)) {
      sliders[category].remove();
      delete sliders[category];
    }
  }
  for (const [category, percent] of Object.entries(volumes)) {
    sliders[category] = sliders[category] || volumeSlider(category);
    sliders[category].show(percent);
  }
}

// Sends a slider's newest value as it's dragged - one at a time, so they arrive in
// order, each the latest when it's sent, and no closer together than spacing, in
// milliseconds. deliver sends one, and mustn't fail.
function steadily(spacing, deliver) {
  let latest = null;
  let sent = null;
  let sentAt = 0;
  let sending = false;
  let waiting = null;

  function push() {
    if (sending || waiting) return;
    // Before any wait, so nothing waits with nothing new to send - else it read as busy
    // for the spacing after every save, and a box left then wasn't redrawn.
    if (latest === sent) return;
    const wait = sentAt + spacing - Date.now();
    if (wait > 0) {
      waiting = setTimeout(() => {
        waiting = null;
        push();
      }, wait);
      return;
    }
    const value = latest;
    sending = true;
    sent = value;
    sentAt = Date.now();
    deliver(value).finally(() => {
      sending = false;
      push();
    });
  }

  return {
    send(value) {
      latest = value;
      push();
    },
    // Whether a value's on its way, or waiting to be.
    get busy() {
      return sending || waiting !== null;
    },
    // What the other end has now, which needn't be sent.
    settled(value) {
      latest = sent = value;
    },
  };
}

// Draws a slider at a level, with its fill and the number beside it. A level not known (null: Feishin's music, until
// it says one) has no number and no fill, and the slider sits half way, still there to set one.
function drawLevel(slider, output, percent) {
  if (percent === null || percent === undefined) {
    slider.value = 50;
    output.textContent = "";
    slider.style.setProperty("--level", "0%");
    return;
  }
  slider.value = percent;
  output.textContent = `${percent}%`;
  slider.style.setProperty("--level", `${percent}%`);
}

// A volume's slider. As it's dragged, each new level is sent, and Nova beeps at it.
function volumeSlider(category) {
  const about = VOLUMES[category] || { label: capitalised(category), icon: "i-sound" };
  const id = `volume-${category}`;
  const made = element("div", undefined, "tile volume");
  const label = element("label", about.label, "label");
  label.htmlFor = id;
  const output = element("output", undefined, "value");
  output.setAttribute("for", id);
  const slider = element("input");
  Object.assign(slider, { type: "range", id, min: 0, max: 100, step: 1 });
  made.append(icon(about.icon), label, output, slider);
  document.getElementById("volumes").append(made);

  let held = false;
  const sender = steadily(VOLUME_EVERY, (percent) => send("/api/volume", { category, percent })
    .then((result) => {
      if (!result.success) toast(result.message || "Couldn't change the volume.", false);
    })
    .catch(() => toast("Couldn't reach Nova.", false)));
  slider.addEventListener("input", () => {
    held = true;
    drawLevel(slider, output, Number(slider.value));
    sender.send(Number(slider.value));
  });
  slider.addEventListener("change", () => {
    held = false;
    sender.send(Number(slider.value));
  });

  return {
    remove: () => made.remove(),
    // Shows the level Nova has - unless the slider's being moved, or a change to it
    // is on its way.
    show(percent) {
      if (held || sender.busy) return;
      sender.settled(percent);
      drawLevel(slider, output, percent);
    },
  };
}

// What's playing

async function loadMusic() {
  awaited("music");
  try {
    const response = answered(await fetchWithin(forChosen("/api/music")));
    if (!response.ok) {
      awaited("music", false);
      noted("music", false);
      return;
    }
    music = await response.json();
    musicAt = Date.now();
  } catch (error) {
    awaited("music", false);
    noted("music", false);
    return;
  }
  awaited("music", true);
  showMusic();
  noted("music", true);
}

function showMusic() {
  showSpotify();
  document.getElementById("music").hidden = !music.available;
  const missing = document.getElementById("music-missing");
  missing.hidden = music.available;
  missing.textContent = music.why || NO_PLAYER;
  if (!music.available) return;
  resumeSongPolling();
  const now = music.now;
  document.getElementById("track").textContent = now ? now.track : "Nothing's playing";
  document.getElementById("artist").textContent = now ? now.artist : "Ask Nova, or pick something below.";
  document.getElementById("album").textContent = now ? now.album : "";

  // The cover's only fetched again once it's a different one.
  const cover = document.getElementById("cover");
  const wanted = now && now.cover ? forChosen(`/api/cover?for=${encodeURIComponent(now.cover)}`) : "";
  if (cover.dataset.for !== wanted) {
    cover.dataset.for = wanted;
    cover.hidden = true;
    if (wanted) cover.src = wanted;
    else cover.removeAttribute("src");
  }

  const playing = Boolean(now && now.playing);
  const button = document.getElementById("play-pause");
  button.setAttribute("aria-label", playing ? "Pause" : "Play");
  button.querySelector("use").setAttribute("href", playing ? "#i-pause" : "#i-play");
  document.getElementById("previous").disabled = !now;
  document.getElementById("next").disabled = !now;
  drawProgress();
  drawIfChanged("playlists", music.playlists, showPlaylists);
}

// How far through the song is - carried on from what Nova last said, while it plays and Nova can be reached.
function drawProgress() {
  const now = music && music.available && music.now;
  const shown = document.getElementById("progress");
  shown.hidden = !(now && now.duration);
  if (shown.hidden) return;
  // Not on past where it was when Nova was lost - nor before it was last heard of, by an answer just in.
  const until = unreachableSince === null ? Date.now() : Math.max(unreachableSince, musicAt);
  const played = Math.min(now.duration, now.position + (now.playing ? (until - musicAt) / 1000 : 0));
  document.getElementById("progress-fill").style.width = `${(played / now.duration) * 100}%`;
  document.getElementById("elapsed").textContent = minutes(played);
  document.getElementById("length").textContent = minutes(now.duration);
}

function minutes(seconds) {
  const whole = Math.floor(seconds);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

// The liked songs first, as they're always there, then the playlists by name.
function showPlaylists(playlists) {
  const names = ["Liked songs", ...playlists.filter((name) => name.toLowerCase() !== "liked songs")];
  const shown = allPlaylists ? names : names.slice(0, MOST_PLAYLISTS);
  const chips = shown.map((name) => {
    const chip = element("button", name, "button quiet");
    chip.type = "button";
    chip.addEventListener("click", () => playMusic({ action: "playlist", playlist: name }, true));
    return chip;
  });
  if (shown.length < names.length) {
    const more = element("button", `${names.length - shown.length} more`, "button quiet");
    more.type = "button";
    more.addEventListener("click", () => {
      allPlaylists = true;
      showPlaylists(playlists);
    });
    chips.push(more);
  }
  document.getElementById("playlists").replaceChildren(...chips);
}

// Find music (docs/decisions/0048)
//
// What the brain says of each song SoulSync found, drawn as text only - its titles and names are
// SoulSync's. Where each stands is the brain's: the page draws the row a Get answers with, and
// while one is Getting asks again every few seconds, only while Music is open and in view.

// Whether Find music is on show: Music open, the page in view and the music not hidden.
function songsInView() {
  return !locked && !document.hidden && openSectionId() === "music" && !document.getElementById("music").hidden;
}

// Searches for the words typed, or with none clears what was found.
async function findSongs(words) {
  const search = ++songsSearch;
  stopSongPolling();
  foundSongs = [];
  songsStart = 0;
  const query = words.trim();
  saySongs(query ? "Searching…" : "");
  drawSongs();
  if (!query) return;
  let found;
  try {
    const response = answered(await fetchWithin(`/api/music/search?q=${encodeURIComponent(query)}`));
    if (!response.ok) throw new Error(String(response.status));
    found = await response.json();
  } catch (error) {
    found = { rows: [], problem: "Couldn't reach Nova." };
  }
  if (search !== songsSearch) return;
  foundSongs = Array.isArray(found.rows) ? found.rows : [];
  saySongs(found.problem || "");
  drawSongs();
  pollSongsLater();
}

// The line under the box: "Searching…" or why nothing was found, with the hint in its place when
// there's neither.
function saySongs(words) {
  document.getElementById("find-songs-said").textContent = words;
  document.getElementById("find-songs-hint").hidden = Boolean(words);
}

// Draws the page of rows on show. Rows already drawn for the same songs are changed in place,
// so their covers aren't asked for again each time a state comes back.
function drawSongs() {
  const list = document.getElementById("found-songs");
  const shown = NovaMusicSearch.pageOf(foundSongs, songsStart);
  const drawn = [...list.children];
  if (drawn.length === shown.length && drawn.every((item, at) => item.dataset.id === shown[at].id)) {
    shown.forEach((row, at) => fillSongRow(drawn[at], row));
  } else {
    list.replaceChildren(...shown.map(songRow));
  }
  list.hidden = !shown.length;
  const more = document.getElementById("more-songs");
  more.hidden = !NovaMusicSearch.hasMore(foundSongs.length);
  more.textContent = NovaMusicSearch.moreLabel(songsStart, foundSongs.length);
}

// A song's row: its cover, or a note of music until there is one, its title with any chips,
// the line under it, and what can be done with it.
function songRow(row) {
  const item = element("li", undefined, "song");
  item.dataset.id = row.id;
  const cover = element("div", undefined, "cover");
  cover.append(icon("i-music"));
  if (row.cover) {
    const image = element("img");
    image.alt = "";
    image.hidden = true;
    image.addEventListener("load", () => (image.hidden = false));
    image.addEventListener("error", () => image.remove());
    image.src = `/api/music/search/cover?id=${encodeURIComponent(row.id)}`;
    cover.append(image);
  }
  const about = element("div", undefined, "about");
  const heading = element("p", undefined, "heading-line");
  heading.append(element("span", undefined, "title"));
  about.append(heading, element("p", undefined, "sub"));
  item.append(cover, about, element("div", undefined, "action"));
  fillSongRow(item, row);
  return item;
}

// Puts a row's words and action into its drawn row - the action only once it's changed, so a
// Get button isn't made afresh under a finger.
function fillSongRow(item, row) {
  const view = NovaMusicSearch.rowView(row);
  const heading = item.querySelector(".heading-line");
  const title = heading.querySelector(".title");
  title.textContent = view.title;
  title.title = view.title;
  const chips = [];
  if (view.best) chips.push(element("span", "Best match", "tag best"));
  if (view.label) chips.push(element("span", view.label, "tag"));
  heading.replaceChildren(title, ...chips);
  const sub = item.querySelector(".sub");
  sub.textContent = view.sub;
  sub.classList.toggle("why", view.action === "failed" && Boolean(row.reason));
  const action = item.querySelector(".action");
  if (action.dataset.action === view.action) return;
  action.dataset.action = view.action;
  if (view.action === "get") {
    const button = element("button", "Get", "get");
    button.type = "button";
    const artists = Array.isArray(row.artists) && row.artists.length ? ` by ${row.artists.join(", ")}` : "";
    button.setAttribute("aria-label", `Get ${view.title}${artists}`);
    button.addEventListener("click", () => getSong(row.id, button));
    action.replaceChildren(button);
  } else if (view.action === "getting") {
    const spinner = icon("i-arc");
    spinner.setAttribute("class", "icon spinner");
    action.replaceChildren(spinner, element("span", "Getting"));
  } else if (view.action === "in_library") {
    action.replaceChildren(icon("i-tick"), element("span", "In library"));
  } else {
    action.replaceChildren(element("span", "Couldn't get"));
  }
}

// Asks the brain for a song, then draws the row it answers with - Getting, as a rule.
async function getSong(id, button) {
  button.disabled = true;
  let result;
  try {
    result = await send("/api/music/get", { id });
  } catch (error) {
    result = { success: false, message: "Couldn't reach Nova." };
  }
  if (!result.success || !result.row) {
    button.disabled = false;
    toast(result.message || "That didn't work.", false);
    return;
  }
  // Let go of first, as a row answered still as Get keeps its button.
  button.disabled = false;
  foundSongs = NovaMusicSearch.withRow(foundSongs, result.row);
  drawSongs();
  pollSongsLater();
}

// Asks how the Getting rows are going in a few seconds, while any is and Find music is on show -
// unless that's already in hand.
function pollSongsLater() {
  if (songsTimer || songsAsking || !foundSongs.length) return;
  if (!NovaMusicSearch.needsPolling(foundSongs) || !songsInView()) return;
  songsTimer = setTimeout(pollSongs, NovaMusicSearch.POLL_EVERY);
}

function stopSongPolling() {
  clearTimeout(songsTimer);
  songsTimer = null;
}

// Asks at once, as Music comes back into view with a row Getting, rather than a few seconds on.
function resumeSongPolling() {
  if (songsTimer || songsAsking || !foundSongs.length) return;
  if (NovaMusicSearch.needsPolling(foundSongs) && songsInView()) pollSongs();
}

async function pollSongs() {
  songsTimer = null;
  if (!songsInView()) return;
  const search = songsSearch;
  const ids = NovaMusicSearch.gettingIds(foundSongs);
  if (!ids.length) return;
  songsAsking = true;
  let states = null;
  try {
    const response = answered(await fetchWithin(`/api/music/search/state?ids=${encodeURIComponent(ids.join(","))}`));
    if (response.ok) states = (await response.json()).states;
  } catch (error) {
    // Asked again next time.
  } finally {
    songsAsking = false;
  }
  if (search !== songsSearch) return;
  if (states) {
    foundSongs = NovaMusicSearch.withStates(foundSongs, states, ids);
    drawSongs();
  }
  pollSongsLater();
}

function setUpFindSongs() {
  const form = document.getElementById("find-songs");
  const query = document.getElementById("find-songs-query");
  const clear = document.getElementById("find-songs-clear");
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    // Put away a phone's keyboard, which would cover the songs.
    query.blur();
    findSongs(query.value);
  });
  query.addEventListener("input", () => {
    clear.hidden = !query.value;
    // Emptied, by hand or by the browser's own clear: what was found goes with the words.
    if (!query.value) findSongs("");
  });
  clear.addEventListener("click", () => {
    query.value = "";
    clear.hidden = true;
    findSongs("");
    query.focus();
  });
  document.getElementById("more-songs").addEventListener("click", () => {
    songsStart = NovaMusicSearch.nextStart(songsStart, foundSongs.length);
    drawSongs();
    // The next songs start above, which may be scrolled out of sight.
    const list = document.getElementById("found-songs");
    if (list.getBoundingClientRect().top < 0) list.scrollIntoView({ block: "start" });
  });
  document.addEventListener("visibilitychange", resumeSongPolling);
}

// Signing in to Spotify

// Whether Nova's signed in to Spotify - shown with every satellite away too, as the
// sign-in is the brain's, for them all.
function showSpotify() {
  showSignIn("spotify", "Spotify", music.spotify);
}

// A sign-in's panel - "spotify" or "google" - shown only when Nova can sign in there,
// with whether it is.
function showSignIn(service, name, state) {
  document.getElementById(service).hidden = !state;
  if (!state) return;
  document.getElementById(`${service}-said`).hidden = !state.signed_in;
  document.getElementById(`${service}-start`).textContent = state.signed_in ? "Sign in again" : `Sign in to ${name}`;
}

// Opens the service's page in a tab of its own. The tab's made in the click itself, as a
// phone's Safari blocks one opened once anything's been waited for, and sent there once
// Nova says where - or, if the browser refused it, the address is a link to tap.
async function startSignIn(service) {
  const tab = window.open("", "_blank");
  // So the service's page can't reach back and send this one somewhere else.
  if (tab) tab.opener = null;
  let result;
  try {
    result = await send(`/api/${service}/start`, {});
  } catch (error) {
    result = { success: false, message: "Couldn't reach Nova." };
  }
  if (!result.success || !String(result.url).startsWith("https://")) {
    if (tab) tab.close();
    toast(result.message || "That didn't work.", false);
    return;
  }
  // The tab could have been closed while Nova was asked.
  const opened = Boolean(tab && !tab.closed);
  document.getElementById(`${service}-link`).href = result.url;
  document.getElementById(`${service}-link-note`).hidden = opened;
  if (opened) tab.location = result.url;
  document.getElementById(`${service}-finish`).hidden = false;
}

// Finishes a sign-in with the address pasted, then shows the part of the page it's in.
async function finishSignIn(service, reload) {
  const address = document.getElementById(`${service}-address`);
  if (!address.value.trim()) return;
  await change(`/api/${service}/finish`, { address: address.value }, reload);
  // Used up whatever the answer, so another try starts afresh.
  address.value = "";
  document.getElementById(`${service}-finish`).hidden = true;
  document.getElementById(`${service}-link-note`).hidden = true;
}

// Approvals
//
// How big actions are approved - see voice_assistant/approvals.py. His passkeys (each one his
// phone, say, which approves with its fingerprint, face or PIN), the satellites which can
// approve (the PC, with Windows Hello), the approval settings, drawn with the others, and the
// recent approvals. On a limited page Nova refuses all of it, so it isn't asked for and only that is said.

async function loadApprovals() {
  document.getElementById("approvals-body").hidden = limited();
  document.getElementById("approvals-npm").hidden = !limited();
  if (limited()) {
    approvals = null;
    awaited("approvals", true);
    noted("approvals", true);
    return;
  }
  awaited("approvals");
  try {
    const response = answered(await fetchWithin("/api/approvals"));
    if (!response.ok) {
      awaited("approvals", false);
      noted("approvals", false);
      return;
    }
    approvals = await response.json();
  } catch (error) {
    awaited("approvals", false);
    noted("approvals", false);
    return;
  }
  awaited("approvals", true);
  showApprovals();
  noted("approvals", true);
}

// Where his OK would be asked for now, as Nova says it - "Check your phone or the PC." - or
// null when there's no way to give one, when nothing is asked. `without` is a passkey being
// removed, which can't approve its own removal. The phone only with its topic set, as Nova
// asks it then and only then.
function checkWords(without) {
  if (!approvals) return null;
  const phone = approvals.phone_topic !== false && approvals.passkeys.some((passkey) => passkey.id !== without);
  const ways = phone ? ["your phone"] : [];
  ways.push(...approvals.satellites.filter((one) => one.can_approve && one.connected).map(spokenOf));
  return ways.length ? `Check ${ways.join(" or ")}.` : null;
}

// Runs a change which may wait for his OK, with the control it came from saying where to give
// it until Nova answers. With no words, it's run as it is.
// `restore` puts the control's words back as they should be then - by default, as they were.
async function whileAsking(label, words, work, restore = null) {
  if (!words) return work();
  const before = label.textContent;
  label.textContent = words;
  try {
    return await work();
  } finally {
    if (restore) restore();
    else label.textContent = before;
  }
}

// How long a change which may wait for his OK is given to be answered, in milliseconds: as long
// as Nova waits for an answer (its "Minutes to wait for an answer", or the most it can be while
// the page doesn't know it), and a little more - else the page would give up first, and say it
// may not have worked of a change which goes through once he approves.
const LONGEST_WAIT_MINUTES = 10;
function approvalWithin() {
  const found = stateSaid && Array.isArray(stateSaid.settings)
    ? stateSaid.settings.find((one) => one.key === "approvals.wait_minutes") : null;
  const minutes = found && Number.isFinite(found.value) && found.value > 0 ? found.value : LONGEST_WAIT_MINUTES;
  return (minutes * 60 + 15) * 1000;
}

// When an approval was asked for, as "Today 14:05" or "3 Nov 14:05", from epoch seconds.
function approvalTime(seconds) {
  const date = new Date(seconds * 1000);
  return `${dayOf(date)} ${clockTime(date)}`;
}

// When a passkey was added, as "Added today", "Added on Tuesday" or "Added on 3 Nov", from epoch seconds.
function addedOn(seconds) {
  const day = dayOf(new Date(seconds * 1000));
  return day === "Today" || day === "Yesterday" ? `Added ${day.toLowerCase()}` : `Added on ${day}`;
}

// What a passkey needs besides itself: the phone's topic, the one place its notification goes.
// Its row's label is quoted, as the page quotes one elsewhere, so it isn't read as a slip.
const NO_PHONE_TOPIC = "set “Topic for sending things to your phone” under Notifications";

// Draws the section from what /api/approvals said. Each list is drawn again only as it changes,
// and not while one of its controls is held down.
function showApprovals() {
  const passkeys = document.getElementById("passkeys");
  // A passkey answers only from the phone's notification, so without its topic it approves
  // nothing - said under the passkeys, or with the first step before one is added.
  const topic = approvals.phone_topic !== false;
  drawIfChanged("passkeys", [approvals.passkeys, topic], () => {
    if (passkeys.querySelector(":active")) return false;
    const empty = topic ? "No passkey yet. Add one on your phone, and it can approve big actions."
      : `No passkey yet. ${capitalised(NO_PHONE_TOPIC)}, then add one on your phone, and it can approve big actions.`;
    const rows = approvals.passkeys.length ? approvals.passkeys.map(passkeyRow) : [emptyRow(empty, "warning")];
    if (approvals.passkeys.length && !topic) rows.push(emptyRow(`Your phone can't be asked yet: ${NO_PHONE_TOPIC}.`, "warning"));
    passkeys.replaceChildren(...rows);
  });
  document.getElementById("add-passkey").hidden = approvals.passkeys.length >= MOST_PASSKEYS;

  const approvers = document.getElementById("approvers");
  document.getElementById("approvers-title").hidden = approvers.hidden = !approvals.satellites.length;
  drawIfChanged("approvers", approvals.satellites, () => {
    if (approvers.querySelector(":active")) return false;
    approvers.replaceChildren(...approvals.satellites.map(approverRow));
  });

  drawIfChanged("recent-approvals", [approvals.recent, approvals.satellites, approvals.passkeys], () => {
    document.getElementById("recent-approvals").replaceChildren(...(approvals.recent.length
      ? approvals.recent.map(recentRow) : [emptyRow("Nothing's been asked for yet.")]));
  });
}

// Shows the section again from Nova, whatever the data says - as a switch which failed to save
// is still showing what wasn't saved.
function reloadApprovals() {
  for (const part of ["passkeys", "approvers", "recent-approvals"]) delete drawn[part];
  return loadApprovals();
}

// A passkey: its name, when it was added, and Remove.
function passkeyRow(passkey) {
  const row = element("li");
  const what = element("span", undefined, "what");
  what.append(element("span", passkey.name, "name"));
  if (Number.isFinite(passkey.added)) what.append(element("span", addedOn(passkey.added), "detail"));
  const actions = element("span", undefined, "actions");
  const remove = element("button", "Remove", "button quiet danger");
  remove.type = "button";
  remove.setAttribute("aria-label", `Remove the ${passkey.name} passkey`);
  remove.addEventListener("click", () => removePasskey(passkey, remove));
  actions.append(remove);
  row.append(icon("i-key"), what, actions);
  return row;
}

// A satellite which said it can approve, and whether it's asked to. Letting it needs his OK
// once there's a way to give one; stopping it is free.
function approverRow(satellite) {
  const row = element("li");
  const what = element("span", undefined, "what");
  // As it's said - "The PC" - which is how the Satellites section heads it too.
  what.append(element("span", nameOf(satellite), "name"));
  what.append(element("span", satellite.connected ? "Connected" : NOT_CONNECTED, "detail"));
  const actions = element("span", undefined, "actions");
  const choice = element("label", undefined, "choice");
  const words = element("span", "Can approve");
  const box = element("input");
  Object.assign(box, { type: "checkbox", checked: Boolean(satellite.can_approve) });
  box.setAttribute("role", "switch");
  box.setAttribute("aria-label", `${nameOf(satellite)} can approve`);
  // Off while its change is out, so it can't be flipped back and forth under a request still waiting.
  box.addEventListener("change", async () => {
    box.disabled = true;
    try {
      await whileAsking(words, box.checked ? checkWords() : null,
        () => change("/api/approvals/can-approve", { name: satellite.name, on: box.checked }, reloadApprovals,
                     approvalWithin()));
    } finally {
      box.disabled = false;
    }
  });
  choice.append(words, box);
  actions.append(choice);
  row.append(dot(satellite.connected ? "good" : "off"), what, actions);
  return row;
}

// How an approval ended, as the recent list says it, with its dot.
const OUTCOMES = {
  approved: ["Approved", "good"],
  refused: ["Refused", "bad"],
  timeout: ["No answer", "off"],
  no_way: ["No way to approve", "off"],
  stopped: ["Nova restarted", "off"],
  // The phone was the only way asked and its notification never went, so it wasn't done.
  unreached: ["Couldn't reach your phone", "off"],
};

// Who answered, as the recent list says it: a passkey by its name, a satellite as it's said,
// the phone's page, which refuses with no passkey, or the approval just before it.
function answeredBy(by) {
  if (!by) return "";
  if (by === "phone") return "Your phone";
  if (by === "trust") return "Covered by an approval just before";
  const satellite = approvals.satellites.find((one) => one.name === by);
  return satellite ? nameOf(satellite) : by;
}

// One approval: what it was for, when, who answered and how it ended.
function recentRow(approval) {
  const row = element("li");
  const [outcome, mood] = OUTCOMES[approval.outcome] || [capitalised(String(approval.outcome || "")), "off"];
  const what = element("span", undefined, "what");
  what.append(element("span", approval.description || "", "name"));
  const parts = [Number.isFinite(approval.at) ? approvalTime(approval.at) : "", answeredBy(approval.by)].filter(Boolean);
  if (parts.length) what.append(element("span", parts.join(" · "), "detail"));
  row.append(dot(mood), what, element("span", outcome, "badge"));
  return row;
}

// Adds a passkey: Nova gives a challenge (once his OK is given, if he has a passkey already), the
// phone makes the passkey with his fingerprint, face or PIN, and Nova checks it and keeps it.
async function addPasskey(event) {
  event.preventDefault();
  // The window of Nova's own app can't make a passkey, and the phone's browser can.
  if (window.novaPhone) {
    tellApp({ type: "browser", path: "/#approvals" });
    return;
  }
  const field = document.getElementById("passkey-name");
  const button = document.getElementById("add-passkey-go");
  const name = field.value.trim();
  if (!name || passkeyComing) {
    field.focus();
    return;
  }
  // A browser offers no passkeys at all at a plain http address, so that is said before anything else.
  if (location.protocol === "http:") {
    toast(NOT_HTTPS, false);
    return;
  }
  if (!window.PublicKeyCredential || !navigator.credentials) {
    toast("This browser can't make a passkey here. Open the page at its Tailscale address on your phone.", false);
    return;
  }
  passkeyComing = true;
  button.disabled = true;
  try {
    const words = approvals && approvals.passkeys.length ? checkWords() : null;
    const begun = await whileAsking(button, words, () => send("/api/passkeys/begin", {}, approvalWithin()));
    if (!begun.success) {
      toast(begun.message || "That didn't work.", false);
      return;
    }
    let made;
    try {
      made = await navigator.credentials.create({ publicKey: {
        challenge: NovaBase64url.b64urlToBytes(begun.challenge),
        rp: { id: begun.rp_id, name: "Nova" },
        user: { id: NovaBase64url.b64urlToBytes(begun.user_id), name: "nova", displayName: "Nova" },
        pubKeyCredParams: [{ type: "public-key", alg: -7 }, { type: "public-key", alg: -257 }],
        authenticatorSelection: { residentKey: "discouraged", userVerification: "required" },
        attestation: "none",
        excludeCredentials: begun.exclude.map((id) => ({ type: "public-key", id: NovaBase64url.b64urlToBytes(id) })),
        timeout: PASSKEY_WAIT,
      } });
    } catch (error) {
      toast(error.name === "InvalidStateError" ? "That passkey is added already." : "No passkey was added.", false);
      return;
    }
    const response = made.response;
    const key = response.getPublicKey ? response.getPublicKey() : null;
    if (!key) {
      toast("This browser can't give Nova the passkey's key, so it wasn't added.", false);
      return;
    }
    const result = await change("/api/passkeys/finish", {
      name,
      credential_id: NovaBase64url.bytesToB64url(made.rawId),
      client_data: NovaBase64url.bytesToB64url(response.clientDataJSON),
      authenticator_data: NovaBase64url.bytesToB64url(response.getAuthenticatorData()),
      public_key: NovaBase64url.bytesToB64url(key),
      algorithm: response.getPublicKeyAlgorithm(),
    }, reloadApprovals);
    if (result.success) field.value = "";
  } catch (error) {
    toast("Couldn't reach Nova.", false);
  } finally {
    passkeyComing = false;
    button.disabled = false;
  }
}

// Removes a passkey - asked first, as the phone it's on can't approve with it again. While
// another way to approve is left, that way has to approve it.
async function removePasskey(passkey, button) {
  if (!confirm(removalQuestion(`the ${passkey.name} passkey`, "It can't approve anything once it's gone."))) return;
  button.disabled = true;
  try {
    await whileAsking(button, checkWords(passkey.id),
      () => change("/api/passkeys/remove", { id: passkey.id }, reloadApprovals, approvalWithin()));
  } finally {
    button.disabled = false;
  }
}

// Calendars and lists

async function loadCalendars() {
  awaited("calendars");
  try {
    const response = answered(await fetchWithin("/api/calendars"));
    if (!response.ok) {
      awaited("calendars", false);
      noted("calendars", false);
      return;
    }
    calendars = await response.json();
  } catch (error) {
    awaited("calendars", false);
    noted("calendars", false);
    return;
  }
  awaited("calendars", true);
  showCalendars();
  noted("calendars", true);
}

// Until Google's keys are set, the section says so, and offers no sign-in. Once signed
// in, it has each calendar and where new events go - or why it hasn't: Google out of
// reach, or no longer taking the sign-in, when the sign-in's button is offered again.
function showCalendars() {
  const missing = document.getElementById("calendars-missing");
  missing.hidden = calendars.available;
  missing.textContent = calendars.available ? "" : calendars.message;
  showSignIn("google", "Google", calendars.available ? calendars : null);

  const list = document.getElementById("calendars");
  const newEvents = document.getElementById("new-events");
  const signedIn = Boolean(calendars.available && calendars.signed_in);
  list.hidden = !calendars.available || (!signedIn && !calendars.message);
  newEvents.hidden = !signedIn || Boolean(calendars.message);
  if (list.hidden) return;
  if (calendars.message) {
    drawIfChanged("calendars", calendars.message, () => list.replaceChildren(emptyRow(calendars.message)));
    return;
  }
  drawIfChanged("calendars", calendars.calendars, () => {
    list.replaceChildren(...(calendars.calendars.length ? calendars.calendars.map(calendarRow) : [emptyRow("Google has no calendars for you.")]));
  });
  const writable = calendars.calendars.filter((each) => each.writable);
  newEvents.hidden = !writable.length;
  drawIfChanged("new-events", [writable, calendars.new_events], () => {
    const select = document.getElementById("new-events-calendar");
    select.replaceChildren(...writable.map((each) => {
      const option = element("option", each.name || "Your calendar");
      option.value = each.id;
      return option;
    }));
    // With no primary in Google's list, new events still go to Google's own primary.
    if (!calendars.new_events) {
      const primary = element("option", "Your main calendar");
      primary.value = "";
      primary.disabled = true;
      select.prepend(primary);
    }
    select.value = calendars.new_events || "";
  });
}

// Sends a change to a calendar's choices. As for the batteries, the rows are drawn again
// whatever the data says, as a switch which failed to save is still showing what wasn't saved.
function changeCalendar(path, body) {
  return change(path, body, () => {
    delete drawn.calendars;
    delete drawn["new-events"];
    return loadCalendars();
  });
}

// A calendar: its name, by Google's own, and a switch each for what's on and for being
// an activity. The ids are by its place in the list, as a calendar's own id can be an
// email address.
function calendarRow(calendar, index) {
  const row = element("li");
  const top = element("div", undefined, "top");
  const what = element("span", undefined, "what");
  what.append(element("span", calendar.name || "No name", "name"));
  if (calendar.primary) what.append(element("span", "Your own", "sub"));
  else if (!calendar.writable) what.append(element("span", "Nova can read it, but not add to it", "sub"));
  if (calendar.activity === null) what.append(element("span", "Can't be an activity - it has no name, or one listed before it has the same name", "sub"));
  top.append(icon("i-calendar"), what);
  row.append(top);

  const choose = (label, key, checked) => {
    const id = `calendar-${key}-${index}`;
    const field = element("div", undefined, "choice");
    const name = element("label", label);
    name.htmlFor = id;
    const box = element("input");
    // Null for an activity it can't be, which is off, and can't be switched on.
    Object.assign(box, { type: "checkbox", id, checked: checked === true, disabled: checked === null });
    box.setAttribute("role", "switch");
    box.addEventListener("change", () => changeCalendar("/api/calendars", { id: calendar.id, [key]: box.checked }));
    field.append(name, box);
    return field;
  };
  row.append(choose("In what's on", "whats_on", calendar.whats_on));
  row.append(choose("An activity", "activity", calendar.activity));
  return row;
}

// Asks the page's other choices of Home Assistant: the main list, the weather and the PCs.
// The PCs a satellite can be chosen from, which Home Assistant says with the other choices
// - only when it has more than one - so none until they've come.
function satellitePcs() {
  return (homeChoices && homeChoices.satellite_pcs) || [];
}

async function loadHomeChoices() {
  awaited("homeChoices");
  try {
    const response = answered(await fetchWithin("/api/home-choices"));
    if (!response.ok) {
      awaited("homeChoices", false);
      return;
    }
    homeChoices = await response.json();
  } catch (error) {
    awaited("homeChoices", false);
    return;
  }
  awaited("homeChoices", true);
  showHomeChoices();
  // The satellites' rows have the PC choice, once it's known.
  if (stateSaid) showSatellites(stateSaid);
}

// The lists and how each device is sent to, as rows; the weather and the PCs as choices,
// only when Nova's told there is one. Without Home Assistant, only why not.
function showHomeChoices() {
  const missing = document.getElementById("home-choices-missing");
  missing.hidden = homeChoices.available;
  missing.textContent = homeChoices.available ? "" : homeChoices.message;
  const lists = document.getElementById("lists");
  const sending = document.getElementById("sending");
  document.getElementById("lists-title").hidden = lists.hidden = !homeChoices.available;
  document.getElementById("sending-title").hidden = sending.hidden = !homeChoices.available || !homeChoices.sending.length;
  document.getElementById("weather-choice").hidden = !homeChoices.available || !homeChoices.weather;
  document.getElementById("pcs-choice").hidden = !homeChoices.available || !homeChoices.pcs;
  if (!homeChoices.available) return;

  drawIfChanged("lists", homeChoices.lists, () => {
    lists.replaceChildren(...(homeChoices.lists.length ? homeChoices.lists.map(listRow) : [emptyRow("Home Assistant has no to-do lists.")]));
  });
  drawIfChanged("sending", homeChoices.sending, () => {
    sending.replaceChildren(...homeChoices.sending.map(sendingRow));
  });
  drawIfChanged("weather", homeChoices.weather, () => {
    if (!homeChoices.weather) return;
    const select = document.getElementById("weather-entity");
    select.replaceChildren(...homeChoices.weather.map((each) => {
      const option = element("option", each.name);
      option.value = each.id;
      return option;
    }));
    const chosen = homeChoices.weather.find((each) => each.chosen);
    select.value = chosen ? chosen.id : "";
  });
  drawIfChanged("pcs", homeChoices.pcs, () => {
    if (!homeChoices.pcs) return;
    document.getElementById("pcs-choice").replaceChildren(...homeChoices.pcs.pcs.map(pcWakeChoice));
  });
}

// Sends a choice. As for the calendars, what's shown is drawn again whatever the data says,
// as a choice which failed to save is still showing what wasn't saved.
function changeHomeChoice(path, body) {
  return change(path, body, () => {
    for (const part of ["lists", "weather", "pcs"]) delete drawn[part];
    return loadHomeChoices();
  });
}

// A to-do list: its name, how many things are still to do on it, its other names, and
// either a mark that it's the main one or a way to make it so.
function listRow(found) {
  const row = element("li");
  const top = element("div", undefined, "top");
  const what = element("span", undefined, "what");
  what.append(element("span", found.name, "name"));
  const parts = [];
  if (found.count !== null) parts.push(`${found.count} ${found.count === 1 ? "thing" : "things"} to do`);
  if (found.aliases.length) parts.push(`Also: ${found.aliases.join(", ")}`);
  if (parts.length) what.append(element("span", parts.join(" - "), "sub"));
  top.append(icon("i-routine"), what);
  row.append(top);
  if (found.main) {
    what.append(element("span", "Main list", "sub"));
  } else {
    const make = element("button", "Make main", "button quiet");
    make.type = "button";
    // Said by a screen reader, which otherwise hears only "Make main" for every list.
    make.setAttribute("aria-label", `Make ${found.name} the main list`);
    make.addEventListener("click", () => changeHomeChoice("/api/lists/main", { id: found.id }));
    row.append(make);
  }
  return row;
}

// A device Nova can send to, and how: nothing to choose.
function sendingRow(device) {
  const row = element("li");
  const top = element("div", undefined, "top");
  const what = element("span", undefined, "what");
  what.append(element("span", device.name, "name"), element("span", device.how, "sub"));
  top.append(icon("i-bell"), what);
  row.append(top);
  return row;
}

// Which Wake-on-LAN button wakes one PC, from all Home Assistant has.
function pcWakeChoice(pc, index) {
  const field = element("div", undefined, "field");
  const id = `pc-wake-${index}`;
  const label = element("label", `Wake ${pc.name} with`);
  label.htmlFor = id;
  const wrap = element("span", undefined, "select");
  const select = element("select");
  select.id = id;
  if (!pc.wake) {
    const none = element("option", "Choose a button");
    none.value = "";
    none.disabled = true;
    select.append(none);
  }
  for (const button of homeChoices.pcs.buttons) {
    const option = element("option", button.name);
    option.value = button.id;
    select.append(option);
  }
  select.value = pc.wake || "";
  select.addEventListener("change", () => changeHomeChoice("/api/pcs/wake", { device: pc.device, button: select.value }));
  wrap.append(select, icon("i-chevron"));
  field.append(label, wrap);
  return field;
}

// Asks the music to do something, then shows what it's doing now - saying how it went
// only when the music itself doesn't, as it does for a pause or a skip.
async function playMusic(body, say) {
  let result;
  try {
    result = await send("/api/music", body);
  } catch (error) {
    result = { success: false, message: "Couldn't reach Nova." };
  }
  if (say || !result.success) toast(result.message || (result.success ? "Done." : "That didn't work."), result.success);
  await loadMusic();
  // Spotify takes a moment to catch up with itself.
  setTimeout(loadMusic, 1200);
  return result;
}

// Home Assistant

async function loadHome() {
  awaited("home");
  try {
    const response = answered(await fetchWithin(forChosen("/api/home")));
    if (!response.ok) {
      awaited("home", false);
      noted("home", false);
      return;
    }
    home = await response.json();
  } catch (error) {
    awaited("home", false);
    noted("home", false);
    return;
  }
  awaited("home", true);
  showHome();
  noted("home", true);
}

function showHome() {
  const routines = document.getElementById("home-routines");
  // Without Home Assistant, the lights say how to connect it, and there are no scripts or scenes.
  if (!home.available || !home.success) {
    // The brain's own reason - no satellite yet, or it's away - else how to connect Home Assistant.
    const why = home.message || NO_HOME;
    drawIfChanged("lights", why, () => {
      for (const id of Object.keys(lights)) delete lights[id];
      document.getElementById("lights").replaceChildren(emptyRow(why));
    });
    routines.hidden = true;
    return;
  }
  drawIfChanged("lights", home.lights.map((light) => [light.id, light.area]), () => {
    for (const id of Object.keys(lights)) delete lights[id];
    // The lights come in order of room, Nova's own first, so each room's heading goes
    // in where its first light does.
    const rows = [];
    let area;
    for (const light of home.lights) {
      if (light.area !== area || !rows.length) {
        area = light.area;
        rows.push(element("li", area || "No room", "area"));
      }
      rows.push((lights[light.id] = lightRow(light)).row);
    }
    document.getElementById("lights").replaceChildren(...(rows.length ? rows : [emptyRow("Home Assistant has no lights.")]));
  });
  for (const light of home.lights) lights[light.id].show(light);
  routines.hidden = false;
  drawIfChanged("routines", home.routines, showRoutines);
}

// The batteries

async function loadBatteries() {
  awaited("batteries");
  try {
    const response = answered(await fetchWithin("/api/batteries"));
    if (!response.ok) {
      awaited("batteries", false);
      noted("batteries", false);
      return;
    }
    batteries = await response.json();
  } catch (error) {
    awaited("batteries", false);
    noted("batteries", false);
    return;
  }
  awaited("batteries", true);
  showBatteries(batteries);
  noted("batteries", true);
}

// Sends a change to a battery's warnings. The rows are drawn again whatever the data
// says, as a switch which failed to save is still showing what wasn't saved.
function changeBattery(path, body) {
  return change(path, body, () => {
    delete drawn.batteries;
    return loadBatteries();
  });
}

function showBatteries(state) {
  const list = document.getElementById("batteries");
  const also = document.getElementById("also-send");
  if (!state.available) {
    also.hidden = true;
    drawIfChanged("batteries", state.message, () => list.replaceChildren(emptyRow(state.message)));
    return;
  }
  also.hidden = false;
  // Set at every load. A switch someone has just tapped is already as they want it, and a
  // load that lands during its own save sets it back for the round trip, then corrects it.
  document.getElementById("also-send-box").checked = state.also_send_when_said;
  drawIfChanged("batteries", state.devices, () => {
    // Not while a number is being typed, which a redraw would wipe - tried again next
    // time. A tapped switch or button keeps the focus in Chromium, so only a box counts.
    const typing = document.activeElement;
    if (typing && typing.type === "number" && list.contains(typing)) return false;
    // Nor while a switch or button is held down: the row drawn again under the pointer
    // loses the click, if it's slow enough to land just after a mark box was edited.
    if (list.querySelector(":active")) return false;
    list.replaceChildren(...(state.devices.length ? state.devices.map(batteryRow) : [emptyRow("Home Assistant has no batteries.")]));
  });
}

// A battery: how it is, a switch for its warnings and one for sending them to the phone,
// a box for each mark, and a way back to the defaults once anything's been changed.
function batteryRow(device) {
  const row = element("li");
  const top = element("div", undefined, "top");
  const what = element("span", undefined, "what");
  what.append(element("span", device.name, "name"));
  const charging = device.charging === null ? "" : device.charging ? ", charging" : ", not charging";
  const decides = device.person ? `, said aloud while ${device.person}'s home` : "";
  what.append(element("span", `${device.level}%${charging}${device.stale ? `, as of ${device.stale} ago` : ""}${decides}`, "sub"));
  top.append(icon("i-battery"), what);
  row.append(top);

  const choose = (label, id, checked, key) => {
    const field = element("div", undefined, "choice");
    const name = element("label", label);
    name.htmlFor = id;
    const box = element("input");
    Object.assign(box, { type: "checkbox", id, checked });
    box.setAttribute("role", "switch");
    box.addEventListener("change", () => changeBattery("/api/batteries", { id: device.id, [key]: box.checked }));
    field.append(name, box);
    return field;
  };
  row.append(choose("Warn me", `battery-on-${device.id}`, device.enabled, "enabled"));
  row.append(choose("Send to my phone", `battery-phone-${device.id}`, device.send_to_phone, "send_to_phone"));

  const marks = element("div", undefined, "marks");
  marks.append(element("span", device.marks.length === 1 ? "Warn at" : "Warn at both"));
  // Every step of the arrow keys or the spinner is a change, and held down they come
  // twenty or thirty a second. Sent one at a time, so they're saved in order and the
  // latest wins - side by side, an earlier could be written last, and the box would
  // jump back to it on leaving.
  const saveMarks = steadily(MARK_EVERY, (marked) => changeBattery("/api/batteries", { id: device.id, marks: marked }));
  const boxes = device.marks.map((mark, i) => {
    const box = element("input");
    Object.assign(box, { type: "number", min: 1, max: 99, step: 1, value: mark });
    box.inputMode = "numeric";
    box.setAttribute("aria-label", `${device.name} warning mark ${i + 1}, in percent`);
    // Blurring on change would end the stepping after one step. Enter ends the typing
    // instead, as leaving the box does.
    box.addEventListener("change", () => saveMarks.send(boxes.map((each) => Number(each.value))));
    box.addEventListener("keydown", (event) => {
      if (event.key === "Enter") box.blur();
    });
    // Done, so the rows held back while it had the focus may be drawn again - unless a
    // step is still to be saved, whose own save draws them with it.
    box.addEventListener("blur", () => {
      if (!drawn.batteries && !saveMarks.busy) loadBatteries();
    });
    marks.append(box, element("span", "%"));
    return box;
  });
  row.append(marks);

  if (device.changed) {
    const back = element("button", "Back to the defaults", "button quiet");
    back.type = "button";
    back.addEventListener("click", () => changeBattery("/api/batteries", { id: device.id, reset: true }));
    row.append(back);
  }
  return row;
}

// Clean songs

async function loadClean() {
  awaited("clean");
  try {
    const response = answered(await fetchWithin("/api/clean"));
    if (!response.ok) {
      awaited("clean", false);
      return;
    }
    cleanSongs = await response.json();
  } catch (error) {
    awaited("clean", false);
    return;
  }
  awaited("clean", true);
  showClean(cleanSongs);
}

// How long until the library check is looked at again: sooner while one is running.
function cleanEvery() {
  return cleanSongs && cleanSongs.running ? CLEAN_RUNNING_EVERY : CLEAN_EVERY;
}

// Check the library and Stop. Stop drops a paused check, which can't be had back, so that's
// asked first.
function setUpClean() {
  document.getElementById("clean-start").addEventListener("click", () => change("/api/clean/check", {}, loadClean));
  document.getElementById("clean-stop").addEventListener("click", () => {
    if (cleanSongs && cleanSongs.paused && !cleanSongs.running
        && !confirm("Drop the paused library check? The next one starts again from the beginning.")) return undefined;
    return change("/api/clean/stop", {}, loadClean);
  });
}

function showClean(state) {
  document.getElementById("clean-title").hidden = false;
  document.getElementById("clean").hidden = false;
  // Switched off, Nova says so and where the switch is, and no check is offered: it would only be
  // refused. A check already running ends after its song, so it is shown until then.
  const off = Boolean(state.switched_off) && !state.running;
  document.getElementById("clean-progress").textContent = off ? state.switched_off : cleanProgress(state);
  // A paused check is carried on from where it stopped, rather than started again.
  const start = document.getElementById("clean-start");
  start.textContent = state.paused ? "Carry on" : "Check the library";
  start.disabled = state.running;
  start.hidden = off;
  // A paused check is kept while switched off, to carry on once switched on again.
  document.getElementById("clean-stop").hidden = off || !(state.running || state.paused);
  // Why a check ended early, as a paused one already says why in its progress.
  const error = document.getElementById("clean-error");
  error.hidden = !state.error || state.running || state.paused;
  error.textContent = error.hidden ? "" : state.error;
  const held = document.getElementById("clean-held");
  held.hidden = !state.held;
  held.textContent = state.held ? `Holding folder: ${counted(state.held, "file", "files")} waiting for you to empty` : "";
  drawIfChanged("clean", CLEAN_LISTS.map(([kind]) => state[kind]), () => {
    const shown = [];
    for (const [kind, heading] of CLEAN_LISTS) {
      if (!state[kind].length) continue;
      const list = element("ul", undefined, "list batteries");
      list.append(...state[kind].map((song) => cleanRow(song, kind)));
      // h4, as the lists sit under the block's own h3, "Clean songs".
      shown.push(element("h4", heading, "subheading"), list);
    }
    document.getElementById("clean-lists").replaceChildren(...shown);
  });
}

// "Checking 112 of 398: Gunna - endless" - the song being heard is the one after those
// done - or "Last check: today at 03:10".
function cleanProgress(state) {
  if (state.running && state.phase === "listing") return "Listing the library";
  if (state.running) {
    const at = `Checking ${Math.min(state.done + 1, state.total)} of ${state.total}`;
    return state.current ? `${at}: ${state.current}` : at;
  }
  if (state.paused) return state.error ? `Paused: ${state.error}` : "Paused";
  if (!state.last_finished) return "Last check: never";
  const finished = new Date(state.last_finished * 1000);
  const day = dayOf(finished);
  return `Last check: ${day === "Today" || day === "Yesterday" ? day.toLowerCase() : day} at ${clockTime(finished)}`;
}

// A song on one of the lists, by name, with why it's there if the list says. A Left out song
// has Put back beside it: its original goes back in the library on his word that it's
// explicit, so it's asked first, and the answer - or why nothing moved - is said in a toast.
function cleanRow(song, kind) {
  const row = element("li");
  const what = element("span", undefined, "what");
  what.append(element("span", song.name, "name"));
  if (song.reason) what.append(element("span", song.reason, "sub"));
  row.append(what);
  if (kind === "only_clean" && song.song_id) {
    const back = element("button", "Put back", "button quiet");
    back.type = "button";
    back.addEventListener("click", () => {
      if (!confirm(`Put back "${song.name}"? Its original goes back in the music folder as it was, and no check will take it out again unless the file changes.`)) return undefined;
      return change("/api/clean/put-back", { song_id: song.song_id }, loadClean);
    });
    row.append(back);
  }
  return row;
}

// The helper

// How the helper stands, in the words the Helper section and its row both use.
const HELPER_WORDS = { working: "Working", unreachable: "Can't reach it", notSetUp: "Not set up" };

// Asks how the helper is - set up, and answering - and what it has spent today, by the helper's own figure. A separate ask from the
// state's, which never waits on the helper: its answer can take a few seconds when the helper is down.
async function loadHelper() {
  try {
    const response = answered(await fetchWithin("/api/jobs?spent=1"));
    if (!response.ok) {
      noted("helper", false);
      return;
    }
    helper = await response.json();
  } catch (error) {
    noted("helper", false);
    return;
  }
  showHelper(helper);
  noted("helper", true);
}

// Which of the three words the helper's answer is.
function helperStands(said) {
  if (!said || said.set_up === false) return "notSetUp";
  return said.reachable === false ? "unreachable" : "working";
}

// How many of the helper's jobs wait for a word from him: a question, or a card.
function helperNeeds(said) {
  if (helperStands(said) !== "working" || !Array.isArray(said.jobs)) return 0;
  return said.jobs.filter((job) => job && job.status === "waiting" && job.needs && ["question", "card"].includes(job.needs.kind)).length;
}

// What the Helper section says over its settings: how it stands and, when it answers, how many jobs need him and
// what it has spent today.
function showHelper(said) {
  const stands = helperStands(said);
  const needs = helperNeeds(said);
  const spent = stands === "working" && Number.isFinite(said.spent_today) ? ` · spent ${NovaPounds.money(said.spent_today)} today` : "";
  drawIfChanged("helper", [stands, spent, needs], () => {
    const line = document.getElementById("helper-status");
    line.textContent = `${HELPER_WORDS[stands]}${needs ? ` · ${NovaList.jobsNeedYou(needs)}` : ""}${spent}`;
    line.classList.toggle("warn", stands === "unreachable");
  });
}

// Football

async function loadFootball() {
  awaited("football");
  try {
    const response = answered(await fetchWithin("/api/football"));
    if (!response.ok) {
      awaited("football", false);
      noted("football", false);
      return;
    }
    football = await response.json();
  } catch (error) {
    awaited("football", false);
    noted("football", false);
    return;
  }
  awaited("football", true);
  showFootball(football);
  noted("football", true);
}

// Sends a change to the followed teams - a switch, a team followed or one removed. The
// rows are drawn again whatever the data says, as a switch which failed to save is still
// showing what wasn't saved. A team followed or removed is drawn again once Home
// Assistant's sensor has caught up too, or a removed team would stay shown until the
// next look - not a switch, which is Nova's own and never touches Home Assistant's box.
// One removed is answered with an Undo, as a timer is, which draws the teams the same way.
function changeFootball(path, body) {
  return change(path, body, () => {
    delete drawn.football;
    if (path !== "/api/football") setTimeout(loadFootball, FOOTBALL_SETTLES);
    return loadFootball();
  });
}

function showFootball(state) {
  const list = document.getElementById("football");
  const follow = document.getElementById("follow-team");
  if (!state.available) {
    follow.hidden = true;
    drawIfChanged("football", state.message, () => list.replaceChildren(emptyRow(state.message)));
    return;
  }
  follow.hidden = false;
  drawIfChanged("football", [state.teams, state.unknown, state.trimmed], () => {
    // Not while a switch or button is held down: the row drawn again under the pointer
    // loses the click, if it's slow enough to land just after the list was read.
    if (list.querySelector(":active")) return false;
    const rows = state.teams.map(footballRow);
    if (!rows.length) rows.push(emptyRow("No teams are followed yet."));
    // Entries in Home Assistant's box which it found no team by, so a bad one can be cleared.
    rows.push(...state.unknown.map(unknownTeamRow));
    if (state.trimmed) rows.push(emptyRow("Home Assistant is showing only some of your teams."));
    list.replaceChildren(...rows);
  });
}

// A followed team: its name, a switch for each kind of announcement, and a way to stop
// following it - at once, with an Undo, which brings it back with its switches as they were.
function footballRow(team) {
  const row = element("li");
  const top = element("div", undefined, "top");
  const what = element("span", undefined, "what");
  what.append(element("span", team.name, "name"));
  // Under the name, as what Home Assistant shows of the team is an old copy.
  if (team.stale) what.append(element("span", "Can't be read right now", "sub"));
  top.append(icon("i-football"), what);
  row.append(top);

  const switches = element("div", undefined, "switches");
  for (const [kind, label] of FOOTBALL_SWITCHES) {
    const id = `football-${kind}-${team.id}`;
    const field = element("div", undefined, "choice");
    const name = element("label", label);
    name.htmlFor = id;
    const box = element("input");
    Object.assign(box, { type: "checkbox", id, checked: team.switches[kind] });
    box.setAttribute("role", "switch");
    box.addEventListener("change", () => changeFootball("/api/football", { id: team.id, kind, on: box.checked }));
    field.append(name, box);
    switches.append(field);
  }
  row.append(switches);

  const remove = element("button", "Remove", "button quiet danger");
  remove.type = "button";
  remove.setAttribute("aria-label", `Remove ${team.name}`);
  remove.addEventListener("click", () => changeFootball("/api/football/unfollow", { name: team.name }));
  row.append(remove);
  return row;
}

// An entry in Home Assistant's box which it found no team by - typed there, say, and
// spelt wrongly - with a way to clear it. The entry is whatever was typed, so as text.
function unknownTeamRow(entry) {
  const row = element("li");
  const top = element("div", undefined, "top");
  const remove = element("button", "Remove", "button quiet danger");
  remove.type = "button";
  remove.setAttribute("aria-label", `Remove ${entry}`);
  remove.addEventListener("click", () => changeFootball("/api/football/unfollow", { name: entry }));
  top.append(element("span", `Home Assistant couldn't find ${entry}`, "what"), remove);
  row.append(top);
  return row;
}

// How a colour looks at full brightness, for a light's icon and swatches.
function colourOf(hue, saturation) {
  return `hsl(${hue}, 100%, ${100 - saturation / 2}%)`;
}

// How a white looks, from amber at the warmest the light makes to cool white at the coolest.
function whiteOf(kelvin, light) {
  const span = light.max_kelvin - light.min_kelvin;
  const cool = span > 0 ? Math.min(1, Math.max(0, (kelvin - light.min_kelvin) / span)) : 0.5;
  return `rgb(${WARM_WHITE.map((part, i) => Math.round(part + (COOL_WHITE[i] - part) * cool)).join(", ")})`;
}

// A light: its switch, and while it's on, how bright it is - dragged as a volume is -
// and, if it can, its colour as swatches and a hue slider, or how warm its white is.
// The icon takes the colour it's set to.
function lightRow(light) {
  const id = `light-${light.id}`;
  const row = element("li");
  const name = element("label", light.name, "what");
  name.htmlFor = id;
  const toggle = element("input");
  Object.assign(toggle, { type: "checkbox", id });
  toggle.setAttribute("role", "switch");
  const unreachable = element("span", "Unavailable", "state");
  const level = element("div", undefined, "level");
  const slider = element("input");
  Object.assign(slider, { type: "range", min: 1, max: 100, step: 1 });
  slider.setAttribute("aria-label", `How bright ${light.name} is`);
  const output = element("output");
  level.append(slider, output);
  const tones = element("div", undefined, "tones");
  row.append(icon("i-bulb"), name, toggle, unreachable, level, tones);

  let switching = false;
  let current = light;
  const check = (result) => {
    if (!result.success) toast(result.message || "Couldn't change the light.", false);
  };
  const tell = (body) => send("/api/light", { id: light.id, ...body }).then(check)
    .catch(() => toast("Couldn't reach Nova.", false));

  // A slider whose newest value goes out steadily as it's dragged, as the brightness
  // does. moved draws what's being dragged to, and while it is, or a value is on its
  // way, what Home Assistant says is left alone.
  function dragged(control, body, moved) {
    const made = { sender: steadily(LIGHT_EVERY, (value) => tell(body(value))), held: false };
    control.addEventListener("input", () => {
      made.held = true;
      moved(Number(control.value));
      made.sender.send(Number(control.value));
    });
    control.addEventListener("change", () => {
      made.held = false;
      made.sender.send(Number(control.value));
      setTimeout(loadHome, 900);
    });
    return made;
  }
  const idle = (made) => !made || !(made.held || made.sender.busy);

  const brightness = dragged(slider, (percent) => ({ brightness: percent }), (percent) => drawLevel(slider, output, percent));

  let hue = null;
  let hueSlider = null;
  if (light.colour_modes.includes("hs")) {
    const swatches = element("div", undefined, "swatches");
    for (const swatch of SWATCHES) {
      const button = element("button", undefined, "swatch");
      button.type = "button";
      button.title = swatch.name;
      button.setAttribute("aria-label", `Make ${light.name} ${swatch.name.toLowerCase()}`);
      button.style.setProperty("background", colourOf(swatch.hue, swatch.saturation));
      button.addEventListener("click", () => {
        row.style.setProperty("--tint", colourOf(swatch.hue, swatch.saturation));
        tell({ hue: swatch.hue, saturation: swatch.saturation });
        setTimeout(loadHome, 900);
      });
      swatches.append(button);
    }
    hueSlider = element("input", undefined, "hue");
    Object.assign(hueSlider, { type: "range", min: 0, max: 360, step: 1 });
    hueSlider.setAttribute("aria-label", `The colour of ${light.name}`);
    // The slider keeps whatever saturation the light has, or is fully saturated if it's set to a white.
    const saturation = () => current.saturation ?? 100;
    hue = dragged(hueSlider, (degrees) => ({ hue: degrees, saturation: saturation() }),
      (degrees) => row.style.setProperty("--tint", colourOf(degrees, saturation())));
    tones.append(swatches, hueSlider);
  }

  let warmth = null;
  let warmthSlider = null;
  if (light.colour_modes.includes("color_temp") && light.min_kelvin && light.max_kelvin) {
    warmthSlider = element("input", undefined, "warmth");
    Object.assign(warmthSlider, { type: "range", min: light.min_kelvin, max: light.max_kelvin, step: 50 });
    warmthSlider.setAttribute("aria-label", `How warm the white of ${light.name} is`);
    warmth = dragged(warmthSlider, (kelvin) => ({ kelvin }),
      (kelvin) => row.style.setProperty("--tint", whiteOf(kelvin, light)));
    tones.append(warmthSlider);
  }

  toggle.addEventListener("change", async () => {
    switching = true;
    row.classList.toggle("on", toggle.checked);
    let result;
    try {
      result = await send("/api/light", { id: light.id, on: toggle.checked });
    } catch (error) {
      result = { success: false, message: "Couldn't reach Nova." };
    }
    switching = false;
    if (!result.success) {
      toast(result.message || "Couldn't switch the light.", false);
      toggle.checked = current.on;
      // The row's look with it, as the next look at Home Assistant is 0.7 seconds off, or fails with Nova gone.
      row.classList.toggle("on", current.on);
    }
    // Home Assistant takes a moment to say it's changed.
    setTimeout(loadHome, 700);
  });

  return {
    row,
    // Shows the light as Home Assistant has it - leaving alone whatever's being changed.
    show(now) {
      current = now;
      unreachable.hidden = now.reachable;
      toggle.hidden = !now.reachable;
      row.classList.toggle("unreachable", !now.reachable);
      if (!switching) {
        toggle.checked = now.on;
        row.classList.toggle("on", now.on);
      }
      level.hidden = !(now.on && now.dimmable && now.reachable);
      tones.hidden = !(now.on && now.reachable && tones.childElementCount > 0);
      if (now.brightness !== null && idle(brightness)) {
        brightness.sender.settled(now.brightness);
        drawLevel(slider, output, now.brightness);
      }
      if (!idle(hue) || !idle(warmth)) return;
      if (now.hue !== null) {
        row.style.setProperty("--tint", colourOf(now.hue, now.saturation));
        if (hueSlider) {
          hue.sender.settled(now.hue);
          hueSlider.value = now.hue;
        }
      } else if (now.kelvin !== null) {
        row.style.setProperty("--tint", whiteOf(now.kelvin, now));
        if (warmthSlider) {
          warmth.sender.settled(now.kelvin);
          warmthSlider.value = now.kelvin;
        }
      } else {
        row.style.removeProperty("--tint");
      }
    },
  };
}

// The user's own routines

const REPEATS = { daily: "Every day", weekdays: "Weekdays", weekends: "Weekends" };

// The routine being changed in the editor, or null for a new one.
let editing = null;

function showOwnRoutines(routines) {
  const rows = routines.map((routine) => {
    const row = element("li", undefined, "routine");
    const what = element("span", undefined, "what");
    what.append(element("span", routine.name, "routine-name"), element("span", startsWhen(routine), "detail"));
    const run = element("button", "Run", "button quiet");
    run.type = "button";
    run.setAttribute("aria-label", `Run ${routine.name}`);
    run.addEventListener("click", async () => {
      run.disabled = true;
      await change("/api/routines/run", { id: routine.id });
      run.disabled = false;
    });
    const edit = element("button", undefined, "icon-button");
    edit.type = "button";
    edit.title = `Change ${routine.name}`;
    edit.setAttribute("aria-label", edit.title);
    edit.append(icon("i-edit"));
    edit.addEventListener("click", () => openEditor(routine));
    row.append(icon("i-routine"), what, run, edit);
    return row;
  });
  document.getElementById("own-routines").replaceChildren(...(rows.length ? rows : [
    emptyRow("No routines yet. One does a few things at once - when you say its words, or at a time you choose.")]));
}

// How a routine starts, in words: "Say “good morning”, or weekdays at 07:00".
function startsWhen(routine) {
  const said = routine.phrases.map((phrase) => `“${phrase}”`).join(" or ");
  const timed = routine.at ? `${REPEATS[routine.repeat]} at ${routine.at}` : "";
  if (said && timed) return `Say ${said}, or ${timed.charAt(0).toLowerCase()}${timed.slice(1)}`;
  if (said) return `Say ${said}`;
  return timed || "Run from here";
}

function openEditor(routine) {
  editing = routine || null;
  document.getElementById("editor-title").textContent = routine ? `Change ${routine.name}` : "New routine";
  document.getElementById("routine-name").value = routine ? routine.name : "";
  document.getElementById("routine-phrases").value = routine ? routine.phrases.join(", ") : "";
  document.getElementById("routine-at").value = routine ? routine.at : "";
  document.getElementById("routine-repeat").value = routine ? routine.repeat : "daily";
  document.getElementById("routine-steps").value = routine ? routine.steps.join("\n") : "";
  showRunsOn(routine ? routine.satellite || "" : "");
  document.getElementById("delete-routine").hidden = !routine;
  document.getElementById("new-routine").hidden = true;
  document.getElementById("routine-editor").hidden = false;
  document.getElementById("routine-name").focus();
}

// The editor's "Runs on", from the satellites the brain lets in - the default first, as
// "", which is what a routine keeps while it has no satellite of its own. Saving sends
// the choice, so a routine saved on the page keeps the satellite it had.
function showRunsOn(chosen) {
  const field = document.getElementById("routine-satellite-field");
  field.hidden = satellites.length < 2;
  const fallback = satellites.find((satellite) => satellite.default);
  const options = [new Option(fallback ? `The default (${spokenOf(fallback)})` : "The default", ""),
                   ...satellites.map((satellite) => new Option(nameOf(satellite), satellite.name))];
  document.getElementById("routine-satellite").replaceChildren(...options);
  // A satellite since removed is no longer offered, so it starts at the default.
  document.getElementById("routine-satellite").value = satellites.some((satellite) => satellite.name === chosen) ? chosen : "";
}

function closeEditor() {
  editing = null;
  document.getElementById("routine-editor").hidden = true;
  document.getElementById("new-routine").hidden = false;
}

// Removes the routine in the editor, once the user's sure - asked first, as there's no Undo for one.
async function removeRoutine() {
  if (!editing || !confirm(removalQuestion(`the ${editing.name} routine`, "Its words, its time and its steps go with it."))) {
    return;
  }
  const result = await change("/api/routines/remove", { id: editing.id });
  if (result.success) closeEditor();
}

// Home Assistant's scripts, to start, and scenes, to set.
function showRoutines(routines) {
  const rows = routines.map((routine) => {
    const scene = routine.kind === "scene";
    const row = element("li", undefined, "routine");
    const start = element("button", scene ? "Set" : "Start", "button quiet");
    start.type = "button";
    start.setAttribute("aria-label", `${scene ? "Set" : "Start"} ${routine.name}`);
    start.addEventListener("click", async () => {
      // A script can do a lot at once, so it's asked about first - and only a yes sends
      // confirmed, without which the brain won't run it. A scene is one tap.
      if (!scene && !confirm(`Run ${routine.name}?`)) return;
      start.disabled = true;
      await change("/api/run", scene ? { id: routine.id } : { id: routine.id, confirmed: true });
      start.disabled = false;
      // A scene changes the lights, and Home Assistant takes a moment to say so.
      setTimeout(loadHome, 900);
    });
    row.append(icon(scene ? "i-scene" : "i-routine"), element("span", routine.name, "what"));
    // Exposed to Assist, as the registry says at this draw, so Nova runs it when asked aloud.
    if (!scene && routine.by_voice) row.append(element("span", "By voice", "when"));
    row.append(start);
    return row;
  });
  document.getElementById("ha-routines").replaceChildren(
    ...(rows.length ? rows : [emptyRow("No scripts or scenes in Home Assistant yet.")]));
}

function showClock(clock) {
  const items = [...clock.timers.map((item) => ({ ...item, kind: "timer" })),
                 ...clock.alarms.map((item) => ({ ...item, kind: "alarm" }))].sort((a, b) => a.due_at - b.due_at);
  counting = [];
  const rows = items.map((item) => {
    const row = element("li");
    const when = element("span", undefined, "when");
    if (item.kind === "timer") {
      when.classList.add("counting");
      when.textContent = countdown(item.due_at);
      counting.push([when, item.due_at]);
    } else {
      // Its time's in its name already.
      when.textContent = dayOf(new Date(item.due_at * 1000));
    }
    const remove = removeButton(`${item.kind === "timer" ? "Cancel" : "Remove"} the ${item.name}`,
                                () => change("/api/remove", { kind: item.kind, id: item.id }));
    row.append(icon(item.kind === "timer" ? "i-timer" : "i-alarm"), element("span", capitalised(item.name), "what"),
               when, remove);
    return row;
  });
  document.getElementById("clock").replaceChildren(
    ...(rows.length ? rows : [emptyRow("No timers or alarms set. Ask Nova for one, or add an alarm here.")]));
}

// What Nova remembers, each with Forget, then how many of the most it keeps (`most`, which Nova sends) are used -
// and once that's all of them, that nothing new is remembered and what to do.
function showMemories(memories, most) {
  const rows = memories.map((fact) => {
    const row = element("li");
    row.append(element("span", fact, "what"), removeButton(`Forget “${fact}”`, () => change("/api/forget", { fact })));
    return row;
  });
  if (rows.length && Number.isInteger(most)) {
    rows.push(memories.length >= most
      ? emptyRow(`Nova's memory is full, at ${most} things, so it remembers nothing new. Forget something here to make room.`,
                 "warning")
      : emptyRow(`${memories.length} of the ${most} things Nova can remember.`));
  }
  document.getElementById("memories").replaceChildren(
    ...(rows.length ? rows : [emptyRow("Nothing yet. Tell Nova something about yourself and it'll remember.")]));
}

// The helper's own key, which is in the Helper section with its address and not under Keys.
const HELPER_KEY = "HELPER_KEY";

function showKeys(keys) {
  const shown = document.getElementById("keys");
  // Not while a key's being put in.
  if (shown.querySelector(".key.open")) return false;
  shown.replaceChildren(...keys.filter((key) => key.name !== HELPER_KEY).map(keyTile));
}

function showHelperKey(keys) {
  const shown = document.getElementById("helper-key");
  if (shown.querySelector(".key.open")) return false;
  shown.replaceChildren(...keys.filter((key) => key.name === HELPER_KEY).map(keyTile));
}

// A key, and whether it's set. The field for a new one only opens when it's asked
// for, as keys are seldom changed - so they take little room the rest of the time.
function keyTile(key) {
  const id = `key-${key.name}`;
  const form = element("form", undefined, "tile key");
  const label = element("label", key.label);
  label.htmlFor = id;
  const state = element("span", undefined, "state");
  state.append(dot(key.set ? "good" : "off"), key.set ? "Set" : "Not set");
  const opener = element("button", undefined, "button quiet");
  opener.type = "button";
  // Named for which key it's for, as "Add" alone wouldn't say.
  const spoken = key.name === HELPER_KEY ? "your helper's key" : `the ${key.label} key`.replace(/ key key$/, " key");
  const showOpen = (open) => {
    opener.textContent = open ? "Cancel" : key.set ? "Replace" : "Add";
    opener.setAttribute("aria-label", open ? `Cancel changing ${spoken}` : `${opener.textContent} ${spoken}`);
  };
  showOpen(false);
  const input = element("input");
  Object.assign(input, { type: "password", id, name: key.name, autocomplete: "off", spellcheck: false,
                         placeholder: "Paste it here" });
  const save = element("button", "Save", "button");
  save.type = "submit";
  save.disabled = true;
  const entry = element("div", undefined, "entry");
  entry.append(input, save);

  function close() {
    form.classList.remove("open");
    input.value = "";
    save.disabled = true;
    showOpen(false);
  }
  opener.addEventListener("click", () => {
    if (form.classList.contains("open")) {
      close();
      return;
    }
    form.classList.add("open");
    showOpen(true);
    input.focus();
  });
  input.addEventListener("input", () => (save.disabled = !input.value.trim()));
  input.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    close();
    opener.focus();
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const value = input.value;
    if (!value.trim()) return;
    close();
    change("/api/keys", { name: key.name, value });
  });
  form.append(label, state, opener, entry);
  return form;
}

// The page's own password, for its public address, through Nginx Proxy Manager (NPM) - drawn from
// /api/login-state, which says only whether it's set.
function showPagePassword(state) {
  const shown = document.getElementById("page-password");
  // Not while it's being put in.
  if (shown.querySelector(".key.open")) return false;
  shown.replaceChildren(pagePasswordTile(state));
}

// As a key's tile, but through NPM replacing it needs the current one too - so a login
// left open on a device can't lock you out - and a password manager may offer to keep it.
function pagePasswordTile(state) {
  const form = element("form", undefined, "tile key");
  const label = element("label", "Page password (for the public address)");
  label.htmlFor = "page-password-new";
  const shownState = element("span", undefined, "state");
  shownState.append(dot(state.set ? "good" : "off"), state.set ? "Set" : "Not set");
  const opener = element("button", undefined, "button quiet");
  opener.type = "button";
  const showOpen = (open) => {
    opener.textContent = open ? "Cancel" : state.set ? "Replace" : "Set";
    opener.setAttribute("aria-label", open ? "Cancel changing the page password" : `${opener.textContent} the page password`);
  };
  showOpen(false);
  const field = (id, autocomplete, placeholder) => {
    const input = element("input");
    Object.assign(input, { type: "password", id, autocomplete, placeholder });
    return input;
  };
  const current = state.route === "npm" && state.set
    ? field("page-password-current", "current-password", "The current one") : null;
  if (current) current.setAttribute("aria-label", "The current page password");
  const input = field("page-password-new", "new-password", "At least 12 characters");
  const save = element("button", "Save", "button");
  save.type = "submit";
  save.disabled = true;
  const entries = [];
  if (current) {
    const entry = element("div", undefined, "entry");
    entry.append(current);
    entries.push(entry);
  }
  const entry = element("div", undefined, "entry");
  entry.append(input, save);
  entries.push(entry);

  const fields = current ? [current, input] : [input];
  function close() {
    form.classList.remove("open");
    for (const each of fields) each.value = "";
    save.disabled = true;
    showOpen(false);
  }
  opener.addEventListener("click", () => {
    if (form.classList.contains("open")) {
      close();
      return;
    }
    form.classList.add("open");
    showOpen(true);
    fields[0].focus();
  });
  for (const each of fields) {
    each.addEventListener("input", () => (save.disabled = fields.some((one) => !one.value)));
    each.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      close();
      opener.focus();
    });
  }
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (fields.some((one) => !one.value)) return;
    // The body is made as change is called, so the fields can be emptied straight after.
    change("/api/page-password", current ? { password: input.value, current: current.value } : { password: input.value },
           checkLogin);
    close();
  });
  form.append(label, shownState, opener, ...entries);
  return form;
}

// Draws each setting into the block of the section it belongs to, under its sub-heading
// where it has one. A section with none has its block empty and hidden. Not while any
// setting, in any section, is being changed.
function showSettings(settings) {
  if (settingsChanged() || settingInputs().includes(document.activeElement)) return false;
  // Each section's settings by sub-heading, in the order Nova gave them.
  const sections = new Map();
  for (const setting of settings) {
    const id = NovaList.sectionOf(setting.key);
    const heading = NovaList.subheadingOf(setting.key);
    if (!sections.has(id)) sections.set(id, new Map());
    const headings = sections.get(id);
    if (!headings.has(heading)) headings.set(heading, []);
    headings.get(heading).push(setting);
  }
  problemLines = [];
  for (const section of NovaList.SECTIONS) {
    const block = document.querySelector(`[data-settings="${section.id}"]`);
    if (!block) continue;
    const headings = sections.get(section.id);
    block.hidden = !headings;
    if (!headings) {
      block.replaceChildren();
      continue;
    }
    const problem = element("p", undefined, "panel problem");
    problemLines.push(problem);
    const groups = [...headings].sort(([one], [other]) => NovaList.SUBHEADING_ORDER.indexOf(one) - NovaList.SUBHEADING_ORDER.indexOf(other))
      .map(([name, members]) => settingsGroup(name, members));
    const panel = element("div", undefined, "panel settings");
    panel.append(...groups);
    const hint = SETTINGS_HINTS[section.id];
    block.replaceChildren(problem, panel, ...(hint ? [element("p", hint, "hint")] : []));
  }
  showSettingsProblem(settingsProblem);
  showCodeLimits();
  countChanges();
  showNight();
}

// Some settings in a panel, under a sub-heading of their own - or, with none, as the
// section's only ones.
function settingsGroup(name, members) {
  const group = element("div", undefined, name ? "group" : "group bare");
  const fields = element("div", undefined, "fields");
  fields.append(...members.map(settingField));
  if (name) {
    const title = element("h3", name);
    title.id = `group-${name.toLowerCase()}`;
    group.setAttribute("role", "group");
    group.setAttribute("aria-labelledby", title.id);
    group.append(title);
  }
  group.append(fields);
  return group;
}

// A setting, with under its label what the label leaves unsaid, if Nova sends any help for it, when
// it's used if that is not straight away, and what Nova has to say of it as things are, if anything.
function settingField(setting) {
  const id = `setting-${setting.key}`;
  const field = element("div", undefined, setting.kind === "yes/no" ? "field switch" : "field");
  const about = element("span", undefined, "about");
  const label = element("label", setting.label);
  label.htmlFor = id;
  about.append(label);
  const input = setting.choices ? choiceInput(setting) : valueInput(setting);
  input.id = id;
  input.name = setting.key;
  // Part of the one settings form, the save bar, which is in none of the sections.
  input.setAttribute("form", "settings");
  // The slider moves a speed between its steps to the nearest - 1.12 typed into the
  // file becoming 1.1 - so it's what's saved that it's compared with, and the moved one
  // shows as a change rather than as what the file says.
  input.dataset.saved = input.type === "range" ? String(setting.value) : valueOf(input);
  // First, as it is about the setting itself, whatever its value or how things are. Read out with the
  // field, as the other two lines are.
  if (setting.help) {
    const help = element("span", setting.help, "detail");
    help.id = `${id}-help`;
    about.append(help);
    input.setAttribute("aria-describedby", help.id);
  }
  if (setting.used !== USED_NOW) {
    const used = element("span", setting.used, "detail");
    used.id = `${id}-used`;
    about.append(used);
    input.setAttribute("aria-describedby", [input.getAttribute("aria-describedby"), used.id].filter(Boolean).join(" "));
    input.dataset.used = "yes";
  }
  if (setting.note) {
    const note = element("span", setting.note, "detail");
    note.id = `${id}-note`;
    about.append(note);
    // Read out with the field, after when it's used.
    input.setAttribute("aria-describedby", [input.getAttribute("aria-describedby"), note.id].filter(Boolean).join(" "));
  }
  field.append(about, setting.key.startsWith("sounds.") && setting.choices ? soundControl(input)
    : setting.choices ? selectBox(input) : input.type === "range" ? speedControl(input) : input);
  // Under the second of the night's two, so it's said once.
  if (setting.key === NIGHT[1]) {
    const none = element("span", "No quiet hours", "detail night");
    none.id = `${id}-night`;
    none.hidden = true;
    field.append(none);
  }
  return field;
}

// One of a few words, picked from a list.
function choiceInput(setting) {
  const select = element("select");
  // One left empty - no music player, on a new install - says so until one is chosen.
  if (setting.value === "") {
    const none = element("option", "None chosen yet");
    none.value = "";
    select.append(none);
  }
  for (const choice of setting.choices) {
    const option = element("option", CHOICE_WORDS[setting.key]?.[choice] || capitalised(choice));
    option.value = choice;
    select.append(option);
  }
  select.value = setting.value;
  return select;
}

function valueInput(setting) {
  const input = element("input");
  if (setting.kind === "yes/no") {
    input.type = "checkbox";
    input.setAttribute("role", "switch");
    input.checked = Boolean(setting.value);
    return input;
  }
  if (setting.form === "number") {
    // Its range before its value, which would otherwise be rounded to the browser's
    // own whole steps from 0 to 100 - 1.25 becoming 1.
    Object.assign(input, { type: setting.key === "voice.speed" ? "range" : "number", min: setting.min,
                           max: setting.max, step: setting.whole ? 1 : 0.05 });
    if (input.type === "number") input.inputMode = setting.whole ? "numeric" : "decimal";
  } else if (setting.form === "time") {
    input.type = "time";
  } else if (setting.form === "address") {
    input.type = "url";
    input.inputMode = "url";
  } else {
    input.type = setting.kind === "number" ? "number" : "text";
    if (setting.kind === "number") {
      input.step = "any";
      input.inputMode = "decimal";
    }
  }
  input.value = Array.isArray(setting.value) ? setting.value.join(", ") : setting.value ?? "";
  input.autocomplete = "off";
  input.spellcheck = false;
  return input;
}

// The speaking speed's slider, with how fast it is beside it, and a button to hear it
// said at that speed before it's saved.
function speedControl(slider) {
  const made = element("div", undefined, "speed");
  const output = element("output", undefined, "value");
  output.setAttribute("for", slider.id);
  const show = () => {
    // "1.0 times" rather than "1 times", and "1.25 times" as it is.
    const speed = Number(slider.value);
    output.textContent = `${Number.isInteger(speed) ? speed.toFixed(1) : speed} times`;
    slider.style.setProperty("--level", `${((speed - slider.min) / (slider.max - slider.min)) * 100}%`);
  };
  show();
  slider.addEventListener("input", show);
  made.append(slider, output, hearButton("Hear it at this speed", "/api/voice/hear", () => ({ speed: Number(slider.value) })));
  return made;
}

// One of the sounds, picked from its choices, with a button to hear the one picked before it's saved.
function soundControl(select) {
  const made = element("div", undefined, "sound-choice");
  made.append(selectBox(select), hearButton("Hear this sound", "/api/sounds/hear",
    () => ({ sound: select.name.slice("sounds.".length), choice: select.value })));
  return made;
}

// A "Hear it": what it's for in full, for a screen reader, where it asks, and what it asks as it's pressed.
function hearButton(label, path, asked) {
  const hear = element("button", "Hear it", "button quiet");
  hear.type = "button";
  hear.setAttribute("aria-label", label);
  hear.addEventListener("click", async () => {
    // Only one at a time - Nova says it's busy to another while one's being said.
    hear.disabled = true;
    let result;
    try {
      result = await send(path, asked());
    } catch (error) {
      result = { success: false, message: "Couldn't reach Nova." };
    }
    hear.disabled = false;
    toast(result.message || (result.success ? "Done." : "That didn't work."), result.success);
  });
  return hear;
}

// Says under the night's second setting when there are no quiet hours, as the two are
// the same - and only then reads it out with it, as a description is read even hidden.
// The first has no note of its own, so keeps just when it's used, if it says.
function showNight() {
  const [from, until] = NIGHT.map((key) => document.getElementById(`setting-${key}`));
  if (!from || !until) return;
  const none = from.value === until.value;
  document.getElementById(`${until.id}-night`).hidden = !none;
  const described = [...(until.dataset.used ? [`${until.id}-used`] : []), ...(none ? [`${until.id}-night`] : [])];
  if (described.length) until.setAttribute("aria-describedby", described.join(" "));
  else until.removeAttribute("aria-describedby");
}

// Shows the two limits on code work only while his own key is picked to pay for it, as his plan costs nothing extra.
// One out of sight goes back to how it was saved, so that nothing is saved which can't be seen.
function showCodeLimits() {
  const inputs = settingInputs();
  const pays = inputs.find((input) => input.name === "helper.code_pays");
  if (!pays) return;
  for (const input of inputs.filter((one) => CODE_LIMITS.includes(one.name))) {
    const field = input.closest(".field");
    field.hidden = pays.value !== "key";
    if (field.hidden) input.value = input.dataset.saved;
  }
}

// A select with the page's own arrow, the browser's being hidden so it matches the fields.
function selectBox(select) {
  const box = element("span", undefined, "select");
  box.append(select, icon("i-chevron"));
  return box;
}

function valueOf(input) {
  return input.type === "checkbox" ? String(input.checked) : input.value;
}

// Every setting's input, in whichever section it is drawn.
function settingInputs() {
  return [...document.querySelectorAll(SETTING_INPUTS)];
}

// Whether any setting differs from how it was saved.
function settingsChanged() {
  return settingInputs().some((input) => valueOf(input) !== input.dataset.saved);
}

// Marks the settings changed since they were saved, says how many there are in all the
// sections, and gives them back. The save bar is shown while there are any, or a restart is
// offered.
function countChanges() {
  const changed = settingInputs().filter((input) => {
    const differs = valueOf(input) !== input.dataset.saved;
    input.closest(".field").classList.toggle("changed", differs);
    return differs;
  });
  // Anything more to save goes before the restart, which then uses it too - and once
  // it's changed back, the restart is offered again.
  const restarting = offerRestart && !changed.length;
  const unsaved = document.getElementById("unsaved");
  unsaved.classList.remove("bad");
  unsaved.textContent = changed.length ? `${counted(changed.length, "change", "changes")} not saved yet.`
    : restarting ? restartSaid : "Nothing's changed yet.";
  const save = document.getElementById("save-settings");
  save.disabled = !changed.length;
  save.hidden = restarting;
  document.getElementById("restart-now").hidden = !restarting;
  // Said to the toasts, which then sit above the bar, and to the page's end, which it would hide.
  const shown = Boolean(changed.length) || offerRestart;
  document.getElementById("settings").hidden = !shown;
  document.body.classList.toggle("save-bar-shown", shown);
  askBeforeLeaving(changed.length > 0);
  return changed;
}

// Whether the browser is asked to check before the page is left: a reload, a link, a Back
// out of the page.
let askingBeforeLeaving = false;

// Asks the browser to check with the user before the page is left, as what's unsaved would be lost.
function checkBeforeLeaving(event) {
  event.preventDefault();
  // What older browsers look for instead; none shows the words.
  event.returnValue = "";
}

// Asks before the page is left only while something is unsaved: a page which asks is never kept
// in the browser's back/forward cache, so it is not asked the rest of the time.
function askBeforeLeaving(unsaved) {
  if (unsaved === askingBeforeLeaving) return;
  askingBeforeLeaving = unsaved;
  if (unsaved) window.addEventListener("beforeunload", checkBeforeLeaving);
  else window.removeEventListener("beforeunload", checkBeforeLeaving);
}

// Says that Nova's saved settings can't be read, if they can't, at the top of each section's
// settings, in the same words - and keeps what Nova said of it for the list to use.
function showSettingsProblem(problem) {
  settingsProblem = problem || "";
  for (const line of problemLines) {
    line.hidden = !settingsProblem;
    line.textContent = settingsProblem
      ? `Couldn't read your saved settings, so Nova's own are shown: ${settingsProblem}` : "";
  }
}

// The night sky behind the page - see sky.js.
function drawSky() {
  NovaSky.draw(document.getElementById("sky"));
}

// The list of sections, and the one open from it
//
// The page is a list of sections with one of them open at a time. Every section is always in
// the page, hidden by CSS unless open, so each keeps what it has drawn and what has been typed
// in it, and each is drawn by the same code whether it is shown or not - opening and closing
// change nothing but which is shown. The open one's id is in the body's data-open, and absent
// while the list shows; settings_list.js says which sections there are.

// Where the page was scrolled to when a section was opened from the list, to put back as it
// is closed.
let listScroll = 0;

// Each section's row in the list as it is shown now, by the section's id, for the focus to go
// back to: the list's own rows, or the ones in a search's results while there are any.
const rowButtons = new Map();

// The list's own rows, drawn once - their groups, and each row by its section's id - kept
// while a search's results are shown in their place.
let plainRows = null;

// Whether "All of Nova" has gone back in the history and the browser hasn't yet said it has
// arrived, so a second press in that moment doesn't go back again, out of the page.
let goingBack = false;

// Whether Nova's state has been drawn into Status yet: until it has, what Status holds is
// not known, and drawing its problems would say there are none.
let statusDrawn = false;

// The id of the section which is open, or null while the list shows.
function openSectionId() {
  return document.body.dataset.open || null;
}

// A chevron, turned by CSS to point on in.
function chevron() {
  const made = icon("i-chevron");
  made.setAttribute("class", "icon chevron");
  return made;
}

// A section's row: its icon, its name with, under it, a line on how it is, and a chevron. Its
// line is empty until drawList says it.
function sectionRow(section) {
  const row = element("button", undefined, "row");
  row.type = "button";
  row.dataset.open = section.id;
  const line = element("span", undefined, "line");
  line.id = `line-${section.id}`;
  row.append(icon(section.icon), element("span", section.name, "name"), line, chevron());
  row.addEventListener("click", () => openSection(section.id));
  return row;
}

// Draws the rows, once, under their groups' names, and makes the list and the back button
// work: the browser's Back too, which closes the open section.
function setUpList() {
  const buttons = new Map();
  const groups = NovaList.GROUPS.map((group) => {
    const title = element("h3", group.name, "subheading");
    title.id = `rows-${group.id}`;
    const rows = element("div", undefined, "list");
    rows.append(...NovaList.SECTIONS.filter((section) => section.group === group.id).map((section) => {
      const row = sectionRow(section);
      buttons.set(section.id, row);
      return row;
    }));
    const made = element("div", undefined, "row-group");
    made.setAttribute("role", "group");
    made.setAttribute("aria-labelledby", title.id);
    made.append(title, rows);
    return made;
  });
  plainRows = { groups, buttons };
  document.getElementById("rows").replaceChildren(...groups);
  useRows(buttons);
  const find = document.getElementById("find");
  find.addEventListener("input", () => showFound(find.value));
  // Enter lets go of the box, so a phone's keyboard closes and the results are there to see.
  find.addEventListener("keydown", (event) => {
    if (event.key === "Enter") find.blur();
  });
  document.getElementById("back").addEventListener("click", closeSection);
  window.addEventListener("popstate", () => {
    goingBack = false;
    showAddress("back");
  });
  // A page brought back from the browser's back/forward cache is told of no popstate, so a Back it
  // was waiting on is let go of here.
  window.addEventListener("pageshow", () => {
    goingBack = false;
  });
  // Status is the one showing beside the list only on a wide screen, which a window can become.
  window.matchMedia(WIDE).addEventListener("change", markRows);
  // Back in view, a line with a time in it - a problem within the hour - is judged afresh at once,
  // rather than at the next load.
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) drawList();
  });
}

// What the list says

// A whole number with thousands' commas, as settings_list.js writes the row's.
function thousands(number) {
  return String(Math.round(Number(number))).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

// When a problem was logged, from the log's own "2026-10-20 17:02", as epoch seconds in the
// page's own zone - as loggedAt reads it - or null for anything else.
function loggedSeconds(text) {
  const found = /^(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d)/.exec(String(text));
  if (!found) return null;
  const [year, month, day, hour, minute] = found.slice(1).map(Number);
  return new Date(year, month - 1, day, hour, minute).getTime() / 1000;
}

// Whether Nova would warn of a battery as it is now: its warnings are on, it isn't charging, and
// it is at or under its highest mark (the rule of due() in voice_assistant/batteries.py).
function batteryIsLow(device) {
  return Boolean(device.enabled) && device.charging !== true && Array.isArray(device.marks)
    && device.marks.length > 0 && device.level <= Math.max(...device.marks);
}

// The view settings_list.js reads, from what the page has been told: each part is null unless
// the load it comes from last worked, so no line or attention row shows an old value as now.
// Not so while Nova is out of reach: every look fails then, the page says it is showing what
// Nova last said and dims it, and the list is the same (see lastSaid), rather than emptying a
// line at a time beside sections which still show the song and the timers.
// Nova's saved settings which can't be read are shown as its own defaults, which say nothing
// of what is in use, so the ones the list reads are left out then.
function currentView() {
  const state = stateSaid || (lastSaid.has("state") ? stateKept : null);
  // Whether a part's own load may be read: its last try worked, or it is what Nova last said before it went.
  const had = (part) => worked[part] || lastSaid.has(part);
  const readable = Boolean(state) && !state.satellites_unreadable;
  const setting = (key) => {
    const found = state && !state.settings_problem ? (state.settings || []).find((one) => one.key === key) : null;
    return found ? found.value : null;
  };
  const [from, until] = NIGHT.map(setting);
  const searching = setting("web_search.enabled");
  const outlets = ["bbc", "sky", "guardian"].map((name) => setting(`news.${name}`));
  const writing = setting("article.enabled");
  const articleTimes = ["weekday_time", "weekend_time"].map((name) => setting(`article.${name}`));
  const talking = setting("conversation.enabled");
  const cutsIn = setting("conversation.talk_over");
  const [stop, walk] = ["stop_minutes", "walk_minutes"].map((name) => setting(`phone.${name}`));
  const volume = state && state.volumes ? state.volumes.general : null;
  const reminder = / reminder$/;
  const lights = had("home") && home && home.available && home.success ? home.lights : null;
  const journeys = state && state.journeys;
  return {
    loaded: Boolean(state),
    tiles: state ? statusTiles(state.status).map((about) => ({
      name: about.label, good: about.mood !== "bad", words: about.words || "" })) : null,
    problems: state ? state.status.problems.map((problem) => ({
      at: loggedSeconds(problem.time), level: problem.level === "warning" ? "warning" : "problem" })) : null,
    restart: Boolean(state && state.restart_needed),
    settingsProblem: state ? settingsProblem : "",
    music: had("music") && music && music.available
      ? { title: music.now ? music.now.track : "", artist: music.now ? music.now.artist : "",
          playing: Boolean(music.now && music.now.playing) } : null,
    clock: state ? { timers: state.clock.timers.filter((one) => !reminder.test(one.name)).length,
                     reminders: state.clock.timers.filter((one) => reminder.test(one.name)).length,
                     alarms: state.clock.alarms.length } : null,
    lights: lights ? { on: lights.filter((light) => light.on).length, total: lights.length } : null,
    batteries: had("batteries") && batteries && batteries.available
      ? batteries.devices.map((device) => ({ name: device.name, percent: device.level, low: batteryIsLow(device) })) : null,
    displays: state ? { total: state.displays.list.length } : null,
    journeys: journeys && Number.isFinite(journeys.requests) && Number.isFinite(journeys.cap)
      ? { requests: journeys.requests, cap: journeys.cap } : null,
    football: had("football") && football && football.available ? { teams: football.teams.length } : null,
    helper: had("helper") && helper ? { stands: helperStands(helper), needs: helperNeeds(helper) } : null,
    google: had("calendars") && calendars ? (!calendars.available ? "off" : calendars.signed_in ? "in" : "out") : null,
    spotify: had("music") && music ? (!music.spotify ? "off" : music.spotify.signed_in ? "in" : "out") : null,
    routines: state ? state.routines.length : null,
    updates: state && state.updates ? { machines: updateMachines(state.updates) } : null,
    satellites: readable ? state.satellites.map((one) => ({ name: one.name, spoken: spokenOf(one),
                                                            connected: Boolean(one.connected),
                                                            isDefault: Boolean(one.default),
                                                            unheard: neverHeardFrom(one) })) : null,
    setUp: { npm: limited() },
    voice: Number.isFinite(volume) ? Math.round(volume) : null,
    webSearch: typeof searching === "boolean" ? searching : null,
    news: outlets.every((on) => typeof on === "boolean") ? { bbc: outlets[0], sky: outlets[1], guardian: outlets[2] } : null,
    article: typeof writing === "boolean" && articleTimes.every((time) => typeof time === "string")
      ? { on: writing, weekday: articleTimes[0], weekend: articleTimes[1] } : null,
    conversation: typeof talking === "boolean" ? { on: talking, talkOver: typeof cutsIn === "string" ? cutsIn : null } : null,
    phone: Number.isFinite(stop) && Number.isFinite(walk) ? { stop, walk } : null,
    plans: state && state.plans ? { setUp: Boolean(state.plans.set_up), waiting: (state.plans.waiting || []).length,
                                    error: state.plans.last_error || "", fetchFailed: Boolean(state.plans.fetch_failed),
                                    lastOk: state.plans.last_ok ? Date.parse(state.plans.last_ok) / 1000 : null } : null,
    quiet: from && until && typeof from === "string" && typeof until === "string"
      ? (from === until ? false : { from, until }) : null,
    memories: state ? state.memories.length : null,
    memoryLimit: state && Number.isInteger(state.memory_limit) ? state.memory_limit : null,
    keys: state && state.keys.length ? { set: state.keys.filter((one) => one.set).length, total: state.keys.length } : null,
    approvals: limited() ? { npm: true }
      : had("approvals") && approvals ? { passkeys: approvals.passkeys.length, phone: approvals.phone_topic !== false,
                                          approvers: approvals.satellites.filter((one) => one.can_approve).map(spokenOf) } : null,
  };
}

// Says a load of one of the parts worked or didn't, and draws the list again from what the page
// now knows.
function noted(part, ok) {
  worked[part] = ok;
  // What Nova last said of it gives way to an answer, and to a look which fails with Nova there.
  if (ok || unreachableSince === null) lastSaid.delete(part);
  drawList();
}

// How many journeys Nova has asked Google for this month, above Journeys' settings, hidden without a count.
function drawJourneys(journeys) {
  const used = document.getElementById("journeys-used");
  const text = journeys
    ? `${thousands(journeys.requests)} of ${thousands(journeys.cap)} journeys asked of Google this month` : "";
  used.hidden = !journeys;
  if (used.textContent !== text) used.textContent = text;
}

// Each row's line, changing only the text and the warning colour which differ - by id, so it
// is whichever row is in the page, the list's own or a search's result.
function drawLines(lines) {
  for (const section of NovaList.SECTIONS) {
    const line = document.getElementById(`line-${section.id}`);
    // A search's results have only the sections found.
    if (!line) continue;
    const { text, warn } = lines[section.id];
    if (line.textContent !== text) line.textContent = text;
    if (line.classList.contains("warn") !== warn) line.classList.toggle("warn", warn);
  }
}

// The attention rows now in the page, by what each says, and the same keys in their order.
const attentionRows = new Map();
let attentionKeys = "";

// A row which says one thing needs attention, and opens the section it is in.
function attentionRow(one) {
  const row = element("button", undefined, "row attention");
  row.type = "button";
  row.dataset.open = one.section;
  row.append(dot("bad"), element("span", one.text, "name"), chevron());
  row.addEventListener("click", () => openSection(one.section));
  return row;
}

// The attention rows, drawn again only when what they say changes, keeping each that is still
// there as it was - and the focus on it if it had it.
function drawAttention(found) {
  const counts = new Map();
  const keys = found.map((one) => {
    const base = JSON.stringify([one.section, one.text]);
    counts.set(base, (counts.get(base) || 0) + 1);
    return `${base}${counts.get(base)}`;
  });
  if (keys.join("\n") === attentionKeys) return;
  const held = [...attentionRows].find(([, row]) => row === document.activeElement);
  const rows = found.map((one, at) => attentionRows.get(keys[at]) || attentionRow(one));
  attentionRows.clear();
  keys.forEach((key, at) => attentionRows.set(key, rows[at]));
  attentionKeys = keys.join("\n");
  document.getElementById("attention").replaceChildren(...rows);
  if (held && attentionRows.has(held[0])) attentionRows.get(held[0]).focus({ preventScroll: true });
}

// Draws what the list says from what the page has loaded: after every load, of the state or of
// any other part. Not while a row is pressed, whose redrawing under the finger could lose the
// press - it's tried again at the next load.
function drawList() {
  const view = currentView();
  const now = Date.now() / 1000;
  drawJourneys(view.journeys);
  if (document.getElementById("list").querySelector(".row:active")) return;
  drawLines(NovaList.lines(view, now));
  drawAttention(NovaList.attention(view, now));
}

// Search

// What a section's own words are read from: its headings, labels, buttons and placeholders.
const OWN_WORDS = "h3, h4, label, button, input[placeholder], textarea[placeholder]";

// The words of a label, without the choices of a field it holds, which are text in it too.
function labelWords(label) {
  const copy = label.cloneNode(true);
  for (const inner of copy.querySelectorAll("select, input, textarea")) inner.remove();
  return copy.textContent.trim();
}

// Whether an element, or any of those above it in the section, is hidden - not shown on the page.
function isHidden(one, section) {
  for (let up = one; up && up !== section; up = up.parentElement) {
    if (up.hidden) return true;
    // A key's field for a new one is hidden by CSS, not by `hidden`, until the key is opened: the
    // only block of the page which is.
    const key = up.parentElement;
    if (up.classList.contains("entry") && key && key.classList.contains("key") && !key.classList.contains("open")) return true;
  }
  return false;
}

// What a search looks through, as NovaList.search has it: each section's name and line, each
// setting's label with its input as the target, and each section's own words as the page stands,
// with the element as the target (a label's control, where it has one, as a label can be hidden
// from sight). A setting is found by its label, by the help line under it and by the words of its
// key too, "quiet hours start at ntfy quiet from", though only the label is shown. A button with no words of its own -
// Previous song, a remove button - is found by its accessible name. A hidden or empty element is
// passed over, as is a setting's own label, which is listed once with its setting; the same words
// twice in a section, once.
function searchEntries() {
  const lines = NovaList.lines(currentView(), Date.now() / 1000);
  const entries = [];
  const seen = new Set();
  const add = (section, kind, text, target, label) => {
    const key = `${section}\n${kind}\n${text.toLowerCase()}`;
    if (!text || seen.has(key)) return;
    seen.add(key);
    entries.push({ section, kind, text, target, label });
  };
  for (const section of NovaList.SECTIONS) {
    add(section.id, "name", section.name, null);
    add(section.id, "line", lines[section.id].text, null);
    const shown = document.getElementById(`section-${section.id}`);
    for (const one of shown.querySelectorAll(OWN_WORDS)) {
      if (isHidden(one, shown)) continue;
      if (one.placeholder) {
        add(section.id, "control", one.placeholder.trim(), one);
      } else if (typeof one.htmlFor === "string" && one.htmlFor.startsWith("setting-")) {
        const input = document.getElementById(one.htmlFor);
        const label = labelWords(one);
        const help = document.getElementById(`${one.htmlFor}-help`);
        const key = one.htmlFor.slice("setting-".length).replace(/[._]/g, " ");
        add(section.id, "setting", [label, help ? help.textContent : "", key].filter(Boolean).join(" "), input || one, label);
      } else if (typeof one.htmlFor === "string") {
        const control = one.htmlFor ? document.getElementById(one.htmlFor) : null;
        add(section.id, "control", labelWords(one), control || one);
      } else {
        add(section.id, "control", one.textContent.trim() || (one.getAttribute("aria-label") || "").trim(), one);
      }
    }
  }
  return entries;
}

// The element last marked as found, and when it is let go.
let marked = null;
let markedTimer = null;

// What is marked for a hit: the field or row it is in - a mark on a switch would paint over the
// switch's own look - or the hit itself, in neither, as a heading is. Not a panel, which can be
// taller than a phone's screen, and centring it could leave the hit out of sight.
const MARKED_BY = ".field, li";

// Opens the section a hit is in, with what holds it scrolled to the middle of the screen and marked
// for a moment, and the focus on the hit itself, so a keyboard or a screen reader is at what was
// looked for - unless it is typed into, whose focus would bring up a phone's keyboard over what
// was looked for: the focus is then left where opening the section put it. A hit whose element
// has since been drawn again isn't in the page, and only the section is opened.
function openFound(id, target) {
  openSection(id);
  if (!target || target.isConnected === false) return;
  clearTimeout(markedTimer);
  if (marked) marked.classList.remove("found");
  const shown = target.closest(MARKED_BY) || target;
  shown.scrollIntoView({ block: "center" });
  shown.classList.add("found");
  marked = shown;
  markedTimer = setTimeout(() => {
    shown.classList.remove("found");
    if (marked === shown) marked = null;
  }, FOUND_FOR);
  if (!TYPED.has(target.type)) target.focus({ preventScroll: true });
}

// A smaller row under a section's own, for a setting or control found in it.
function hitRow(section, hit) {
  const row = element("button", undefined, "row hit");
  row.type = "button";
  row.setAttribute("aria-label", `${hit.label}, in ${section.name}`);
  row.append(element("span", hit.label, "name"));
  row.addEventListener("click", () => openFound(section.id, hit.target));
  return row;
}

// Takes these as the rows now in the page, the list's own or a search's results: they are where
// the focus goes back to, and the one for the open section is marked.
function useRows(buttons) {
  rowButtons.clear();
  for (const [id, row] of buttons) rowButtons.set(id, row);
  markRows();
}

// Shows the list's own rows again, or in their place what a query finds: each section found as
// its usual row, with its hits under it, or a line saying nothing matched. The results are
// made as the box changes and not again while the page's loads come in, which only change the
// lines in them.
function showFound(query) {
  if (!plainRows) return;
  const rows = document.getElementById("rows");
  // What a screen reader is told of the results, from a place kept in the page, as one made with
  // them isn't read out.
  let said = "";
  if (!NovaList.words(query).length) {
    rows.replaceChildren(...plainRows.groups);
    useRows(plainRows.buttons);
  } else {
    const found = NovaList.search(query, searchEntries());
    const buttons = new Map();
    if (found.length) {
      const list = element("div", undefined, "list");
      for (const one of found) {
        const section = NovaList.SECTIONS.find((each) => each.id === one.section);
        const row = sectionRow(section);
        buttons.set(section.id, row);
        list.append(row, ...one.hits.map((hit) => hitRow(section, hit)));
      }
      const group = element("div", undefined, "row-group");
      group.append(list);
      rows.replaceChildren(group);
      said = `${counted(found.length, "section", "sections")} found`;
    } else {
      said = "Nothing on this page matches that.";
      rows.replaceChildren(element("p", said, "panel note"));
    }
    useRows(buttons);
  }
  const telling = document.getElementById("find-said");
  if (telling.textContent !== said) telling.textContent = said;
  // The rows now in the page were drawn while the others were out of it, or are new.
  drawLines(NovaList.lines(currentView(), Date.now() / 1000));
}

// Which sections and which row are shown as open. Status is the one showing on a wide
// screen while none is open, though the body then has no data-open.
function showOnly(id) {
  if (id) document.body.dataset.open = id;
  else delete document.body.dataset.open;
  for (const section of NovaList.SECTIONS) {
    document.getElementById(`section-${section.id}`).classList.toggle("open", section.id === id);
  }
  markRows();
  // Measured as they're drawn, and a hidden section has no size to measure: so the problems
  // are measured again as Status comes into view, for "Show all" to be right. Only then: with
  // Status still hidden it would only undo a "Show all", and before Nova has been heard from
  // it would say there are no problems. With nothing open Status is in view on a wide screen.
  const statusShown = id ? id === "status" : window.matchMedia(WIDE).matches;
  if (statusShown && statusDrawn) showProblems();
  // Find music's Gets are only followed while Music is open.
  if (id === "music") resumeSongPolling();
}

// Marks the row of the section on show: the open one's, or Status's while none is open, which is
// in view beside the list on a wide screen. Its look is CSS's, shown only there; that it is the
// current one is said only where it is in view - the open section's at every width, Status's
// only on a wide screen.
function markRows() {
  const open = openSectionId();
  const current = open || (window.matchMedia(WIDE).matches ? "status" : null);
  for (const [id, row] of rowButtons) {
    row.classList.toggle("showing", id === (open || "status"));
    if (id === current) row.setAttribute("aria-current", "true");
    else row.removeAttribute("aria-current");
  }
}

// Opens a section from the top, with the focus on its heading. `how` is "tap" for a row
// tapped, "back" for the browser's Back, Forward or a typed address - which are steps in the
// history already - or "load" for the address the page was opened at.
//
// The history keeps one entry of the page's own above the list however many sections are
// opened one after another, as on a wide screen, where the list stays beside them: a tap
// with one already open takes that entry's place rather than adding to it, so Back goes to
// the list, and a second Back leaves the page. A link to a section has no entry of this
// load's above the list yet, so one is made, with the link's entry made the bare page under
// it. A reload inside a section is taken as a link too: the entry under its own is the list
// of the load before, which Back would load afresh, losing what's unsaved.
//
// While the page is locked nothing opens: the address is looked at again once it's let in.
function openSection(id, how = "tap") {
  const section = document.getElementById(`section-${id}`);
  if (locked || !section || !NovaList.SECTIONS.some((one) => one.id === id) || openSectionId() === id) return;
  if (!openSectionId()) listScroll = window.scrollY;
  // Marked as this load's, so closing knows going back reaches this load's list, not another
  // site or a load gone before.
  if (how === "tap" && openSectionId()) {
    history.replaceState({ nova: PAGE_LOAD }, "", `#${id}`);
  } else if (how === "tap") {
    history.pushState({ nova: PAGE_LOAD }, "", `#${id}`);
  } else if (how === "load" && !thisLoads()) {
    history.replaceState(null, "", location.pathname + location.search);
    history.pushState({ nova: PAGE_LOAD }, "", `#${id}`);
  }
  showOnly(id);
  window.scrollTo(0, 0);
  const heading = document.getElementById(`${id}-title`);
  if (heading) heading.focus({ preventScroll: true });
}

// Whether the history entry the page is at was made by this load of it.
function thisLoads() {
  return Boolean(history.state) && history.state.nova === PAGE_LOAD;
}

// Shows the list again, as it was scrolled to, with the focus on the row of the section
// which was open - or, with a search's results showing and the row not among them, on the
// search box.
function showList(was) {
  showOnly(null);
  window.scrollTo(0, listScroll);
  const row = rowButtons.get(was) || document.getElementById("find");
  row.focus({ preventScroll: true });
}

// Closes the open section. Going back in the history, if this load pushed the section there,
// shows the list as the browser's Back does, through popstate. An entry which isn't this load's
// - an address typed in, or the history cut from under it - may have nothing of this load's
// before it, and going back would leave the page or load it afresh, so the address is made the
// bare page instead.
function closeSection() {
  const was = openSectionId();
  if (!was || goingBack) return;
  if (thisLoads()) {
    goingBack = true;
    history.back();
    return;
  }
  history.replaceState(null, "", location.pathname + location.search);
  showList(was);
}

// Opens or closes to match the address: the section it names, or the list for any other.
function showAddress(how) {
  if (locked) return;
  const id = NovaList.fromHash(location.hash);
  const was = openSectionId();
  if (id) openSection(id, how);
  else if (was) showList(was);
}

// Keeps the toasts, and a field tabbed to, clear of the save bar, as tall as it's drawn -
// a long save error, or an iPhone's home bar under it, makes it taller. Its height goes to
// --save-bar through the CSSOM, which the page's CSP lets through where a style attribute
// wouldn't be. Only while it's shown, as a hidden bar has no height.
function followSaveBar() {
  if (!("ResizeObserver" in window)) return;
  const bar = document.querySelector(".save-bar");
  const page = document.documentElement;
  new ResizeObserver(() => {
    if (bar.offsetHeight) page.style.setProperty("--save-bar", `${bar.offsetHeight}px`);
  }).observe(bar);
}

// Whether a changed setting needs his OK before Nova saves it: raising an approval setting, one of the
// helper's spending limits or either of a drive's two times, which loosens what each is held to, lowering the
// rate those limits are turned into dollars at with a helper set up, which does the same, having his key pay for
// code work, letting the password address do everything, which opens all of it to a password, or changing where
// the phone's approvals go.
// The same ones voice_assistant/settings_page.py asks for (_approve_raises).
const CODE_LIMITS = ["helper.code_job_limit", "helper.code_day_limit"];
const HELPER_LIMITS = ["helper.job_limit", "helper.day_limit", ...CODE_LIMITS];
const DRIVE_LIMITS = ["phone.stop_minutes", "phone.walk_minutes"];
const PROXY_EVERYTHING = "settings_page.proxy_everything";
function needsOk(input) {
  if (input.name === PROXY_EVERYTHING) return input.checked && input.dataset.saved !== "true";
  if (input.name === "ntfy.phone" || input.name === "ntfy.url") return true;
  if (input.name === "helper.code_pays") return input.value === "key" && input.dataset.saved !== "key";
  if (input.name === "usage.pounds_per_dollar") {
    return Boolean(helper && helper.set_up) && Number(input.value) < Number(input.dataset.saved);
  }
  const loosens = input.name.startsWith("approvals.")
    || HELPER_LIMITS.includes(input.name) || DRIVE_LIMITS.includes(input.name);
  return loosens && Number(input.value) > Number(input.dataset.saved);
}

// The settings form, which is only the save bar: what a change in any setting does to it,
// and saving them all.
function setUpSettings() {
  // At the document, as an input drawn outside the form is part of it only by its form
  // attribute: its events don't pass through the form.
  for (const happened of ["input", "change"]) {
    document.addEventListener(happened, (event) => {
      if (!event.target.getAttribute || event.target.getAttribute("form") !== "settings") return;
      showCodeLimits();
      countChanges();
      showNight();
    });
  }
  const form = document.getElementById("settings");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const changed = countChanges();
    if (!changed.length) return;
    const changes = Object.fromEntries(
      changed.map((input) => [input.name, input.type === "checkbox" ? input.checked : input.value]));
    // Raising a setting which loosens what Nova is held to needs his OK, which the save waits for.
    const raised = changed.some(needsOk);
    // What this page itself may do is asked again before it's drawn, not taken from the look just before.
    if (PROXY_EVERYTHING in changes) loginFresh = false;
    // Said once: in the bar, which stays beside Restart Nova, or with what's still unsaved after a failure;
    // in a toast only when the bar goes, everything used straight away.
    const result = await whileAsking(document.getElementById("unsaved"), raised ? checkWords() : null,
      () => change("/api/settings", { changes }, load, raised ? approvalWithin() : CHANGE_WITHIN,
                   (answer) => answer.success && !answer.restart_needed), countChanges);
    if (result.success) {
      for (const input of changed) input.dataset.saved = valueOf(input);
      offerRestart = Boolean(result.restart_needed);
      restartSaid = result.message || "Saved. Some of it is used once Nova restarts.";
      countChanges();
      // The bar gone, a focus which was in it - or which the save button let go of as it was
      // turned off - would drop to the page's body: it goes where reading carries on instead.
      // Saved with Enter in a field, the field keeps it.
      const held = document.activeElement;
      if (form.hidden && (!held || held === document.body || form.contains(held))) {
        const open = openSectionId();
        document.getElementById(open ? `${open}-title` : "find").focus({ preventScroll: true });
      }
    } else {
      // In the save bar, which stays while the changes are still unsaved.
      const unsaved = document.getElementById("unsaved");
      unsaved.textContent = result.message || "That didn't work.";
      unsaved.classList.add("bad");
    }
  });
}

document.addEventListener("DOMContentLoaded", () => {
  setUpList();
  drawSky();
  followSaveBar();
  setUpSettings();
  setUpClean();
  let resized = null;
  window.addEventListener("resize", () => {
    clearTimeout(resized);
    resized = setTimeout(drawSky, 200);
  });
  tick();

  // A satellite is added the one way from either of the two places which can: the name in that place's
  // box, the one ask of Nova, and its password shown once in the place which asked.
  const addsSatellite = (form, box, show) => document.getElementById(form).addEventListener("submit", async (event) => {
    event.preventDefault();
    const field = document.getElementById(box);
    const name = field.value.trim();
    if (!name) return;
    const result = await change("/api/satellites/add", { name });
    if (result.success && result.password) {
      field.value = "";
      show(name, result.password);
    }
  });
  addsSatellite("add-satellite", "satellite-name", (name, password) => showPassword(name, password, true));
  addsSatellite("setup-add", "setup-name", showSetUpPassword);
  // Copied from the panel's own text, the only place it's kept. Without the clipboard
  // - which a browser only offers over HTTPS - it's selected, to be copied from there.
  const copiesPassword = (button, text) => {
    const copy = document.getElementById(button);
    copy.addEventListener("click", async () => {
      const shown = document.getElementById(text);
      try {
        await navigator.clipboard.writeText(shown.textContent);
        copy.textContent = "Copied";
      } catch (error) {
        const range = document.createRange();
        range.selectNodeContents(shown);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        toast("Couldn't copy it, so it's selected - copy it from there.", false);
      }
    });
  };
  copiesPassword("password-copy", "password-text");
  copiesPassword("setup-password-copy", "setup-password-text");
  document.getElementById("password-close").addEventListener("click", closePassword);
  document.getElementById("setup-password-close").addEventListener("click", closeSetUpPassword);
  document.getElementById("setup-to-satellites").addEventListener("click", () => openSection("satellites"));
  if (window.novaPhone) {
    window.novaPhone.onmessage = heardFromApp;
    document.getElementById("this-phone-go").addEventListener("click", addThisPhone);
  }

  document.getElementById("add-display").addEventListener("submit", async (event) => {
    event.preventDefault();
    const field = document.getElementById("add-display-name");
    const name = field.value.trim();
    if (!name) return;
    displayKeyComing = true;
    try {
      // Always with its satellite - null for the default's.
      const satellite = document.getElementById("add-display-satellite").value || null;
      const result = await change("/api/displays/add", { display: { name, satellite } });
      if (result.success && result.key) {
        // The satellite too, which left chosen would count as half done and hold back an update reload.
        document.getElementById("add-display").reset();
        showDisplayKey(result.display.name, result, true);
      }
    } finally {
      displayKeyComing = false;
    }
  });
  // As a satellite's password: copied from the panel's own text, or selected there.
  const copyKey = document.getElementById("display-key-copy");
  copyKey.addEventListener("click", async () => {
    const shown = document.getElementById("display-key-text");
    try {
      await navigator.clipboard.writeText(shown.textContent);
      copyKey.textContent = "Copied";
    } catch (error) {
      const range = document.createRange();
      range.selectNodeContents(shown);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      toast("Couldn't copy it, so it's selected - copy it from there.", false);
    }
  });
  document.getElementById("display-key-close").addEventListener("click", closeDisplayKey);
  document.getElementById("renew-name").addEventListener("input", () => {
    document.getElementById("renew-go").disabled = document.getElementById("renew-name").value !== renewing;
  });
  document.getElementById("renew-panel").addEventListener("submit", (event) => {
    event.preventDefault();
    giveNewPassword();
  });
  document.getElementById("renew-cancel").addEventListener("click", cancelRenew);
  // From a password just made under Satellites to what is run on the new machine. The panel is left open:
  // the password is shown only the once, and is wanted again when its set-up asks.
  document.getElementById("password-steps").addEventListener("click", () => openSection("setup"));
  document.getElementById("renew-panel").addEventListener("keydown", (event) => {
    if (event.key === "Escape") cancelRenew();
  });

  document.getElementById("problems-all").addEventListener("click", () => {
    allProblems = !allProblems;
    showProblems();
  });

  document.getElementById("add-alarm").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target;
    const result = await change("/api/alarms", { time: form.time.value, repeat: form.repeat.value });
    if (result.success) form.reset();
  });

  const restart = () => {
    if (confirm("Restart Nova now? It takes about half a minute.")) change("/api/restart");
  };
  document.getElementById("restart-button").addEventListener("click", restart);
  document.getElementById("restart-now").addEventListener("click", restart);

  // Gone as it's pressed, so it can't be pressed twice - back at the quick check
  // once Nova's answered, if anything's still ringing.
  const stop = document.getElementById("stop");
  stop.addEventListener("click", async () => {
    stop.hidden = true;
    stopping = true;
    try {
      await change("/api/stop", {}, async () => {
        stopping = false;
        await live();
      });
    } finally {
      // Whatever happened, so Stop can't stay away for good.
      stopping = false;
    }
  });

  // Put back as Nova last had it if the change didn't work - even with Nova out of
  // reach, when the page can't be shown afresh.
  document.getElementById("mute").addEventListener("change", async (event) => {
    const result = await change("/api/mute", { muted: event.target.checked });
    if (!result.success) showMuted();
  });

  const cover = document.getElementById("cover");
  cover.addEventListener("load", () => (cover.hidden = false));
  cover.addEventListener("error", () => (cover.hidden = true));
  document.getElementById("play-pause").addEventListener("click", () =>
    playMusic({ action: music && music.now && music.now.playing ? "pause" : "play" }));
  document.getElementById("previous").addEventListener("click", () => playMusic({ action: "previous" }));
  document.getElementById("next").addEventListener("click", () => playMusic({ action: "skip" }));
  document.getElementById("spotify-start").addEventListener("click", () => startSignIn("spotify"));
  document.getElementById("spotify-finish").addEventListener("submit", (event) => {
    event.preventDefault();
    finishSignIn("spotify", loadMusic);
  });
  document.getElementById("google-start").addEventListener("click", () => startSignIn("google"));
  document.getElementById("google-finish").addEventListener("submit", (event) => {
    event.preventDefault();
    finishSignIn("google", loadCalendars);
  });
  document.getElementById("new-events-calendar").addEventListener("change", (event) =>
    changeCalendar("/api/calendars/new-events", { id: event.target.value }));
  document.getElementById("weather-entity").addEventListener("change", (event) =>
    changeHomeChoice("/api/weather", { id: event.target.value }));
  document.getElementById("play-something").addEventListener("submit", async (event) => {
    event.preventDefault();
    const query = event.target.query;
    if (!query.value.trim()) return;
    const result = await playMusic({ action: "play", query: query.value }, true);
    if (result.success) query.value = "";
  });

  document.getElementById("new-routine").addEventListener("click", () => openEditor(null));
  document.getElementById("cancel-routine").addEventListener("click", closeEditor);
  document.getElementById("routine-editor").addEventListener("submit", async (event) => {
    event.preventDefault();
    const field = (id) => document.getElementById(id).value;
    // With the choice hidden, a routine is saved as it was - not dropped to the default.
    // That's one satellite at most, so a satellite since removed goes to the default,
    // where Nova moves its routines anyway, rather than being refused with no choice
    // shown to change it.
    const kept = editing && satellites.some((satellite) => satellite.name === editing.satellite)
      ? editing.satellite : "";
    const runsOn = document.getElementById("routine-satellite-field").hidden && editing
      ? kept : field("routine-satellite");
    const routine = { id: editing ? editing.id : undefined, name: field("routine-name"), phrases: field("routine-phrases"),
                      at: field("routine-at"), repeat: field("routine-repeat"), steps: field("routine-steps"),
                      satellite: runsOn };
    const result = await change("/api/routines", { routine });
    if (result.success) closeEditor();
  });
  document.getElementById("delete-routine").addEventListener("click", removeRoutine);

  document.getElementById("login").addEventListener("submit", logIn);
  document.getElementById("log-out").addEventListener("click", logOut);
  document.getElementById("log-out-everywhere").addEventListener("click", () => {
    if (confirm("Log out every device which logged in with the page password?")) {
      change("/api/logout-everywhere", {}, checkLogin);
    }
  });

  setUpFindSongs();
  setUpUpdates();
  every(stateEvery, load);
  every(LIVE_EVERY, live);
  every(MUSIC_EVERY, loadMusic);
  every(HOME_EVERY, loadHome);
  every(BATTERIES_EVERY, loadBatteries);
  every(FOOTBALL_EVERY, loadFootball);
  every(HELPER_EVERY, loadHelper);
  every(cleanEvery, loadClean);
  every(CALENDARS_EVERY, loadCalendars);
  every(HOME_CHOICES_EVERY, loadHomeChoices);
  every(APPROVALS_EVERY, loadApprovals);
  document.getElementById("add-passkey").addEventListener("submit", addPasskey);
  document.getElementById("also-send-box").addEventListener("change", (event) =>
    changeBattery("/api/batteries/also", { on: event.target.checked }));
  // Home Assistant has to look the team up, which is usually a few seconds and can take up
  // to about a minute, so the button is off until it has answered. The name stays in the box
  // if it didn't work, to be put right.
  document.getElementById("follow-team").addEventListener("submit", async (event) => {
    event.preventDefault();
    const field = document.getElementById("follow-name");
    const button = event.target.querySelector("button");
    const name = field.value.trim();
    if (!name) return;
    button.disabled = true;
    try {
      const result = await changeFootball("/api/football/follow", { name });
      if (result.success) field.value = "";
    } finally {
      button.disabled = false;
    }
  });
  // Each of the above waits, locked, until this says the page may be shown.
  checkLogin();
});
