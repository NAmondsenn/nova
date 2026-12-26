# 0055: the helper makes changes, and Nova hands them over

26 December 2026 · Status: In use · Agreed with the user in chat

**Context.** The helper of [0052](0052-the-helper.md) only looks. The user wants to say what's wrong or what he'd like, about anything he runs or about Nova herself, and have it done: not only the jobs somebody thought of beforehand. A change takes hours rather than minutes, needs him in the middle, and must never go live by itself.

**Decision.**

1. **A change is a second kind of job**, handed over by the same tool to a helper which says it makes changes. It can be any job: Claude is given no list of projects or kinds, and the helper turns down what it can't do. With a helper which only looks, everything is said and sent as before.
2. **He says what's wrong first.** Claude says back what it understood in one short sentence, then "I'll work on it." It has to give that sentence with every change, and may before the helper has said what it does, just after a start. If it gives none, Nova names what the job is about: "About the clock's light: I'll work on it." What goes in the job is his own words and not Claude's guess at the cause. "Fix that" alone is asked about: "What's wrong with it?"
3. **What she can't do, or got wrong, is a job too.** One about Nova herself takes the last ten minutes of her log with it, so "you said that twice" can be looked into. No other job does.
4. **Nothing goes live before he has seen its card**, and the yes is given at the helper's own page, not through Nova. She can hand a change over, stop it and say how it stands. Whoever talks to her, she can't say yes for him.
5. **When it needs him, his phone has it, always**, as that's where he answers. Outside the quiet hours the satellite he asked at says there's a question, or that it's ready, and never reads either out. In them nothing is said and the phone makes no sound. This differs from a look, whose answer is said at any hour: there he has just asked and is waiting.
6. **Each is told once, and is told only once his phone has it.** What's said may be said to an empty room, and a card nobody saw ends the job after a week. So if his phone can't be reached it's said all the same, without claiming that it's on the phone, and the phone alone is tried again until it has it or the job waits for something else. With no phone to tell, saying it is enough. The number of the last one told, and of the last one only said, are kept with the job, so no restart tells him twice or loses one. Waiting for Claude's limit is told nowhere but on the Jobs page.
7. **A change is followed for eight days**, one more than the helper lets it wait for him, and a helper which is out of reach meanwhile is no reason to give it up.
8. **An answer whose own answer is lost is never sent again blindly.** The job is read once, and he's told what that says. Only what gives the same when it's sent again is sent once more: putting a change back, and the line of a job taken over. So the job which puts one back is followed, and its card told, though its first answer was lost.
9. **His Claude plan pays for the code work**, unless he picks his key: then up to £3 a change and £10 a day. Picking the key, or raising either, needs a fresh approval, as the limits in 0052 do.
10. **What he says of a change he says on the Jobs page**, and at the page's public address only if he has let that do everything, as approving is. Put it live is a link away from Nova there, and never something Nova sends. The page says what became of each thing he does in words of its own, and that it can't tell when no answer came: never that it didn't work.
11. **His yes to a change to Nova is also the start of her update** ([0040](0040-update-once-everything-updates.md)), so that a change he has put live is there without his pressing anything more. It takes only what GitHub's `main` has. It's started only for a change she handed over, put back herself or answered for him.
12. **One update for a change, ever.** That one is for it is in the jobs file before the updater is asked. Changes which are ready together share one, and one which gets ready during another's waits for its own. If it fails, the helper is told why and takes the change off GitHub again.
13. **The helper is told that it went in only once she runs it**, and has for the minute in which it could still be taken back. Stopped anywhere on the way, she takes the update up as she starts, or says that it isn't known. What she says of the update is what any update says, and then how the change went.

**Turned down.**

- *Approving a change by voice, or on Nova's own page.* A voice can be a recording or a guest, and Nova is one of the things a change can be to. What lets a change through shouldn't be what it changes.
- *Reading the question or the card out.* It's long, it's somebody else's words, and it's better read before it's answered.
- *Giving a change up after a day*, as a look is. He may be away for a weekend.
- *Sending her log with every job.* It holds what was said in the house, and is of no use to a job which isn't about her.
- *A list of the projects it may work on, in Nova.* It would be out of date, and the helper's own sentence says it.
- *Trying an update again for a change it failed for.* What wouldn't start once won't start again, and each try has her down for some minutes.

**The builder's calls, not the user's.** The words Nova uses, looking at a change every 10 seconds and every 30 while it waits, waiting ten minutes before trying again to tell him, the ranges of the two limits (£0.50 to £20 and £1 to £50), and a stop which says "It's too late to stop that one" once a change is going live. On the Jobs page: its words, that a yes or an answer counts only once it has been there for six tenths of a second, as a second tap can land on it, and that Continue in Claude is there until a change goes live, and again, without asking first, on one which couldn't be finished or reached its limit. Of her own update for a change: that an install which follows releases has none, as no release has the change yet, that it waits until she's free with no limit, that in the quiet hours only what needs him goes to his phone, and that the helper is told how it went for two days at most, by when it has ended the job by itself. Also that one update restarts her twice at most, and that a change which didn't go in isn't told of while another update is under way, as that may bring it.

**Known and left.**

- Told "I've stopped" while the helper is out of reach, he may still have said yes at its page a moment before. The change is then live, and he's told so.
- Nova killed in the same moment as his phone took a notification may tell him a second time.
- With both answers to putting a change back lost, he's told that it may have got there. If it did, the new job is on the Jobs page, but Nova doesn't follow it, so its card isn't told.
- Killed in the instant between noting that an update is for a change and asking the updater, she says that it didn't go in, though none was tried. The change is taken off GitHub and has to be asked for again.
- New code which is in place, but which she couldn't restart into, is told to nobody but him until she has restarted, whatever an update he asks for meanwhile comes to. If that takes more than a day the helper ends the job saying that it can't tell.
- Two changes which share an update share how it went: if one of them stops her starting, both are taken off GitHub.
- The helper doesn't say which commit a change is. So one which came in with an update made for something else, before its own had begun, is said not to be in if its own then fails, in whatever way, though she runs it. So is one which he has taken back by hand without restarting her, and which a later update that fails had put there again. The helper takes it off GitHub, and the next update takes it out of her.
- Code whose install failed, and which couldn't be taken back, is said not to be in. If she's restarted before he has run the page's command she starts on it all the same.
- The helper masks what it's sent. Nova sends her log as it is, to the one address he gave.
- Once "Who pays for code work" or one of its two limits is saved on the page at anything but what ships, code from before this refuses the settings file, as it has no such setting, and Nova doesn't start on it. So it is with putting back any change to Nova which brought a setting that was saved since: she doesn't start, is taken back to the code she had, and the change stays in. Those lines have to be taken out of her settings file first, which saving what ships on the page does.
- Code from before this knows no job which waits for him. If Nova runs on that while one does, she lets go of it within a quarter of an hour, saying that she has lost touch with the helper. Back on newer code she doesn't tell him of it again when he says yes at the helper's own page, and one to Nova herself then waits for the next Update Nova.

**Hardware.** None shapes this: the helper runs on a machine of its own.
