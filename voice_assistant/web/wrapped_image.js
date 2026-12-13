// The Wrapped's summary as a picture to keep - see wrapped.js, which has the summary's Save image button call
// NovaWrappedImage.save(card, pictureAddress, key), and wrapped_story.js, which says what the summary has on it.
//
// The summary is drawn on a canvas 1080 by 1920, a phone's whole screen: the black of the cards, their green and
// pink glows, the top artist's picture as a banner across the top with its words, the top five artists and songs
// side by side, the figures, and "Nova Wrapped" small at the foot - the summary card as the page draws it, in the
// page's own typeface. Then the picture is offered through the phone's share sheet (Web Share with a file) where
// that works, and where it doesn't, or on a computer, it is downloaded as nova-wrapped-<key>.png. save() says how
// that went: "shared", "saved" (downloaded), "cancelled" (he closed the share sheet, which is no fault, so
// wrapped.js says nothing) or "failed".
//
// Where everything goes is worked out apart from the drawing, from a measure of text, so that it can be tested
// with no page: layout() gives every word and where it stands, fit() cuts a name to its place, wrap() breaks an
// album's title into lines, cover() crops a picture to the banner, fileName() names the file. Everything from a
// Wrapped is drawn as text (fillText), never as markup. The picture comes from the address the page gives, on its
// own origin, so the canvas stays readable; one which won't load is a tile of the banner's colours, and the
// summary is saved all the same.
//
// It sets one global, NovaWrappedImage, and touches nothing of the page but what it is given and the browser's
// document, fonts, share sheet and timers, which it looks for as it needs them.

"use strict";

(() => {
  // The picture's size, in pixels.
  const WIDTH = 1080;
  const HEIGHT = 1920;

  // The banner across its top, and how far down its picture is cropped to (the card's object-position, 50% 28%).
  const BANNER = 760;
  const BANNER_AT = 0.28;

  // Where the two lists begin, and the figures.
  const LISTS_AT = 860;
  const FIGURES_AT = 1460;

  // The margin at its sides, the gutter between its two columns, and the columns' width and left edges.
  const SIDE = 72;
  const GUTTER = 48;
  const COLUMN = (WIDTH - 2 * SIDE - GUTTER) / 2;
  const COLUMNS = [SIDE, SIDE + COLUMN + GUTTER];

  // The sizes of type, in pixels: the lists' names, their headings and the figures' labels, the banner's words
  // and how far apart their letters are, and the foot's.
  const TYPE = 44;
  const HEADING = 34;
  const MASTHEAD = 34;
  const TRACKING = 6;
  const FOOT = 28;

  // Where the banner's words stand, and the foot's.
  const MASTHEAD_AT = BANNER - 80;
  const FOOT_AT = 1850;

  // A list: its names come down from here, this far apart, five at most; and a name stands this far from its place.
  const ROWS_AT = LISTS_AT + 64;
  const ROW = 86;
  const PLACES = 5;
  const PLACE_GAP = 16;

  // The figures: how far a figure's value is from its label, how much more than its type's size a line of it
  // takes, how far apart rows of them are, and the lowest they may go. A pair of figures are as big as the first
  // of these sizes at which both fit their column, and the album's title as the first at which it fits the room.
  const LABEL_ROOM = 46;
  const LEADING = 1.1;
  const FIGURE_GAP = 36;
  const FIGURES_END = 1822;
  const FIGURE_SIZES = [104, 96, 88, 80, 72, 64];
  const ALBUM_SIZES = [72, 64, 56, 48];

  // The typeface of the page, then what a phone has if it hasn't come; and what is asked of the page's fonts
  // before drawing, which has all its weights in the one file.
  const FAMILY = "'Bricolage Grotesque', system-ui, sans-serif";
  const LOAD = "800 44px 'Bricolage Grotesque'";
  const fontOf = (weight, size) => `${weight} ${size}px ${FAMILY}`;

  // Colours: the cards' black, white and dimmer white for words, and the minutes' green.
  const INK = "#050505";
  const WHITE = "#ffffff";
  const SOFT = "rgba(255, 255, 255, 0.85)";
  const DIM = "rgba(255, 255, 255, 0.6)";
  const FAINT = "rgba(255, 255, 255, 0.5)";
  const GREEN = "#4ade80";

  // The glows, as the summary card has them (wrapped_cards.css) scaled from its em to this picture's pixels: where
  // each is centred, how far it reaches, its colour as red, green and blue, and how strong it is at its middle.
  const GLOWS = [
    { x: 277, y: 410, reach: 775, colour: "74, 222, 128", strength: 0.5 },
    { x: 968, y: 1902, reach: 719, colour: "255, 79, 163", strength: 0.42 },
  ];

  // How long a font or a picture is waited for, in milliseconds, before the summary is drawn without it; and how
  // long a downloaded file's address is kept for the browser to take the file from.
  const WAIT = 10000;
  const KEPT = 30000;

  // What a phone or a tablet is to a browser: touch first, with a pointer which can't hover.
  const TOUCH_FIRST = "(hover: none) and (pointer: coarse)";

  const isObject = (value) => value !== null && typeof value === "object";

  // A name or a title, or null if it is missing or only spaces.
  const textOf = (value) => (typeof value === "string" && value.trim() ? value.trim() : null);

  // The words of a text, with no spaces.
  const wordsOf = (text) => (typeof text === "string" ? text.split(/\s+/).filter(Boolean) : []);

  // The file's name: the Wrapped's key, which is a year or a year and month ("2026-11"), kept to plain letters
  // and figures so that nothing in it can make it other than a file's name.
  function fileName(key) {
    const plain = typeof key === "string" ? key.replace(/[^A-Za-z0-9-]+/g, "-").replace(/^-+|-+$/g, "") : "";
    return plain ? `nova-wrapped-${plain}.png` : "nova-wrapped.png";
  }

  // How many of `letters` (from `least`, to `most`) may stand at the start of a line `width` wide with `tail`
  // after them: a search, as a title may be long. A letter is a whole one, not half of one a phone holds in two.
  function reach(measure, letters, tail, width, least, most) {
    let low = least;
    let high = most;
    while (low < high) {
      const middle = Math.ceil((low + high) / 2);
      if (measure(letters.slice(0, middle).join("") + tail) <= width) low = middle;
      else high = middle - 1;
    }
    return low;
  }

  // A text which fits `width` as it is, or else its longest start which does with "..." added, less any spaces it
  // ends with, so that the dots follow a word. Where not even the dots fit, the dots. `measure(text)` is how wide a
  // text is, in pixels.
  function fit(measure, text, width) {
    if (typeof text !== "string") return "";
    if (measure(text) <= width) return text;
    const letters = Array.from(text);
    return `${letters.slice(0, reach(measure, letters, "...", width, 0, letters.length - 1)).join("").trimEnd()}...`;
  }

  // A text broken into lines no wider than `width`, at its spaces: never cut short. A word wider than a line is
  // broken where it has to be.
  function wrap(measure, text, width) {
    const lines = [];
    let line = "";
    for (const word of wordsOf(text)) {
      if (line && measure(`${line} ${word}`) <= width) {
        line = `${line} ${word}`;
        continue;
      }
      if (line) lines.push(line);
      let rest = Array.from(word);
      while (rest.length > 1 && measure(rest.join("")) > width) {
        const cut = reach(measure, rest, "", width, 1, rest.length - 1);
        lines.push(rest.slice(0, cut).join(""));
        rest = rest.slice(cut);
      }
      line = rest.join("");
    }
    if (line) lines.push(line);
    return lines;
  }

  // The part of a picture `width` by `height` which fills a box, as CSS's object-fit: cover does: all of it that
  // can be, in the middle across, and `at` of the way down what is left over. { x, y, width, height }, in the
  // picture's own pixels.
  function cover(width, height, boxWidth, boxHeight, at) {
    const scale = Math.max(boxWidth / width, boxHeight / height);
    const shownWidth = boxWidth / scale;
    const shownHeight = boxHeight / scale;
    return { x: (width - shownWidth) / 2, y: (height - shownHeight) * at, width: shownWidth, height: shownHeight };
  }

  // Every word of the summary and where it stands, in the order it is drawn: { text, x, y, size, font, colour },
  // and for the banner's words `tracking` (how far apart their letters are) and for the foot `align`. y is the top
  // of a line's type. `card` is the summary as wrapped_story.js makes it, and `measure(text, font)` how wide a
  // text is in a font, in pixels. What the card lacks is left out, and what is left stays where it is.
  function layout(card, measure) {
    const given = isObject(card) ? card : {};
    const labels = isObject(given.labels) ? given.labels : {};
    const items = [];
    const put = (text, x, y, size, weight, colour, more) => items.push({ text, x, y, size, font: fontOf(weight, size), colour, ...more });
    const at = (weight, size) => (text) => measure(text, fontOf(weight, size));
    const across = WIDTH - 2 * SIDE;

    // The banner's words, bottom left of the banner, with their letters spaced out, which makes them wider.
    const banner = textOf(given.banner);
    if (banner) {
      const spaced = (text) => measure(text, fontOf(700, MASTHEAD)) + TRACKING * Array.from(text).length;
      put(fit(spaced, banner, across), SIDE, MASTHEAD_AT, MASTHEAD, 700, SOFT, { tracking: TRACKING });
    }

    // The two lists: the first there is takes the first column. Each name is beside its place.
    const names = (list) => (Array.isArray(list) ? list.map(textOf).filter(Boolean).slice(0, PLACES) : []);
    const lists = [[labels.artists, given.artists], [labels.songs, given.songs]]
      .map(([label, list]) => ({ label: textOf(label), names: names(list) }))
      .filter((list) => list.names.length);
    const indent = measure("0", fontOf(700, TYPE)) + PLACE_GAP;
    lists.forEach((list, column) => {
      const x = COLUMNS[column];
      if (list.label) put(fit(at(400, HEADING), list.label, COLUMN), x, LISTS_AT, HEADING, 400, DIM);
      list.names.forEach((name, row) => {
        const y = ROWS_AT + row * ROW;
        put(String(row + 1), x, y, TYPE, 700, DIM);
        put(fit(at(700, TYPE), name, COLUMN - indent), x + indent, y, TYPE, 700, WHITE);
      });
    });

    // The figures: all but the album's two to a row, and the album's title, which is long, across the width.
    const figures = (Array.isArray(given.stats) ? given.stats : []).filter((stat) => isObject(stat) && textOf(stat.value));
    const label = (stat, x, y) => {
      const said = textOf(stat.label);
      if (said) put(fit(at(400, HEADING), said, COLUMN), x, y, HEADING, 400, DIM);
    };
    const short = figures.filter((stat) => stat.key !== "album");
    let top = FIGURES_AT;
    for (let first = 0; first < short.length; first += 2) {
      const row = short.slice(first, first + 2);
      // As big as both fit their column at.
      const size = FIGURE_SIZES.find((one) => row.every((stat) => at(800, one)(textOf(stat.value)) <= COLUMN)) ?? FIGURE_SIZES[FIGURE_SIZES.length - 1];
      row.forEach((stat, column) => {
        label(stat, COLUMNS[column], top);
        put(fit(at(800, size), textOf(stat.value), COLUMN), COLUMNS[column], top + LABEL_ROOM, size, 800, stat.key === "minutes" ? GREEN : WHITE);
      });
      top += LABEL_ROOM + Math.round(size * LEADING) + FIGURE_GAP;
    }
    for (const stat of figures.filter((one) => one.key === "album")) {
      label(stat, SIDE, top);
      const start = top + LABEL_ROOM;
      const room = FIGURES_END - start;
      // As big as it can be while it is no taller than the room: the biggest size at which it wraps to lines which fit.
      let size = ALBUM_SIZES[0];
      let lines = [];
      for (const one of ALBUM_SIZES) {
        size = one;
        lines = wrap(at(800, size), textOf(stat.value), across);
        if (lines.length * Math.round(size * LEADING) <= room) break;
      }
      // At the smallest size, a title which still won't fit is wrapped as far as there is room and ended with dots.
      const most = Math.max(1, Math.floor(room / Math.round(size * LEADING)));
      if (lines.length > most) lines = [...lines.slice(0, most - 1), fit(at(800, size), lines.slice(most - 1).join(" "), across)];
      lines.forEach((line, row) => put(line, SIDE, start + row * Math.round(size * LEADING), size, 800, WHITE));
      top = start + lines.length * Math.round(size * LEADING) + FIGURE_GAP;
    }

    put("Nova Wrapped", WIDTH / 2, FOOT_AT, FOOT, 700, FAINT, { align: "center" });
    return items;
  }

  // Drawing

  // A promise's answer, or `otherwise` where it breaks or hasn't answered in WAIT milliseconds: a font or a
  // picture which never comes mustn't keep the button waiting for good.
  function within(promise, otherwise) {
    return new Promise((resolve) => {
      const timer = setTimeout(() => resolve(otherwise), WAIT);
      Promise.resolve(promise).then(
        (value) => {
          clearTimeout(timer);
          resolve(value);
        },
        () => {
          clearTimeout(timer);
          resolve(otherwise);
        },
      );
    });
  }

  // The page's typeface, loaded: the canvas draws in a font only once it has come, and in another until then.
  function fontsReady() {
    try {
      return document.fonts.load(LOAD);
    } catch {
      return null;
    }
  }

  // The banner's picture, loaded, or null where the card has none, the page has no address for it, or it won't
  // load. The address is on the page's own origin, so a picture drawn from it leaves the canvas readable.
  function pictureFor(card, pictureAddress, key) {
    let address = null;
    try {
      address = Number.isInteger(card.picture) && card.picture >= 0 ? pictureAddress(key, card.picture) : null;
    } catch {
      address = null;
    }
    if (typeof address !== "string" || !address) return null;
    return new Promise((resolve) => {
      const picture = new Image();
      picture.onload = () => resolve(picture);
      picture.onerror = () => resolve(null);
      picture.src = address;
    });
  }

  // The banner: its picture, cropped to fill it, or if there is none (or it can't be drawn) the colours it has
  // under its picture on the card, green to pink across it on a slant of 135 degrees.
  function drawBanner(ctx, picture) {
    if (picture && picture.naturalWidth > 0 && picture.naturalHeight > 0) {
      const part = cover(picture.naturalWidth, picture.naturalHeight, WIDTH, BANNER, BANNER_AT);
      try {
        ctx.imageSmoothingQuality = "high";
        ctx.drawImage(picture, part.x, part.y, part.width, part.height, 0, 0, WIDTH, BANNER);
        return;
      } catch {
        // A picture which loaded and can't be drawn is as good as none.
      }
    }
    const tile = ctx.createLinearGradient((WIDTH - BANNER) / 4, (BANNER - WIDTH) / 4, (3 * WIDTH + BANNER) / 4, (WIDTH + 3 * BANNER) / 4);
    tile.addColorStop(0, "rgba(74, 222, 128, 0.32)");
    tile.addColorStop(1, "rgba(255, 79, 163, 0.32)");
    ctx.fillStyle = tile;
    ctx.fillRect(0, 0, WIDTH, BANNER);
  }

  // The whole picture, from the bottom up: the black, the two glows, the banner and the dark fade over its foot
  // (clear from 30% down, as on the card, so that its words read over any picture), then every word.
  function paint(ctx, picture, items) {
    ctx.fillStyle = INK;
    ctx.fillRect(0, 0, WIDTH, HEIGHT);
    for (const glow of GLOWS) {
      const light = ctx.createRadialGradient(glow.x, glow.y, 0, glow.x, glow.y, glow.reach);
      light.addColorStop(0, `rgba(${glow.colour}, ${glow.strength})`);
      light.addColorStop(1, `rgba(${glow.colour}, 0)`);
      ctx.fillStyle = light;
      ctx.fillRect(0, 0, WIDTH, HEIGHT);
    }
    drawBanner(ctx, picture);
    const fade = ctx.createLinearGradient(0, 0, 0, BANNER);
    fade.addColorStop(0.3, "rgba(5, 5, 5, 0)");
    fade.addColorStop(1, "rgba(5, 5, 5, 0.85)");
    ctx.fillStyle = fade;
    ctx.fillRect(0, 0, WIDTH, BANNER);

    ctx.textBaseline = "top";
    // A canvas which can space letters out is told how far, and a browser which can't draws them as they come.
    const spaces = "letterSpacing" in ctx;
    for (const item of items) {
      ctx.font = item.font;
      ctx.fillStyle = item.colour;
      ctx.textAlign = item.align || "left";
      if (spaces) ctx.letterSpacing = item.tracking ? `${item.tracking}px` : "0px";
      ctx.fillText(item.text, item.x, item.y);
    }
  }

  // The summary drawn on a new canvas, once its font and picture have come (or have been given up on).
  async function draw(card, pictureAddress, key) {
    if (!isObject(card)) throw new Error("There is no summary to draw.");
    const canvas = document.createElement("canvas");
    canvas.width = WIDTH;
    canvas.height = HEIGHT;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("There is no canvas to draw on.");
    const [, picture] = await Promise.all([within(fontsReady(), null), within(pictureFor(card, pictureAddress, key), null)]);
    paint(ctx, picture, layout(card, (text, font) => {
      ctx.font = font;
      return ctx.measureText(text).width;
    }));
    return canvas;
  }

  // The canvas as a PNG. A canvas which has been given a picture from another origin won't, and nor will one
  // which can't make one.
  function blobOf(canvas) {
    return new Promise((resolve, reject) => {
      canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("The canvas gave no picture."))), "image/png");
    });
  }

  // Offering it

  // Whether this is a phone or a tablet, the only kind which shares the picture: a computer's browser may say it
  // can share a file and open a share window which has nowhere to save it (Windows' hasn't), so a computer
  // downloads it. A browser which can't say is taken to be a computer.
  function touchFirst() {
    try {
      return typeof globalThis.matchMedia === "function" && globalThis.matchMedia(TOUCH_FIRST).matches === true;
    } catch {
      return false;
    }
  }

  // Whether the phone can share the file: a browser may have no share, or not one for files.
  function canShare(file) {
    try {
      return typeof navigator.share === "function" && typeof navigator.canShare === "function" && Boolean(navigator.canShare({ files: [file] }));
    } catch {
      return false;
    }
  }

  // The file downloaded, through a link made for it, whose address is let go once the browser has had time to
  // take the file from it: not before, or some browsers lose the download.
  function download(blob, name) {
    const address = URL.createObjectURL(blob);
    try {
      const link = document.createElement("a");
      link.href = address;
      link.download = name;
      document.body.append(link);
      try {
        link.click();
      } finally {
        link.remove();
      }
    } finally {
      setTimeout(() => URL.revokeObjectURL(address), KEPT);
    }
  }

  // The picture shared on a phone, or where it can't be, and on a computer, downloaded: "shared" or "saved". If he
  // closes the share sheet it is "cancelled": nothing went wrong, and nothing is downloaded behind his back. A share
  // which fails for any other reason (a browser wants a tap which came longer ago than it will hear, as the picture
  // takes a moment to draw) is downloaded instead, and "failed" is where that fails too.
  async function offer(blob, name) {
    let file = null;
    try {
      file = new File([blob], name, { type: "image/png" });
    } catch {
      file = null;
    }
    if (file && touchFirst() && canShare(file)) {
      try {
        await navigator.share({ files: [file] });
        return "shared";
      } catch (error) {
        if (error && error.name === "AbortError") return "cancelled";
      }
    }
    download(blob, name);
    return "saved";
  }

  // Draws the summary card as a picture and offers it: shares it, or downloads it as nova-wrapped-<key>.png.
  // `pictureAddress(key, number)` is the page's address for one of the Wrapped's pictures. Resolves to "shared",
  // "saved", "cancelled" or "failed", and never rejects.
  async function save(card, pictureAddress, key) {
    try {
      const canvas = await draw(card, pictureAddress, key);
      return await offer(await blobOf(canvas), fileName(key));
    } catch {
      return "failed";
    }
  }

  globalThis.NovaWrappedImage = { fileName, fit, wrap, cover, layout, save };
})();
