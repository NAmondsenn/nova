# Decision records

Why Nova is the way it is. Each record is one decision: what the need was, what was chosen, what was turned down and why, and what was known not to work. To use Nova you need none of them: start with [the front page](../../README.md).

**How to read them.** They were written during the build, with an AI coding assistant, for the author's own use. So "the user" and "he" are the author, and "my calls", "the builder" and "Claude's calls" are the assistant's. "PVE2" is the author's home server, a machine with no graphics card (an Intel i5-8400), and the brain runs in a container on it. A record is history: later work adds a dated line under "Since" and doesn't rewrite what was decided, so where two disagree the later one holds, and the pages in [docs](../) say how Nova is now. Line 3 of each says whether it is still in use. The hand checks at a record's foot refer to [the release checklist](../release-checklist.md), and one named in the text by a bare number is from an earlier numbering of it. The designs and build plans behind the records are in this repository's history from before 1.0.0.

**The assistant's calls.** Many records list choices the assistant made and the author didn't, for him to overrule. They stand as built, unless a later record says otherwise.

## Start here

- [0006](0006-the-pi-as-a-satellite.md): the two halves, a brain which thinks and satellites which hear and speak.
- [0008](0008-home-assistant-first.md): Home Assistant first, for anything it can do or knows.
- [0009](0009-the-settings-page.md) and [0028](0028-the-page-as-a-list.md): the settings page, what is on it and how it is laid out.
- [0037](0037-approval-for-big-actions.md): approving a big action with a fingerprint.
- [0039](0039-conversation-mode.md): conversations, with no wake word between turns.
- [0040](0040-update-once-everything-updates.md): one press updates every machine, and a bad update takes itself back.

## By area

**How it fits together**

- [0004](0004-pve2-backend.md): the heavy work moves off the Pi to a server.
- [0006](0006-the-pi-as-a-satellite.md): a brain and its light satellites.
- [0029](0029-quiet-while-another-speaks.md): the others stop listening while one speaks.
- [0040](0040-update-once-everything-updates.md): one press updates every machine.
- [0043](0043-the-mac-updates-itself.md): the Mac updates itself with them.

**Hearing and the wake word**

- [0001](0001-one-microphone-stream.md): one microphone stream, never closed.
- [0002](0002-one-speaker.md): one speaker, which every sound goes through.
- [0010](0010-media-aware-wake-word.md): a stronger wake word while something plays in the room.
- [0011](0011-the-voice-check.md): a check that it is your voice.
- [0036](0036-the-pc-knows-when-you-stop.md): a computer knows when you stop speaking.

**Talking to Nova**

- [0003](0003-local-commands-first.md): everyday commands are handled before Claude.
- [0027](0027-ask-nova-by-typing.md): asking by typing, in Home Assistant.
- [0033](0033-which-device.md): Claude knows which device you are speaking through.
- [0039](0039-conversation-mode.md): conversations.
- [0042](0042-plans-into-the-vault.md): a plan talked through is written up as a note.
- [0050](0050-what-nova-spends.md): what Claude costs, recorded and watched.
- [0051](0051-the-news.md): Nova searches the web when it needs to, and tells the news.
- [0052](0052-the-helper.md): a job Nova has no tool for goes to a helper, which looks into it and answers.
- [0055](0055-the-helper-makes-changes.md): the helper makes changes, and nothing goes live before you have said yes.
- [0061](0061-jobs-for-websites.md): what only a website can say goes to the helper, with the town he is in.

**Home Assistant and the day**

- [0005](0005-nova-in-home-assistant.md): Nova as a device there, which decides its room.
- [0007](0007-battery-warnings.md): battery levels and warnings.
- [0008](0008-home-assistant-first.md): Home Assistant first, for new things by voice.
- [0025](0025-leaving-time.md): when to leave, and how long a journey takes.
- [0053](0053-the-daily-article.md): a daily article, written at his first talk of the day, on the phone and said once.
- [0056](0056-snooze-and-settings-by-voice.md): snoozing what rings, and changing settings by voice.

**The settings page and approvals**

- [0009](0009-the-settings-page.md): everything you would change, on one page.
- [0028](0028-the-page-as-a-list.md): the page as a list, one section at a time.
- [0037](0037-approval-for-big-actions.md): approval for big actions.
- [0049](0049-the-pages-password.md): the page behind a password, at an address of your own.

**Music**

- [0012](0012-music-fetched-by-voice.md): music fetched by voice.
- [0017](0017-listening-stats.md): listening stats and the Wrapped.
- [0020](0020-new-music.md): new music, found and fetched.
- [0022](0022-clean-songs-by-ear.md): clean songs found by ear, and swapped.
- [0030](0030-changing-playlists-and-the-calendar.md): changing playlists and the calendar by voice, and "undo that".
- [0032](0032-music-that-moves-and-notes-on-the-computer.md): music that moves between satellites, and notes on the computer.
- [0044](0044-no-clean-songs-ever.md): no clean songs in the library at all.
- [0047](0047-the-wrapped-as-a-story.md): the Wrapped as a story to watch.
- [0048](0048-music-search-in-home-assistant.md): searching for music, on the page and in Home Assistant.

**The computers**

- [0026](0026-the-pc-as-a-push-to-talk-satellite.md): a Windows PC as a satellite, spoken to by a press.
- [0031](0031-windows-media-controls.md): Nova's music in Windows' media controls.
- [0034](0034-opening-things-and-commands-at-the-computer.md): opening things, and commands at the computer.
- [0035](0035-the-orb-on-the-computers-screen.md): the orb on the screen.
- [0038](0038-nova-on-the-computer-as-an-app.md): Nova as an app, with an icon and a menu.
- [0041](0041-nova-on-the-mac-as-an-app.md): the same on a Mac.
- [0046](0046-music-in-feishin.md): music in Feishin.

**The phone**

- [0054](0054-nova-on-the-phone.md): an app for an Android phone, one more satellite, tapped to talk.
- [0057](0057-driving-mode.md): hands-free, where the phone hears "Hey Nova" in the car and one fingerprint does for all of it.
- [0058](0058-journeys-from-the-phone.md): a journey from where the phone is, opened in Waze or Google Maps.
- [0059](0059-music-on-the-phone.md): what plays on the phone, and music moved to and from it.
- [0060](0060-calling-from-the-phone.md): a number called from the phone, once the user has said yes to it.

**The clock**

- [0013](0013-the-clock-display.md): the clock display.
- [0045](0045-light-buttons-on-the-clock.md): light buttons on it.

**Football**

- [0014](0014-football.md): football, through Home Assistant.
- [0015](0015-football-round-two.md): BBC Sport, line-ups, and a fortnight on the card.
- [0016](0016-football-what-happened.md): what happened in a match.
- [0018](0018-football-older-games.md): older games.
- [0019](0019-football-gaps.md): the known gaps.
- [0021](0021-football-last-gaps.md): the last gaps.
- [0023](0023-football-did-you-mean.md): "did you mean".
- [0024](0024-football-called-off.md): a called-off match is said.

## Superseded or changed

None is wholly superseded. These are in use with a part of them changed by a later record:

- [0004](0004-pve2-backend.md): Nova working on the Pi by itself, and the stage which kept it so, by [0006](0006-the-pi-as-a-satellite.md).
- [0005](0005-nova-in-home-assistant.md): whose device it is, by [0006](0006-the-pi-as-a-satellite.md), and typed words reaching Home Assistant, by [0027](0027-ask-nova-by-typing.md).
- [0008](0008-home-assistant-first.md): changing the calendar by voice, by [0030](0030-changing-playlists-and-the-calendar.md), and what asks first, by [0037](0037-approval-for-big-actions.md).
- [0009](0009-the-settings-page.md): how the page is laid out, by [0028](0028-the-page-as-a-list.md).
- [0010](0010-media-aware-wake-word.md): what counts as something playing, by [0031](0031-windows-media-controls.md) and [0046](0046-music-in-feishin.md).
- [0012](0012-music-fetched-by-voice.md): how a clean song is told and what is done with it, by [0022](0022-clean-songs-by-ear.md) and [0044](0044-no-clean-songs-ever.md).
- [0013](0013-the-clock-display.md): lights on the clock, by [0045](0045-light-buttons-on-the-clock.md).
- [0014](0014-football.md): football's later rounds, by [0015](0015-football-round-two.md), [0016](0016-football-what-happened.md), [0018](0018-football-older-games.md), [0019](0019-football-gaps.md), [0021](0021-football-last-gaps.md), [0023](0023-football-did-you-mean.md) and [0024](0024-football-called-off.md).
- [0016](0016-football-what-happened.md): which match is meant just after midnight, by [0021](0021-football-last-gaps.md).
- [0017](0017-listening-stats.md): the Wrapped's page and what it keeps, by [0047](0047-the-wrapped-as-a-story.md).
- [0018](0018-football-older-games.md): how far back BBC Sport is read, by [0021](0021-football-last-gaps.md).
- [0019](0019-football-gaps.md): the names a competition goes by, by [0021](0021-football-last-gaps.md).
- [0022](0022-clean-songs-by-ear.md): what is done with a clean copy, by [0044](0044-no-clean-songs-ever.md).
- [0025](0025-leaving-time.md): where a journey starts at a phone and a Mac, and that Nova reads no position, by [0058](0058-journeys-from-the-phone.md).
- [0026](0026-the-pc-as-a-push-to-talk-satellite.md): what it left for later and how the PC is updated, by [0034](0034-opening-things-and-commands-at-the-computer.md), [0038](0038-nova-on-the-computer-as-an-app.md), [0040](0040-update-once-everything-updates.md) and [0041](0041-nova-on-the-mac-as-an-app.md).
- [0031](0031-windows-media-controls.md): what the Start menu's shortcut does, by [0038](0038-nova-on-the-computer-as-an-app.md), and where music plays, by [0046](0046-music-in-feishin.md).
- [0034](0034-opening-things-and-commands-at-the-computer.md): shutting down without asking first, by [0037](0037-approval-for-big-actions.md).
- [0037](0037-approval-for-big-actions.md): asking first in a conversation, by [0039](0039-conversation-mode.md), Touch ID, by [0041](0041-nova-on-the-mac-as-an-app.md), whether running a helper is a big action, by [0052](0052-the-helper.md), and how a big action is approved in hands-free, by [0057](0057-driving-mode.md).
- [0038](0038-nova-on-the-computer-as-an-app.md): the Mac's menu, by [0041](0041-nova-on-the-mac-as-an-app.md).
- [0039](0039-conversation-mode.md): what becomes of a plan, by [0042](0042-plans-into-the-vault.md).
- [0040](0040-update-once-everything-updates.md): the Mac, by [0043](0043-the-mac-updates-itself.md), a phone, which its user updates, by [0054](0054-nova-on-the-phone.md), and what starts an update, by [0055](0055-the-helper-makes-changes.md).
- [0041](0041-nova-on-the-mac-as-an-app.md): how it is updated, by [0043](0043-the-mac-updates-itself.md), and where music plays, by [0046](0046-music-in-feishin.md).
- [0049](0049-the-pages-password.md): what a login can do, by [0037](0037-approval-for-big-actions.md).
- [0052](0052-the-helper.md): what the helper may do, when Nova says how a job went and who pays, for a change, by [0055](0055-the-helper-makes-changes.md).
- [0054](0054-nova-on-the-phone.md): no wake word on the phone, and nothing running with the app closed, by [0057](0057-driving-mode.md).
- [0058](0058-journeys-from-the-phone.md): when the phone is asked where it is, by [0061](0061-jobs-for-websites.md).
