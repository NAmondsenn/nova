// The article page - see voice_assistant/web/article.js and article.html.
//
// The script is run in a context of its own over a small stand-in for the page: nodes which keep
// their children, text and classes, and a fetch which answers as the test says. What the article
// says is a model's words from alerts and feeds, so most of these are about what is only text.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const web = (name) => readFileSync(new URL(`../../voice_assistant/web/${name}`, import.meta.url), "utf8");
const SCRIPT = web("article.js");
const HTML = web("article.html");

const ID = "a1".repeat(16);

class Node {
  constructor(tag = "div") {
    this.tag = tag;
    this.children = [];
    this.className = "";
    this.hidden = false;
    this.dataset = {};
    this.text = "";
    this.href = "";
  }

  get textContent() {
    return this.children.length ? this.children.map((child) => child.textContent).join("") : this.text;
  }

  set textContent(value) {
    this.children = [];
    this.text = String(value);
  }

  set innerHTML(value) {
    throw new Error(`innerHTML was set to ${String(value).slice(0, 40)}`);
  }

  append(...nodes) {
    this.children.push(...nodes);
  }

  replaceChildren(...nodes) {
    this.children = [...nodes];
    this.text = "";
  }

  all() {
    return [this, ...this.children.flatMap((child) => child.all())];
  }
}

function standIn(answer) {
  const nodes = {};
  for (const [, id, rest] of HTML.matchAll(/<[a-z0-9]+ [^>]*?id="([^"]+)"([^>]*)>/g)) {
    nodes[id] = new Node();
    nodes[id].hidden = /\shidden(\s|>|$)/.test(` ${rest}`);
  }
  const sandbox = {
    document: { getElementById: (id) => nodes[id], createElement: (tag) => new Node(tag) },
    fetch: async () => ({ ok: (answer.status ?? 200) < 300, status: answer.status ?? 200, json: async () => answer.body }),
    Array, String, Number, Date,
  };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(SCRIPT, sandbox);
  return { nodes, ready: sandbox.NovaArticle.ready };
}

const article = (day, text, jobs = []) => ({ day, written_at: 1, spoken: "Morning.", plain: false,
  sections: [{ key: "lab", title: "The lab", text, jobs }] });

test("article text is drawn as text, never as markup", async () => {
  const { nodes, ready } = standIn({ body: { articles: [article("2026-12-24", "<img src=x onerror=alert(1)>")] } });
  await ready;
  const all = nodes.days.all();
  assert.ok(!all.some((node) => node.tag === "img"));
  assert.ok(nodes.days.textContent.includes("<img src=x onerror=alert(1)>"));
  assert.equal(nodes.days.hidden, false);
});

test("days are drawn in the order given, newest first", async () => {
  const { nodes, ready } = standIn({ body: { articles: [article("2026-12-24", "Today."), article("2026-12-23", "Before.")] } });
  await ready;
  assert.deepEqual(nodes.days.children.map((day) => day.dataset.day), ["2026-12-24", "2026-12-23"]);
});

test("a job id links to the jobs page, and one which isn't an id doesn't", async () => {
  const { nodes, ready } = standIn({ body: { articles: [article("2026-12-24", "x", [ID, '"><script>x</script>', 5])] } });
  await ready;
  const links = nodes.days.all().filter((node) => node.tag === "a");
  assert.deepEqual(links.map((link) => link.href), [`/jobs#${ID}`]);
});

test("nothing kept says so, and a refused login says where to log in", async () => {
  const none = standIn({ body: { articles: [] } });
  await none.ready;
  assert.ok(none.nodes.message.textContent.startsWith("No article yet"));
  assert.equal(none.nodes.days.hidden, true);
  const refused = standIn({ status: 401 });
  await refused.ready;
  assert.equal(refused.nodes["message-link"].href, "/");
});
