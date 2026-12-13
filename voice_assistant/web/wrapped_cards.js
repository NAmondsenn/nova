// The Wrapped's cards drawn - see wrapped_story.js, which works out what each card says, and wrapped.js,
// which shows them one after another as the story.
//
// NovaWrappedCards.make(card, context) draws one card of the story as <section class="card card-<kind>">,
// and NovaWrappedCards.answer(section, chosen) shows the guess answered. The context is what the page
// knows and a card doesn't: picture(n) is the address of a picture by its number, or null where there is
// none, reduced says whether motion is turned down, and others are the other saved Wrapped to link to.
//
// Every kind is dressed as mock-up C draws it: lit by a pair of colour glows drifting behind it (or, the
// peak hour, by its own sunrise), its parts moving in, each look in wrapped_cards.css. Changing how a kind
// looks means changing its own function here and its part of that stylesheet, and no more: the page finds
// a few things on a card by these, which every drawing of it keeps,
//   [data-choice="<n>"]   each choice of the guess, a button, which wrapped.js sees tapped and answers,
//   [data-action="save"]  the summary's Save image button, which wrapped.js saves the picture from,
//   [data-action="again"] the summary's Watch again button, which wrapped.js starts the story over from,
//   a[href]               the summary's links to the other Wrapped, which are simply followed.
//
// A figure which a card may not have is null, and the card is drawn without it. Everything from a
// Wrapped goes on the page as text, never as markup, and a style is only ever set through the CSSOM, as
// the page's Content-Security-Policy allows nothing inline. A card's words are all the story's
// (wrapped_story.js): only its shapes are made here. How a part moves in, and when, is the stylesheet's.
// What's set here is only a part's place in a row of them (--at), and what it shows: where a reel stops
// (--to), how tall a bar is (--height), how far a cover turns (--turn), how big a bubble is (--size, and
// the room the bubbles have: --rows, --wide, --extra, --fallback), how long the months' labels are
// (--reach), how many lines the guess's answer will take (--answer), and the size of type which fits its
// words in their place (--fit).

"use strict";

(() => {
  // With more other Wrapped than this to link to, the summary's banner is lower, to give them room.
  const MANY_OTHERS = 8;

  // The intro's wall: the order of the covers in a block of four rows of four, so that with eight no
  // cover is beside or over itself, even where one block meets the next. With fewer, it goes round them.
  // Three blocks, so that it never runs out as it scrolls by one.
  const WALL = [0, 1, 2, 3, 4, 5, 6, 7, 2, 7, 0, 4, 3, 6, 1, 5];
  const WALL_BLOCKS = 3;

  // How many figures an odometer's reel has: 0 to 9, three times over, so that it spins twice and then
  // stops on its own digit in the third.
  const REEL = 30;

  // The largest an odometer's figure is, in the card's em, and the widest it may be: a digit takes about
  // 0.62 of the type's size across, and a comma 0.3.
  const ODOMETER_SIZE = 7.5;
  const ODOMETER_WIDTH = 21;

  // How wide a card's words may be, in its em: a card is at least 24.4 of them across, less its sides.
  // And how wide the summary's glass is inside them, for its figures.
  const WIDTH = 21;
  const GLASS_WIDTH = 18.5;

  // How far each of the top songs two to five turns in the fan, in degrees, by its place: the nearer the
  // top, the nearer the middle, on alternate sides, as a hand of cards is held.
  const TURNS = new Map([[2, 13], [3, -13], [4, 26], [5, -26]]);

  // The top five's bubbles: how much height the card has for them where it can't be measured (a browser
  // without container units), and how tall, in the card's em, the pill under the top one and each row's
  // gap and names are, beside the bubbles themselves.
  const FIVE_ROOM = 27;
  const FIVE_TAG = 0.75;
  const FIVE_ROW = 2.2;

  // How wide a summary's figure may be, in the card's em, and still share its line with the others.
  const SHARED = 9;

  // The size of the guess's answer, in the card's em, which the room kept for it is counted at.
  const ANSWER_SIZE = 1.0625;

  const SVG = "http://www.w3.org/2000/svg";

  // The card each section was drawn from, so that answering can say what was right.
  const drawn = new WeakMap();

  // Helpers

  // A list, or an empty one if it isn't one.
  const listOf = (value) => (Array.isArray(value) ? value : []);

  // An element, its text as text.
  function element(tag, text, className) {
    const made = document.createElement(tag);
    if (text !== undefined && text !== null) made.textContent = String(text);
    if (className) made.className = className;
    return made;
  }

  // An element of words, a line of them unless it says otherwise, or nothing where there are none.
  function words(text, className = "line", tag = "p") {
    return typeof text === "string" && text ? element(tag, text, className) : null;
  }

  // Puts the parts there are into a parent in order, leaving out those which are null.
  function put(parent, ...parts) {
    for (const part of parts) {
      if (part) parent.append(part);
    }
    return parent;
  }

  // A picture, or null where there is none to ask for. One which won't load is taken off the page, rather
  // than leave the browser's broken one, unless `broken` says what else to do with it.
  function image(scene, number, className, broken) {
    const address = scene.picture(number);
    if (!address) return null;
    const made = element("img", null, className);
    made.alt = "";
    made.decoding = "async";
    made.src = address;
    made.addEventListener("error", () => (broken ? broken(made) : made.remove()), { once: true });
    return made;
  }

  // A part of a card which moves in: "rise", "pop" or "fade", as wrapped_cards.css has them. Null stays null.
  function moving(made, way) {
    if (made) made.classList.add(way);
    return made;
  }

  // Where a part stands in a row of them, from 0, which the stylesheet times its way in by.
  function placed(made, at) {
    made.style.setProperty("--at", String(at));
    return made;
  }

  // A drawing, of paths in a 24 by 24 box, which a screen reader passes over.
  function drawing(className, ...paths) {
    const made = document.createElementNS(SVG, "svg");
    made.setAttribute("viewBox", "0 0 24 24");
    made.setAttribute("class", className);
    made.setAttribute("aria-hidden", "true");
    for (const path of paths) {
      const line = document.createElementNS(SVG, "path");
      line.setAttribute("d", path);
      made.append(line);
    }
    return made;
  }

  // The glows of a card, behind everything on it, both unless it says which: their colours and places are
  // its kind's.
  function glows(holder, which = ["one", "two"]) {
    for (const one of which) {
      const glow = element("div", null, `glow ${one}`);
      glow.setAttribute("aria-hidden", "true");
      holder.append(glow);
    }
  }

  // A cover, or where there is none or it won't load, a tile of colour with a note on it.
  function cover(scene, number, className) {
    const note = () => put(element("div", null, `${className} note`), drawing("glyph",
      "M8 5.5 20 3v12.6a3 3 0 1 1-2-2.83V7.1l-8 1.8v8.7a3 3 0 1 1-2-2.83z"));
    return image(scene, number, className, (made) => made.replaceWith(note())) || note();
  }

  // An artist's picture, or where there is none or it won't load, a tinted circle with their initials: the
  // first letters of the first two words of their name.
  function face(scene, number, name, className) {
    const letters = String(name || "").trim().split(/\s+/).filter(Boolean).slice(0, 2)
      .map((word) => Array.from(word)[0]).join("").toUpperCase() || "?";
    const initials = () => {
      // Their name is beside it, so a screen reader needn't hear the letters as well.
      const made = put(element("div", null, `${className} initials`), element("span", letters));
      made.setAttribute("aria-hidden", "true");
      return made;
    };
    return image(scene, number, className, (made) => made.replaceWith(initials())) || initials();
  }

  // About how wide a text is, in its own em: capitals, figures and the wide small letters wider than the
  // others, and spaces, stops and thin letters narrower. It errs wide, so that a word thought to fit does.
  function across(text) {
    let width = 0;
    for (const character of String(text)) {
      if (/[\s.,:;'’!|ijl]/.test(character)) width += 0.3;
      else if (/[ftr()-]/.test(character)) width += 0.4;
      else if (/[A-Z0-9mw@&%#]/.test(character)) width += 0.68;
      else width += 0.56;
    }
    return width;
  }

  // How wide each of a text's words is, in its own em: see across().
  const widths = (text) => String(text).split(/\s+/).filter(Boolean).map(across);

  // How many lines words of these widths take at a size of type, in the card's em, on lines no wider than
  // `width`: broken at their spaces, greedily, as a browser breaks them. None for no words.
  function linesOf(sizes, size, width) {
    let lines = 0;
    let used = 0;
    for (const word of sizes) {
      const next = used + (across(" ") + word) * size;
      if (lines && next <= width) {
        used = next;
      } else {
        lines++;
        used = word * size;
      }
    }
    return lines;
  }

  // The size of type, in the card's em, at which a text is as big as its place allows: no bigger than
  // `most`, its words on lines no wider than `width`, and its lines, `leading` apart, no taller than
  // `height` in all. Never smaller than `least`, where the stylesheet breaks a word too long for its line.
  function fitted(text, most, least, width, height, leading) {
    const sizes = widths(text);
    for (let size = most; size > least; size *= 0.96) {
      if (Math.max(0, ...sizes) * size > width) continue;
      if (linesOf(sizes, size, width) * size * leading <= height) return size;
    }
    return least;
  }

  // Words as big as their place on the card allows: see fitted(). Null stays null.
  function sized(made, most, least, height, leading) {
    if (made) made.style.setProperty("--fit", `${fitted(made.textContent, most, least, WIDTH, height, leading).toFixed(2)}em`);
    return made;
  }

  // The minutes as an odometer: a reel of figures for each digit, which spins and stops on it, the first
  // from the left soonest; a comma stands still. Read out as the figure, not as the reels' thirty digits.
  function odometer(figure) {
    const reels = element("span", null, "odometer");
    reels.setAttribute("aria-hidden", "true");
    let digits = 0;
    let marks = 0;
    for (const character of figure) {
      if (!/\d/.test(character)) {
        reels.append(element("span", character, "mark"));
        marks++;
        continue;
      }
      const strip = placed(element("span", null, "figures"), digits++);
      for (let turn = 0; turn < REEL; turn++) strip.append(element("span", turn % 10));
      // Twice round, then its own digit.
      strip.style.setProperty("--to", String(REEL - 10 + Number(character)));
      reels.append(put(element("span", null, "reel"), strip));
    }
    // As big as it can be while it still fits across the card.
    const size = Math.min(ODOMETER_SIZE, ODOMETER_WIDTH / (0.62 * digits + 0.3 * marks));
    reels.style.setProperty("--fit", `${size.toFixed(2)}em`);
    return put(element("p", null, "figure"), element("span", figure, "sr"), reels);
  }

  // The cards, one function for each kind of them

  // The month's covers as a tilted wall, scrolling slowly up behind a dark fade, and its name rising at the
  // foot. Without covers, no wall, and the glows have the card.
  function drawIntro(section, card, scene) {
    const numbers = listOf(card.covers).filter((number) => scene.picture(number));
    if (numbers.length) {
      const covers = element("div", null, "wall-covers");
      for (let block = 0; block < WALL_BLOCKS; block++) {
        for (const at of WALL) {
          // One which won't load leaves its place, or the wall would come apart as it scrolls.
          put(covers, image(scene, numbers[at % numbers.length], null, (made) => made.replaceWith(element("span", null, "lost"))));
        }
      }
      const wall = put(element("div", null, "wall"), covers);
      wall.setAttribute("aria-hidden", "true");
      put(section, wall, element("div", null, "wall-fade"));
    } else {
      section.classList.add("bare");
    }
    glows(section);
    const title = element("h1", null, "title");
    listOf(card.title).forEach((word, at) => {
      if (at) title.append(" ");
      title.append(placed(element("span", word, "rise"), at));
    });
    put(section, moving(words(card.pill, "pill", "span"), "pop"), moving(words(card.dates, "dates"), "fade"),
      title.childElementCount ? title : null, moving(words(card.line), "rise"));
  }

  // The minutes rolling up on an odometer, then what they come to, and three tiles of the rest popping in.
  function drawMinutes(section, card) {
    glows(section);
    const tiles = element("div", null, "tiles");
    listOf(card.tiles).forEach((tile, at) => {
      // A space between the figure and its word, for a screen reader: it isn't seen.
      tiles.append(placed(put(element("div", null, "tile pop"), element("b", tile.figure), " ", element("span", tile.label)), at));
    });
    put(section, moving(words(card.kicker, "kicker"), "rise"), typeof card.figure === "string" ? odometer(card.figure) : null,
      moving(words(card.label, "name"), "rise"), moving(words(card.sentence), "rise"), tiles.childElementCount ? tiles : null);
  }

  // A month as a calendar: a tile for each day, lit by the day's plays in five steps, the biggest yellow and
  // ringed, each lighting up in turn; then the biggest day's plays.
  function drawDays(section, card) {
    glows(section);
    const heads = element("div", null, "weekdays rise");
    heads.setAttribute("aria-hidden", "true");
    for (const letter of listOf(card.weekdays)) heads.append(element("span", letter));
    // Its tiles say how much was played by their light alone: read out, they would only be numbers, and the
    // words over and under them say what they show.
    const calendar = element("div", null, "calendar");
    calendar.setAttribute("aria-hidden", "true");
    for (const cell of listOf(card.cells)) {
      if (cell.blank) {
        calendar.append(element("span", null, "cell blank"));
        continue;
      }
      const day = placed(element("span", null, "cell day"), cell.day);
      // A day outside the Wrapped's window wasn't counted, which isn't the same as a day of no plays: one is
      // outlined, the other dark.
      if (typeof cell.level === "number") {
        day.dataset.level = String(cell.level);
        if (cell.level > 0) day.append(element("i", null, "light"));
      } else {
        day.classList.add("uncounted");
      }
      day.append(element("b", cell.day));
      if (cell.biggest) {
        day.classList.add("biggest");
        day.append(element("i", null, "ring"));
      }
      calendar.append(day);
    }
    const parts = card.biggestParts;
    const standout = parts ? put(element("p", null, "standout rise"), element("b", parts.figure), " ", element("span", parts.words)) : null;
    put(section, moving(words(card.kicker, "kicker"), "rise"), moving(words(card.headline, "title", "h2"), "rise"),
      heads, calendar, standout);
  }

  // A year month by month: a bar of minutes for each month growing up, the biggest yellow, with the month
  // and its top artist under it; then the biggest month and day. A month whose minutes aren't known has an
  // outlined place and no bar, as it isn't a month of none.
  function drawMonths(section, card) {
    glows(section);
    const bars = listOf(card.bars);
    const known = bars.map((bar) => bar.minutes).filter((minutes) => typeof minutes === "number" && minutes >= 0);
    const most = known.length ? Math.max(...known) : 0;
    const chart = element("ol", null, "chart");
    // The most characters of a month or an artist under a bar, which its strip is made as long as.
    const reach = Math.max(0, ...bars.map((bar) => Math.max(String(bar.label || "").length, String(bar.artist || "").length)));
    chart.style.setProperty("--reach", String(reach));
    bars.forEach((bar, at) => {
      const slot = element("span", null, "slot");
      if (typeof bar.minutes === "number" && bar.minutes > 0 && most > 0) {
        const fill = element("i", null, "amount");
        fill.style.setProperty("--height", (bar.minutes / most).toFixed(4));
        slot.append(fill);
      }
      const under = put(element("span", null, "under fade"), element("b", bar.label), " ", words(bar.artist, "", "span"),
        " ", words(bar.said, "sr", "span"));
      const month = placed(put(element("li"), slot, under), at);
      if (bar.biggest) month.classList.add("biggest");
      if (typeof bar.minutes !== "number") month.classList.add("unknown");
      chart.append(month);
    });
    const lines = [words(card.biggest, "", "p"), words(card.day, "", "p")].filter(Boolean);
    put(section, moving(words(card.kicker, "kicker"), "rise"), chart.childElementCount ? chart : null,
      lines.length ? put(element("div", null, "standout rise"), ...lines) : null);
  }

  // The guess: its choices are buttons, which wrapped.js answers through answer() below.
  function drawGuess(section, card, scene) {
    glows(section);
    const lines = listOf(card.lines);
    const choices = element("div", null, "choices");
    listOf(card.choices).forEach((choice, at) => {
      const button = element("button", null, "choice");
      button.type = "button";
      button.dataset.choice = String(at);
      const label = put(element("span", null, "words"), element("b", choice.title), " ", words(choice.artist, "", "span"));
      put(button, cover(scene, choice.picture, "cover"), label, drawing("tick", "M4 12.5l5 5L20 6.5"));
      // Each rises in on a holder of its own, so that a wrong one's shake is the button's alone.
      choices.append(placed(put(element("div", null, "choice-in rise"), button), at));
    });
    // What's shown once it's answered, which answer() fills in.
    const verdict = element("p", null, "verdict");
    verdict.hidden = true;
    const reveal = words(card.reveal, "line reveal");
    if (reveal) reveal.hidden = true;
    const hint = words(card.hint, "hint fade");
    if (hint) hint.prepend(element("i", null, "dot"));
    // Room for the verdict and the answer from the start, so that nothing above moves when he answers: as many
    // lines of the answer as its words come to.
    const after = put(element("div", null, "after"), hint, verdict, reveal);
    after.style.setProperty("--answer", String(reveal ? linesOf(widths(card.reveal), ANSWER_SIZE, WIDTH) : 0));
    put(section, moving(words(card.pill, "pill", "span"), "pop"), moving(sized(words(lines[0], "title", "h2"), 2, 1.4, 4.4, 1.04), "rise"),
      moving(words(lines[1]), "rise"), choices, after);
  }

  // The top five songs' covers as a hand of cards: stacked, then fanning out about a point below them,
  // number one last and so on top, lifting out with a white edge; then number one's title, and two to five
  // in glass.
  function drawSongs(section, card, scene) {
    glows(section);
    const covers = listOf(card.fan);
    const fan = element("div", null, "fan");
    fan.setAttribute("aria-hidden", "true");
    covers.forEach((number, at) => {
      // Its place in the top five, from 1: the fan has number one last.
      const place = covers.length - at;
      // A holder turns, so that a cover which won't load is a note in the same place.
      const leaf = put(element("div", null, place === 1 ? "leaf first" : "leaf"), cover(scene, number, "cover"));
      if (TURNS.has(place)) leaf.style.setProperty("--turn", `${TURNS.get(place)}deg`);
      fan.append(leaf);
    });
    const rest = element("ol", null, "rest");
    listOf(card.rest).forEach((song, at) => {
      const title = put(element("b"), element("span", song.place, "at"), " ", typeof song.title === "string" ? song.title : null);
      rest.append(placed(put(element("li", null, "song rise"), title, words(song.line, "by", "span")), at));
    });
    // The fan in a room of its own, which is what gives on a card too short for everything: see wrapped_cards.css.
    put(section, moving(words(card.heading, "kicker"), "rise"), covers.length ? put(element("div", null, "hand"), fan) : null,
      moving(words(card.kicker, "lead"), "rise"), moving(sized(words(card.title, "title", "h2"), 2.5, 1.5, 5.3, 1.04), "rise"),
      moving(words(card.line), "rise"), rest.childElementCount ? rest : null);
  }

  // The top artist: a black curtain teasing who it is, which lifts on their picture filling the card,
  // zooming slowly out under a dark fade; then their name, huge, at the foot. Without a picture, or with one
  // which won't load, no curtain: the name, a little above the middle, on a green glow.
  function drawArtist(section, card, scene) {
    // The card without a picture: no shade or curtain either, and both glows on it. One whose picture fails
    // becomes it, rather than lift its curtain onto a shade over nothing.
    const bare = () => {
      section.classList.add("bare");
      for (const part of section.querySelectorAll(".photo, .shade, .curtain, .glow")) part.remove();
      glows(section);
    };
    const photo = image(scene, card.picture, "photo", bare);
    if (!photo) {
      bare();
    } else {
      put(section, photo, element("div", null, "shade"));
      glows(section, ["one"]);
    }
    put(section, moving(words(card.kicker, "kicker"), "rise"), moving(sized(words(card.name, "name", "h2"), 7, 2.75, 12, 0.95), "rise"),
      moving(words(card.line), "rise"));
    if (!photo) return;
    // "Your top artist is" and its dots, which blink while it waits.
    const tease = String(card.tease || "");
    const dots = tease.endsWith("...") ? "..." : "";
    const said = put(element("p", null, "tease"), tease.slice(0, tease.length - dots.length), dots ? element("span", dots, "dots") : null);
    const curtain = element("div", null, "curtain");
    // The words under it say the same, once it has lifted.
    curtain.setAttribute("aria-hidden", "true");
    glows(curtain, ["two"]);
    section.append(put(curtain, tease ? said : null));
  }

  // The top five as bubbles, their areas by their plays: the top artist's big, with a pill of their name
  // and plays on its foot, and the others in two rows under it, each bobbing. They take the height the card
  // has to spare, the top one as much as 13.75em across and each of the others its size of that: the
  // stylesheet works it out from the rows' sizes, which are set here.
  function drawFive(section, card, scene) {
    glows(section);
    const bubbles = listOf(card.bubbles);
    // A bubble's size, as a share of the top one's width: more than nothing, and no more than all of it.
    const sizeOf = (bubble) => (Number.isFinite(bubble.size) && bubble.size > 0 ? Math.min(1, bubble.size) : 1);
    const who = (bubble, at) => {
      const made = placed(element("div", null, at ? "who pop" : "who lead pop"), at);
      made.style.setProperty("--size", sizeOf(bubble).toFixed(4));
      return put(made, put(element("div", null, "bob"), face(scene, bubble.picture, bubble.name, "face")));
    };
    // Their name, and their plays as a figure, which a screen reader hears in words instead.
    const named = (bubble, className) => {
      const figure = element("span", bubble.figure, "figure");
      figure.setAttribute("aria-hidden", "true");
      return put(element("p", null, className), element("b", bubble.name), " ", figure, words(bubble.said, "sr", "span"));
    };
    const cluster = element("div", null, "cluster");
    if (bubbles.length) {
      cluster.append(put(element("div", null, "first"), who(bubbles[0], 0), moving(named(bubbles[0], "tag"), "pop")));
    }
    const rows = [bubbles.slice(1, 3), bubbles.slice(3, 5)].filter((row) => row.length);
    rows.forEach((row, index) => {
      cluster.append(put(element("div", null, "row"), ...row.map((bubble, at) => put(who(bubble, 1 + index * 2 + at), named(bubble, "label")))));
    });
    // How tall the rows come to, in the top bubble's widths, with what's beside the bubbles in em; and how
    // wide the wider row is.
    const tallest = rows.reduce((sum, row) => sum + Math.max(...row.map(sizeOf)), 1);
    const widest = Math.max(1, ...rows.map((row) => row.reduce((sum, bubble) => sum + sizeOf(bubble), 0)));
    const extra = FIVE_TAG + rows.length * FIVE_ROW;
    cluster.style.setProperty("--rows", tallest.toFixed(3));
    cluster.style.setProperty("--wide", widest.toFixed(3));
    cluster.style.setProperty("--extra", `${extra.toFixed(2)}em`);
    cluster.style.setProperty("--fallback", `${Math.min(13.75, (FIVE_ROOM - extra) / tallest, (WIDTH - 1.5) / widest).toFixed(2)}em`);
    put(section, moving(words(card.kicker, "kicker"), "rise"), moving(sized(words(card.headline, "title", "h2"), 2.5, 1.75, 5.3, 1.02), "rise"),
      cluster, moving(words(card.caption, "caption"), "fade"));
  }

  // The artists new to the year, their pictures popping in one by one, each with their name and plays.
  function drawNew(section, card, scene) {
    glows(section);
    const list = element("ol", null, "found");
    listOf(card.artists).forEach((artist, at) => {
      const who = put(element("div", null, "who fade"), element("b", artist.name), words(artist.said, "", "span"));
      list.append(placed(put(element("li"), face(scene, artist.picture, artist.name, "face pop"), who), at));
    });
    put(section, moving(sized(words(card.headline, "title", "h2"), 2.5, 1.75, 5.3, 1.02), "rise"),
      list.childElementCount ? list : null);
  }

  // The top album in front of the next two, which spread out behind it; its title, huge, and in glass the
  // next two, or whose all three are.
  function drawAlbum(section, card, scene) {
    glows(section);
    const pictures = listOf(card.pictures);
    const stack = element("div", null, "stack");
    stack.setAttribute("aria-hidden", "true");
    // The second and third behind, spreading out to the left and the right, and number one in front.
    for (const [at, side] of [[1, "left"], [2, "right"], [0, "front"]]) {
      if (at < pictures.length) stack.append(put(element("div", null, `sleeve ${side}`), cover(scene, pictures[at], "cover")));
    }
    put(section, moving(words(card.kicker, "kicker"), "rise"), pictures.length ? stack : null,
      moving(sized(words(card.title, "name", "h2"), 5.25, 2, 8, 1), "rise"), moving(words(card.line), "rise"),
      moving(words(card.panel, "standout"), "rise"));
  }

  // The peak hour, huge, over a sky warming to amber, where a sun rises to the horizon and the day's 24
  // hours stand on it as bars, the peak's bright. One saved before the Wrapped kept its hours has the sun
  // and the horizon, and no bars.
  function drawHour(section, card) {
    // The sky, the sun and the land under the horizon, which are only to be seen.
    for (const part of ["sky", "sun", "ground"]) {
      const made = element("div", null, part);
      made.setAttribute("aria-hidden", "true");
      section.append(made);
    }
    let chart = null;
    const bars = listOf(card.bars);
    if (bars.length) {
      chart = element("div", null, "hours");
      chart.setAttribute("role", "img");
      if (card.barsLabel) chart.setAttribute("aria-label", card.barsLabel);
      bars.forEach((bar, at) => {
        const hour = placed(element("i", null, bar.peak ? "peak" : null), at);
        const height = Number.isFinite(bar.height) ? Math.min(1, Math.max(0, bar.height)) : 0;
        hour.style.setProperty("--height", height.toFixed(4));
        chart.append(hour);
      });
    }
    put(section, moving(words(card.kicker, "kicker"), "rise"), moving(sized(words(card.hour, "hour"), 10.5, 4, 10.2, 0.95), "rise"),
      moving(words(card.listener, "listener"), "rise"), moving(words(card.line), "rise"), chart);
  }

  // The whole on a glass card: the top artist's picture as a banner, the top five artists and songs side by
  // side, and the figures; then Save image and Watch again, and under them, small, every other Wrapped.
  function drawSummary(section, card, scene) {
    glows(section);
    const labels = card.labels || {};
    const banner = put(element("div", null, "banner"), image(scene, card.picture, null), words(card.banner, "masthead"));
    const columns = element("div", null, "columns");
    for (const [label, names] of [[labels.artists, card.artists], [labels.songs, card.songs]]) {
      const list = element("ol");
      for (const name of listOf(names)) list.append(element("li", name));
      if (list.childElementCount) put(columns, put(element("div"), words(label, "head"), list));
    }
    const stats = element("dl", null, "stats");
    for (const stat of listOf(card.stats)) {
      const value = element("dd", stat.value);
      const one = put(element("div", null, "stat"), element("dt", stat.label), value);
      // Which figure it is, for its colour: the minutes are green.
      if (typeof stat.key === "string" && /^[a-z]+$/.test(stat.key)) one.classList.add(`stat-${stat.key}`);
      // One too long to share a line with the others (an album's title can be) has one of its own, its type
      // a step smaller if that fits it in two lines: never cut short.
      if (across(stat.value) * 1.5 > SHARED) {
        one.classList.add("long");
        value.style.setProperty("--fit", `${fitted(stat.value, 1.5, 1.05, GLASS_WIDTH, 3.4, 1.1).toFixed(2)}em`);
      }
      stats.append(one);
    }
    const body = put(element("div", null, "body"), columns.childElementCount ? columns : null, stats.childElementCount ? stats : null);
    const glass = put(element("div", null, "glass pop"), banner, body.childElementCount ? body : null);

    const save = element("button", "Save image", "save rise");
    save.type = "button";
    save.dataset.action = "save";
    const again = element("button", "Watch again", "again rise");
    again.type = "button";
    again.dataset.action = "again";

    // Every other saved Wrapped, newest first, each a link to its own story. A key goes into an address, so
    // is encoded. With more than there's room for, the list scrolls rather than any being left out.
    const others = scene.others.filter((other) => other && typeof other.key === "string");
    let nav = null;
    if (others.length) {
      const list = element("ul");
      for (const other of others) {
        const link = element("a", other.label || other.key);
        link.href = `/wrapped?key=${encodeURIComponent(other.key)}`;
        list.append(put(element("li"), link));
      }
      // Seen as its heading, and heard as the list's name.
      const head = words(labels.others, "head");
      if (head) head.setAttribute("aria-hidden", "true");
      nav = put(element("nav", null, "others fade"), head, list);
      if (labels.others) nav.setAttribute("aria-label", labels.others);
      if (others.length > MANY_OTHERS) section.classList.add("many");
    }
    put(section, glass, put(element("div", null, "actions"), save, again), nav);
    fitNames(section);
  }

  // Cuts a summary's names to one line (the class "cut") where, whole, they would run what's under them on below the
  // card's room, into the chip's, and only there. A phone's height, its browser's bars and how long the names are all
  // decide that, so it is measured: once the card is laid out, whenever its size changes, and once its type has come.
  // To the fraction of a pixel, as an overrun can be that small; the card's sliding in moves it and all on it alike.
  function fitNames(section) {
    let observer = null;
    let shown = false;
    const check = () => {
      // A card which has been on the page and gone from it has nothing left to fit, and its observer is let go.
      if (!section.isConnected) {
        if (shown && observer) observer.disconnect();
        return;
      }
      shown = true;
      section.classList.remove("cut");
      const last = section.querySelector(":scope > .others") || section.querySelector(":scope > .actions");
      const room = section.getBoundingClientRect().bottom - parseFloat(getComputedStyle(section).paddingBottom);
      if (last && last.getBoundingClientRect().bottom > room + 0.5) section.classList.add("cut");
    };
    if (typeof ResizeObserver === "function") {
      observer = new ResizeObserver(check);
      observer.observe(section);
    }
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(check, () => {});
  }

  const DRAW = new Map([
    ["intro", drawIntro], ["minutes", drawMinutes], ["days", drawDays], ["months", drawMonths],
    ["guess", drawGuess], ["songs", drawSongs], ["artist", drawArtist], ["five", drawFive],
    ["new", drawNew], ["album", drawAlbum], ["hour", drawHour], ["summary", drawSummary],
  ]);

  // Making and answering

  // One card, drawn from what the story says of it. A kind this doesn't know is an empty card, so a story
  // from a newer script than this one still goes on.
  function make(card, context) {
    const scene = {
      picture: context && typeof context.picture === "function" ? context.picture : () => null,
      reduced: Boolean(context && context.reduced),
      others: context ? listOf(context.others) : [],
    };
    const kind = card && typeof card.kind === "string" ? card.kind : "";
    const section = element("section", null, `card card-${kind}`);
    const draw = DRAW.get(kind);
    if (draw) draw(section, card, scene);
    drawn.set(section, card);
    return section;
  }

  // The guess answered with the choice at `chosen`, from 0: the right one lights up green with a tick, a
  // wrong pick shakes with a red edge and the other dims, and the verdict and the answer are shown. Once only.
  function answer(section, chosen) {
    const card = drawn.get(section);
    if (!card || card.kind !== "guess" || section.classList.contains("answered")) return;
    const choices = listOf(card.choices);
    if (!Number.isInteger(chosen) || chosen < 0 || chosen >= choices.length) return;
    const right = choices.findIndex((choice) => choice.right);
    section.classList.add("answered");
    section.querySelectorAll("[data-choice]").forEach((button, at) => {
      button.classList.toggle("right", at === right);
      button.classList.toggle("wrong", at === chosen && at !== right);
      button.classList.toggle("dim", at !== right && at !== chosen);
      button.setAttribute("aria-disabled", "true");
    });
    const said = card.verdicts || {};
    const verdict = section.querySelector(".verdict");
    if (verdict) {
      verdict.textContent = (chosen === right ? said.right : said.wrong) || "";
      verdict.hidden = false;
    }
    const reveal = section.querySelector(".reveal");
    if (reveal) reveal.hidden = false;
    const hint = section.querySelector(".hint");
    if (hint) hint.hidden = true;
  }

  globalThis.NovaWrappedCards = { make, answer };
})();
