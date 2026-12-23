// What money is called on the pages: pounds as Nova says them. Loaded before the scripts which use it, by the
// settings page and the Jobs page, which say what the helper cost the same way. It touches nothing on a page.

"use strict";

(() => {
  // Pounds in words: "0p" for nothing, "under 1p" for less than a penny, pence under a pound, else pounds and
  // pence. Nearly a pound is a pound: 99.5p and over are "£1.00", never "100p".
  function money(pounds) {
    const amount = Number(pounds);
    if (!Number.isFinite(amount) || amount <= 0) return "0p";
    if (amount < 0.01) return "under 1p";
    const pence = Math.round(amount * 100);
    if (amount < 1) return pence < 100 ? `${pence}p` : "£1.00";
    return `£${amount.toFixed(2)}`;
  }

  globalThis.NovaPounds = { money };
})();
