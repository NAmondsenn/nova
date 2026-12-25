// The phone's approval page - see voice_assistant/web/approve.js and approve.html.
//
// The script is run in a context of its own over a small stand-in for the page, as the settings
// page's is in settings_sections.test.mjs: just enough of the DOM, the address, a fetch which
// answers as Nova would and a passkey prompt which answers as the phone would. Only small
// strings, numbers and booleans are compared, never the stand-in's nodes.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const SCRIPT = readFileSync(new URL("../../voice_assistant/web/approve.js", import.meta.url), "utf8");
// Its base64url helpers, loaded before it as the page loads them.
const BASE64URL = readFileSync(new URL("../../voice_assistant/web/base64url.js", import.meta.url), "utf8");
const HTML = readFileSync(new URL("../../voice_assistant/web/approve.html", import.meta.url), "utf8");
const STYLE = readFileSync(new URL("../../voice_assistant/web/settings.css", import.meta.url), "utf8");

const ID = "0123456789abcdef0123456789abcdef";

// An element, as far as the page's script uses one.
class Node {
  constructor(tag) {
    this.tag = tag;
    this.text = "";
    this.children = [];
    this.hidden = false;
    this.disabled = false;
    this.listeners = {};
    this.dataset = {};
  }

  get textContent() {
    return this.text + this.children.map((child) => child.textContent).join("");
  }

  set textContent(value) {
    this.text = String(value);
    this.children = [];
  }

  addEventListener(kind, listener) {
    (this.listeners[kind] ||= []).push(listener);
  }

  // Each of the listeners for a click, waited for.
  click() {
    return Promise.all((this.listeners.click || []).map((listener) => listener()));
  }
}

const bytes = (...values) => Uint8Array.from(values).buffer;

// Lets everything the page has started run: its fetches answer at once, so a few turns are enough.
const settle = async () => {
  for (let turn = 0; turn < 20; turn += 1) await new Promise((done) => setImmediate(done));
};

// The page's clock and timers, moved by hand: `step(ms)` runs each timer due on the way, in turn.
function handClock() {
  const clock = { now: 1_800_000_000_000, timers: [], next: 1 };
  clock.setTimeout = (run, ms = 0) => {
    clock.timers.push({ id: clock.next, at: clock.now + Math.max(0, ms), run });
    return clock.next++;
  };
  clock.clearTimeout = (id) => {
    clock.timers = clock.timers.filter((each) => each.id !== id);
  };
  clock.step = async (ms) => {
    const end = clock.now + ms;
    for (;;) {
      clock.timers.sort((a, b) => a.at - b.at);
      if (!clock.timers.length || clock.timers[0].at > end) break;
      const due = clock.timers.shift();
      clock.now = due.at;
      due.run();
      await settle();
    }
    clock.now = end;
  };
  return clock;
}

// The script over a stand-in page at `path`, with Nova saying `request` of it and the phone's
// passkey prompt doing `prompt` (a function of the options it was given). What Nova says of the
// request can be changed as it goes, through the `nova` handed back.
// `protocol` is the page's, and `passkeys` false is a browser with no passkeys at all.
async function page({ path = `/approve/${ID}`, search = "", request = null, prompt = null, down = false, out = false,
                      protocol = "https:", passkeys = true } = {}) {
  const nodes = new Map();
  const listeners = [];
  const document = {
    visibilityState: "visible",
    getElementById(id) {
      if (!nodes.has(id)) nodes.set(id, new Node("div"));
      return nodes.get(id);
    },
    addEventListener(kind, listener) {
      if (kind === "visibilitychange") listeners.push(listener);
    },
  };
  // The phone going to another app and back: the page hidden, then at the front again.
  const toFront = async () => {
    for (const state of ["hidden", "visible"]) {
      document.visibilityState = state;
      listeners.forEach((listener) => listener());
      await settle();
    }
  };
  const clock = handClock();
  const asked = [];
  const posted = [];
  const answers = { "/api/approvals/answer": { success: true, message: "Approved." },
                    "/api/approvals/refuse": { success: true, message: "Refused." } };
  // `down`: Nova can't be reached at all, as when the phone is off the tailnet. `out`: this phone's login
  // at the password address has ended, so Nova refuses it all.
  const nova = { request, down, out };
  const answer = (body) => (nova.out ? { ok: false, status: 401, json: async () => ({ success: false, message: "Log in first." }) }
    : { ok: true, status: 200, json: async () => body });
  const prompts = [];
  const context = vm.createContext({
    document,
    location: { pathname: path, search, protocol },
    isSecureContext: protocol === "https:",
    ...(passkeys ? { PublicKeyCredential: class PublicKeyCredential {} } : {}),
    console,
    atob,
    btoa,
    setTimeout: clock.setTimeout,
    clearTimeout: clock.clearTimeout,
    Date: { now: () => clock.now },
    navigator: !passkeys ? {} : {
      credentials: {
        async get(options) {
          prompts.push(options);
          return prompt(options);
        },
      },
    },
    async fetch(url, options = {}) {
      if (nova.down) throw new TypeError("Failed to fetch");
      if (options.method === "POST") {
        posted.push({ url, headers: options.headers, body: JSON.parse(options.body) });
        return answer(answers[url]);
      }
      asked.push(url);
      return answer(nova.request);
    },
  });
  vm.runInContext(BASE64URL, context, { filename: "base64url.js" });
  vm.runInContext(SCRIPT, context, { filename: "approve.js" });
  await context.NovaApprove.ready;
  const node = (id) => document.getElementById(id);
  return { context, node, asked, posted, prompts, answers, nova, clock, toFront,
           // How long the page says is left, if it says.
           left: () => (node("left").hidden ? "" : node("left").textContent),
           // The heading's words.
           heading: () => node("title").textContent,
           // How the heading is drawn: "good", "bad", or undefined while it only asks.
           mood: () => node("approve-title").dataset.mood,
           // What the page shows, in words: the description if shown, the buttons if shown, and what it said.
           shows: () => [node("description").hidden ? "" : node("description").textContent,
                         node("buttons").hidden ? "" : "buttons", node("said").hidden ? "" : node("said").textContent]
             .filter(Boolean).join(" | ") };
}

const SIGNED = () => ({ id: "AQID", rawId: bytes(1, 2, 3),
                        response: { clientDataJSON: bytes(1), authenticatorData: bytes(2), signature: bytes(3) } });

const OPEN = { state: "open", description: "Remove 'Dentist', Tue 25 Nov 10:00", challenge: "AAEC_w",
               credentials: ["AQID", "BAUG"], rp_id: "nova.example.ts.net" };

test("the id is read from the path", () => {
  const context = vm.createContext({ atob, btoa, document: undefined });
  vm.runInContext(BASE64URL, context);
  vm.runInContext(SCRIPT, context);
  const { idFromPath, b64urlToBytes } = context.NovaApprove;
  // base64url.js's own, handed on.
  assert.equal(b64urlToBytes, context.NovaBase64url.b64urlToBytes);
  assert.equal(idFromPath(`/approve/${ID}`), ID);
  for (const path of ["/approve/", `/approve/${ID}/`, `/approve/${ID}0`, `/approve/${ID.toUpperCase()}`,
                      `/approve/${ID.slice(1)}`, `/other/approve/${ID}`, "/", "", null, undefined]) {
    assert.equal(idFromPath(path), null, String(path));
  }
});

test("an open request shows its description and both buttons", async () => {
  const shown = await page({ request: { ...OPEN, description: "<b>Remove</b> 'Dentist'" } });
  assert.deepEqual(shown.asked, [`/api/approvals/request?id=${ID}`]);
  // As text, never as markup.
  assert.equal(shown.shows(), "<b>Remove</b> 'Dentist' | buttons");
  assert.equal(shown.heading(), "Approve?");
  assert.equal(shown.node("approve").disabled, false);
  assert.equal(shown.node("refuse").disabled, false);
});

test("approving posts the assertion as base64url with the page's header", async () => {
  const shown = await page({
    request: OPEN,
    prompt: () => ({ id: "AQID", rawId: bytes(1, 2, 3), type: "public-key",
                     response: { clientDataJSON: bytes(123, 125), authenticatorData: bytes(5, 6, 7, 250),
                                 signature: bytes(48, 69, 2, 33, 254) } }),
  });
  await shown.node("approve").click();
  // The passkey prompt, for this request's challenge and his passkeys, needing his fingerprint or PIN.
  const asked = JSON.parse(JSON.stringify(shown.prompts[0].publicKey, (key, value) =>
    (value && value.byteLength !== undefined ? Array.from(new Uint8Array(value)) : value)));
  assert.deepEqual(asked, { challenge: [0, 1, 2, 255], rpId: "nova.example.ts.net",
                            allowCredentials: [{ type: "public-key", id: [1, 2, 3] }, { type: "public-key", id: [4, 5, 6] }],
                            userVerification: "required", timeout: 120000 });
  assert.equal(shown.posted.length, 1);
  const { url, headers, body } = shown.posted[0];
  assert.equal(url, "/api/approvals/answer");
  assert.equal(headers["X-Nova"], "page");
  assert.equal(headers["Content-Type"], "application/json");
  assert.deepEqual(body, { id: ID, credential_id: "AQID", client_data: "e30", authenticator_data: "BQYH-g",
                           signature: "MEUCIf4" });
  assert.equal(shown.shows(), "Remove 'Dentist', Tue 25 Nov 10:00 | Nova is doing it now. You can close this page.");
  assert.equal(shown.heading(), "Approved");
});

test("refusing posts the id alone, with no passkey asked for", async () => {
  const shown = await page({ request: OPEN });
  await shown.node("refuse").click();
  assert.equal(shown.prompts.length, 0);
  assert.deepEqual(shown.posted.map((one) => [one.url, one.headers["X-Nova"], JSON.stringify(one.body)]),
                   [["/api/approvals/refuse", "page", JSON.stringify({ id: ID })]]);
  assert.equal(shown.shows(), "Remove 'Dentist', Tue 25 Nov 10:00 | Nova won't do it. You can close this page.");
  assert.equal(shown.heading(), "Refused");
});

// What Recent approvals on the settings page calls each ending, and the line under it here.
const ENDINGS = {
  approved: ["answered", "Approved", "Already answered, so Nova went ahead. You can close this page."],
  refused: ["answered", "Refused", "Already answered, so Nova won't do it. You can close this page."],
  timeout: ["expired", "No answer", "This ran out, so nothing was done. Ask Nova again if you still want it."],
  unreached: ["expired", "Couldn't reach your phone",
              "Nova couldn't send this to your phone, so it stopped waiting and nothing was done. Ask again if you still want it."],
  stopped: ["expired", "Nova restarted",
            "Nova restarted before it was answered, so nothing was done. Ask again if you still want it."],
  no_way: ["expired", "No way to approve", "Nothing could approve this, so nothing was done."],
};

test("a request already ended shows what it was for, under how it ended as Recent approvals names it", async () => {
  for (const [outcome, [state, heading, line]] of Object.entries(ENDINGS)) {
    const shown = await page({ request: { state, outcome, description: "Remove 'Dentist'", credentials: [], rp_id: null } });
    assert.equal(shown.heading(), heading, outcome);
    assert.equal(shown.shows(), `Remove 'Dentist' | ${line}`, outcome);
  }
  // An ending this page doesn't know yet still says it's over, with no buttons.
  const other = await page({ request: { state: "expired", outcome: "new", description: "Remove 'Dentist'", credentials: [] } });
  assert.equal(other.heading(), "Closed");
  assert.equal(other.shows(), "Remove 'Dentist' | This can't be answered any more. You can close this page.");
});

test("a request Nova doesn't know, or an address which is no request's, says there's no such request", async () => {
  const line = "The link may be broken, or the request ended over an hour ago or before Nova restarted.";
  const unknown = await page({ request: { state: "unknown", description: "", credentials: [], rp_id: null } });
  assert.equal(unknown.heading(), "No such request");
  assert.equal(unknown.shows(), line);
  // Nor is Nova asked of an address which is no request's.
  const nowhere = await page({ path: "/approve/nonsense" });
  assert.deepEqual(nowhere.asked, []);
  assert.equal(nowhere.heading(), "No such request");
  assert.equal(nowhere.shows(), line);
});

test("an answer not taken is drawn as Nova says the request is now, whatever the answer's words", async () => {
  // Answered at the PC while the page was open: the page asks again and says how it ended.
  const late = await page({ request: OPEN, prompt: SIGNED });
  late.answers["/api/approvals/answer"] = { success: false, message: "Something Nova says." };
  late.nova.request = { state: "answered", outcome: "refused", description: OPEN.description, credentials: [] };
  await late.node("approve").click();
  assert.equal(late.heading(), "Refused");
  assert.equal(late.shows(), "Remove 'Dentist', Tue 25 Nov 10:00 | Already answered, so Nova won't do it. You can close this page.");
  // Run out before Refuse was tapped.
  const run = await page({ request: OPEN });
  run.answers["/api/approvals/refuse"] = { success: false, message: "Something Nova says." };
  run.nova.request = { state: "expired", outcome: "timeout", description: OPEN.description, credentials: [] };
  await run.node("refuse").click();
  assert.equal(run.heading(), "No answer");
  assert.equal(run.shows().startsWith("Remove 'Dentist', Tue 25 Nov 10:00 | This ran out"), true, run.shows());
  // Still open: what Nova said, with the buttons, under a heading which says it wasn't done.
  const open = await page({ request: OPEN });
  open.answers["/api/approvals/refuse"] = { success: false, message: "That passkey can't answer this." };
  await open.node("refuse").click();
  assert.equal(open.heading(), "Not refused yet");
  assert.equal(open.shows(), "Remove 'Dentist', Tue 25 Nov 10:00 | buttons | That passkey can't answer this.");
});

test("Nova out of reach is said, as the page opens and as it answers", async () => {
  const down = await page({ request: OPEN, down: true });
  assert.equal(down.heading(), "Couldn't reach Nova");
  assert.equal(down.shows(), "Open the notification again in a moment.");
  const shown = await page({ request: OPEN, prompt: SIGNED });
  shown.nova.down = true;
  await shown.node("approve").click();
  assert.equal(shown.heading(), "Not approved yet");
  assert.equal(shown.shows(), "Remove 'Dentist', Tue 25 Nov 10:00 | buttons | Couldn't reach Nova. Try again in a moment.");
  await shown.node("refuse").click();
  assert.equal(shown.heading(), "Not refused yet");
  assert.equal(shown.shows(), "Remove 'Dentist', Tue 25 Nov 10:00 | buttons | Couldn't reach Nova. Try again in a moment.");
});

test("a phone whose login has ended is told to log in, with the way there, and never asked for a passkey", async () => {
  const line = "Log in to Nova on this phone, then open the notification again.";
  const out = await page({ request: OPEN, prompt: SIGNED, search: "?go=1", out: true });
  assert.equal(`${out.heading()}|${out.shows()}|${out.node("log-in").hidden}`, `Log in first|${line}|false`);
  assert.equal(out.prompts.length, 0);
  assert.equal(HTML.includes(`<p class="said" id="log-in" hidden><a href="/">Log in</a></p>`), true);
  // One which ends while the page is open is told so at the answer, which was not taken.
  const ended = await page({ request: OPEN });
  assert.equal(ended.node("log-in").hidden, true);
  ended.nova.out = true;
  await ended.node("refuse").click();
  assert.equal(`${ended.heading()}|${ended.node("buttons").hidden}|${ended.node("log-in").hidden}`, "Log in first|true|false");
});

test("the heading is drawn good for a yes, bad for a refusal or a failure, and plain while it asks", async () => {
  const asking = await page({ request: OPEN, prompt: SIGNED });
  assert.equal(asking.mood(), undefined);
  await asking.node("approve").click();
  assert.equal(asking.mood(), "good");
  for (const outcome of ["refused", "timeout", "unreached", "stopped", "no_way", "new"]) {
    const ended = await page({ request: { state: "expired", outcome, description: "x", credentials: [] } });
    assert.equal(ended.mood(), "bad", outcome);
  }
  assert.equal((await page({ request: { state: "answered", outcome: "approved", description: "x" } })).mood(), "good");
  assert.equal((await page({ request: { state: "unknown" } })).mood(), "bad");
  assert.equal((await page({ request: OPEN, down: true })).mood(), "bad");
  const cancelled = await page({ request: OPEN, prompt: () => { throw new Error("cancelled"); } });
  await cancelled.node("approve").click();
  assert.equal(cancelled.mood(), "bad");
  // Asking for a tap is no failure: it still only asks.
  const tap = await page({ search: "?go=1", request: OPEN, prompt: () => { throw new Error("no gesture"); } });
  assert.equal(tap.shows().endsWith("Tap Approve to continue."), true);
  assert.equal(tap.mood(), undefined);
  // Drawn bigger than the description, a yes in Nova's own light and the rest in the ember.
  const rule = (selector) => (STYLE.split(`${selector} {`)[1] || "").split("}")[0];
  assert.match(rule(".approval .heading[data-mood]"), /font-size: 30px/);
  assert.match(rule('.approval .heading[data-mood="good"] .icon'), /var\(--starlight\)/);
  assert.match(rule('.approval .heading[data-mood="bad"] .icon'), /var\(--ember\)/);
});

test("on a wide screen the masthead sits in the panel's own column, as the plans page's does", () => {
  // From 720px up only: at a phone's width both already fill the page.
  const wide = STYLE.split("@media (min-width: 720px) {\n  body.approving .masthead {")[1];
  assert.notEqual(wide, undefined);
  const rule = wide.split("}")[0];
  assert.match(rule, /max-width: 440px/);
  assert.match(rule, /margin-left: auto/);
  assert.match(rule, /margin-right: auto/);
});

test("an open request missing its description or challenge says so plainly, with no buttons", async () => {
  for (const missing of [{ description: "" }, { description: undefined }, { challenge: undefined }, { challenge: 7 }]) {
    const shown = await page({ request: { ...OPEN, ...missing } });
    assert.equal(shown.shows(), "Nova didn't send this request properly. Open the notification again.", JSON.stringify(missing));
  }
});

test("the passkeys' relying party is left out only when Nova gives none", async () => {
  const signed = () => ({ id: "AQID", rawId: bytes(1, 2, 3),
                          response: { clientDataJSON: bytes(1), authenticatorData: bytes(2), signature: bytes(3) } });
  const without = await page({ request: { ...OPEN, rp_id: null }, prompt: signed });
  await without.node("approve").click();
  assert.equal("rpId" in without.prompts[0].publicKey, false);
  const given = await page({ request: OPEN, prompt: signed });
  await given.node("approve").click();
  assert.equal(given.prompts[0].publicKey.rpId, "nova.example.ts.net");
});

test("a cancelled passkey prompt keeps the buttons", async () => {
  const shown = await page({
    request: OPEN,
    prompt: () => {
      const error = new Error("The operation either timed out or was not allowed.");
      error.name = "NotAllowedError";
      throw error;
    },
  });
  await shown.node("approve").click();
  assert.equal(shown.posted.length, 0);
  assert.equal(shown.heading(), "Not approved yet");
  assert.equal(shown.shows().startsWith("Remove 'Dentist', Tue 25 Nov 10:00 | buttons"), true, shown.shows());
  assert.equal(shown.node("approve").disabled, false);
  assert.equal(shown.node("refuse").disabled, false);
  // And a passkey which didn't check out leaves them too, to try again.
  shown.context.navigator.credentials.get = async () => ({ id: "AQID", rawId: bytes(1, 2, 3),
    response: { clientDataJSON: bytes(1), authenticatorData: bytes(2), signature: bytes(3) } });
  shown.answers["/api/approvals/answer"] = { success: false, message: "That didn't check out." };
  await shown.node("approve").click();
  assert.equal(shown.shows(), "Remove 'Dentist', Tue 25 Nov 10:00 | buttons | That didn't check out.");
});

// A prompt which fails with this DOMException name, as WebAuthn names them.
const failing = (name) => () => {
  const error = new Error(`The prompt failed: ${name}.`);
  error.name = name;
  throw error;
};

test("a cancel, a prompt run out or no passkey here are said together, as a phone can't tell them apart", async () => {
  for (const name of ["NotAllowedError", "AbortError", "UnknownError"]) {
    const shown = await page({ request: OPEN, prompt: failing(name) });
    await shown.node("approve").click();
    assert.equal(shown.heading(), "Not approved yet", name);
    assert.equal(shown.shows(), "Remove 'Dentist', Tue 25 Nov 10:00 | buttons | Try again, or Refuse. "
                 + "If no passkey was offered, open the notification on the phone your passkey is on.", name);
    assert.equal(shown.node("approve").hidden, false, name);
  }
});

// Approve gone for good, Refuse left, under "Can't approve here" and why.
const cantApprove = (shown, why) => {
  assert.equal(shown.heading(), "Can't approve here");
  assert.equal(shown.shows(), `Remove 'Dentist', Tue 25 Nov 10:00 | buttons | ${why}`);
  assert.equal(shown.node("approve").hidden, true);
  assert.equal(shown.node("refuse").hidden, false);
};

test("a page not at https, or a browser with no passkeys, says so before asking, leaving only Refuse", async () => {
  const http = await page({ search: "?go=1", request: OPEN, prompt: SIGNED, protocol: "http:" });
  assert.equal(http.prompts.length, 0);
  cantApprove(http, "Passkeys only work at the page's https address. Open the notification again to get there.");
  const none = await page({ search: "?go=1", request: OPEN, passkeys: false });
  cantApprove(none, "This browser can't use a passkey here. Open the notification on the phone your passkey is on.");
  // Refuse still works there.
  await none.node("refuse").click();
  assert.equal(none.heading(), "Refused");
});

test("a passkey added at another address is told from a cancel, and never asked for again", async () => {
  const wrong = "Your passkey was added at another address, so it can't approve here. "
    + "Open the notification again to reach the right one.";
  const shown = await page({ search: "?go=1", request: OPEN, prompt: failing("SecurityError") });
  assert.equal(shown.prompts.length, 1);
  cantApprove(shown, wrong);
  await shown.node("approve").click();
  assert.equal(shown.prompts.length, 1);
  // A browser which turns out not to do passkeys, the same way.
  const unsupported = await page({ request: OPEN, prompt: failing("NotSupportedError") });
  await unsupported.node("approve").click();
  cantApprove(unsupported, "This browser can't use a passkey here. Open the notification on the phone your passkey is on.");
});

test("an open request says how long is left in plain words, as its time runs down", async () => {
  const shown = await page({ request: { ...OPEN, seconds_left: 150 } });
  assert.equal(shown.left(), "2 minutes left to answer.");
  await shown.clock.step(31000);
  assert.equal(shown.left(), "Over a minute left to answer.");
  await shown.clock.step(60000);
  assert.equal(shown.left(), "Under a minute left to answer.");
  // Asked by nobody until the time is up.
  assert.equal(shown.asked.length, 1);
  // A Nova which says nothing of the time leaves it unsaid.
  assert.equal((await page({ request: OPEN })).left(), "");
});

test("when its time is up the page asks Nova again and says how it ended, with no passkey asked for", async () => {
  const shown = await page({ request: { ...OPEN, seconds_left: 120 }, prompt: SIGNED });
  shown.nova.request = { state: "expired", outcome: "timeout", description: OPEN.description, credentials: [] };
  await shown.clock.step(119000);
  assert.equal(shown.asked.length, 1);
  assert.equal(shown.heading(), "Approve?");
  await shown.clock.step(1000);
  assert.equal(shown.asked.length, 2);
  assert.equal(shown.heading(), "No answer");
  assert.equal(shown.shows(), "Remove 'Dentist', Tue 25 Nov 10:00 | This ran out, so nothing was done. "
               + "Ask Nova again if you still want it.");
  assert.equal(shown.left(), "");
  assert.equal(shown.prompts.length, 0);
  // Nor is Nova asked again after that.
  await shown.clock.step(600000);
  assert.equal(shown.asked.length, 2);
});

test("Approve tapped after the time is up asks Nova, not his fingerprint", async () => {
  // A phone asleep holds the page's timers back, so the page hasn't looked yet.
  const shown = await page({ request: { ...OPEN, seconds_left: 120 }, prompt: SIGNED });
  shown.nova.request = { state: "expired", outcome: "timeout", description: OPEN.description, credentials: [] };
  shown.clock.now += 130000;
  await shown.node("approve").click();
  assert.equal(shown.prompts.length, 0);
  assert.equal(shown.posted.length, 0);
  assert.equal(shown.heading(), "No answer");
});

test("back at the front, the page asks Nova again and draws an ending, or keeps what it said", async () => {
  const shown = await page({ request: { ...OPEN, seconds_left: 120 }, prompt: failing("NotAllowedError") });
  await shown.node("approve").click();
  // Still open: what was said of the try stays, with the time left as Nova says it now.
  shown.nova.request = { ...OPEN, seconds_left: 45 };
  await shown.toFront();
  assert.equal(shown.asked.length, 2);
  assert.equal(shown.heading(), "Not approved yet");
  assert.equal(shown.left(), "Under a minute left to answer.");
  // Answered at the PC meanwhile.
  shown.nova.request = { state: "answered", outcome: "approved", description: OPEN.description, credentials: [] };
  await shown.toFront();
  assert.equal(shown.heading(), "Approved");
  assert.equal(shown.shows(), "Remove 'Dentist', Tue 25 Nov 10:00 | Already answered, so Nova went ahead. "
               + "You can close this page.");
  assert.equal(shown.left(), "");
});

test("an answer being given is never redrawn under it", async () => {
  let signed;
  const prompt = () => new Promise((done) => { signed = done; });
  const shown = await page({ request: { ...OPEN, seconds_left: 30 }, prompt });
  const tapped = shown.node("approve").click();
  await settle();
  // The prompt still showing as the time runs out and the page comes to the front: nothing is asked.
  shown.nova.request = { state: "expired", outcome: "timeout", description: OPEN.description, credentials: [] };
  await shown.clock.step(31000);
  await shown.toFront();
  assert.equal(shown.asked.length, 1);
  // Its own answer then says how it ended, and the page draws that.
  shown.answers["/api/approvals/answer"] = { success: false, message: "This has run out." };
  signed(SIGNED());
  await tapped;
  assert.equal(shown.heading(), "No answer");
});

test("the page has each id the script asks for, exactly once, and loads its look from the settings page", () => {
  const asked = new Set([...SCRIPT.matchAll(/getElementById\("([^"]+)"\)/g)].map((one) => one[1]));
  assert.equal(asked.size >= 5, true);
  const wrong = [...asked].filter((id) => HTML.split(`id="${id}"`).length - 1 !== 1);
  assert.equal(wrong.join(","), "");
  // At /approve/<id>, so its files are asked for from the top.
  assert.equal(HTML.includes('<link rel="stylesheet" href="/settings.css">'), true);
  assert.equal(HTML.includes('<script src="/approve.js" defer></script>'), true);
  assert.equal(HTML.indexOf('<script src="/base64url.js" defer></script>') < HTML.indexOf('<script src="/approve.js"'), true);
  assert.equal(HTML.includes('<script src="/base64url.js" defer></script>'), true);
});

test("opened from the notification, the page approves by itself, once", async () => {
  const shown = await page({ search: "?go=1", request: OPEN, prompt: SIGNED });
  // The passkey prompt came with no tap, and its answer was sent.
  assert.equal(shown.prompts.length, 1);
  assert.deepEqual(shown.posted.map((one) => one.url), ["/api/approvals/answer"]);
  assert.equal(shown.shows(), "Remove 'Dentist', Tue 25 Nov 10:00 | Nova is doing it now. You can close this page.");
  assert.equal(shown.heading(), "Approved");
  // Refuse is never done by itself.
  assert.equal(shown.posted.some((one) => one.url === "/api/approvals/refuse"), false);
});

test("without go=1, nothing happens until Approve is tapped", async () => {
  for (const search of ["", "?go=0", "?going=1", "?x=go=1"]) {
    const shown = await page({ search, request: OPEN, prompt: SIGNED });
    assert.equal(shown.prompts.length, 0, search);
    assert.equal(shown.shows(), "Remove 'Dentist', Tue 25 Nov 10:00 | buttons", search);
  }
  const { goFrom } = (await page({ path: "/nowhere" })).context.NovaApprove;
  assert.equal(goFrom("?go=1"), true);
  assert.equal(goFrom("?a=b&go=1"), true);
  assert.equal(goFrom(undefined), false);
});

test("a browser which won't ask without a tap leaves Approve, asking for one", async () => {
  let refused = true;
  const shown = await page({
    search: "?go=1",
    request: OPEN,
    prompt: () => {
      if (refused) {
        const error = new Error("The request is not allowed without a user gesture.");
        error.name = "NotAllowedError";
        throw error;
      }
      return SIGNED();
    },
  });
  assert.equal(shown.prompts.length, 1);
  assert.equal(shown.posted.length, 0);
  assert.equal(shown.shows(), "Remove 'Dentist', Tue 25 Nov 10:00 | buttons | Tap Approve to continue.");
  assert.equal(shown.node("approve").disabled, false);
  // The tap then approves as ever.
  refused = false;
  await shown.node("approve").click();
  assert.equal(shown.shows(), "Remove 'Dentist', Tue 25 Nov 10:00 | Nova is doing it now. You can close this page.");
  assert.equal(shown.heading(), "Approved");
});

test("a request no longer open never asks for a passkey, go=1 or not", async () => {
  const shown = await page({ search: "?go=1", request: { state: "answered", outcome: "approved", description: "x",
                                                         credentials: [] }, prompt: SIGNED });
  assert.equal(shown.prompts.length, 0);
  assert.equal(shown.shows(), "x | Already answered, so Nova went ahead. You can close this page.");
});
