// The plans page's note drawing - see voice_assistant/web/plans.js and plans.html.
//
// The script is run in a context of its own with no page at all, as approve.js's is: it then
// only makes its functions, which are compared here as strings. Nothing from a note may reach
// the page as markup, so most of these are about what is escaped.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const SCRIPT = readFileSync(new URL("../../voice_assistant/web/plans.js", import.meta.url), "utf8");

const context = { globalThis: null };
context.globalThis = context;
vm.runInNewContext(SCRIPT, context);
const { drawNote, stripFrontMatter } = context.NovaPlans;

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
