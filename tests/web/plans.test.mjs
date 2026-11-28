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
