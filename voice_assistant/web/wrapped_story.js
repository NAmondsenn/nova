// The Wrapped's story as words - see voice_assistant/wrapped.py, which makes and keeps each Wrapped,
// and voice_assistant/settings_page.py, which serves this.
//
// Given one saved Wrapped, this works out the cards of its story and every word on them, by the rules
// of docs/superpowers/specs/2026-12-10-wrapped-story-design.md: which cards the Wrapped has the figures
// for, what each says, and which of its top songs plays under it. It never touches the page: it is given
// plain data and gives plain data back, so it can be tested with no page at all. Its words are plain
// text, which the page puts on as text and never as markup, and a picture is only its number, as the
// Wrapped saved it: the page turns that into an address.
//
// A Wrapped saved before the story was redesigned lacks some of the newer figures (its days and hours,
// its songs' ids, the covers of its songs and albums), and a thin one has fewer than five of something,
// or a tie at the top. A card whose figures aren't there is left out, and a picture which isn't there is
// null. It sets one global, NovaWrappedStory, and is loaded before the scripts which draw the cards.

"use strict";

(() => {
  // Said in English, whatever language the phone is in.
  const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December"];
  // From Sunday, as Date's getUTCDay counts them.
  const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  // Their first letters from Monday, as the heads of a month's calendar.
  const WEEKDAYS = [...DAYS.slice(1), DAYS[0]].map((day) => day.charAt(0));

  // How long each card is shown, in milliseconds. Null is a card which waits, for a tap or an answer.
  const LENGTHS = {
    intro: null, minutes: 6500, days: 7000, months: 7000, guess: null, songs: 7500,
    artist: 8500, five: 7500, new: 7000, album: 7500, hour: 6500, summary: null,
  };

  // The place of the top song each card plays, before one with no id is passed over: from 0, as the
  // song stands in the Wrapped's top songs, which is also what its clip is asked for by. The artist's
  // and the album's are those where the five have a song of theirs, else these. See placeFor.
  const SONG_AT = new Map([
    ["intro", 1], ["minutes", 1], ["days", 1], ["months", 1], ["guess", 0], ["songs", 0],
    ["artist", 2], ["five", 2], ["new", 2], ["album", 3], ["hour", 4], ["summary", 0],
  ]);

  // How many top songs a Wrapped keeps, and so how many places a song can have.
  const PLACES = 5;

  // The most covers the intro's wall is made of.
  const COVERS = 8;

  // A day, in milliseconds.
  const DAY = 24 * 60 * 60 * 1000;

  // The most days a month's dates can span: it is the last 30. A longer period is a year's.
  const MONTH_SPAN = 31;

  // Helpers

  // Whether something is a figure to count with: there, and not below nothing.
  const isCount = (value) => typeof value === "number" && Number.isFinite(value) && value >= 0;

  const isObject = (value) => value !== null && typeof value === "object";

  // A list, or an empty one if it isn't one: what a Wrapped saved without it gives.
  const listOf = (value) => (Array.isArray(value) ? value : []);

  // A name or a title, or null if it is missing or only spaces.
  const textOf = (value) => (typeof value === "string" && value.trim() ? value.trim() : null);

  // A picture's number as the Wrapped saved it, or null. 0 is the first picture, not a missing one.
  const pictureOf = (value) => (Number.isInteger(value) && value >= 0 ? value : null);

  // A figure with its thousands' commas: 5237 is "5,237".
  const grouped = (number) => String(Math.round(number)).replace(/\B(?=(\d{3})+(?!\d))/g, ",");

  // A word for one or for many: "play" for 1, "plays" for any other number.
  const plural = (number, word) => (Math.round(number) === 1 ? word : `${word}s`);

  // A figure and what it counts: "1 play", "2 plays".
  const counted = (number, word) => `${grouped(number)} ${plural(number, word)}`;

  // Whether a Wrapped has minutes to say: a whole one at least.
  const hasMinutes = (saved) => isCount(saved.minutes) && Math.round(saved.minutes) >= 1;

  // The 24 counts of plays for the hours of the day, midnight first, or null if the Wrapped hasn't
  // them: one saved before it kept them hasn't.
  const hoursOf = (hours) => (Array.isArray(hours) && hours.length === 24 && hours.every((plays) => isCount(plays)) ? hours : null);

  // Said words

  // A day as the Wrapped writes it, "2026-11-22": its parts, its weekday (0 is Sunday) and its time in
  // UTC - or null if it isn't a day. It is all worked out in UTC, so that the phone's time zone can't
  // move it to the day before or after.
  function dateOf(text) {
    const found = typeof text === "string" ? /^(\d{4})-(\d{2})-(\d{2})$/.exec(text) : null;
    if (!found) return null;
    const year = Number(found[1]);
    const month = Number(found[2]);
    const day = Number(found[3]);
    const time = Date.UTC(year, month - 1, day);
    const date = new Date(time);
    // Date.UTC carries "30 February" over into March: a day it has moved isn't one.
    if (date.getUTCFullYear() !== year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== day) return null;
    return { year, month, day, weekday: date.getUTCDay(), time };
  }

  // "Sunday 22 November", from "2026-11-22" - or null if it isn't a day.
  function dateSaid(text) {
    const date = dateOf(text);
    return date ? `${DAYS[date.weekday]} ${date.day} ${MONTHS[date.month - 1]}` : null;
  }

  // The dates a Wrapped covers: "1 to 30 November" for a month, "3 November to 2 December" for one made
  // late, and a year's with its year, "1 January to 30 November 2026". Null if it has none to say.
  function periodSaid(period) {
    const start = dateOf(isObject(period) ? period.start : null);
    const end = dateOf(isObject(period) ? period.end : null);
    if (!start || !end) return null;
    const first = `${start.day} ${MONTHS[start.month - 1]}`;
    const last = `${end.day} ${MONTHS[end.month - 1]}`;
    // Longer than a month's days is a year's, which says its year: once if both ends are in it, else each its own.
    if ((end.time - start.time) / DAY > MONTH_SPAN) {
      return start.year === end.year ? `${first} to ${last} ${end.year}` : `${first} ${start.year} to ${last} ${end.year}`;
    }
    // A month's own pill says its year, so its dates needn't.
    return start.month === end.month ? `${start.day} to ${last}` : `${first} to ${last}`;
  }

  // "That's 3 days, 15 hours and 17 minutes, back to back.", with the parts which are nothing left out.
  // Null under an hour, which is too short to be said so.
  function minutesSaid(minutes) {
    if (!isCount(minutes) || Math.round(minutes) < 60) return null;
    const whole = Math.round(minutes);
    const parts = [[Math.floor(whole / 1440), "day"], [Math.floor((whole % 1440) / 60), "hour"], [whole % 60, "minute"]]
      .filter(([number]) => number > 0)
      .map(([number, word]) => counted(number, word));
    const said = parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}` : parts[0];
    return `That's ${said}, back to back.`;
  }

  // An hour of the day as a person says it: "midnight", "9am", "noon", "4pm". Null if it isn't a
  // whole number from 0 to 23.
  function hourSaid(hour) {
    if (!Number.isInteger(hour) || hour < 0 || hour > 23) return null;
    if (hour === 0) return "midnight";
    if (hour === 12) return "noon";
    return `${hour % 12}${hour < 12 ? "am" : "pm"}`;
  }

  // What the top artist's plays came to: "150 plays. One in every 10 songs you played." when the total over
  // their plays is within 5% of a whole number of 2 or more, else their share of it, "300 plays, 30% of
  // everything you played." With no total to go by, or one smaller than the plays (which can't be), only
  // the plays. Null without the plays.
  function oneInEvery(total, plays) {
    if (!isCount(plays)) return null;
    const said = counted(plays, "play");
    if (!(isCount(total) && plays > 0 && plays <= total)) return `${said}.`;
    const ratio = total / plays;
    const whole = Math.round(ratio);
    if (whole >= 2 && Math.abs(ratio - whole) / ratio <= 0.05) {
      return `${said}. One in every ${grouped(whole)} songs you played.`;
    }
    return `${said}, ${Math.round((plays / total) * 100)}% of everything you played.`;
  }

  // A Wrapped's key as it is said: "November 2026" for "2026-11", and a year's as it is, "2026".
  function labelOf(key) {
    const found = /^(\d{4})-(\d{2})$/.exec(key);
    const month = found ? Number(found[2]) : 0;
    return month >= 1 && month <= 12 ? `${MONTHS[month - 1]} ${found[1]}` : key;
  }

  // Reading the Wrapped

  // One top song, artist or album as the cards use it, with what it lacks as null - a name it lacks
  // marks it as not there. Its place is where the Wrapped lists it, from 0.
  function entry(item, place) {
    const saved = isObject(item) ? item : {};
    return {
      place,
      name: textOf(saved.name),
      artist: textOf(saved.artist),
      album: textOf(saved.album),
      plays: isCount(saved.plays) ? saved.plays : null,
      picture: pictureOf(saved.picture),
      // Only a song with an id can be played. One saved before ids were kept has none, nor has one
      // whose id SoulSync didn't give.
      playable: Boolean(saved.song),
    };
  }

  // The entries of a list which have a name. Artists and albums are only read in order, so a place
  // lost by one without a name matters to nothing.
  const named = (list) => listOf(list).map((item, place) => entry(item, place)).filter((one) => one.name);

  // The Wrapped as the cards read it.
  function read(wrapped) {
    const saved = isObject(wrapped) ? wrapped : {};
    const key = typeof saved.key === "string" ? saved.key : "";
    return {
      saved,
      key,
      kind: saved.kind === "year" ? "year" : "month",
      label: labelOf(key),
      // Kept by place, even a song with no name: its place is what its clip is asked for by.
      tracks: listOf(saved.top_tracks).slice(0, PLACES).map((item, place) => entry(item, place)),
      artists: named(saved.top_artists),
      albums: named(saved.top_albums),
    };
  }

  // Whether a song is the artist's: its artist has theirs in its name, as a song by several of them has.
  // Case aside.
  const isBy = (song, artist) => song.artist !== null && song.artist.toLowerCase().includes(artist.name.toLowerCase());

  // The place of the song a card plays: the table's, and where that song has no id, the next place with
  // one, going round again after the last. Null if none has, or if the kind isn't a card's.
  function placeFor(kind, facts) {
    let wanted = SONG_AT.get(kind);
    if (wanted === undefined) return null;
    // The top artist's best song among the five, and the top album's.
    const artist = facts.artists[0];
    const album = facts.albums[0];
    if (kind === "artist" && artist) {
      const best = facts.tracks.find((song) => song.playable && isBy(song, artist));
      if (best) wanted = best.place;
    } else if (kind === "album" && album) {
      const best = facts.tracks.find((song) => song.playable && song.album !== null
        && song.album.toLowerCase() === album.name.toLowerCase());
      if (best) wanted = best.place;
    }
    for (let step = 0; step < PLACES; step++) {
      const song = facts.tracks[(wanted + step) % PLACES];
      if (song && song.playable) return song.place;
    }
    return null;
  }

  const choice = (song, right) => ({ title: song.name, artist: song.artist, picture: song.picture, right });

  // The guess's three choices, or null if there can't be three: the top song and two which had fewer
  // plays, other artists' songs before the top song's artist's. Where the right one goes comes from the
  // key, so it is the same every time the Wrapped is shown.
  function choicesOf(facts) {
    const top = facts.tracks[0];
    if (!top || !top.name || top.plays === null) return null;
    const others = facts.tracks.slice(1);
    // A song with as many plays as the top song is never a choice, and with one the top is a tie, which
    // has no one song to guess.
    if (others.some((song) => song.plays !== null && song.plays >= top.plays)) return null;
    const fewer = others.filter((song) => song.name && song.plays !== null);
    const same = (song) => top.artist !== null && song.artist !== null && song.artist.toLowerCase() === top.artist.toLowerCase();
    const wrong = [...fewer.filter((song) => !same(song)), ...fewer.filter(same)]
      .slice(0, 2)
      // Shown in their rank order, whatever order they were picked in.
      .sort((a, b) => a.place - b.place);
    if (wrong.length < 2) return null;
    let sum = 0;
    for (let at = 0; at < facts.key.length; at++) sum += facts.key.charCodeAt(at);
    const choices = wrong.map((song) => choice(song, false));
    choices.splice(sum % 3, 0, choice(top, true));
    return choices;
  }

  // "Artist One · 40 plays", or without the word for the plays: whichever of the two a song or album has.
  function lineOf(one, withWord = true) {
    const plays = one.plays === null ? null : (withWord ? counted(one.plays, "play") : grouped(one.plays));
    return [one.artist, plays].filter((part) => part !== null).join(" · ") || null;
  }

  // The cards. Each gives its fields, or null if the Wrapped hasn't the figures for it.

  function introCard(facts) {
    // The songs' covers and then the albums', each once: a song's is often its album's.
    const covers = [];
    for (const one of [...facts.tracks, ...facts.albums]) {
      if (one.picture !== null && !covers.includes(one.picture) && covers.length < COVERS) covers.push(one.picture);
    }
    return {
      pill: facts.label,
      dates: periodSaid(facts.saved.period),
      // The name of it, a word to a line.
      title: ["Nova", "Wrapped"],
      line: `Your ${facts.kind} in music. Tap to start.`,
      covers,
    };
  }

  function minutesCard(facts) {
    const { saved } = facts;
    if (!hasMinutes(saved)) return null;
    const tiles = [[saved.plays, "play"], [saved.tracks, "song"], [saved.artists, "artist"]]
      .filter(([figure]) => isCount(figure))
      .map(([figure, word]) => ({ figure: grouped(figure), label: plural(figure, word) }));
    return {
      kicker: `This ${facts.kind} you played`,
      figure: grouped(saved.minutes),
      label: `${plural(saved.minutes, "minute")} of music`,
      sentence: minutesSaid(saved.minutes),
      tiles,
    };
  }

  // A month as a calendar, Monday first. A day of the month the Wrapped has no count for is one outside
  // its window, which it didn't count, so it is neither a day off nor a day on.
  function daysCard(facts) {
    const found = /^(\d{4})-(\d{2})$/.exec(facts.key);
    const year = found ? Number(found[1]) : 0;
    const month = found ? Number(found[2]) : 0;
    if (month < 1 || month > 12) return null;
    // The plays of each day counted, by its number in the month. A day of another month isn't this one's.
    const played = new Map();
    for (const one of listOf(facts.saved.days)) {
      const date = isObject(one) ? dateOf(one.date) : null;
      if (date && date.year === year && date.month === month && isCount(one.plays)) played.set(date.day, one.plays);
    }
    if (!played.size) return null;
    const most = Math.max(...played.values());
    // The ringed tile is the busiest day, if it is one of those counted and had any plays.
    const busiest = isObject(facts.saved.busiest_day) ? facts.saved.busiest_day : {};
    const busiestDate = dateOf(busiest.date);
    const ringed = busiestDate && busiestDate.year === year && busiestDate.month === month && played.get(busiestDate.day) > 0
      ? busiestDate.day : null;
    // Monday first: Date counts from Sunday, so Sunday (0) is the last of the seven.
    const blanks = (new Date(Date.UTC(year, month - 1, 1)).getUTCDay() + 6) % 7;
    const length = new Date(Date.UTC(year, month, 0)).getUTCDate();
    const cells = Array.from({ length: blanks }, () => ({ blank: true }));
    for (let day = 1; day <= length; day++) {
      const plays = played.get(day);
      // Null if it wasn't counted, 0 for none, else the five steps from the busiest day down.
      const level = plays === undefined ? null : (plays > 0 ? Math.ceil((plays / most) * 5) : 0);
      cells.push({ day, level, biggest: day === ringed });
    }
    const withMusic = [...played.values()].filter((plays) => plays > 0).length;
    const everyDay = withMusic === played.size;
    // The busiest day's plays, and the words after them.
    const parts = ringed !== null && isCount(busiest.plays)
      ? { figure: grouped(busiest.plays), words: `${plural(busiest.plays, "play")} on ${dateSaid(busiest.date)}, your biggest day.` }
      : null;
    return {
      // Only true of a month with no day off.
      kicker: everyDay ? "Every single day" : null,
      headline: everyDay ? "Not one day off." : `${withMusic} of ${played.size} ${plural(played.size, "day")} with music.`,
      weekdays: WEEKDAYS.slice(),
      cells,
      biggest: parts ? `${parts.figure} ${parts.words}` : null,
      // The same, in its two parts, which the card sets apart.
      biggestParts: parts,
    };
  }

  // A year month by month.
  function monthsCard(facts) {
    const bars = listOf(facts.saved.months)
      .filter((one) => isObject(one) && textOf(one.label))
      .map((one) => ({
        // A month whose minutes aren't there stays null: that isn't a month of none, which is 0.
        label: textOf(one.label), minutes: isCount(one.minutes) ? one.minutes : null, artist: textOf(one.top_artist), biggest: false,
        // Its minutes as they are said, which its bar only shows.
        said: isCount(one.minutes) ? counted(one.minutes, "minute") : null,
      }));
    if (!bars.length) return null;
    // The biggest month can't be said while any month's minutes aren't known, as it might be that one.
    const most = bars.every((bar) => bar.minutes !== null) ? Math.max(...bars.map((bar) => bar.minutes)) : 0;
    // The earliest of a tie, as the busiest day is; none if no month had any minutes.
    const top = most > 0 ? bars.find((bar) => bar.minutes === most) : null;
    if (top) top.biggest = true;
    const busiest = isObject(facts.saved.busiest_day) ? facts.saved.busiest_day : {};
    const day = dateSaid(busiest.date);
    return {
      kicker: "Month by month",
      bars,
      biggest: top ? `Your biggest month: ${top.label}, ${counted(top.minutes, "minute")}.` : null,
      day: day && isCount(busiest.plays) ? `Your biggest day: ${day}, ${counted(busiest.plays, "play")}.` : null,
    };
  }

  function guessCard(facts) {
    const choices = choicesOf(facts);
    if (!choices) return null;
    const top = facts.tracks[0];
    const artist = facts.artists[0];
    let lines = ["Can you guess your top song?"];
    // Said of the top artist only if there is one, and the top song is known to be someone else's: a song
    // with no artist saved is nobody's as far as is known, so nothing is said of whose it is.
    if (artist && top.artist !== null && !isBy(top, artist)) {
      const second = facts.artists[1];
      // "By a mile" is twice the second artist's plays, which needs a second artist to be ahead of.
      const mile = Boolean(second) && artist.plays !== null && second.plays !== null && artist.plays >= second.plays * 2;
      lines = [`${artist.name} was your top artist${mile ? " by a mile" : ""}.`,
        "But your top song was someone else's. Can you guess it?"];
    }
    return {
      pill: "Quick question",
      lines,
      choices,
      // What it says while it waits.
      hint: "Tap your guess",
      verdicts: { right: "Nailed it.", wrong: "Close, but no." },
      reveal: `${top.name}, ${counted(top.plays, "play")}.`,
      // The song which plays once he has answered.
      afterAnswer: placeFor("guess", facts),
    };
  }

  function songsCard(facts) {
    const top = facts.tracks[0];
    if (!top || !top.name) return null;
    const rest = facts.tracks.slice(1).filter((song) => song.name)
      .map((song) => ({ place: song.place + 1, title: song.name, line: lineOf(song, false) }));
    return {
      // Over the fan of covers: one song isn't songs.
      heading: rest.length ? "Your top songs" : "Your top song",
      kicker: "Number one",
      title: top.name,
      line: lineOf(top),
      picture: top.picture,
      // Number one last, to lie on top of the others. A cover which is missing keeps its place.
      fan: facts.tracks.map((song) => song.picture).reverse(),
      rest,
    };
  }

  function artistCard(facts) {
    const top = facts.artists[0];
    if (!top) return null;
    return {
      tease: "Your top artist is...",
      kicker: "Your top artist",
      name: top.name,
      line: oneInEvery(facts.saved.plays, top.plays),
      picture: top.picture,
    };
  }

  function fiveCard(facts) {
    const top = facts.artists.slice(0, PLACES);
    const first = top.length ? top[0].plays : null;
    // Every circle is sized against the top artist's plays: without them there is nothing to size by.
    if (first === null || first <= 0) return null;
    // An artist with no plays has no circle, as its size would be nothing.
    const drawn = top.filter((one) => one.plays !== null && one.plays > 0);
    if (drawn.length < 2) return null;
    // "Then everyone else" is said of all the other artists' plays, so it needs every one of them: one which
    // isn't known could make the rest more than the top artist's.
    const alone = top.every((one) => one.plays !== null) && first > top.slice(1).reduce((sum, one) => sum + one.plays, 0);
    return {
      kicker: alone ? "Your top five" : null,
      headline: alone ? `${top[0].name}, then everyone else.` : "Your top five",
      // The circles' areas go by plays, so how far across each is goes by the square root of them. Their plays
      // are shown as a figure beside the name, and said in words to a screen reader.
      bubbles: drawn.map((one) => ({
        name: one.name, plays: one.plays, picture: one.picture, size: Math.sqrt(one.plays / first),
        figure: grouped(one.plays), said: counted(one.plays, "play"),
      })),
      caption: "Circles sized by plays",
    };
  }

  // The artists first played in the year.
  function newCard(facts) {
    const found = named(facts.saved.discoveries).slice(0, PLACES);
    if (!found.length) return null;
    return {
      headline: "New to you this year",
      artists: found.map((one) => ({
        name: one.name, plays: one.plays, picture: one.picture, said: one.plays === null ? null : counted(one.plays, "play"),
      })),
    };
  }

  function albumCard(facts) {
    const top = facts.albums[0];
    if (!top) return null;
    const three = facts.albums.slice(0, 3);
    // An artist as one name, whatever its case and spaces.
    const whose = (one) => (one.artist === null ? null : one.artist.toLowerCase().replace(/\s+/g, ""));
    // An album and its plays, as far as it has them.
    const said = (one) => (one.plays === null ? one.name : `${one.name}, ${counted(one.plays, "play")}`);
    let panel = null;
    if (three.length === 3 && whose(top) !== null && three.every((one) => whose(one) === whose(top))) {
      panel = `${top.artist} took your top three albums.`;
    } else if (three.length === 3) {
      panel = `Then ${said(three[1])}${three[1].plays === null ? "" : ","} and ${said(three[2])}.`;
    } else if (three.length === 2) {
      panel = `Then ${said(three[1])}.`;
    }
    return {
      kicker: "Your top album",
      title: top.name,
      line: lineOf(top),
      // Number one first. A cover which is missing keeps its place.
      pictures: three.map((one) => one.picture),
      panel,
    };
  }

  function hourCard(facts) {
    const peak = facts.saved.peak_hour;
    const hour = hourSaid(peak);
    if (hour === null) return null;
    const hours = hoursOf(facts.saved.hours);
    const most = hours ? Math.max(...hours) : 0;
    const listener = textOf(facts.saved.time_of_day);
    return {
      kicker: "Your music peaked at",
      hour,
      // "an afternoon listener" as a sentence.
      listener: listener ? `${listener.charAt(0).toUpperCase()}${listener.slice(1)}${listener.endsWith(".") ? "" : "."}` : null,
      // Said only with the bars to show it by.
      line: hours ? "That's the hour you pressed play the most." : null,
      bars: hours ? hours.map((plays, at) => ({ height: most > 0 ? plays / most : 0, peak: at === peak })) : null,
      // What the bars show, for a screen reader, which can't see them.
      barsLabel: hours ? "Plays in each hour of the day, from midnight" : null,
    };
  }

  function summaryCard(facts) {
    const { saved } = facts;
    // Each figure with a key which says which it is, whichever others are there.
    const stats = [];
    if (hasMinutes(saved)) stats.push({ key: "minutes", label: "Minutes", value: grouped(saved.minutes) });
    if (facts.albums.length) stats.push({ key: "album", label: "Top album", value: facts.albums[0].name });
    const hour = hourSaid(saved.peak_hour);
    if (hour !== null) stats.push({ key: "hour", label: "Peak hour", value: hour });
    return {
      banner: `NOVA WRAPPED · ${facts.label.toUpperCase()}`,
      // Over its two lists, and over the links to the other Wrapped under it.
      labels: { artists: "Top artists", songs: "Top songs", others: "Your other Wrapped" },
      picture: facts.artists.length ? facts.artists[0].picture : null,
      artists: facts.artists.slice(0, PLACES).map((one) => one.name),
      songs: facts.tracks.filter((song) => song.name).map((song) => song.name),
      stats,
    };
  }

  // The cards in order, each with what makes its fields, and which kind of Wrapped it is for: a month
  // has days where a year has months, and only a year has new artists.
  const CARDS = [
    ["intro", introCard, null], ["minutes", minutesCard, null], ["days", daysCard, "month"], ["months", monthsCard, "year"],
    ["guess", guessCard, null], ["songs", songsCard, null], ["artist", artistCard, null], ["five", fiveCard, null],
    ["new", newCard, "year"], ["album", albumCard, null], ["hour", hourCard, null], ["summary", summaryCard, null],
  ];

  // The story of a Wrapped: its cards, and its other Wrapped (by `keys`, those saved) to list under the
  // last. The guess plays no song until it is answered, so its own is null and its afterAnswer is the
  // place of the one which then does.
  function story(wrapped, keys) {
    const facts = read(wrapped);
    const cards = [];
    for (const [kind, make, only] of CARDS) {
      if (only !== null && only !== facts.kind) continue;
      const fields = make(facts);
      if (fields) cards.push({ kind, length: LENGTHS[kind], song: kind === "guess" ? null : placeFor(kind, facts), ...fields });
    }
    // A key goes into a link's address, so only what a Wrapped's key looks like is let through.
    const others = listOf(keys)
      .filter((key) => typeof key === "string" && /^\d{4}(-\d{2})?$/.test(key) && key !== facts.key)
      .map((key) => ({ key, label: labelOf(key) }));
    return {
      key: facts.key,
      kind: facts.kind,
      label: facts.label,
      hasSound: facts.tracks.some((song) => song.playable),
      cards,
      others,
    };
  }

  // The place of the song a kind of card plays in a Wrapped, or null if none of its songs can play.
  const songFor = (kind, wrapped) => placeFor(kind, read(wrapped));

  // The guess's choices for a Wrapped, or null if it has none.
  const choicesFor = (wrapped) => choicesOf(read(wrapped));

  globalThis.NovaWrappedStory = { story, minutesSaid, hourSaid, dateSaid, periodSaid, oneInEvery, choicesFor, songFor };
})();
