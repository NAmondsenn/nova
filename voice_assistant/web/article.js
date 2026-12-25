// The article page - see voice_assistant/article.py, which writes the articles, and
// settings_page.py, which serves this.
//
// The kept articles come from /api/article, newest first: today's at the top, the earlier days
// below, each part a card. Read only. What the article says was written by a model from alerts,
// headlines and the lab, so it reaches the page only as text (textContent); a job id becomes a
// link to /jobs#<id> only if it looks like one of the helper's, and is never markup.
//
// Through NPM, /api/article needs the settings page's login, which this page hasn't a form for:
// refused, it says so and links to the settings page to log in there.

"use strict";

(() => {
  const LIST = "/api/article";

  // The helper's ids, as the Jobs page checks them.
  const JOB_ID = /^[0-9a-f]{32}$/;
  const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // "24 Dec", with the year if it isn't this one, from "2026-12-24".
  function daySaid(text) {
    const found = DAY.exec(text || "");
    if (!found) return "";
    const said = `${Number(found[3])} ${MONTHS[Number(found[2]) - 1]}`;
    return Number(found[1]) === new Date().getFullYear() ? said : `${said} ${found[1]}`;
  }

  // Says why there's nothing to show, with a link onwards if there's somewhere to go.
  function say(text, link, linkText) {
    document.getElementById("days").hidden = true;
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

  // One part of a day as a card: its title, its words as paragraphs, then a link to each job it came from.
  function drawSection(section) {
    const card = el("section", "card");
    card.append(el("h3", "", String(section.title ?? "")));
    for (const line of String(section.text ?? "").split(/\n+/)) {
      if (line.trim()) card.append(el("p", "", line));
    }
    const ids = (Array.isArray(section.jobs) ? section.jobs : []).filter((id) => typeof id === "string" && JOB_ID.test(id));
    if (ids.length) {
      const jobs = el("p", "jobs");
      for (const id of ids) {
        const link = el("a", "", "The job");
        link.href = `/jobs#${id}`;
        jobs.append(link);
      }
      card.append(jobs);
    }
    return card;
  }

  function drawDay(article) {
    const day = el("article", "day");
    day.dataset.day = String(article.day ?? "");
    day.append(el("h2", "", daySaid(article.day) || String(article.day ?? "")));
    if (article.spoken) day.append(el("p", "spoken", String(article.spoken)));
    for (const section of Array.isArray(article.sections) ? article.sections : []) day.append(drawSection(section));
    return day;
  }

  async function show() {
    let response;
    try {
      response = await fetch(LIST, { cache: "no-store", credentials: "same-origin" });
    } catch {
      say("Couldn't reach Nova. Try again in a moment.");
      return;
    }
    if (response.status === 401) return say("Log in first, then open your article again.", "/", "Log in");
    if (response.status === 403) {
      return say("This Tailscale login isn't let in. The settings page says what to change.", "/", "Open the settings page");
    }
    let found = null;
    try {
      if (response.ok) found = await response.json();
    } catch {
      found = null;
    }
    if (!found) return say("Nova couldn't open your article right now. Try again in a moment.");
    const articles = Array.isArray(found.articles) ? found.articles : [];
    if (!articles.length) return say("No article yet. The first is written at the time set on the settings page.");
    const days = document.getElementById("days");
    days.replaceChildren(...articles.map(drawDay));
    document.getElementById("message").hidden = true;
    document.getElementById("message-link").hidden = true;
    days.hidden = false;
  }

  // Only in a browser's page - the tests also run this with no page at all.
  const ready = typeof document === "undefined" || !document ? Promise.resolve() : show();
  globalThis.NovaArticle = { show, ready, daySaid };
})();
