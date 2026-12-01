# 0044: No clean songs in the library, ever

1 December 2026 · Asked for by the user in chat ("no clean versions in my library, ever. Just simply filter out every clean song, however that needs to be done ... pick the way that does it reliably") · Builds on 0022 · Release 0.9.5

**Context.** Decision 0022 judges a song by ear: Nemotron listens and counts the lyric swears it hears. On 20 Nov 2026 a hand check showed the ear is wrong on sung and autotuned swears: of 46 songs it called clean or unsure, 3 were clean. And 0022 keeps a clean song in two cases: when no explicit copy comes down ("only came down clean, so I've kept it", the original put back), and when the ear can't judge it (lyrics with fewer than 3 swears, censored lyrics such as "f**k" counting as none, or no lyrics). He wants neither: no clean song stays in, and he left the how to the builder.

**What tells clean from explicit reliably.** Deezer's public catalogue lists both releases of most songs, each marked by the label (`explicit_content_lyrics` 1 explicit, 3 edited) and each with a 30 second preview. Lining his file up against the previews says which recording it is. A test on the brain on 1 Dec 2026 (seven songs, read-only): his explicit files match Deezer's explicit preview with a smoothed frame similarity of 0.97 to 0.99 and a lowest point of 0.91 or more, with no gaps; against the edited preview of the same song the same files show the censor gaps (runs of 0.16 to 0.3 s well below the rest) or a lower match throughout (In My Feelings: 0.90); another song or mix scores near 0 and is ignored. The search must be Deezer's plain one ("artist title"); its fielded search missed half of them, and a clean edit can have its own title (fukumean's is "umean"), so versions are matched by artist and length, not title. The labels on Deezer's releases are trusted; the labels on his files never are (0022 still holds there).

**Decision.**

1. **Compared first, heard only when that says nothing.** Every song whose lyrics have at least one swear, or that has no lyrics found, is compared with Deezer's previews of it.
   - The versions: Deezer's search for "artist title", keeping results whose artist contains his song's artist (case aside) and whose length is within 3 seconds of his file, with a preview. Previews are fetched with a size cap and decoded by ffmpeg like the song.
   - Each preview is lined up with the song (the best offset) and compared frame by frame. **Same recording**: median similarity at least 0.93. **Matches**: same recording with no gap (a run of at least 0.16 s more than 0.15 under the median) and a lowest point (1st percentile) of at least 0.85. **Differs**: same recording, but not a match.
   - **Explicit** when it matches an explicit release and differs from an edited one. **Clean** when it matches an edited release and differs from every explicit one, or differs from an explicit release and matches none. Anything else says nothing (no versions, nothing the same recording, or only an explicit release it matches, whose preview may hold no swear).
   - When the comparison says nothing, the ear judges as in 0022, unchanged (its thresholds and method stand). A stored ear verdict for the same file is reused rather than heard again.
   - The numbers are defaults in config.yaml (`clean_check.compare_*`), set from the test above; change them only with another.
2. **Censored lyrics count.** In the lyrics, a word of a letter or two then asterisks, hashes or dashes (`f**k`, `sh*t`, `n***a`, `b***h`, `f--k`) counts as a swear. The ear's transcript is counted as before.
3. **Doubt counts as clean.** A song is left in only if it is judged explicit, or there is nothing to judge (fewer than 3 swears in its lyrics, or none found, and the comparison said nothing). Clean and unsure are both swapped (0022 section 4). "Unsure" stays a verdict and a reason on the lists, never a reason to keep.
4. **A clean copy never goes back.** The swap sets the clean copy aside first and only an explicit copy (by section 1) is ever kept in the music folder. When no explicit copy comes (every try clean or unsure, a re-fetch that doesn't land, or a step that fails), the original and every try's copy stay in `.nova-held` and the song is listed as **Left out** with the reason. This replaces 0022 section 8's "the original always comes back" and section 3's "kept". The download is said as "X only came down clean, so I've left it out." Nothing is ever deleted (0022's rule stands).
5. **Left out is tried again.** The nightly check asks again, through the wishlist, for each Left out song whose last try was 30 or more days ago (it is no longer in Navidrome, so the list entry keeps its title, artist and album), and keeps a copy only if it is explicit.
6. **His word wins.** Each Left out entry on the settings page has "Put back": the original copy returns to its own path (if a file now sits there, nothing moves and it says so), Navidrome scans, the song comes off the list, and the file gets an "explicit" verdict "on his word", so no check takes it out again until the file changes.
7. **The whole library once more.** Every stored verdict that is not explicit, and every ear verdict, is judged again once by section 1 (cheap: no listening unless the comparison says nothing). Verdicts given by hand on 20 Nov 2026 ("checked by hand", "marked explicit on his word") stand: those files were compared with explicit copies frame by frame.
8. **The comparison runs apart**, as 0022's listening does: in a short-lived process at the lowest priority, so Nova's replies are never slowed.

**Not part of this.** Deleting anything. Labels on his files. Paid sources. Changing SoulSync.

**Must not happen.** A song judged clean or unsure left in the music folder after its swap ends. A file deleted, overwritten, or moved anywhere but `.nova-held`. A key in a log. The brain's replies slowed.

**Hardware.** pve2 has no GPU. The comparison is cheap on the processor (a few seconds a song), and the ear, about 35 s a song, now runs only where the comparison says nothing.

**Privacy.** Each compared song's artist and title go to Deezer's public search, as 0022's go to LRCLIB.
