# 0056: Snooze, and changing settings by voice

26 December 2026 · Status: In use · Agreed with the user in chat

**Context.** The user asked for a snooze whose length he can change, "on like 10 or 15 minutes", and to change that setting, "and the same for other settings", by saying so. Nova had no snooze: anything said over a ringing alarm silences it, so "snooze" turned the alarm off for good. Settings could only be changed on the settings page.

**Decision.**

1. **"Snooze" puts off what's ringing.** An alarm, a timer or a reminder which can be heard where he's speaking stops, and rings again in full 10 minutes later, on the satellite it rang on. "Snooze for 5" is for that once. It can be snoozed as often as he likes. Nova says "Snoozed for 10 minutes.", so a mishearing is heard.
2. **It's one of Nova's own commands**, with no request to Claude, so it's quick and works with the internet down. "Five more minutes" is one too, while something rings. Anything worded differently is Claude's, with the same tool.
3. **A snoozed one is an ordinary timer or alarm**, with an id of its own: saved, in the satellite's copy, so it still rings with the brain away, on the settings page and in "what alarms do I have". A repeating alarm's next day is untouched. "Cancel the snooze" lets go of it.
4. **Just stopped counts as ringing**, for two minutes, so "snooze" still works after a "stop" or a mishearing silenced it. Only what was stopped last does. Just snoozed counts too, so "snooze for 15" puts right a "fifty" and doesn't make a second.
5. **The length is a setting**, `timers.snooze_minutes`, 10 by default and from 1 to 60, on the settings page under Timers and alarms. It's read at each snooze.
6. **Any switch, number, choice, time or day on the settings page can be changed by voice.** Claude reads the list of settings, with what each is now, only when he asks about one (`read_settings`), then changes it by its key (`change_setting`). The change is saved by the page's own save, with the same limits and the same checks. Nova says the new value and the old, and "undo that" puts it back. She says it by a name made for saying, "Snooze time has been updated to 5 minutes. It was previously 10.", as the user asked: the page's own label, "Minutes a snooze lasts", stays on the page.
7. **What has to be typed isn't changed by voice:** addresses, ports, names, topics, folders, lists of sites and keys. Nova says it's on the settings page.
8. **What the page asks approval for, voice asks approval for**: raising an approval setting or one of the helper's limits, having his key pay for code work, and letting the password address do everything. So does having updates bring work in progress, which the page only changes at its Tailscale address. Each needs an answer of its own, not one given a minute ago for something else. Unlike the page, it is refused when no way to approve is set up, as anybody in the room can speak.
9. **A change is asked first** ("Change snooze time from 10 to 5 minutes?") **unless his own words name the setting**, in this request or the one before, and always when Claude has read anything others wrote to answer him: a web page, the news, a helper's answer, a song's title. What Claude reads stays in front of it for the next few requests, so a headline could otherwise change a setting as he asks for the lamp.
10. **"How sure Nova must be it's your voice" isn't guarded**, by voice as on the page: it's there to keep films from waking Nova (0011), not as a lock.

**Approaches.**

- *Claude reads the list when asked, then changes one.* Chosen: any wording works, and all that other requests carry is two short tool descriptions, and the list itself for the few after it was read. A change takes one more round with Claude, about a second.
- *Every setting in the tool's description.* No extra round, but about 3,000 tokens with every request, whatever it was for.
- *Fixed phrases matched by Nova's own rules.* Works offline, but only for the wordings thought of beforehand.

**The designer's calls, not the user's.** 10 rather than 15; reminders and timers as well as alarms; two minutes after a stop; up to a day for a snooze of its own length; "undo that"; the limits of 7 to 10.

**Since, on 26 December.** The phone has a Snooze button on its ring's screen, above Stop, and on the notification, beside it. The user asked for both, and picked the look from pictures. It lasts as long as the setting says, which the phone is told with its copy of what is due. It works with the brain away: the phone sets its own ring by the id it knows, and tells the brain until when once it can. The brain then sets the same one, as 3 has it, and says in the phone's copy which it stands for. The phone lets go of its own only once the brain says that it has it, so a link lost at any moment leaves one ring, never two or none. Should the brain have forgotten the first ring by the time it hears, as after a restart, it sets one all the same, as a reminder of "what you snoozed on your phone" if it was no alarm: one ring too many is better than one the user counts on and never hears. A snooze which ran out with the phone off for more than ten minutes is kept for "what did I miss", unless the brain has forgotten that ring too. It isn't rung late, nor sent to the phone's notifications a second time.

**Not done.** What isn't in the page's list of settings - volumes, battery marks, calendars, satellites - has its own ways.

**Hardware.** None shapes this.
