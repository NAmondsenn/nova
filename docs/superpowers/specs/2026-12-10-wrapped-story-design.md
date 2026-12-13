# The Wrapped as a story to watch: design

10 December 2026. Asked for in chat: the Wrapped "just looks really basic and boring", and he wants it animated and "like Spotify's". Three directions were mocked up with a real month's figures. He picked C, "colour washes" ("C is amazing"), and said songs should play as he watches. The mock-ups' sources, with their pictures, are kept out of git in `.superpowers/mockups/2026-12-10-wrapped/` of the main checkout (`Wash.dc.html` is C); they hold his real listening, so nothing from them is copied here. Every how below that he didn't say is my call.

## Intent

Today's page (`wrapped.html`, `.js`, `.css`) is a black story of text cards that fade up, with the top artists' pictures. It is right but flat. Spotify's Wrapped works because it feels like an event: bold type, colour, things moving, a guess before a reveal, and your own songs playing. The aim is that feeling, built only from what Nova already knows, and never at the cost of a true figure.

## Goals

- The look and motion of mock-up C: black cards lit by drifting colour glows (a different pair on each card), big bold type, real covers and pictures, each card sliding up over the last.
- Ten cards for a month and eleven for a year, each from the saved Wrapped's own figures.
- His songs play as he watches: a 30-second bit of each card's song, from Navidrome through the brain, from his first tap, with a sound button, and the pause button stopping it.
- A guessing game: his top song from three choices, the story waiting for his answer.
- Save image: the summary card as a picture to share or keep.
- Wrapped saved before this change show in the new design too, with their covers filled in.

## Non-goals

- When a Wrapped is made, its notification and Home Assistant's Music view stay as they are. Nova reading it out keeps its wording; it says the new peak hour (under Data) because that is what's saved.
- No video, no sharing link, no public page.
- No new service, no change to SoulSync or Navidrome, no framework or library on the page, nothing fetched from another site.
- No genre card: SoulSync's genre tags are too thin to be true (one month read 100% one genre).

## Anti-goals (a failure even if it works)

- A figure or sentence that isn't true of the saved data: no "31 days in a row" for a 30-day month, no "by a mile" when it was close, no "every day" when a day was missed.
- Sound before he has tapped, or sound he can't stop at once.
- An artist, song or album name in the logs, or in this public repo's code, tests or docs: tests and the page preview use made-up names.
- Stutter on his phone: only transforms and opacity animate; the glows are gradients, never live blur.

## Constraints

- The page's Content-Security-Policy is `default-src 'self'`: nothing inline (no style attributes or `<style>` in the markup), no `data:` or `blob:` pictures in `<img>`, no outside fonts. Values set per element (delays, sizes, fills, rotations) go through the CSSOM, for example `style.setProperty("--delay", ...)`, as today's page already does.
- Bricolage Grotesque (the mock-up's face, SIL Open Font Licence) is bundled as a woff2 beside `Outfit.woff2` and served through `FILES`.
- The page and every new endpoint sit behind the settings page's login through NPM (`_let_in`), as `/api/wrapped` does now.
- Phones only allow sound after a tap on the page.
- Everything from the Wrapped goes on the page as text, never as HTML.
- Builds and tests on CT 109 keep to its load limits.

## Approaches

1. **Rebuild the page in place (chosen).** The same `/wrapped` link, login and data; `wrapped.py` saves a little more; a new endpoint passes song clips through from Navidrome.
2. **A separate site for the Wrapped.** Not built: a new service to show data that lives on the brain, and a second login.
3. **A video made on the brain.** Not built: rendering one wants a graphics card the brain hasn't got, the file would be large, and it would lose tapping, pausing and the guess.

## The story (a month)

For each card: what it shows, its words (in quotes; `<angle brackets>` are data) and when it is left out. The song each card plays is under Sound. Timings, colours and easing follow mock-up C.

1. **Intro.** A tilted wall of the month's covers (the top songs' and top albums', repeated to fill) scrolling slowly upwards behind a dark fade, with green and blue glows. A pill with "<Month> <year>" and, small under it, the window's real dates ("1 to 30 November"), since a month is SoulSync's last 30 days. "Nova" and "Wrapped", big. "Your month in music. Tap to start." The story waits here for his first tap, which starts both the story and the sound (my call), so the sound always comes with it. Without covers the wall is left out and the glows fill the card.
2. **Minutes.** The minutes roll up digit by digit, each digit a reel that spins and stops, left first. "minutes of music". "That's <d> days, <h> hours and <m> minutes, back to back." with zero parts left out ("That's 15 hours and 17 minutes, back to back." under a day; the sentence is left out under an hour). Three glass tiles: plays, songs, artists.
3. **Days.** The month as a calendar, Monday first, of rounded tiles. Each day is lit by its plays in five steps from the busiest day down; a day with none stays dark; a day of the month outside the Wrapped's 30-day window is drawn as not counted (outlined, no number fill). The headline is "Not one day off." when every counted day had plays, else "<n> of <m> days with music." The busiest of the month's days glows yellow with a ring, and under the calendar: "<plays> plays on <Thursday 19 November>, your biggest day." (always one of the tiles: see `busiest_day` under Data). Left out when the Wrapped has no days (one made before this change).
4. **Guess.** A "Quick question" pill. When the top song isn't the top artist's: "<Top artist> was your top artist[ by a mile]." ("by a mile" when they had at least twice the second artist's plays), then "But your top song was someone else's. Can you guess it?". Otherwise "Can you guess your top song?". Three choices, each with its cover, title and artist: the top song and two of the next four, other artists than the top song's first, in an order fixed by the Wrapped's key so it is the same each time. The story waits. On a tap the right one lights green with a tick, a wrong pick shakes with a red edge, the other dims; then "Nailed it." or "Close, but no." and "<title>, <plays> plays.", five seconds, and on. The answer lasts for that viewing only. A song with as many plays as the top song is never a choice; the guess is left out when the top is a tie, or with fewer than three top songs.
5. **Top songs.** The five covers start as a stack, fan out like a hand of cards, and the top one lifts, ringed in white. "Number one", the title big, "<artist> · <plays> plays", then two to five in glass tiles ("2 <title>", "<artist> · <plays>"). A missing cover is a gradient tile with a note.
6. **Top artist.** A black curtain with "Your top artist is..." for about two seconds lifts on the artist's picture filling the card, slowly zooming out under a dark fade. "Your top artist", the name huge, then "<plays> plays. One in every <n> songs you played." when the total divided by their plays is within 5% of a whole number of 2 or more, else "<plays> plays, <p>% of everything you played." Without a picture: the name on a green glow and no curtain.
7. **Top five.** Bubbles sized by plays, area in proportion. The top artist's is big with a pill "<name> <plays>"; the other four are smaller with their names and plays under them, each bobbing gently. Small: "Circles sized by plays". The headline is "<name>, then everyone else." when the top artist's plays beat the other four's together, else "Your top five". A missing picture is a tinted circle with initials.
8. **Top album.** The top three covers: number one in front, two and three spreading out behind it. The title huge, "<artist> · <plays> plays", and in a glass panel "<artist> took your top three albums." when one artist has all three, else "Then <second> and <third>." with their plays. With fewer than three albums, only those there.
9. **Peak hour.** "Your music peaked at", the hour huge ("9pm", "noon", "midnight"), the time of day as Nova says it now ("An evening listener."), and "That's the hour you pressed play the most." Behind it a warm sun rises to a horizon of 24 thin bars, one for each hour, heights by plays; the peak hour is the tallest bar and is drawn bright. An old Wrapped has no hours and its saved hour is SoulSync's busiest slot of a single weekday (see Data), so its card shows the sun and horizon without bars and leaves out "That's the hour you pressed play the most.". Left out without a peak hour.
10. **Summary.** A glass card: the top artist's picture as a banner with "NOVA WRAPPED · <MONTH YEAR>", the top five artists and songs side by side, then minutes, top album and peak hour. Under it, "Save image" and "Watch again", and under those, small, today's list of his other saved Wrapped (from `keys`), so an older one is still a tap away (my call). The story stops here rather than looping.

## A year

The same story, with "<year>" in the pill and "Your year in music." on the intro, and two changes:

- **Month by month** takes the place of Days: a bar of minutes for each month, labelled with the month and that month's top artist, the biggest month bright; under it "Your biggest month: <month>, <minutes> minutes." and "Your biggest day: <date>, <plays> plays."
- **New to you** comes after Top five: up to five artists first played that year (its discoveries), their pictures popping in one by one with their plays, under "New to you this year". Left out when there are none.

Eleven cards in all.

## Around the cards

- Progress segments along the top, one per card; the guess's fills only once it's answered.
- A top row: Nova's star and "Nova Wrapped"; a pause button, which stops the story and the sound; a sound button, which mutes, remembered on that device in localStorage (the page works without it).
- A song chip at the bottom while something plays: three moving bars and "<title> · <artist>".
- A tap on the right 70% below the top row goes on, on the left 30% goes back; swipes and arrow keys as today; space pauses (my call).
- The next card slides up over the last, which shrinks back and dims; going back slides down.
- `?key=` picks a Wrapped as today; the login message and the "none yet" message keep their wording in the new look.
- Reduced motion: no wall scroll, zoom, float or bob, the odometer shows its figure at once, and cards cross-fade.

## Sound

- One audio element. Nothing plays until his first tap on the page; that tap starts the current card's song. The sound button turns it off and on; pause pauses it.
- Each card names one of the top five songs by its place. A song carries on across cards that name the same one, and fades over about half a second when it changes. The table (my call):

  | Card | Song |
  |---|---|
  | Intro, Minutes, Days (Month by month) | 2 |
  | Guess | none until answered, then 1 |
  | Top songs | 1 |
  | Top artist | the top artist's best-placed song in the five, else 3 |
  | Top five (and New to you) | 3, or the next not used yet |
  | Top album | the best-placed song from the top album, else 4 |
  | Peak hour | 5 |
  | Summary | 1 |

  A missing song falls to the next one in the five; with no songs at all there is no sound button.
- `GET /api/wrapped/clip?key=<key>&n=<place>` plays that Wrapped's song at that place and nothing else: Nova looks the song up by the id saved with it, asks Navidrome for it as MP3 at 192 kbit/s starting a third of the way in, and passes at most 30 seconds through. 404 when the Wrapped, the place or the song isn't there; 502 when Navidrome fails. Behind the login like `/api/wrapped`, and Navidrome's password never reaches the page.
- A clip that fails or stalls: the story goes on silently and the chip hides.

## Data (wrapped.py)

New in a Wrapped; one saved before this change simply lacks them, and the page copes:

- `top_tracks` entries gain `song` (Navidrome's song id: SoulSync's stats give an `id` that looks like Navidrome's, to be confirmed; if it isn't, Nova finds the song in Navidrome by title and artist) and `picture` (their cover's number).
- `top_albums` entries gain `picture`.
- `days` (a month): `[{"date", "plays"}]` for the named month's dates inside the window, from the 30-day window's `timeline`.
- `hours`: 24 play counts, midnight first, summed over the week from the window's `clock` grid (the 30-day window's for a month, the 12-month window's for a year).
- Covers are fetched once, when the Wrapped is made (SoulSync's picture for each cover address), not on every listening refresh, and numbered with the artists' pictures as today.
- `peak_hour`, and `time_of_day` from it, become the hour with the most plays over the whole week: the tallest of `hours`, for a month and for a year. Until now a month saved SoulSync's `clock.peak`, which is the busiest hour of a single weekday and can be hours away from it (checked on 10 December: one window's slot was hours away from the hour with the most plays), so the bars would contradict the headline. A year has used "Your Year"'s `top_hour`; with `hours` saved it uses the tallest bar too, so the page and Nova always name the same hour. Wrapped saved before this change keep theirs.
- `busiest_day`, for a month with `days`, is the busiest of those days, so the calendar's ringed tile and Nova's words are the same day even when a Wrapped is made late and its window runs into the next month. A year keeps "Your Year"'s `peak_day`.
- `active_days` and `longest_streak` stay as saved. The month's page counts from `days` and says nothing of the streak, as the calendar shows it.
- Filling in old Wrapped (my call): when the page asks for a Wrapped without covers or song ids, Nova finds them once in Navidrome by title and artist and saves them, keeping every figure as it was. Logged without names.

## The page

`wrapped.html`, `wrapped.js` and `wrapped.css` are rewritten. The words come from a pure module (my call) that turns a Wrapped into its list of cards and their text by the rules above, tested with node; the rest draws the cards, plays the sound and handles touch. Cards are built with `createElement` and text only, as today.

## Save image

The summary is drawn on a 1080 by 1920 canvas in the page: black, two glows, the banner picture, the lists and figures in the bundled font. It is offered through the phone's share sheet (Web Share with a file) where that works, else downloaded as `nova-wrapped-<key>.png`. The pictures come from the page's own address, so the canvas stays readable.

## Hardware

Nothing here is shaped by the hardware: the phone draws the animation, Navidrome on its own container makes the clips (about 720 KB each at 192 kbit/s), and the brain only passes them through. The one idea the hardware rules out is a video version, which would want a graphics card on the brain.

## Testing

- `test_wrapped.py`: covers and song ids saved; days only for dates inside both the month and the window; hours summed; `peak_hour` the tallest of the hours, not `clock.peak`, for a month and a year; `busiest_day` one of the month's days when the window runs past it; old Wrapped load as before; filling in keeps every figure; no names logged.
- The settings page's route tests: `/api/wrapped/clip` behind the login, its 404s, the 30-second cap, Navidrome failing as 502, only the Wrapped's own songs; the font served.
- `tests/web/wrapped_story.test.mjs`: cards left out when their data is missing; every copy rule both ways ("by a mile", "then everyone else", "took your top three albums", "one in every", "Not one day off."); the guess's choices and fixed order; the sound table and its fallbacks.
- The page preview on the Pi with made-up Wrapped (a month and a year, with and without covers), at phone and wide sizes.
- By hand on his phone from the notification's link. He plays the sound himself.

## Release

Decision record 0047. Version 0.9.9 (his OK, 10 December, with the design). Branch `wrapped-redesign` from GitHub's main; pushed on his word; the brain pulls it and nova-backend restarts on his named job.

Timing: December's Wrapped, made at 00:05 on 1 January, is the first that can have `days` and `hours`, and only if the data part is live on the brain by then: SoulSync's windows move on, and filling in later only reaches Navidrome (covers and songs). So the work is ordered with the data part (wrapped.py, the clip endpoint) first, able to go out on its own before 1 January if the page isn't ready.

## Settled with him

- The design as written, and version 0.9.9 (10 December). If the data part has to go out first on its own, that release needs its number agreed with him then.

## Left to the builder

- Exact colours per card, timings and easing, from mock-up C.
- How the clip seeks: Navidrome's `timeOffset` while transcoding, or a ranged request, after checking what this Navidrome supports.
- When old Wrapped are filled in: on first view, or once at start.
