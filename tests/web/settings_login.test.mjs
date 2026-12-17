// Logging in to the settings page through its public address (Nginx Proxy Manager): the lock before a login,
// the login form and how it fails, a login which ends while the page is in use, and Log out and Log out
// everywhere - see voice_assistant/web/settings.js and settings_standin.mjs for the stand-in page.

import assert from "node:assert/strict";
import { test } from "node:test";

import { DIRECT, STATE, Status, made, page } from "./settings_standin.mjs";

// What /api/login-state says through the proxy: logged in or not, with the page password set.
const NPM = { route: "npm", logged_in: false, password_set: true, page: "one" };
const IN = { ...NPM, logged_in: true };

// The page with the login form as the HTML has it, hidden until it's wanted; set up as at its load if `wired`.
async function withLogin(login, { wired = false, answers = {} } = {}) {
  const shown = page({ wired, answers: { "/api/login-state": login, ...answers } });
  const form = shown.node("login");
  form.append(made("input", { id: "login-password", type: "password" }), made("button", { type: "submit" }));
  for (const id of ["login", "login-first", "login-said", "log-out"]) shown.node(id).hidden = true;
  if (wired) await shown.wire();
  return shown;
}

// The form sent with the password given, as the page's own submit does.
async function logIn(shown, password) {
  shown.node("login-password").value = password;
  await shown.context.logIn({ target: shown.node("login"), preventDefault() {} });
}

const locked = (shown) => shown.body.classes.has("locked");
const said = (shown) => (shown.node("login-said").hidden ? "" : shown.node("login-said").textContent);

test("through the proxy with no login only the form is shown, with the focus in it, and Nova is asked nothing else", async () => {
  const shown = await withLogin(NPM);
  await shown.context.load();
  assert.equal(locked(shown), true);
  assert.equal(shown.node("login").hidden, false);
  assert.equal(shown.node("login-first").hidden, true);
  assert.equal(shown.focused().id, "login-password");
  assert.equal(shown.asked.join("|"), "GET /api/login-state");
  // With no page password set yet, there's no form: only where to set one.
  const first = await withLogin({ ...NPM, password_set: false });
  await first.context.load();
  assert.equal(first.node("login").hidden, true);
  assert.equal(first.node("login-first").hidden, false);
});

test("at the Tailscale address there's no lock and no Log out", async () => {
  const shown = await withLogin(DIRECT);
  await shown.context.load();
  assert.equal(locked(shown), false);
  assert.equal(shown.node("login").hidden, true);
  assert.equal(shown.node("log-out").hidden, true);
  assert.equal(shown.asked.join("|"), "GET /api/login-state|GET /api/state");
});

test("a password which works unlocks the page, and is gone from the field as it's sent", async () => {
  const shown = await withLogin(NPM);
  await shown.context.load();
  shown.given["/api/login"] = () => {
    shown.given["/api/login-state"] = IN;
    return { success: true, message: "Logged in." };
  };
  await logIn(shown, "made-up-password");
  assert.equal(shown.sentTo("/api/login")[0].password, "made-up-password");
  assert.equal(shown.holds("made-up-password"), false);
  assert.equal(locked(shown), false);
  assert.equal(shown.node("login").hidden, true);
  assert.equal(shown.node("log-out").hidden, false);
  // An empty field sends nothing.
  await logIn(shown, "");
  assert.equal(shown.sentTo("/api/login").length, 1);
});

test("the form's failures each say what went wrong under it, with the field empty and the focus back in it", async () => {
  const failed = async (answers, down = false) => {
    const shown = await withLogin(NPM);
    await shown.context.load();
    Object.assign(shown.given, answers);
    shown.down = down;
    await logIn(shown, "made-up-password");
    assert.equal(locked(shown), true);
    assert.equal(shown.node("login-password").value, "");
    assert.equal(shown.focused().id, "login-password");
    assert.equal(shown.node("login").querySelector("button").disabled, false);
    return said(shown);
  };
  // Refused, in Nova's own words.
  assert.equal(await failed({ "/api/login": { success: false, message: "That isn't the page password." } }),
               "That isn't the page password.");
  // Nova out of reach.
  assert.equal(await failed({}, true), "Couldn't reach Nova.");
  // Logged in, but the browser sent no login back, so Nova still says there's none.
  assert.equal(await failed({ "/api/login": { success: true, message: "Logged in." } }),
               "Logged in, but this browser didn't keep it - check it's the https:// address, with cookies allowed.");
  // Logged in, but Nova couldn't be asked again to show the page.
  assert.equal(await failed({ "/api/login": { success: true, message: "Logged in." }, "/api/login-state": null }),
               "Logged in, but Nova couldn't be reached to show the page - try again in a moment.");
});

test("a login which ends while the page is in use brings the form back once, however many asks are refused", async () => {
  const shown = await withLogin(IN);
  await shown.context.load();
  assert.equal(locked(shown), false);
  // The login ended on another device: every ask is refused, and Nova now says there's no login.
  shown.given["/api/home"] = new Status(401);
  shown.given["/api/batteries"] = new Status(401);
  shown.given["/api/login-state"] = NPM;
  const before = shown.asked.length;
  await Promise.all([shown.context.loadHome(), shown.context.loadBatteries()]);
  assert.equal(locked(shown), true);
  assert.equal(shown.node("login").hidden, false);
  assert.equal(shown.asked.slice(before).filter((one) => one === "GET /api/login-state").length, 1);
  // Not taken from where the user was: the focus is only put in the form when the page is first shown.
  assert.equal(shown.focused() === null, true);
});

test("a refused ask brings the form even when whether there's a login couldn't be read at the start", async () => {
  const shown = await withLogin(null, { answers: { "/api/home": new Status(401) } });
  await shown.context.load();
  // Shown, as the page can't tell, and its asks refused.
  assert.equal(locked(shown), false);
  await shown.context.loadHome();
  assert.equal(locked(shown), true);
  assert.equal(shown.node("login").hidden, false);
});

test("Log out sends it and reloads the page, and one Nova refuses says why and leaves the page as it is", async () => {
  const shown = await withLogin(IN, { wired: true });
  await shown.context.load();
  await shown.click(shown.node("log-out"));
  assert.equal(shown.sentTo("/api/logout").length, 1);
  assert.equal(shown.reloads.length, 1);
  const refused = await withLogin(IN, { wired: true, answers: { "/api/logout": { success: false, message: "Nova couldn't log you out." } } });
  await refused.context.load();
  const before = refused.asked.length;
  await refused.click(refused.node("log-out"));
  assert.equal(refused.reloads.length, 0);
  assert.equal(refused.node("toast").textContent, "Nova couldn't log you out.");
  assert.equal(refused.since(before), "POST /api/logout|GET /api/login-state");
});

test("Log out everywhere asks first, and only then logs every device out and looks at the login again", async () => {
  const shown = await withLogin(IN, { wired: true });
  await shown.context.load();
  shown.confirming = false;
  await shown.click(shown.node("log-out-everywhere"));
  assert.equal(shown.questions.join("|"), "Log out every device which logged in with the page password?");
  assert.equal(shown.sentTo("/api/logout-everywhere").length, 0);
  shown.confirming = true;
  shown.given["/api/logout-everywhere"] = () => {
    shown.given["/api/login-state"] = NPM;
    return { success: true, message: "Every device is logged out." };
  };
  const before = shown.asked.length;
  await shown.click(shown.node("log-out-everywhere"));
  assert.equal(shown.since(before), "POST /api/logout-everywhere|GET /api/login-state");
  assert.equal(shown.node("toast").textContent, "Every device is logged out.");
  assert.equal(locked(shown), true);
});
