// Nova's settings page inside its app for Android phones: which way of adding the phone is offered, and the
// page's part of adding it - see voice_assistant/web/phone_app.js for the rules, settings.js for the page and
// settings_standin.mjs for the stand-in page. The app is a stand-in too: what it is told is kept, and it says
// only what the test has it say. Everything is made up.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

import { HTML, STATE, page, settle } from "./settings_standin.mjs";

const context = vm.createContext({});
vm.runInContext(readFileSync(new URL("../../voice_assistant/web/phone_app.js", import.meta.url), "utf8"), context);
const Phone = context.NovaPhone;

// A satellite as /api/state gives one: a phone which isn't connected, unless told otherwise. One Nova has yet to
// hear from has no machine, and Nova says all the same whether it is a phone.
const satellite = (name, fields = {}) => ({ name, spoken: name, connected: false, machine: "phone", phone: true, ...fields });
const NEW = { machine: null };
const PC = satellite("pc", { machine: "pc", phone: false, connected: true });

// What is offered, as "add phone-2" or "none", to an app added by a name, or by none, which Nova may have refused.
const offered = (satellites, name, refused = false) => {
  const found = Phone.offer(satellites, { name, refused });
  return [found.do, found.name].filter((one) => one !== undefined).join(" ");
};

test("a phone which is connected has nothing to add", () => {
  assert.equal(offered([PC, satellite("phone", { connected: true })], "phone"), "none");
  // Whatever its name, and whatever the other phones do.
  assert.equal(offered([satellite("phone"), satellite("hall", { connected: true })], "hall"), "none");
});

test("a phone which hasn't been added is, by the first name which isn't taken", () => {
  assert.equal(offered([], null), "add phone");
  assert.equal(offered([PC], null), "add phone");
  // Another phone which is connected is another phone.
  assert.equal(offered([satellite("phone", { connected: true })], null), "add phone-2");
  assert.equal(offered([satellite("phone", { connected: true }), satellite("phone-2", { connected: true })], null), "add phone-3");
  // The name can be any machine's.
  assert.equal(offered([satellite("phone", { machine: "pi", phone: false })], null), "add phone-2");
  assert.equal(offered([satellite("phone-2", { connected: true })], null), "add phone");
});

test("one which Nova hasn't refused has nothing to add, though it isn't connected this moment", () => {
  // Its link is dropped a while after the app is left, and is only just being made again as the page looks.
  assert.equal(offered([PC, satellite("phone")], "phone"), "none");
  assert.equal(offered([satellite("phone", NEW)], "phone"), "none");
  assert.equal(offered([satellite("phone"), satellite("phone-2")], "phone-2"), "none");
});

test("one whose name another phone has taken is added by the next, and never cuts that one off", () => {
  // Nova refuses it and yet its satellite is connected: that is the other phone.
  assert.equal(offered([PC, satellite("phone", { connected: true })], "phone", true), "add phone-2");
  assert.equal(offered([satellite("phone", { connected: true }), satellite("phone-2")], "phone", true), "add phone-3");
});

test("another kind of machine by its name isn't this phone, and is left alone", () => {
  // The phone was removed on the page, and a Pi has been added by the name it had.
  const pi = { machine: "pi", phone: false };
  assert.equal(offered([satellite("phone", pi)], "phone", true), "add phone-2");
  assert.equal(offered([satellite("phone", pi)], "phone"), "add phone-2");
  assert.equal(offered([satellite("phone", { ...pi, connected: true })], "phone", true), "add phone-2");
});

test("one which was added before and isn't connected is used again", () => {
  // Its password was changed on the page, or the app was removed and installed again, and knows nothing.
  assert.equal(offered([PC, satellite("phone")], "phone", true), "again phone");
  assert.equal(offered([satellite("phone", NEW)], "phone", true), "again phone");
  assert.equal(offered([PC, satellite("phone")], null), "again phone");
  assert.equal(offered([satellite("phone", { connected: true }), satellite("phone-2")], null), "again phone-2");
  // Its own name comes before another's.
  assert.equal(offered([satellite("phone"), satellite("phone-2")], "phone-2", true), "again phone-2");
  // Added, with the app gone before it had its password, so that Nova has never heard from it.
  assert.equal(offered([satellite("phone", NEW)], null), "again phone");
  assert.equal(offered([satellite("garage", { ...NEW, phone: false })], null), "add phone");
  // Which is Nova's to say, whatever the name.
  assert.equal(offered([satellite("hall", NEW)], null), "again hall");
});

test("a phone removed on the page is added anew, and never takes another phone's place", () => {
  assert.equal(offered([PC], "phone", true), "add phone");
  assert.equal(offered([satellite("phone")], "phone-2", true), "add phone-2");
  // It isn't one of Nova's, whether or not the app has heard so yet.
  assert.equal(offered([PC], "phone"), "add phone");
});

test("what the app says is believed only as word of which satellite this phone is, and of whether Nova refused it", () => {
  const heard = (text) => JSON.stringify(Phone.heard(text));
  assert.equal(heard('{"type":"phone","name":"phone-2","refused":true}'), '{"name":"phone-2","refused":true}');
  assert.equal(heard('{"type":"phone","name":null,"refused":false,"more":1}'), '{"name":null,"refused":false}');
  for (const text of ["", "phone", "null", "[]", '{"type":"other","name":"phone","refused":true}', '{"type":"phone","refused":false}',
                      '{"type":"phone","name":7,"refused":false}', '{"type":"phone","name":"phone"}',
                      '{"type":"phone","name":"phone","refused":"no"}', undefined]) {
    assert.equal(Phone.heard(text), undefined, String(text));
  }
});

// The page in the app's window, drawn once with the satellites given, and the app having said which of them this
// phone is and whether Nova refused it. `told` is all the page has told the app, each as its JSON text, and `say`
// has the app answer, by default as one which wasn't refused.
async function inApp({ satellites = [], name = null, refused = false, answers = {} } = {}) {
  const told = [];
  const app = { postMessage: (text) => told.push(text), onmessage: null };
  const shown = page({ app, wired: true, answers: { "/api/state": { ...STATE, satellites }, ...answers } });
  await shown.wire();
  await shown.context.load();
  const say = async (message) => {
    app.onmessage({ data: JSON.stringify({ refused: false, ...message }) });
    await settle();
  };
  await say({ type: "phone", name, refused });
  return { shown, told, say, box: shown.node("this-phone"), said: shown.node("this-phone-said"), go: shown.node("this-phone-go") };
}

// The page told so far, by the types of what it said.
const types = (told) => told.map((text) => JSON.parse(text).type).join(" ");

const PASSWORD = "made-up-made-up-made-up-made-up-123";

// Has the brain add a satellite, or give one another password, and say so in its state from then on.
function takes(shown, path) {
  shown.given[path] = ({ body }) => {
    const others = shown.given["/api/state"].satellites.filter((one) => one.name !== body.name);
    shown.given["/api/state"] = { ...STATE, satellites: [...others, satellite(body.name, NEW)] };
    return { success: true, message: `Added ${body.name}. Its password is shown only this once.`, password: PASSWORD };
  };
}

test("in a browser nothing is drawn, asked or said of it", async () => {
  const shown = page({ wired: true, answers: { "/api/state": { ...STATE, satellites: [satellite("phone")] } } });
  shown.node("this-phone").hidden = true;
  await shown.wire();
  await shown.context.load();
  assert.equal(shown.node("this-phone").hidden, true);
  assert.equal(shown.node("this-phone-said").textContent, "");
  assert.equal(shown.node("this-phone-go").listeners.click, undefined);
  // It is hidden in the page itself, too, so nothing of it shows before the scripts have run.
  assert.match(HTML, /<div class="notice" id="this-phone" hidden>/);
});

test("the app is asked which satellite this phone is each time the page has heard from Nova, and nothing shows before it has said", async () => {
  const told = [];
  const app = { postMessage: (text) => told.push(text), onmessage: null };
  const shown = page({ app, wired: true });
  shown.node("this-phone").hidden = true;
  await shown.wire();
  await shown.context.load();
  assert.equal(told.join("|"), '{"type":"ready"}');
  assert.equal(shown.node("this-phone").hidden, true);
  await shown.context.load();
  assert.equal(types(told), "ready ready");
  // With Nova out of reach there is nothing to offer.
  shown.down = true;
  await shown.context.load();
  assert.equal(types(told), "ready ready");
});

test("a phone which hasn't been added is offered to be, and its password goes straight to the app and is never on the page", async () => {
  const { shown, told, say, box, said, go } = await inApp();
  assert.equal(`${box.hidden}|${said.textContent}|${go.textContent}|${go.hidden}`,
               "false|Nova doesn't know this phone yet.|Add this phone|false");
  takes(shown, "/api/satellites/add");
  told.length = 0;
  await shown.click(go);
  assert.equal(shown.sentTo("/api/satellites/add").map((one) => one.name).join("|"), "phone");
  assert.equal(shown.questions.length, 0);
  // To the app alone, once. What is kept of it on the page is its name.
  assert.equal(told.join("|"), `{"type":"paired","name":"phone","password":"${PASSWORD}"}`);
  assert.equal(shown.holds(PASSWORD), false);
  assert.equal(shown.get("JSON.stringify([stateSaid, stateKept, drawn])").includes(PASSWORD), false);
  assert.equal(shown.node("password-panel").hidden === false && shown.node("password-text").textContent !== "", false);
  // The brain's own sentence is of a password shown, and none is.
  assert.equal(shown.node("toast").textContent, "");
  // Until the app has saved it, it says that it is on its way, with nothing to press.
  assert.equal(`${said.textContent}|${go.hidden}`, "Adding this phone…|true");
  await say({ type: "phone", name: "phone" });
  assert.equal(`${box.hidden}|${said.textContent}|${go.hidden}`, "false|This phone is added. Go back and tap the orb to talk.|true");
  // It stays, so that it can be read, as the phone connects.
  shown.given["/api/state"] = { ...STATE, satellites: [satellite("phone", { connected: true })] };
  await shown.context.load();
  assert.equal(types(told), "paired ready");
  await say({ type: "phone", name: "phone" });
  assert.equal(said.textContent, "This phone is added. Go back and tap the orb to talk.");
});

test("a phone which is connected is offered nothing, nor is one which is on its way back", async () => {
  const { box } = await inApp({ satellites: [satellite("phone", { connected: true })], name: "phone" });
  assert.equal(box.hidden, true);
  assert.equal((await inApp({ satellites: [satellite("phone")], name: "phone" })).box.hidden, true);
});

test("a phone whose name another has taken is offered one of its own, and nothing is asked or taken away", async () => {
  const { shown, told, go, said } = await inApp({ satellites: [satellite("phone", { connected: true })], name: "phone", refused: true });
  assert.equal(`${said.textContent}|${go.textContent}`, "Nova doesn't know this phone yet.|Add this phone");
  takes(shown, "/api/satellites/add");
  told.length = 0;
  await shown.click(go);
  assert.equal(shown.sentTo("/api/satellites/add").map((one) => one.name).join("|"), "phone-2");
  assert.equal(shown.sentTo("/api/satellites/password").length + shown.questions.length, 0);
  assert.equal(told.join("|"), `{"type":"paired","name":"phone-2","password":"${PASSWORD}"}`);
});

test("a look which ends while the app saves the password asks it nothing, so its next word is of the save", async () => {
  // The app was asked which satellite it is, said what it still was, and the page took that for a failed save.
  const { shown, told, say, go, said } = await inApp({ satellites: [satellite("phone")] });
  takes(shown, "/api/satellites/password");
  told.length = 0;
  await shown.click(go);
  assert.equal(types(told), "paired");
  await shown.context.load();
  await shown.context.load();
  assert.equal(types(told), "paired");
  assert.equal(`${said.textContent}|${go.hidden}|${shown.node("toast").textContent}`, "Adding this phone…|true|");
  await say({ type: "phone", name: "phone" });
  assert.equal(said.textContent, "This phone is added. Go back and tap the orb to talk.");
  // And from then on it is asked as before.
  await shown.context.load();
  assert.equal(types(told), "paired ready");
});

test("a page which never sent the password doesn't wait for word of it", async () => {
  const { shown, told, go, said } = await inApp();
  // Something of the page fails between Nova's answer and the app being told.
  shown.context.tellApp = () => {
    throw new Error("made up");
  };
  takes(shown, "/api/satellites/add");
  await assert.rejects(shown.context.addThisPhone(), /made up/);
  assert.equal(shown.get("phoneComing"), null);
  assert.equal(shown.get("passwordComing"), false);
  assert.equal(`${go.disabled}|${go.hidden}|${go.textContent}|${said.textContent}`,
               "false|false|Use phone again|This phone isn't connected to Nova.");
  assert.equal(types(told).includes("paired"), false);
});

test("a phone added before is used again, once that has been asked", async () => {
  const { shown, told, say, box, said, go } = await inApp({ satellites: [PC, satellite("phone")] });
  assert.equal(`${box.hidden}|${said.textContent}|${go.textContent}`, "false|This phone isn't connected to Nova.|Use phone again");
  takes(shown, "/api/satellites/password");
  told.length = 0;
  shown.confirming = false;
  await shown.click(go);
  assert.equal(shown.questions.join("|"), "The phone added before as phone stops working. Go on?");
  assert.equal(shown.sent.length, 0);
  assert.equal(told.length, 0);
  // It can be pressed again.
  assert.equal(`${go.disabled}|${go.hidden}|${go.textContent}`, "false|false|Use phone again");
  shown.confirming = true;
  await shown.click(go);
  assert.equal(shown.sentTo("/api/satellites/password").map((one) => one.name).join("|"), "phone");
  assert.equal(shown.sentTo("/api/satellites/add").length, 0);
  assert.equal(told.join("|"), `{"type":"paired","name":"phone","password":"${PASSWORD}"}`);
  assert.equal(shown.holds(PASSWORD), false);
  await say({ type: "phone", name: "phone" });
  assert.equal(said.textContent, "This phone is added. Go back and tap the orb to talk.");
});

test("what is done is decided as it is pressed, from what Nova says then", async () => {
  // A satellite of that name was added elsewhere since: it isn't given another password without a question.
  const taken = await inApp();
  taken.shown.given["/api/state"] = { ...STATE, satellites: [satellite("phone")] };
  taken.shown.confirming = false;
  await taken.shown.click(taken.go);
  assert.equal(taken.shown.questions.join("|"), "The phone added before as phone stops working. Go on?");
  assert.equal(taken.shown.sent.length, 0);
  // And another phone has connected by the name this one had: its password is left as it is.
  const late = await inApp({ satellites: [satellite("phone")], name: "phone", refused: true });
  assert.equal(late.go.textContent, "Use phone again");
  takes(late.shown, "/api/satellites/add");
  late.shown.given["/api/state"] = { ...STATE, satellites: [satellite("phone", { connected: true })] };
  await late.shown.click(late.go);
  assert.equal(late.shown.sentTo("/api/satellites/password").length + late.shown.questions.length, 0);
  assert.equal(late.shown.sentTo("/api/satellites/add").map((one) => one.name).join("|"), "phone-2");
});

test("when it doesn't work it says why, and can be pressed again", async () => {
  const { shown, told, go, said } = await inApp({ answers: {
    "/api/satellites/add": { success: false, message: "There's already a satellite called phone." } } });
  told.length = 0;
  await shown.click(go);
  assert.equal(shown.node("toast").textContent, "There's already a satellite called phone.");
  assert.equal(types(told).includes("paired"), false);
  assert.equal(`${go.disabled}|${go.hidden}|${said.textContent}`, "false|false|Nova doesn't know this phone yet.");
  // With Nova out of reach nothing is tried.
  shown.down = true;
  const before = shown.sent.length;
  await shown.click(go);
  assert.equal(shown.node("toast").textContent, "Couldn't reach Nova.");
  assert.equal(shown.sent.length, before);
  assert.equal(go.disabled, false);
});

test("a password the app couldn't save is said, and the phone is offered another", async () => {
  const { shown, say, go, said } = await inApp();
  takes(shown, "/api/satellites/add");
  await shown.click(go);
  await say({ type: "phone", name: null });
  assert.equal(shown.node("toast").textContent, "This phone couldn't save its password, so press it again.");
  assert.equal(`${go.hidden}|${go.textContent}|${said.textContent}`, "false|Use phone again|This phone isn't connected to Nova.");
});

test("a phone removed on the page after it was added is offered to be added again", async () => {
  const { shown, say, go } = await inApp();
  takes(shown, "/api/satellites/add");
  await shown.click(go);
  await say({ type: "phone", name: "phone" });
  shown.given["/api/state"] = STATE;
  await shown.context.load();
  await say({ type: "phone", name: "phone" });
  assert.equal(`${go.hidden}|${go.textContent}`, "false|Add this phone");
});

test("a phone given another password on the page since it was added is offered to be used again", async () => {
  const { shown, say, go, said } = await inApp();
  takes(shown, "/api/satellites/add");
  await shown.click(go);
  await say({ type: "phone", name: "phone" });
  await shown.context.load();
  await say({ type: "phone", name: "phone", refused: true });
  assert.equal(`${said.textContent}|${go.hidden}|${go.textContent}`, "This phone isn't connected to Nova.|false|Use phone again");
});

test("the page isn't reloaded for an update while a phone is being added", async () => {
  const { shown, go } = await inApp();
  let during = null;
  shown.given["/api/satellites/add"] = () => {
    during = shown.get("passwordComing");
    return { success: false, message: "No." };
  };
  await shown.click(go);
  assert.equal(during, true);
  assert.equal(shown.get("passwordComing"), false);
});

test("nothing is offered while Nova can't read its satellites", async () => {
  const unreadable = await inApp({ answers: { "/api/state": { ...STATE, satellites_unreadable: true } } });
  assert.equal(unreadable.box.hidden, true);
});

test("Add a passkey in the app opens the phone's browser there, with no name needed and nothing begun", async () => {
  const { shown, told } = await inApp({ satellites: [satellite("phone", { connected: true })], name: "phone" });
  told.length = 0;
  await shown.submit(shown.node("add-passkey"));
  assert.equal(told.join("|"), '{"type":"browser","path":"/#approvals"}');
  assert.equal(shown.sent.length, 0);
});
