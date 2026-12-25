// The rules of Nova's settings page inside Nova's own app for Android phones - see
// voice_assistant/settings_page.py and voice_assistant/web/settings.js.
//
// The app opens this same page in a window of its own, which has a way to talk to the app,
// `window.novaPhone`, that no browser has. This decides what the page offers there: to add the phone as a
// satellite, to use one again which was added before, or nothing. It never touches the page, nor the app: it
// is given plain data and gives plain data back, so it can be tested with no page at all. It sets one
// global, NovaPhone, and is loaded before settings.js, which does the drawing and the talking.

"use strict";

(() => {
  // The name a phone is given, with a number after it once that's taken: "phone", "phone-2", "phone-3".
  const NAME = "phone";
  const NAMED = /^phone(?:-\d+)?$/;

  // What is said of each thing offered, and on its button, if it has one.
  const ADDING = { said: "Adding this phone…", button: null };
  const ADDED = { said: "This phone is added. Go back and tap the orb to talk.", button: null };

  // Whether a satellite which isn't connected is a phone. One which has never been heard from has no kind of
  // machine yet, so only its name tells: added, say, by an app which closed before it had its password.
  function lostPhone(satellite) {
    if (satellite.connected) return false;
    return satellite.machine ? satellite.machine === "phone" : NAMED.test(satellite.name);
  }

  // What this phone is offered, from the satellites Nova has and what the app said of it (see heard):
  // { do: "none" } when it is one of them; { do: "again", name } for the one it was before Nova refused it, or
  // may have been; and { do: "add", name } otherwise, by the first name no satellite has.
  function offer(satellites, { name, refused }) {
    // Another kind of machine by its name has been added since, and mustn't be cut off by it.
    const own = satellites.find((one) => one.name === name && (!one.machine || one.machine === "phone"));
    // Not being connected is no sign of anything wrong: the app drops its link a while after it is left.
    if (own && !refused) return { do: "none" };
    // Only an app which knows no name takes a lost phone's place: one which does was a satellite of its own.
    const again = own || (name === null ? satellites.find(lostPhone) : undefined);
    // Where it is connected and yet this phone was refused, another phone is that one now.
    if (again && !again.connected) return { do: "again", name: again.name };
    let free = NAME;
    for (let number = 2; satellites.some((one) => one.name === free); number += 1) free = `${NAME}-${number}`;
    return { do: "add", name: free };
  }

  // The words for an offer, or null for nothing to offer.
  function words(offered) {
    if (offered.do === "add") return { said: "Nova doesn't know this phone yet.", button: "Add this phone" };
    if (offered.do === "again") return { said: "This phone isn't connected to Nova.", button: `Use ${offered.name} again` };
    return null;
  }

  // What is asked before a satellite is given another password, which stops the phone that has the one before.
  function question(name) {
    return `The phone added before as ${name} stops working. Go on?`;
  }

  // What the app said: the name this phone was added by, or null if it hasn't been, and whether Nova refused
  // it the last time it tried, as it does by a name or a password which is no longer right. Undefined for
  // anything else, which is no answer.
  function heard(text) {
    let message;
    try {
      message = JSON.parse(text);
    } catch (error) {
      return undefined;
    }
    if (!message || message.type !== "phone" || typeof message.refused !== "boolean") return undefined;
    if (message.name !== null && typeof message.name !== "string") return undefined;
    return { name: message.name, refused: message.refused };
  }

  globalThis.NovaPhone = { ADDING, ADDED, offer, words, question, heard };
})();
