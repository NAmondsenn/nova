// Keys and passkeys on the settings page: a key set or replaced through /api/keys, whose text is never left in
// the page, and a passkey added with the phone and removed through /api/passkeys - see
// voice_assistant/web/settings.js and settings_standin.mjs for the stand-in page. The phone's passkey is
// faked as tests/web/approve.test.mjs fakes it.

import assert from "node:assert/strict";
import { test } from "node:test";

import { STATE, page } from "./settings_standin.mjs";

// Keys as /api/state gives them: one set, one not.
const KEYS = [{ name: "anthropic_api_key", label: "Claude", set: true }, { name: "tfl_app_key", label: "TfL", set: false }];

// The page with the keys drawn.
async function withKeys(keys = KEYS) {
  const shown = page({ answers: { "/api/state": { ...STATE, keys } } });
  await shown.context.load();
  return shown;
}

// A key's tile by its label, and its parts.
function tileOf(shown, label) {
  const tile = shown.node("keys").children.find((one) => one.querySelector("label").textContent === label);
  const buttons = tile.querySelectorAll("button");
  return { tile, opener: buttons[0], save: buttons[1], field: tile.querySelector("input"),
           state: tile.querySelector(".state").textContent };
}

test("each key says whether it's set, with Replace for one that is and Add for one that isn't", async () => {
  const shown = await withKeys();
  const claude = tileOf(shown, "Claude");
  const tfl = tileOf(shown, "TfL");
  assert.equal(`${claude.state}|${tfl.state}`, "Set|Not set");
  assert.equal(`${claude.opener.textContent}|${tfl.opener.textContent}`, "Replace|Add");
  assert.equal(claude.opener.getAttribute("aria-label"), "Replace the Claude key");
  assert.equal(claude.field.type, "password");
  assert.equal(claude.tile.classes.has("open"), false);
});

test("a key whose label says that it is one is called one once", async () => {
  const shown = await withKeys([{ name: "GOOGLE_PLACES_KEY", label: "Google Places key", set: false }]);
  const places = tileOf(shown, "Google Places key");
  assert.equal(places.opener.getAttribute("aria-label"), "Add the Google Places key");
  await shown.click(places.opener);
  shown.input(places.field, "made-up-places-key");
  await shown.submit(places.tile);
  assert.equal(shown.sentTo("/api/keys").map((one) => `${one.name}=${one.value}`).join("|"), "GOOGLE_PLACES_KEY=made-up-places-key");
  assert.equal(shown.holds("made-up-places-key"), false);
});

test("a key added is sent once with its name, and its text is never left in the page", async () => {
  const shown = await withKeys();
  const tfl = tileOf(shown, "TfL");
  await shown.click(tfl.opener);
  assert.equal(tfl.tile.classes.has("open"), true);
  assert.equal(tfl.opener.textContent, "Cancel");
  assert.equal(shown.focused() === tfl.field, true);
  assert.equal(tfl.save.disabled, true);
  shown.input(tfl.field, "made-up-secret");
  assert.equal(tfl.save.disabled, false);
  await shown.submit(tfl.tile);
  assert.equal(shown.sentTo("/api/keys").map((one) => `${one.name}=${one.value}`).join("|"), "tfl_app_key=made-up-secret");
  assert.equal(shown.holds("made-up-secret"), false);
  assert.equal(tfl.tile.classes.has("open"), false);
  assert.equal(tfl.save.disabled, true);
});

test("a key replaced is sent the same way, and its tile isn't drawn over while it's being put in", async () => {
  const shown = await withKeys();
  const claude = tileOf(shown, "Claude");
  await shown.click(claude.opener);
  shown.input(claude.field, "made-up-new");
  // Nova looked at meanwhile, saying another key is set now: what's typed stays where it is.
  shown.given["/api/state"] = { ...STATE, keys: KEYS.map((one) => ({ ...one, set: true })) };
  await shown.context.load();
  assert.equal(tileOf(shown, "TfL").state, "Not set");
  assert.equal(claude.field.value, "made-up-new");
  await shown.submit(claude.tile);
  assert.equal(shown.sentTo("/api/keys").map((one) => `${one.name}=${one.value}`).join("|"), "anthropic_api_key=made-up-new");
  assert.equal(shown.holds("made-up-new"), false);
  // The look the change asks for draws the keys as Nova has them now.
  assert.equal(tileOf(shown, "TfL").state, "Set");
});

test("a key's field is emptied as it's closed, by Cancel or Escape, with nothing sent", async () => {
  const shown = await withKeys();
  const claude = tileOf(shown, "Claude");
  await shown.click(claude.opener);
  shown.input(claude.field, "made-up-half");
  await shown.click(claude.opener);
  assert.equal(claude.tile.classes.has("open"), false);
  assert.equal(shown.holds("made-up-half"), false);
  await shown.click(claude.opener);
  shown.input(claude.field, "made-up-half");
  shown.press(claude.field, "Escape");
  assert.equal(shown.holds("made-up-half"), false);
  assert.equal(shown.focused() === claude.opener, true);
  // A field of spaces alone sends nothing.
  await shown.click(claude.opener);
  shown.input(claude.field, "   ");
  assert.equal(claude.save.disabled, true);
  await shown.submit(claude.tile);
  assert.equal(shown.sentTo("/api/keys").length, 0);
});

// Bytes, as the browser gives a passkey's parts.
const bytes = (...values) => new Uint8Array(values);

// What /api/approvals says: the passkeys given, no satellite which can approve, nothing asked yet.
const approvals = (passkeys) => ({ passkeys, satellites: [], trusted_until: null, recent: [] });

// What /api/passkeys/begin says: the challenge and the user, base64url, and a passkey to leave out.
const BEGUN = { success: true, challenge: "AAEC_w", user_id: "BAUG", rp_id: "nova.example.ts.net", exclude: ["AQID"] };

// The page in a browser which can make a passkey, the phone making each with `made` and the options kept.
function withPasskeys(made, passkeys = []) {
  const options = [];
  const shown = page({
    passkeys: true,
    navigator: { credentials: { async create(asked) {
      options.push(asked.publicKey);
      return made();
    } } },
    answers: { "/api/approvals": approvals(passkeys), "/api/passkeys/begin": BEGUN },
  });
  return { shown, options };
}

// A passkey the phone made, with the parts Nova keeps.
const MADE = () => ({ rawId: bytes(1, 2, 3), response: { clientDataJSON: bytes(123, 125),
                                                         getAuthenticatorData: () => bytes(5, 6, 7, 250),
                                                         getPublicKey: () => bytes(9, 8),
                                                         getPublicKeyAlgorithm: () => -7 } });

const addPasskey = (shown) => shown.context.addPasskey({ preventDefault() {} });

test("a passkey is added: Nova's challenge, the phone's passkey made, and what it made sent as base64url", async () => {
  const { shown, options } = withPasskeys(MADE);
  shown.node("passkey-name").value = " Phone ";
  await addPasskey(shown);
  assert.equal(shown.asked.filter((one) => one.startsWith("POST")).join("|"), "POST /api/passkeys/begin|POST /api/passkeys/finish");
  // The phone was asked with Nova's challenge, its name for the brain, and the passkey it has already left out.
  const [asked] = options;
  assert.equal([...asked.challenge].join(","), "0,1,2,255");
  assert.equal(`${asked.rp.id} ${[...asked.user.id].join(",")} ${asked.authenticatorSelection.userVerification}`,
               "nova.example.ts.net 4,5,6 required");
  assert.equal(asked.excludeCredentials.map((one) => [...one.id].join(",")).join("|"), "1,2,3");
  const [finish] = shown.sentTo("/api/passkeys/finish");
  assert.equal([finish.name, finish.credential_id, finish.client_data, finish.authenticator_data, finish.public_key,
                finish.algorithm].join(" "), "Phone AQID e30 BQYH-g CQg -7");
  // Then the section is looked at again, and the box is empty for the next.
  assert.equal(shown.asked.at(-1), "GET /api/approvals");
  assert.equal(shown.node("passkey-name").value, "");
  assert.equal(shown.node("add-passkey-go").disabled, false);
});

test("a passkey the phone didn't make, or has already, says so and sends Nova nothing more", async () => {
  for (const [name, said] of [["NotAllowedError", "No passkey was added."], ["InvalidStateError", "That passkey is added already."]]) {
    const { shown } = withPasskeys(() => {
      throw Object.assign(new Error("made up"), { name });
    });
    shown.node("passkey-name").value = "Phone";
    await addPasskey(shown);
    assert.equal(shown.node("toast").textContent, said);
    assert.equal(shown.sentTo("/api/passkeys/finish").length, 0);
    assert.equal(shown.node("passkey-name").value, "Phone");
  }
});

test("a passkey removed is asked about first, then sent by its id, and the section looked at again", async () => {
  const { shown } = withPasskeys(MADE, [{ id: "AQID", name: "Phone", added: 1700000000 }]);
  await shown.context.loadApprovals();
  const remove = shown.node("passkeys").children[0].querySelector("button");
  assert.equal(remove.getAttribute("aria-label"), "Remove the Phone passkey");
  shown.confirming = false;
  await shown.click(remove);
  assert.equal(shown.sentTo("/api/passkeys/remove").length, 0);
  shown.confirming = true;
  const before = shown.asked.length;
  await shown.click(remove);
  assert.equal(shown.since(before), "POST /api/passkeys/remove|GET /api/approvals");
  assert.equal(shown.sentTo("/api/passkeys/remove")[0].id, "AQID");
  assert.equal(remove.disabled, false);
});
