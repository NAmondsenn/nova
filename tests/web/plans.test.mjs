// The plans page's note drawing - see voice_assistant/web/plans.js and plans.html.
//
// The script is run in a context of its own with no page at all, as approve.js's is: it then
// only makes its functions, which are compared here as strings. Nothing from a note may reach
// the page as markup, so most of these are about what is escaped.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const NOTE = readFileSync(new URL("../../voice_assistant/web/note.js", import.meta.url), "utf8");
const SCRIPT = readFileSync(new URL("../../voice_assistant/web/plans.js", import.meta.url), "utf8");

// note.js first, as the page loads it: it draws the notes, which plans.js only asks for.
const context = { globalThis: null };
context.globalThis = context;
vm.runInNewContext(NOTE, context);
vm.runInNewContext(SCRIPT, context);
const { drawNote, stripFrontMatter } = context.NovaNote;

test("drawing a note is note.js's, which the plans page loads before its own script", () => {
  assert.equal(typeof context.NovaPlans.drawNote, "undefined");
  const page = readFileSync(new URL("../../voice_assistant/web/plans.html", import.meta.url), "utf8");
  assert.ok(page.indexOf('<script src="note.js" defer>') > 0
    && page.indexOf('<script src="note.js" defer>') < page.indexOf('<script src="plans.js" defer>'));
  assert.ok(!SCRIPT.includes("function drawNote") && !NOTE.includes("fetch("));
});

test("a script tag in a note is text, not a tag", () => {
  const html = drawNote("# Hello\n\n<script>alert(1)</script>");
  assert.ok(!html.includes("<script"));
  assert.ok(html.includes("&lt;script&gt;alert(1)&lt;/script&gt;"));
});

test("an image with an error handler is text, not a tag", () => {
  const html = drawNote('<img src=x onerror="alert(1)">');
  assert.ok(!html.includes("<img"));
  assert.ok(html.includes("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;"));
});

test("a link is its text only, whatever its address", () => {
  const html = drawNote("See [the shop](javascript:alert(1)) and [docs](https://example.com/a).");
  assert.ok(!html.includes("href") && !html.includes("javascript") && !html.includes("example.com"));
  assert.ok(html.includes("See the shop and docs."));
});

test("a link's text is escaped too", () => {
  const html = drawNote("[<b>x</b>](http://a.example)");
  assert.ok(!html.includes("<b>"));
  assert.ok(html.includes("&lt;b&gt;x&lt;/b&gt;"));
});

test("quotes and ampersands are escaped", () => {
  assert.ok(drawNote(`Tom & "Jerry's"`).includes("Tom &amp; &quot;Jerry&#39;s&quot;"));
});

test("a heading's text is escaped", () => {
  assert.equal(drawNote("## <i>Goal</i>"), "<h2>&lt;i&gt;Goal&lt;/i&gt;</h2>");
});

test("headings, paragraphs and bold are drawn", () => {
  const html = drawNote("# One\n## Two\n### Three\n\nSome **bold** words\nover two lines.");
  assert.ok(html.includes("<h1>One</h1><h2>Two</h2><h3>Three</h3>"));
  assert.ok(html.includes("<p>Some <strong>bold</strong> words over two lines.</p>"));
});

test("a list is drawn, with disabled checkboxes for tasks", () => {
  const html = drawNote("- plain\n- [ ] to do\n- [x] done\n\nAfter.");
  assert.equal(html,
    '<ul><li>plain</li>'
    + '<li class="task"><input type="checkbox" disabled> to do</li>'
    + '<li class="task"><input type="checkbox" disabled checked> done</li></ul><p>After.</p>');
});

test("bold inside a list item is drawn", () => {
  assert.ok(drawNote("- a **b** c").includes("<li>a <strong>b</strong> c</li>"));
});

test("an empty note draws nothing", () => {
  assert.equal(drawNote(""), "");
  assert.equal(drawNote("\n\n"), "");
});

test("front matter is stripped, and only at the very start", () => {
  assert.equal(stripFrontMatter("---\nupdated: 2026-11-20\n---\n# Title\n"), "# Title\n");
  assert.equal(stripFrontMatter("# Title\n\n---\nnot: front\n---\n"), "# Title\n\n---\nnot: front\n---\n");
  assert.equal(stripFrontMatter("---\nnever closed\n# Title"), "---\nnever closed\n# Title");
});

test("drawNote does not draw front matter", () => {
  assert.ok(!drawNote("---\nupdated: 2026-11-20\n---\n# Title").includes("updated"));
});

test("empty front matter is stripped too", () => {
  assert.equal(stripFrontMatter("---\n---\n# T"), "# T");
  assert.equal(drawNote("---\n---\n# T"), "<h1>T</h1>");
});

test("a note with Windows line endings is drawn as with Unix ones", () => {
  const text = "---\r\nupdated: 2026-11-20\r\n---\r\n# T\r\n\r\n- a\r\n- [x] b\r\n\r\nEnd";
  assert.equal(drawNote(text), drawNote(text.replaceAll("\r\n", "\n")));
  assert.ok(!drawNote(text).includes("\r") && !drawNote(text).includes("updated"));
});

test("a note with no headings is paragraphs", () => {
  assert.equal(drawNote("Just words.\n\nMore words."), "<p>Just words.</p><p>More words.</p>");
});

test("a note of only front matter draws nothing", () => {
  assert.equal(drawNote("---\nupdated: 2026-11-20\n---\n"), "");
});

test("a very long line is drawn whole, and escaped", () => {
  const long = "<b>".repeat(20000);
  const html = drawNote(long);
  assert.equal(html, `<p>${"&lt;b&gt;".repeat(20000)}</p>`);
  const bold = drawNote("**" + "a".repeat(100000) + "**");
  assert.equal(bold.length, "<p><strong></strong></p>".length + 100000);
});

test("the settings page's Plans section opens the plans, and the plans page's Nova leads back", () => {
  const web = (name) => readFileSync(new URL(`../../voice_assistant/web/${name}`, import.meta.url), "utf8");
  const settings = web("settings.html");
  const section = settings.slice(settings.indexOf('id="section-plans"'), settings.indexOf('id="section-notifications"'));
  assert.ok(section.includes('<a class="button quiet" href="/plans">Open your plans</a>'));
  assert.ok(web("plans.html").includes('<a href="/">Nova</a>'));
});

test("a plan's row keeps the page's ring round it when the keyboard is on it", () => {
  // Read from the stylesheet, as no test here draws a page: no rule may take the ring off anything,
  // and the row's sits inside it, where the list's rounded corners don't cut it off.
  const style = readFileSync(new URL("../../voice_assistant/web/plans.css", import.meta.url), "utf8");
  assert.ok(/(^|\n):focus-visible \{\s*outline: 2px solid var\(--starlight\);/.test(style));
  assert.equal(/outline:\s*(none|0)\b/.test(style), false);
  assert.ok(/\.list a:focus-visible \{[^}]*outline-offset: -2px;/.test(style));
});

// A note written or edited by hand: the page lists every note in the folder, not only Nova's own.

test("a numbered list is drawn as one, not run together into a paragraph", () => {
  assert.equal(drawNote("1. first\n2. second\n3. third"), "<ol><li>first</li><li>second</li><li>third</li></ol>");
  assert.equal(drawNote("1) first\n2) second"), "<ol><li>first</li><li>second</li></ol>");
});

test("a numbered list keeps the number it starts at", () => {
  // As when a paragraph comes between two halves of it.
  assert.equal(drawNote("1. first\n\nThen wait.\n\n2. second\n3. third"),
    '<ol><li>first</li></ol><p>Then wait.</p><ol start="2"><li>second</li><li>third</li></ol>');
});

test("star and plus bullets are bullets, as dashes are", () => {
  assert.equal(drawNote("* one\n* two"), "<ul><li>one</li><li>two</li></ul>");
  assert.equal(drawNote("+ one\n+ two"), "<ul><li>one</li><li>two</li></ul>");
  assert.equal(drawNote("* [ ] to do\n+ [x] done"),
    '<ul><li class="task"><input type="checkbox" disabled> to do</li>'
    + '<li class="task"><input type="checkbox" disabled checked> done</li></ul>');
});

test("bullets and then numbers are two lists", () => {
  assert.equal(drawNote("- one\n1. first"), "<ul><li>one</li></ul><ol><li>first</li></ol>");
});

test("an indented item is drawn inside the item above it", () => {
  assert.equal(drawNote("- parent\n  - child\n  - [x] done\n- next"),
    '<ul><li>parent<ul><li>child</li><li class="task"><input type="checkbox" disabled checked> done</li></ul></li>'
    + "<li>next</li></ul>");
  assert.equal(drawNote("1. parent\n\t* child\n2. next"), "<ol><li>parent<ul><li>child</li></ul></li><li>next</li></ol>");
  assert.equal(drawNote("- parent\n   1. first\n   2. second"), "<ul><li>parent<ol><li>first</li><li>second</li></ol></li></ul>");
});

test("an item indented further still is kept at the one level drawn", () => {
  assert.equal(drawNote("- parent\n  - child\n    - deeper"), "<ul><li>parent<ul><li>child</li><li>deeper</li></ul></li></ul>");
});

test("an indented item with none above it starts a list of its own", () => {
  assert.equal(drawNote("Words.\n  - item"), "<p>Words.</p><ul><li>item</li></ul>");
});

test("a heading below the third is drawn as the third", () => {
  assert.equal(drawNote("#### Four\n##### Five\n###### Six"), "<h3>Four</h3><h3>Five</h3><h3>Six</h3>");
  // Seven is no heading in Markdown either.
  assert.equal(drawNote("####### Seven"), "<p>####### Seven</p>");
});

test("a rule is drawn as a rule", () => {
  assert.equal(drawNote("Above\n\n---\n\nBelow"), "<p>Above</p><hr><p>Below</p>");
  for (const rule of ["***", "___", "- - -", "* * *", "-----"]) assert.equal(drawNote(rule), "<hr>", rule);
  // Not front matter, which is only at the very start and closed, and not a bullet.
  assert.equal(drawNote("---\nupdated: 2026-11-20\n---\n# T\n\n---"), "<h1>T</h1><hr>");
  assert.equal(drawNote("- - one"), "<ul><li>- one</li></ul>");
});

test("emphasis is drawn, by stars or by underscores", () => {
  assert.equal(drawNote("Some *italic* and _more_ words."), "<p>Some <em>italic</em> and <em>more</em> words.</p>");
  assert.equal(drawNote("- *one* **two** ***three***"),
    "<ul><li><em>one</em> <strong>two</strong> <strong><em>three</em></strong></li></ul>");
  assert.equal(drawNote("*<b>*"), "<p><em>&lt;b&gt;</em></p>");
});

test("stars and underscores which aren't emphasis are left as written", () => {
  assert.equal(drawNote("2 * 3 * 4 and a_long_file_name and _ alone _"), "<p>2 * 3 * 4 and a_long_file_name and _ alone _</p>");
  assert.equal(drawNote("caf\u00e9_au_lait"), "<p>caf\u00e9_au_lait</p>");
});

// What is read of a note once it's drawn, which is also what is copied from it.
const read = (html) => html.replace(/<[^>]*>/g, "").replace(/&#(\d+);/g, (_, code) => String.fromCharCode(code)).replace(/&amp;/g, "&");

test("an address keeps its underscores and stars, up to the next space", () => {
  for (const address of ["https://a.example/_new_/", "http://a.example/*/b/*", "https://a.example/**", "https://a.example/**/b/**",
    "https://a.example/***b***/c_d_?e=_f_&g=*", "https://a.example/_"]) {
    assert.equal(read(drawNote(`Found at ${address} and *there* or _here_`)), `Found at ${address} and there or here`);
    assert.equal(read(drawNote(`- ${address} ${address}\n- **two** ${address} **three**`)), `${address} ${address}two ${address} three`);
  }
  assert.equal(drawNote("https://a.example/_new_/ is _new_"), "<p>https://a.example/&#95;new&#95;/ is <em>new</em></p>");
  // It's escaped as everything is.
  assert.equal(drawNote('https://a.example/_"<b>_'), "<p>https://a.example/&#95;&quot;&lt;b&gt;&#95;</p>");
});

test("marks round an address are still emphasis, and no part of it", () => {
  const address = "https://a.example/_new_/*/b";
  const kept = "https://a.example/&#95;new&#95;/&#42;/b";
  assert.equal(drawNote(`**${address}**`), `<p><strong>${kept}</strong></p>`);
  assert.equal(drawNote(`*${address}*, _${address}_ and ***${address}***.`),
    `<p><em>${kept}</em>, <em>${kept}</em> and <strong><em>${kept}</em></strong>.</p>`);
  assert.equal(drawNote(`**See ${address} now** or **see ${address}**.`), `<p><strong>See ${kept} now</strong> or <strong>see ${kept}</strong>.</p>`);
  assert.equal(drawNote(`It's there *(${address})*`), `<p>It&#39;s there <em>(${kept})</em></p>`);
  assert.equal(drawNote(`"**${address}**" and '_${address}_'`), `<p>&quot;<strong>${kept}</strong>&quot; and &#39;<em>${kept}</em>&#39;</p>`);
});

test("backticks are dropped, and what was between them is kept as written", () => {
  assert.equal(drawNote("Run `git pull` then `rm *.tmp` and `a_b_c`."), "<p>Run git pull then rm *.tmp and a_b_c.</p>");
  assert.equal(drawNote("`*not emphasis*` and `<b>`"), "<p>*not emphasis* and &lt;b&gt;</p>");
  assert.equal(drawNote("An odd ` one"), "<p>An odd  one</p>");
});

test("a fenced block is kept line by line, with nothing in it read as Markdown", () => {
  assert.equal(drawNote("Before\n```\nline one\n  # line **two**\n\n- <b>three</b>\n```\nAfter"),
    "<p>Before</p><pre>line one\n  # line **two**\n\n- &lt;b&gt;three&lt;/b&gt;</pre><p>After</p>");
  // The language named after the marks is not text, and tildes fence too.
  assert.equal(drawNote("```python\nprint(1)\n```"), "<pre>print(1)</pre>");
  assert.equal(drawNote("~~~\n``` inside\n~~~"), "<pre>``` inside</pre>");
});

test("a fenced block never closed runs to the end of the note", () => {
  assert.equal(drawNote("```\none\n# two"), "<pre>one\n# two</pre>");
});

test("a quoted line is drawn as a quote", () => {
  assert.equal(drawNote("> A quoted line"), "<blockquote><p>A quoted line</p></blockquote>");
  assert.equal(drawNote("Said:\n> one **two**\n> three\n\nAfter"),
    "<p>Said:</p><blockquote><p>one <strong>two</strong> three</p></blockquote><p>After</p>");
  assert.equal(drawNote("> <i>x</i>"), "<blockquote><p>&lt;i&gt;x&lt;/i&gt;</p></blockquote>");
});

test("a note written by hand is drawn with none of its marks showing", () => {
  const html = drawNote(["# By hand", "", "Some *italic* words, some `code`, and a [link](https://example.invalid/).", "",
    "1. First step", "2. Second step", "", "* A star bullet", "", "- A parent item", "  - A nested item", "",
    "#### A fourth-level heading", "", "> A quoted line", "", "```", "code line one", "code line two", "```", "", "---"].join("\n"));
  assert.equal(html, "<h1>By hand</h1><p>Some <em>italic</em> words, some code, and a link.</p>"
    + "<ol><li>First step</li><li>Second step</li></ol><ul><li>A star bullet</li></ul>"
    + "<ul><li>A parent item<ul><li>A nested item</li></ul></li></ul><h3>A fourth-level heading</h3>"
    + "<blockquote><p>A quoted line</p></blockquote><pre>code line one\ncode line two</pre><hr>");
});

// The page's script over a small stand-in for the page: the nodes it asks for by id, and fetch
// answering as the test says. What the page then shows is read from those nodes.
function standIn(fetch, hash = "") {
  const nodes = {};
  const node = () => ({ hidden: true, textContent: "", href: "", children: [], replaceChildren(...c) { this.children = c; }, append(...c) { this.children.push(...c); } });
  for (const id of ["list", "note", "body", "notice", "message", "message-link"]) nodes[id] = node();
  const location = { hash };
  const sandbox = {
    document: { getElementById: (id) => nodes[id], createElement: node, importNode: (n) => n },
    window: { addEventListener() {}, scrollTo() {}, location },
    DOMParser: class { parseFromString(html) { return { body: { childNodes: [{ html }] } }; } },
    fetch,
    encodeURIComponent, decodeURIComponent, Array, String, Date, Promise,
  };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(NOTE, sandbox);
  vm.runInNewContext(SCRIPT, sandbox);
  return { nodes, location, page: sandbox.NovaPlans };
}

// Nova's answer to every request, as fetch gives it.
const answering = (body, status = 200) => async () => ({ ok: status >= 200 && status < 300, status, json: async () => body });

// The page once its first answer is drawn: what each part says, or null for a part not shown.
async function drawn(fetch, hash = "") {
  const { nodes, page } = standIn(fetch, hash);
  await page.ready;
  const said = (id) => (nodes[id].hidden ? null : nodes[id].textContent);
  return { message: said("message"), link: said("message-link"), linkTo: nodes["message-link"].href,
           notice: said("notice"), rows: nodes.list.hidden ? null : nodes.list.children.length };
}

const PLAN = { name: "2026-11-20-garage-shelving.md", title: "Garage shelving", day: "2026-11-20" };
const NOT_SET_UP = "Plans need your notes vault, which isn't set up. Add its git address and Nova's key for it on the settings page, under Plans.";
const SWITCHED_OFF = "Writing up plans is switched off on the settings page, under Plans.";

test("a slow answer to an earlier view doesn't draw over a newer one", async () => {
  const waiting = [];
  const { nodes, location, page } = standIn((address) => new Promise((resolve) => waiting.push({ address, resolve })), "#a.md");
  const reply = (index, body) => waiting[index].resolve({ ok: true, status: 200, json: async () => body });
  assert.ok(waiting[0].address.includes("name=a.md"));
  location.hash = "#b.md";
  page.show();
  reply(1, { name: "b.md", text: "# B" });
  await new Promise((resolve) => setTimeout(resolve, 20));
  reply(0, { name: "a.md", text: "# A" });
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(nodes.body.children.length, 1);
  assert.equal(nodes.body.children[0].html, "<h1>B</h1>");
});

test("the plans are listed, with nothing said over them while all is well", async () => {
  const page = await drawn(answering({ plans: [PLAN, PLAN], set_up: true, enabled: true }));
  assert.equal(page.rows, 2);
  assert.equal(page.message, null);
  assert.equal(page.link, null);
  assert.equal(page.notice, null);
});

test("with no plans yet and nothing wrong the page says how one is made", async () => {
  const page = await drawn(answering({ plans: [], set_up: true, enabled: true }));
  assert.equal(page.message, "No plans yet. Say 'write that up' in a conversation.");
  assert.equal(page.link, null);
});

test("an answer which doesn't say whether plans are set up is read as all well", async () => {
  // An older Nova's answer: the list alone.
  assert.equal((await drawn(answering({ plans: [] }))).message, "No plans yet. Say 'write that up' in a conversation.");
  assert.equal((await drawn(answering({ plans: [PLAN] }))).notice, null);
});

test("with the vault not set up the page says what plans need, never to say 'write that up'", async () => {
  // What every new install shows: nothing said in a conversation would write a plan.
  const page = await drawn(answering({ plans: [], set_up: false, enabled: true }));
  assert.equal(page.message, NOT_SET_UP);
  assert.equal(page.link, "Open the settings page");
  assert.equal(page.linkTo, "/#plans");
  assert.equal(page.rows, null);
});

test("with plans switched off the page says so, and where", async () => {
  const page = await drawn(answering({ plans: [], set_up: true, enabled: false }));
  assert.equal(page.message, SWITCHED_OFF);
  assert.equal(page.link, "Open the settings page");
  assert.equal(page.linkTo, "/#plans");
});

test("the vault not set up is said before plans switched off, as the voice says it", async () => {
  assert.equal((await drawn(answering({ plans: [], set_up: false, enabled: false }))).message, NOT_SET_UP);
});

test("plans already written are still listed, with what is wrong over them", async () => {
  const off = await drawn(answering({ plans: [PLAN], set_up: true, enabled: false }));
  assert.equal(off.rows, 1);
  assert.equal(off.notice, SWITCHED_OFF);
  assert.equal(off.message, null);
  assert.equal(off.link, null);
  assert.equal((await drawn(answering({ plans: [PLAN], set_up: false, enabled: true }))).notice, NOT_SET_UP);
});

test("a vault Nova couldn't fetch is said over the list, which may be old", async () => {
  const page = await drawn(answering({ plans: [PLAN], set_up: true, enabled: true, fetch_failed: true }));
  assert.equal(page.rows, 1);
  assert.equal(page.notice, "Nova couldn't fetch your notes vault, so this list may be old.");
  assert.equal(page.message, null);
});

test("with no plans and the vault not fetched the page doesn't say there are none", async () => {
  const page = await drawn(answering({ plans: [], set_up: true, enabled: true, fetch_failed: true }));
  assert.equal(page.message, "Nova couldn't fetch your notes vault, so any plans in it aren't shown.");
  assert.equal(page.link, "Open the settings page");
  assert.equal(page.linkTo, "/#plans");
});

test("plans switched off is said before a vault not fetched", async () => {
  const page = await drawn(answering({ plans: [PLAN], set_up: true, enabled: false, fetch_failed: true }));
  assert.equal(page.notice, SWITCHED_OFF);
});

test("a note is shown without what was said over the list", async () => {
  const { nodes, location, page } = standIn(answering({ plans: [PLAN], set_up: true, enabled: false, name: "a.md", text: "# A" }));
  await page.ready;
  assert.equal(nodes.notice.hidden, false);
  location.hash = "#a.md";
  await page.show();
  assert.equal(nodes.notice.hidden, true);
  assert.equal(nodes.note.hidden, false);
});

// What is said when there's no answer to draw.

test("Nova out of reach is said as the other pages say it", async () => {
  const page = await drawn(async () => { throw new TypeError("no network"); });
  assert.equal(page.message, "Couldn't reach Nova. Try again in a moment.");
  assert.equal(page.link, null);
  assert.equal(page.rows, null);
});

test("not logged in through the proxy, the page says to log in first, with the way there", async () => {
  const page = await drawn(answering({ success: false, message: "Log in first." }, 401));
  assert.equal(page.message, "Log in first, then open your plans again.");
  assert.equal(page.link, "Log in");
  assert.equal(page.linkTo, "/");
});

test("a Tailscale login which isn't let in is told so, not told to log in", async () => {
  // There is nothing to log in to at the Tailscale address: the same refusal waits there, in words
  // which say what to change.
  const page = await drawn(async () => ({ ok: false, status: 403, json: async () => { throw new SyntaxError("not JSON"); } }));
  assert.equal(page.message, "This Tailscale login isn't let in. The settings page says what to change.");
  assert.equal(page.link, "Open the settings page");
  assert.equal(page.linkTo, "/");
});

test("a plan which isn't there is said, with the way back to the list", async () => {
  const page = await drawn(answering({ success: false, message: "There's no plan by that name." }, 404), "#gone.md");
  assert.equal(page.message, "There's no plan by that name.");
  assert.equal(page.link, "See your plans");
  assert.equal(page.linkTo, "#");
});

test("an answer which can't be read is said as something which will pass", async () => {
  const unread = await drawn(async () => ({ ok: true, status: 200, json: async () => { throw new SyntaxError("not JSON"); } }));
  assert.equal(unread.message, "Nova couldn't open your plans right now. Try again in a moment.");
  assert.equal(unread.link, null);
  assert.equal((await drawn(answering({ success: false }, 500))).message, "Nova couldn't open your plans right now. Try again in a moment.");
});
