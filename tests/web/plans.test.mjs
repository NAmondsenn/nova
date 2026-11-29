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

// The page's script over a small stand-in for the page, to see what a slow answer does.
test("a slow answer to an earlier view doesn't draw over a newer one", async () => {
  const nodes = {};
  const node = () => ({ hidden: true, textContent: "", children: [], replaceChildren(...c) { this.children = c; }, append(...c) { this.children.push(...c); } });
  for (const id of ["list", "note", "body", "message", "message-link"]) nodes[id] = node();
  const waiting = [];
  const location = { hash: "#a.md" };
  const sandbox = {
    document: { getElementById: (id) => nodes[id], createElement: node, importNode: (n) => n },
    window: { addEventListener() {}, scrollTo() {}, location },
    DOMParser: class { parseFromString(html) { return { body: { childNodes: [{ html }] } }; } },
    fetch: (address) => new Promise((resolve) => waiting.push({ address, resolve })),
    encodeURIComponent, decodeURIComponent, Array, String, Date, Promise,
  };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(SCRIPT, sandbox);
  const reply = (index, body) => waiting[index].resolve({ ok: true, status: 200, json: async () => body });
  assert.ok(waiting[0].address.includes("name=a.md"));
  location.hash = "#b.md";
  sandbox.NovaPlans.show();
  reply(1, { name: "b.md", text: "# B" });
  await new Promise((resolve) => setTimeout(resolve, 20));
  reply(0, { name: "a.md", text: "# A" });
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.equal(nodes.body.children.length, 1);
  assert.equal(nodes.body.children[0].html, "<h1>B</h1>");
});
