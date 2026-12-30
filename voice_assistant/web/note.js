// Draws text written by somebody as safe HTML - used by the plans page, which shows notes, and the
// Jobs page, which shows what the helper found. See plans.js and jobs.js.
//
// Everything is escaped before any tag of its own is added: nothing of the text is ever markup, a
// link is drawn as its text and never as a link, and the result is meant to be parsed by DOMParser,
// which runs no script, rather than set as a page's HTML. It sets one global, NovaNote.

"use strict";

(() => {
  // Text safe to put between tags or inside a quoted attribute.
  function escaped(text) {
    return text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  }

  // Whether the last such marks of a text begin something in it which isn't closed there.
  function opened(text, marks) {
    const at = text.lastIndexOf(marks);
    return at >= 0 && !/[\p{L}\p{N}*_/]/u.test(text.charAt(at - 1)) && !/\s/.test(text.charAt(at + marks.length));
  }

  // Escaped text whose addresses, each up to the next space, have their own _ and * written so that they're never
  // taken for emphasis: without them it's another address, and it's there to be copied. Marks at its end which close
  // what was opened before it are no part of it.
  function addressesKept(text) {
    return text.replace(/https?:\/\/\S+/g, (found, at) => {
      const end = /(\*{1,3}|_)(?:[.,;:!?)]|&quot;|&#39;)*$/.exec(found);
      const address = end && opened(text.slice(0, at), end[1]) ? found.slice(0, end.index) : found;
      return address.replace(/[*_]/g, (mark) => `&#${mark.charCodeAt(0)};`) + found.slice(address.length);
    });
  }

  // Bold and emphasis in text already escaped. Underscores count only round a whole word, so a
  // file_name keeps its own; and emphasis never reaches over bold, whose tags it would cut across.
  function emphasised(text) {
    return addressesKept(text)
      .replace(/\*\*\*(.+?)\*\*\*/g, "<strong><em>$1</em></strong>")
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^\s*<>](?:[^*<>]*[^\s*<>])?)\*/g, "<em>$1</em>")
      .replace(/(^|[^\p{L}\p{N}_])_([^\s_<>](?:[^_<>]*[^\s_<>])?)_(?![\p{L}\p{N}_])/gu, "$1<em>$2</em>");
  }

  // A line's text: links (an address may hold one pair of parentheses) as their text; backticks
  // dropped, with what was between a pair kept as written; everything escaped; then the bold
  // and the emphasis, but for what is an address.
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

  globalThis.NovaNote = { drawNote, stripFrontMatter };
})();
