// The plans page - see voice_assistant/plan_notes.py, which finds the notes, and
// settings_page.py, which serves this.
//
// The list of plans comes from /api/plans, newest first; tapping one opens it (its file name
// goes in the address after a #, so back and reload work) from /api/plans/note, drawn by
// drawNote. Read only. A note is the user's own words, so nothing from it is ever put on the
// page as markup: drawNote escapes every piece of text before it adds its own tags, a link
// is drawn as its text and never as a link, and the result is parsed by DOMParser, which
// runs no script, rather than set as a page's HTML.
//
// Through NPM, /api/plans needs the settings page's login, which this page hasn't a form
// for: refused, it says so and links to the settings page to log in there.

"use strict";

(() => {
  // Which view was asked for last, so a slow answer to an earlier one doesn't draw over it.
  let current = 0;

  // Where the list and a note are asked for.
  const LIST = "/api/plans";
  const NOTE = "/api/plans/note";

  // The settings page, at its Plans section: where what plans need is set.
  const SETTINGS = "/#plans";

  // Why no plan will be written, as the voice says each (actions.UNAVAILABLE and PLANS_OFF).
  const NOT_SET_UP = "Plans need your notes vault, which isn't set up. Add its git address and Nova's key for it on the settings page, under Plans.";
  const SWITCHED_OFF = "Writing up plans is switched off on the settings page, under Plans.";
  // The vault not fetched at Nova's last try: over the plans of the copy it has, and with none.
  // Never why: the settings page has the reason.
  const NOT_FETCHED = "Nova couldn't fetch your notes vault, so this list may be old.";
  const NONE_FETCHED = "Nova couldn't fetch your notes vault, so any plans in it aren't shown.";

  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  // Text safe to put between tags or inside a quoted attribute.
  function escaped(text) {
    return text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  }

  // A line's text: links (an address may hold one pair of parentheses) as their text, then everything escaped, then the bold.
  function inline(text) {
    const plain = text.replace(/\[([^\]]*)\]\((?:[^()]|\([^()]*\))*\)/g, "$1");
    return escaped(plain).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  }

  // A note without its front matter: the --- lines at the very start and what's between them.
  function stripFrontMatter(text) {
    const match = /^---[ \t]*\r?\n(?:[\s\S]*?\r?\n)?---[ \t]*(?:\r?\n|$)/.exec(text);
    return match ? text.slice(match[0].length) : text;
  }

  // A note as HTML, every piece of its text escaped: headings (# to ###), lists, tasks (shown
  // not ticked from here), paragraphs and bold. Nothing else of the note's is kept as markup.
  function drawNote(text) {
    const out = [];
    let paragraph = [];
    let items = [];
    const endParagraph = () => {
      if (paragraph.length) out.push(`<p>${inline(paragraph.join(" "))}</p>`);
      paragraph = [];
    };
    const endList = () => {
      if (items.length) out.push(`<ul>${items.join("")}</ul>`);
      items = [];
    };
    for (const raw of stripFrontMatter(text).split(/\r?\n/)) {
      const line = raw.trimEnd();
      let found;
      if (!line.trim()) {
        endParagraph();
        endList();
      } else if ((found = /^(#{1,3})\s+(.*)$/.exec(line))) {
        endParagraph();
        endList();
        out.push(`<h${found[1].length}>${inline(found[2])}</h${found[1].length}>`);
      } else if ((found = /^- \[([ xX])\]\s+(.*)$/.exec(line))) {
        endParagraph();
        const ticked = found[1] === " " ? "" : " checked";
        items.push(`<li class="task"><input type="checkbox" disabled${ticked}> ${inline(found[2])}</li>`);
      } else if ((found = /^- (.*)$/.exec(line))) {
        endParagraph();
        items.push(`<li>${inline(found[1])}</li>`);
      } else {
        endList();
        paragraph.push(line.trim());
      }
    }
    endParagraph();
    endList();
    return out.join("");
  }

  // "20 Nov", with the year if it isn't this one, from "2026-11-20".
  function daySaid(text) {
    const found = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text || "");
    if (!found) return "";
    const said = `${Number(found[3])} ${MONTHS[Number(found[2]) - 1]}`;
    return Number(found[1]) === new Date().getFullYear() ? said : `${said} ${found[1]}`;
  }

  // What is wrong with plans as a whole, from the list's answer, in the order the voice says it:
  // the vault not set up, then plans switched off - and then the vault not fetched, which the
  // voice has no sentence for. Null when nothing is - which an answer without these, as an
  // older Nova's, is read as.
  function wrong(found, listed) {
    if (found.set_up === false) return NOT_SET_UP;
    if (found.enabled === false) return SWITCHED_OFF;
    if (found.fetch_failed === true) return listed ? NOT_FETCHED : NONE_FETCHED;
    return null;
  }

  // Says why there's nothing to show, with a link onwards if there's somewhere to go.
  function say(text, link, linkText) {
    for (const id of ["list", "note", "notice"]) document.getElementById(id).hidden = true;
    const message = document.getElementById("message");
    message.textContent = text;
    message.hidden = false;
    const onwards = document.getElementById("message-link");
    onwards.hidden = !link;
    if (link) {
      onwards.href = link;
      onwards.textContent = linkText;
    }
  }

  // The answer to a request, or what to say if it isn't one: null when it's been said.
  async function asked(address, mine) {
    let response;
    try {
      response = await fetch(address, { cache: "no-store", credentials: "same-origin" });
    } catch {
      if (mine !== current) return null;
      say("Nova can't be reached just now. Try again in a moment.");
      return null;
    }
    // A newer view has been asked for since: this answer is out of date, and says nothing.
    if (mine !== current) return null;
    // 401 through NPM without a login, 403 on the tailnet for a login not let in.
    if (response.status === 401 || response.status === 403) {
      say("Log in to Nova's page first, then open your plans again.", "/", "Log in");
      return null;
    }
    if (response.status === 404) {
      say("There's no plan by that name.", "#", "See your plans");
      return null;
    }
    try {
      if (response.ok) {
        const json = await response.json();
        return mine === current ? json : null;
      }
    } catch {
      // Said below.
    }
    if (mine !== current) return null;
    say("Nova couldn't open your plans just now. Try again in a moment.");
    return null;
  }

  async function showList(mine) {
    const found = await asked(LIST, mine);
    if (!found) return;
    const plans = Array.isArray(found.plans) ? found.plans : [];
    const why = wrong(found, plans.length > 0);
    if (!plans.length) {
      // Saying "write that up" writes nothing while something is wrong, so that is said instead.
      if (why) say(why, SETTINGS, "Open the settings page");
      else say("No plans yet. Say 'write that up' in a conversation.");
      return;
    }
    const list = document.getElementById("list");
    list.replaceChildren();
    for (const plan of plans) {
      const item = document.createElement("li");
      const link = document.createElement("a");
      link.href = `#${encodeURIComponent(plan.name)}`;
      const title = document.createElement("span");
      title.className = "title";
      title.textContent = String(plan.title);
      const day = document.createElement("span");
      day.className = "day";
      day.textContent = daySaid(plan.day);
      link.append(title, day);
      item.append(link);
      list.append(item);
    }
    // The plans already written are still his to read: what is wrong goes over them.
    const notice = document.getElementById("notice");
    notice.textContent = why || "";
    notice.hidden = !why;
    document.getElementById("message").hidden = true;
    document.getElementById("message-link").hidden = true;
    document.getElementById("note").hidden = true;
    list.hidden = false;
  }

  async function showNote(name, mine) {
    const found = await asked(`${NOTE}?name=${encodeURIComponent(name)}`, mine);
    if (!found) return;
    const body = document.getElementById("body");
    const parsed = new DOMParser().parseFromString(drawNote(String(found.text)), "text/html");
    body.replaceChildren(...Array.from(parsed.body.childNodes, (node) => document.importNode(node, true)));
    for (const id of ["message", "message-link", "notice", "list"]) document.getElementById(id).hidden = true;
    document.getElementById("note").hidden = false;
    window.scrollTo(0, 0);
  }

  // What the address's # asks for: a plan, or the list.
  function show() {
    let name = "";
    try {
      name = decodeURIComponent(window.location.hash.slice(1));
    } catch {
      name = "";
    }
    current += 1;
    return name ? showNote(name, current) : showList(current);
  }

  // Only in a browser's page - the tests also run this with no page at all.
  const ready = typeof document === "undefined" || !document ? Promise.resolve() : show();
  if (typeof document !== "undefined" && document) window.addEventListener("hashchange", show);
  globalThis.NovaPlans = { drawNote, stripFrontMatter, show, ready };
})();
