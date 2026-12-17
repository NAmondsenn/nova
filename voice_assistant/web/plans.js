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
// for: refused, it says so and links to the settings page to log in there. At the Tailscale
// address there is no login: a Tailscale login not let in is told that instead.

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
  // Never why: its text is the vault's own, and this is also served through the proxy.
  const NOT_FETCHED = "Nova couldn't fetch your notes vault, so this list may be old.";
  const NONE_FETCHED = "Nova couldn't fetch your notes vault, so any plans in it aren't shown.";

  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  // Text safe to put between tags or inside a quoted attribute.
  function escaped(text) {
    return text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  }

  // Bold and emphasis in text already escaped. Underscores count only round a whole word, so a
  // file_name keeps its own; and emphasis never reaches over bold, whose tags it would cut across.
  function emphasised(text) {
    return text
      .replace(/\*\*\*(.+?)\*\*\*/g, "<strong><em>$1</em></strong>")
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^\s*<>](?:[^*<>]*[^\s*<>])?)\*/g, "<em>$1</em>")
      .replace(/(^|[^\p{L}\p{N}_])_([^\s_<>](?:[^_<>]*[^\s_<>])?)_(?![\p{L}\p{N}_])/gu, "$1<em>$2</em>");
  }

  // A line's text: links (an address may hold one pair of parentheses) as their text; backticks
  // dropped, with what was between a pair kept as written; everything escaped; then the bold
  // and the emphasis.
  function inline(text) {
    const plain = text.replace(/\[([^\]]*)\]\((?:[^()]|\([^()]*\))*\)/g, "$1");
    // Split on the pairs, which are then every second piece.
    return plain.split(/(`[^`]+`)/)
      .map((piece, index) => (index % 2 ? escaped(piece.slice(1, -1)) : emphasised(escaped(piece.replace(/`/g, "")))))
      .join("");
  }

  // A note without its front matter: the --- lines at the very start and what's between them.
  function stripFrontMatter(text) {
    const match = /^---[ \t]*\r?\n(?:[\s\S]*?\r?\n)?---[ \t]*(?:\r?\n|$)/.exec(text);
    return match ? text.slice(match[0].length) : text;
  }

  // A list as HTML: an item's own list, if it has one, goes inside the item.
  function listed(list) {
    const from = list.tag === "ol" && list.start !== 1 ? ` start="${list.start}"` : "";
    const items = list.items.map((item) => `<li${item.task ? ' class="task"' : ""}>${item.html}${item.inner ? listed(item.inner) : ""}</li>`);
    return `<${list.tag}${from}>${items.join("")}</${list.tag}>`;
  }

  // A note as HTML, every piece of its text escaped. What Nova writes: headings, bullets, tasks
  // (shown, not ticked from here), paragraphs and bold. And what a note written by hand may hold:
  // numbered lists, * and + bullets, an item indented under another (one level: deeper ones join
  // it), headings below the third (drawn as the third), a rule, emphasis, a quoted line and a
  // fenced block, kept line by line. Nothing else of the note's is kept as markup: a table is
  // its lines as a paragraph.
  function drawNote(text) {
    const out = [];
    let paragraph = [];
    let quote = [];
    // The list being gathered: its tag, the number it starts at and its items.
    let list = null;
    // The fenced block being gathered: the marks which opened it, and its lines.
    let fence = null;
    const endParagraph = () => {
      if (paragraph.length) out.push(`<p>${inline(paragraph.join(" "))}</p>`);
      paragraph = [];
    };
    const endQuote = () => {
      if (quote.length) out.push(`<blockquote><p>${inline(quote.join(" "))}</p></blockquote>`);
      quote = [];
    };
    const endList = () => {
      if (list) out.push(listed(list));
      list = null;
    };
    const endFence = () => {
      if (fence) out.push(`<pre>${fence.lines.map(escaped).join("\n")}</pre>`);
      fence = null;
    };
    const endAll = () => {
      endParagraph();
      endQuote();
      endList();
    };
    // An item of a list, from what a line gave: how far in it starts, its number if it has one, its text.
    const addItem = (indent, number, words) => {
      const task = /^\[([ xX])\]\s+(.*)$/.exec(words);
      const item = task
        ? { task: true, html: `<input type="checkbox" disabled${task[1] === " " ? "" : " checked"}> ${inline(task[2])}` }
        : { html: inline(words) };
      const fresh = () => ({ tag: number === undefined ? "ul" : "ol", start: Number(number || 1), items: [] });
      if (list && indent >= 2) {
        const above = list.items[list.items.length - 1];
        if (!above.inner) above.inner = fresh();
        above.inner.items.push(item);
        return;
      }
      if (list && list.tag !== fresh().tag) endList();
      if (!list) list = fresh();
      list.items.push(item);
    };
    for (const raw of stripFrontMatter(text).split(/\r?\n/)) {
      const line = raw.trimEnd();
      let found;
      if (fence) {
        // Closed by a line of its own marks alone, at least as many as opened it.
        const marks = line.trim();
        if (marks.length >= fence.marks.length && marks === fence.marks[0].repeat(marks.length)) endFence();
        else fence.lines.push(line);
      } else if (!line.trim()) {
        endAll();
      } else if ((found = /^\s*(`{3,}|~{3,})/.exec(line))) {
        endAll();
        fence = { marks: found[1], lines: [] };
      } else if ((found = /^(#{1,6})\s+(.*)$/.exec(line))) {
        endAll();
        const level = Math.min(found[1].length, 3);
        out.push(`<h${level}>${inline(found[2])}</h${level}>`);
      } else if (/^\s*([-*_])(?:[ \t]*\1){2,}$/.test(line)) {
        endAll();
        out.push("<hr>");
      } else if ((found = /^\s*(?:>\s?)+(.*)$/.exec(line))) {
        endParagraph();
        endList();
        if (found[1]) quote.push(found[1]);
      } else if ((found = /^(\s*)(?:[-*+]|(\d{1,9})[.)])\s+(.*)$/.exec(line))) {
        endParagraph();
        endQuote();
        addItem(found[1].replace(/\t/g, "    ").length, found[2], found[3]);
      } else {
        endQuote();
        endList();
        paragraph.push(line.trim());
      }
    }
    endFence();
    endAll();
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
      say("Couldn't reach Nova. Try again in a moment.");
      return null;
    }
    // A newer view has been asked for since: this answer is out of date, and says nothing.
    if (mine !== current) return null;
    // Through NPM without a login: the settings page has the form.
    if (response.status === 401) {
      say("Log in first, then open your plans again.", "/", "Log in");
      return null;
    }
    // On the tailnet for a login not let in. There's nothing to log in to: the settings page's
    // address answers that login with what to add, and where.
    if (response.status === 403) {
      say("This Tailscale login isn't let in. The settings page says what to change.", "/", "Open the settings page");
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
    say("Nova couldn't open your plans right now. Try again in a moment.");
    return null;
  }

  async function showList(mine) {
    const found = await asked(LIST, mine);
    if (!found) return;
    const plans = Array.isArray(found.plans) ? found.plans : [];
    const why = wrong(found, plans.length > 0);
    if (!plans.length) {
      // While something is wrong "No plans yet" may not be so, and saying "write that up" may
      // write nothing: what is wrong is said instead.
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
