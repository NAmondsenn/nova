// The phone's approval page - see voice_assistant/approvals.py and settings_page.py.
//
// His phone's notification opens it at /approve/<request id>. It asks Nova for that request
// and shows what it is for, with Approve and Refuse. Approve asks the phone for his passkey,
// which needs his fingerprint, face or PIN, against the request's own challenge, and sends
// Nova what the phone signed; Nova checks it. Refuse needs no passkey. Once the request has
// ended - here, elsewhere first, or run out - the heading says how, as the settings page's
// Recent approvals names it, over what it was for and what happens next. It sets one global,
// NovaApprove, for the tests, with base64url.js's helpers, which it uses.
//
// The notification's address ends ?go=1, and then the page starts Approve by itself, once,
// as it opens: a tap on the notification goes straight to his fingerprint. A browser which
// won't ask for a passkey without a tap of his own leaves the buttons, saying so.
//
// A request waits only so long (a setting). While it's open the page says how long is left, and
// asks Nova again when that time is up and whenever it comes back to the front, so a page left
// open never offers Approve, or takes his fingerprint, for a request already ended.

"use strict";

(() => {
  // How each way a request ends is shown, by approvals.py's name for it: the heading, as Recent
  // approvals on the settings page names it, and the line under it, for one found already ended.
  const ENDED = {
    approved: ["Approved", "Already answered, so Nova went ahead. You can close this page."],
    refused: ["Refused", "Already answered, so Nova won't do it. You can close this page."],
    timeout: ["No answer", "This ran out, so nothing was done. Ask Nova again if you still want it."],
    // The phone was the only way asked and Nova couldn't send the notification, so it stopped waiting.
    unreached: ["Couldn't reach your phone",
                "Nova couldn't send this to your phone, so it stopped waiting and nothing was done. "
                + "Ask again if you still want it."],
    stopped: ["Nova restarted", "Nova restarted before it was answered, so nothing was done. Ask again if you still want it."],
    no_way: ["No way to approve", "Nothing could approve this, so nothing was done."],
  };
  // Any other ending a newer Nova might send.
  const CLOSED = ["Closed", "This can't be answered any more. You can close this page."];
  // Said instead, under Approved or Refused, when the answer was given here just now.
  const JUST = { approved: "Nova is doing it now. You can close this page.",
                 refused: "Nova won't do it. You can close this page." };
  // An address which is no request's, or a request Nova doesn't know.
  const NO_SUCH = ["No such request", "The link may be broken, or the request ended over an hour ago or before Nova restarted."];
  // At the page's password address (see settings_page.py), once this phone's login has ended.
  const LOG_IN = ["Log in first", "Log in to Nova on this phone, then open the notification again."];
  // Why Approve can never work on this page, said under "Can't approve here" with Refuse alone left:
  // a page not at https, or a browser with no passkeys, is told before anything is asked; an address
  // which isn't the passkey's is told by the prompt's SecurityError, as WebAuthn names it.
  const NOT_HTTPS = "Passkeys only work at the page's https address. Open the notification again to get there.";
  const NO_PASSKEYS = "This browser can't use a passkey here. Open the notification on the phone your passkey is on.";
  const WRONG_ADDRESS = "Your passkey was added at another address, so it can't approve here. "
    + "Open the notification again to reach the right one.";
  // Said after any other failed prompt. A cancel, the prompt running out and no passkey for Nova on
  // this phone are all a NotAllowedError on Android's Chrome, so they can't be told apart: both are said.
  const TRY_AGAIN = "Try again, or Refuse. If no passkey was offered, open the notification on the phone your passkey is on.";
  // How long is left to answer, in plain words, given the seconds.
  const leftWords = (seconds) => {
    if (seconds >= 120) return `${Math.floor(seconds / 60)} minutes left to answer.`;
    return seconds >= 60 ? "Over a minute left to answer." : "Under a minute left to answer.";
  };
  // How long the phone's passkey prompt may wait for him, in milliseconds.
  const PROMPT_WAIT = 120000;

  // From base64url.js, loaded first.
  const { b64urlToBytes, bytesToB64url } = globalThis.NovaBase64url;

  // Whether the page's address asks it to start Approve by itself: ?go=1, as the notification's has.
  const goFrom = (search) => /(?:^\?|&)go=1(?:&|$)/.test(String(search == null ? "" : search));

  // The request's id in the page's address, as Nova serves the page: /approve/ and 32
  // lower-case hex digits, and nothing more - else null.
  const idFromPath = (path) => {
    const found = /^\/approve\/([0-9a-f]{32})$/.exec(String(path == null ? "" : path));
    return found ? found[1] : null;
  };

  // Sends Nova an answer, with the header which says it comes from the page itself.
  const post = async (path, body) => {
    const response = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Nova": "page" },
      body: JSON.stringify(body),
    });
    return response.json();
  };

  // The page, once it's in the browser: what's shown and what the buttons do.
  const start = async () => {
    const heading = document.getElementById("approve-title");
    const title = document.getElementById("title");
    const description = document.getElementById("description");
    const left = document.getElementById("left");
    const buttons = document.getElementById("buttons");
    const approve = document.getElementById("approve");
    const refuse = document.getElementById("refuse");
    const said = document.getElementById("said");
    const logIn = document.getElementById("log-in");
    // The settings page's sky, drawn again as the phone turns.
    if (globalThis.NovaSky) {
      const sky = document.getElementById("sky");
      NovaSky.draw(sky);
      window.addEventListener("resize", () => NovaSky.draw(sky));
    }

    // What Nova last said of the request.
    let request = null;
    // When, by this phone's clock, an open request's time is up (null if Nova didn't say), the
    // timer which next looks, and whether an answer is being given here, which nothing interrupts.
    let deadline = null;
    let timer = null;
    let busy = false;
    // Why Approve can never work here, once that's known, else "".
    let cannot = "";
    if (globalThis.isSecureContext === false || location.protocol === "http:") cannot = NOT_HTTPS;
    else if (!globalThis.PublicKeyCredential || !navigator.credentials || typeof navigator.credentials.get !== "function") {
      cannot = NO_PASSKEYS;
    }

    // Shows a heading and the line under it, with the request's description if `described`,
    // whichever buttons are asked for (never Approve once it can't work here), and the heading's
    // mood: "good" for a yes, "bad" for a refusal or a failure, none while it only asks.
    const show = (words, line, { described = false, buttons: shown = false, mood = "bad" } = {}) => {
      title.textContent = words;
      if (mood) heading.dataset.mood = mood;
      else delete heading.dataset.mood;
      // As text: a description names his own events and albums, which could hold anything.
      const text = described && request && typeof request.description === "string" ? request.description : "";
      description.textContent = text;
      description.hidden = !text;
      buttons.hidden = !shown;
      approve.hidden = Boolean(cannot);
      approve.disabled = refuse.disabled = false;
      said.textContent = line || "";
      said.hidden = !line;
      logIn.hidden = words !== LOG_IN[0];
      counted();
    };
    // Still open, with the buttons, under a heading which says how the last try went.
    const again = (words, line, mood = "bad") => show(words, line, { described: true, buttons: true, mood });

    // When an open request's time is up by this phone's clock, from the seconds Nova gave; else null.
    const until = (answer) => (answer && answer.state === "open" && Number.isFinite(answer.seconds_left)
      ? Date.now() + answer.seconds_left * 1000 : null);
    // Says how long is left while the request is open with its buttons, and looks again in a
    // second: once the time is up, Nova is asked how it ended.
    const counted = () => {
      clearTimeout(timer);
      timer = null;
      const open = request && request.state === "open" && !buttons.hidden && deadline !== null;
      const ms = open ? deadline - Date.now() : 0;
      left.hidden = !open || ms <= 0;
      if (!open) return;
      if (ms <= 0) {
        // Not while an answer is being given: that answer's own reply says how it ended.
        if (busy) timer = setTimeout(counted, 1000);
        else refresh();
        return;
      }
      left.textContent = leftWords(ms / 1000);
      timer = setTimeout(counted, Math.min(ms, 1000));
    };

    // Draws the request as Nova says it is now - `here` once it was answered on this page, just now.
    const draw = (answer, here) => {
      request = answer;
      deadline = until(answer);
      if (answer && answer.state === "logged_out") {
        show(...LOG_IN);
        return;
      }
      if (!answer || !["open", "answered", "expired"].includes(answer.state)) {
        show(...NO_SUCH);
        return;
      }
      if (answer.state !== "open") {
        const [words, line] = ENDED[answer.outcome] || CLOSED;
        show(words, (here && JUST[answer.outcome]) || line,
             { described: true, mood: answer.outcome === "approved" ? "good" : "bad" });
        return;
      }
      // Open, but missing what it needs to be shown or answered: said plainly, rather than an empty
      // request with buttons which can't work.
      if (typeof answer.description !== "string" || !answer.description
          || typeof answer.challenge !== "string" || !answer.challenge) {
        show("Not approved yet", "Nova didn't send this request properly. Open the notification again.");
        return;
      }
      if (cannot) again("Can't approve here", cannot);
      else again("Approve?", "", null);
    };

    // What Nova says of the request now, or null if it can't be reached. A login which has ended is an
    // ending of its own, as nothing can be answered here without one.
    const ask = async () => {
      try {
        const response = await fetch(`/api/approvals/request?id=${id}`);
        if (response.status === 401) return { state: "logged_out" };
        return await response.json();
      } catch (error) {
        return null;
      }
    };

    // Asks Nova how an open request stands now, and draws it if it has ended. Still open, only how
    // long is left is drawn afresh, so what was said under it stays. Nova out of reach once the time
    // is up is said, as Approve can't work then; before, the page is left as it is.
    const refresh = async () => {
      if (busy || !request || request.state !== "open") return;
      const now = await ask();
      if (busy || !request || request.state !== "open") return;
      if (now === null) {
        if (deadline !== null && Date.now() >= deadline) {
          show("Couldn't reach Nova", "Open the notification again in a moment.", { described: true });
        }
        return;
      }
      if (now.state !== "open") {
        draw(now);
        return;
      }
      request = now;
      deadline = until(now);
      counted();
    };

    // What Nova said of an answer given here. Done, it's drawn as that; not done, Nova is asked how
    // the request stands - it may have ended elsewhere first, or run out - and that is drawn, so no
    // sentence of Nova's is matched here. Still open, the buttons stay, under why it wasn't done.
    const answered = async (result, outcome, notYet) => {
      if (result && result.success) {
        draw({ ...request, state: "answered", outcome }, true);
        return;
      }
      const now = await ask();
      if (now && now.state !== "open") {
        draw(now);
        return;
      }
      again(notYet, (result && result.message) || "That didn't work.");
    };

    show("Approve?", "", { mood: null });
    const id = idFromPath(location.pathname);
    if (!id) {
      show(...NO_SUCH);
      return;
    }
    const first = await ask();
    if (first === null) {
      show("Couldn't reach Nova", "Open the notification again in a moment.");
      return;
    }
    draw(first);

    // Gives an answer here, one at a time: nothing else redraws the page meanwhile.
    const answering = async (give) => {
      if (busy) return;
      busy = true;
      try {
        await give();
      } finally {
        busy = false;
      }
    };

    // Asks the phone for his passkey and sends Nova what it signed. By itself (`automatic`, as
    // the page opens) a browser may refuse without a tap of his, so a failure then asks for one.
    const approveNow = async (automatic) => {
      if (cannot || busy) return;
      // Its time up by this phone's clock, though the page hasn't been told yet: Nova is asked how it
      // ended, rather than his fingerprint taken for a request which can no longer be approved.
      if (deadline !== null && Date.now() >= deadline) {
        await refresh();
        return;
      }
      await answering(() => approving(automatic));
    };
    const approving = async (automatic) => {
      approve.disabled = refuse.disabled = true;
      said.hidden = true;
      let credential;
      try {
        const publicKey = {
          challenge: b64urlToBytes(request.challenge),
          allowCredentials: (request.credentials || []).map((each) => ({ type: "public-key", id: b64urlToBytes(each) })),
          userVerification: "required",
          timeout: PROMPT_WAIT,
        };
        // The passkeys' relying party, whenever Nova gives it - left out, the browser would take
        // the page's own host, which is the same unless the page was reached another way.
        if (typeof request.rp_id === "string" && request.rp_id) publicKey.rpId = request.rp_id;
        credential = await navigator.credentials.get({ publicKey });
        if (!credential) throw new Error("no passkey");
      } catch (error) {
        const name = error && error.name;
        // At an address which isn't the passkey's, or in a browser which can't do it: trying again
        // can never work, so only Refuse is left, and ?go=1 never asks again.
        if (name === "SecurityError" || name === "NotSupportedError") {
          cannot = name === "SecurityError" ? WRONG_ADDRESS : NO_PASSKEYS;
          again("Can't approve here", cannot);
        } else if (automatic) {
          // Refused without a tap of his, most likely: the buttons stay, to tap.
          again("Approve?", "Tap Approve to continue.", null);
        } else {
          // Cancelled, timed out, or no passkey here: the buttons stay, to try again or to refuse.
          again("Not approved yet", TRY_AGAIN);
        }
        return;
      }
      let result;
      try {
        result = await post("/api/approvals/answer", {
          id,
          credential_id: bytesToB64url(credential.rawId),
          client_data: bytesToB64url(credential.response.clientDataJSON),
          authenticator_data: bytesToB64url(credential.response.authenticatorData),
          signature: bytesToB64url(credential.response.signature),
        });
      } catch (error) {
        again("Not approved yet", "Couldn't reach Nova. Try again in a moment.");
        return;
      }
      await answered(result, "approved", "Not approved yet");
    };
    approve.addEventListener("click", () => approveNow(false));

    refuse.addEventListener("click", () => answering(async () => {
      approve.disabled = refuse.disabled = true;
      let result;
      try {
        result = await post("/api/approvals/refuse", { id });
      } catch (error) {
        again("Not refused yet", "Couldn't reach Nova. Try again in a moment.");
        return;
      }
      await answered(result, "refused", "Not refused yet");
    }));

    // Back at the front - the phone unlocked, or back from another app - it may have ended meanwhile,
    // and a page in the background has its timers held back.
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") refresh();
    });

    // Opened from the notification: Approve, once, with no second tap. Refuse stays a button.
    if (!buttons.hidden && !cannot && goFrom(location.search)) await approveNow(true);
  };

  // Only in a browser's page - the tests also run this with no page at all.
  const ready = typeof document === "undefined" || !document ? Promise.resolve() : start();
  globalThis.NovaApprove = { b64urlToBytes, bytesToB64url, idFromPath, goFrom, ready };
})();
