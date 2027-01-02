# 0061: What only a website can say right now goes to the helper, with the town he is in

30 December 2026 · Status: In use · Agreed with the user in chat

**Context.** In the car the user asked whether a five-a-side pitch was free that night. Nova found the place, its hours and its phone number, and couldn't see the free slots: a search finds what a page said when it was last read, not what is on it now. He wants live things from any website: free slots, stock, prices, whatever he asks. The helper of [0052](0052-the-helper.md) gets a browser of its own for it. This is Nova's side.

**Decision.**

1. **A job for websites is a look, with one thing more.** `hand_over` has `websites`, which Claude sets when a website is needed right now, and Nova says "I'll look into it." as for any look. The answer comes back the same way, and on the Jobs page a picture of the page it came from stands under it, so that he can see for himself what the site said.
2. **It's there only while it works.** The helper lists `web` in `takes` while its browser is there, and `websites` is offered to Claude only then, and only with "Use websites" on. An older helper is sent what it always was. A job which Claude says is one goes out as one also if the browser has gone since it was offered, or it would be looked for in the lab: the helper says that it can't use its browser. For a change, or a helper which has never listed `web`, the job goes without. With "Use websites" off every look to a helper which has listed `web` has `web: null`, as a helper with a browser may ask websites by itself otherwise.
3. **`look_up` keeps facts and news.** While `websites` is offered, its description leaves what is free, in stock or for sale right now to `hand_over`. It goes by the tools offered beside it, so the two never disagree, and both stay the same from one request to the next.
4. **A town goes with it, and where he is out it's the town he is in.** At a phone Nova asks the phone, as "where am I?" does, and says "Let me check." once if that takes over 2.5 seconds, as for a journey. If the phone can't say, or nobody spoke at it, or its app is too old to be asked, there is no town, and never the one he lives in in its place: a wrong town gives an answer which sounds right and isn't. If location is switched off or not allowed he is told so, once a day at most. At a computer which says that it is away from home there is no town either, by the rule journeys go by, and asked anywhere else it is "Your town". This changes [0058](0058-journeys-from-the-phone.md), where the phone was asked where it is for a journey and for "where am I?" and at no other time.
5. **The first half of the postcode goes with the town he lives in alone**, and only if he gave it. A whole postcode tells a street, so the settings page doesn't take one.
6. **What Claude knows of the conversation stays here**, and so does Nova's log: a page which a website shows could coax either out of the helper. Everything needed has to stand in the job.
7. **Where he is goes to the helper alone.** It is in no log and Claude isn't told it. What the helper found does go to Claude when he asks about it, and may name the place. The town is kept with the job in `helper_jobs.json` only until the helper has the job, so that one sent again after a restart is the same, wherever he is by then.
8. **A website which refuses gets him a link.** (2 January 2027, his words: "it should just send a link", and say that it has been sent to his devices.) Until then Nova said that the link was on the Jobs page, which he had to go and open. It goes through ntfy's phone topic, as the rest of the helper's does, and only once it's with ntfy does she say so. The address comes from the web, so only a plain website's is sent, and the message names the site which opens.

**Turned down.**

- *The search finding it.* It gives what was true when the page was last read.
- *Asking "Where are you?" when the phone can't say.* The helper can say that it needs the town, and he can name one as he asks.
- *The street or the point.* The town says well enough which branch is near, and more is no website's to know.

**The designer's calls, not the user's.** The postcode goes only if the phone's town is spelt as "Your town" is, but for capitals: another town of nearly the same name would get the wrong half of a postcode. A name from the phone which can't be a town's, as it has a number in it, counts as none.

**Not done.** Booking, buying and signing in: a look does none of them.

**Known and left.**

- Nova asks what the helper takes every ten minutes, so for that long after its browser has gone Claude may still be offered `websites`. What he asks then ends with the helper saying that it can't use its browser.
- Without Home Assistant there are no journeys, which keep what was said today, so he isn't told why the phone couldn't say where it is.

**Hardware.** None shapes this: the browser is the helper's, on a machine of its own.
