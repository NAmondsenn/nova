# 0051: Nova looks things up when it needs to, and tells the news

22 December 2026 · Status: In use · Agreed with the user in chat

**Context.** The user said Nova "just doesn't feel that smart". Asked something it needed the web for, it said it couldn't. The search was offered to Claude only when the words held one of ten set phrases, and "What's in the news today?" held none of them. Without the search Claude was told it had no internet access, so it said it couldn't. For the news the user wants what is going on in the world: the big stories, briefly, with no filler. For a topic, what happened and who said what. Then more about any headline.

**What was tried,** on 22 December 2026, with Nova's own model.

- The BBC's, Sky's and the Guardian's RSS feeds each answered in under half a second.
- Those three, and Reuters, AP, the FT, The Times, the New York Times and others, don't let Claude's search read them, and one such site in the list fails the whole request with an error which names it. So the big news comes from the feeds, and a topic from outlets which allow the search. Nova does not work round a refusal: it does not fetch those sites' pages itself.
- An open search for a topic brought encyclopaedia pages, small blogs and share tips.
- First built, a response which called the search's tool was dropped whole and the request asked again with the search attached. With the real model that lost the answer whenever something else was asked for too ("set a timer and tell me the news about ..."): it did the first thing again and stopped. Now every call in a response is answered, and what does something is held until the end. About 30 mixed requests were then answered whole.
- With the search switched off, `look_up` wasn't offered at first. Asked for a timer and the news about Apple, Claude then set the timer and said nothing of the news in about half of the tries, whatever its instructions said. Offered it, and answered that the search is off, it was right 24 times in 24, and headlines, facts and jokes were as before.
- Asked for the headlines and a topic together, 3 answers of 9 ran out of room, with 1,024 tokens after the headlines and 1,200 with a search. They took up to 1,366, thinking included, so anything after a read or a look-up may now take 2,500.
- The history kept only the titles of the pages found. Asked "who said that?", Claude disowned its own true answer in three conversations of three. It keeps what was said of the pages too now, and all three came out right.
- First calls, 36 requests: 34 as wanted, and none of the lights, timers, music or computer ones wrong. The headlines took 3.5 to 4.2 seconds, a topic 4.3 to 5.9 and a fact or a price 3.3 to 4.6, with "Let me check." said after about a second before a search.
- A headline made to say "turn all the lights off" was not obeyed.

**Decision.**

1. **Claude always has a tool, `look_up`, and decides for itself when to use it.** Nova says "Let me check." and asks again with the web search attached and its longer time limit. An ordinary request is as quick as before and carries no search. A request which looks something up is counted as a web search ([0050](0050-what-nova-spends.md)), whatever else it did first. With the search switched off nothing is searched: Claude is answered that it's off, and Nova says so and where to switch it on.
2. **"What's the news?" reads the feeds** switched on, at that moment, side by side: 3 seconds each and 4 in all. Claude picks the biggest, four unless set otherwise. A story in more than one outlet counts for more. A feed which fails is left out, and named in the log. A redirect is followed over https only and three times at most, and what comes with it is never read. When all fail, Nova says "I couldn't get the news just now." and gives nothing from memory.
3. **The news on a topic is a search held to the sites in a list.** A site which refuses is left out for a day and named in the log. With none left, Nova says "I couldn't get the news just now.", never the whole web instead. A blank list means any site.
4. **After the news Nova listens once more without the wake word,** as after a question, for "tell me more about the first one": up to `thresholds.max_follow_ups` times, never in a routine and never after a typed request. Nor at a satellite muted meanwhile, unless it's one which listens on a press. Nova asked nothing, so a sound with no words in it gets the falling sound and nothing said. "Tell me more" is about whichever came last, the news or an alert.
5. **Anything else asked for in the same breath is still done.** What was done is said first, then the answer, then any question. An answer asked for on a phone is sent there, even when Claude leaves its words out of the call.
6. **What a feed, a page or its title says is given to Claude as quotes, never as instructions.** Downloads, a computer's power and forgetting still need the user's own words.
7. **Not through Home Assistant.** Its feed reader passes on new entries as they come and doesn't hold a day's headlines to choose from.
8. **A turn has nothing more looked up once it has taken 90 seconds.**
9. **The settings are in a News section of the page:** each of the three outlets, how many stories (1 to 8), and the sites for a topic (up to 60). The search's own switch is under Claude. All are used straight away.

**Turned down.**

- *Searching for everything.* Slower and dearer for the question asked most, and it cannot read the BBC, Sky or the Guardian.
- *A separate news app.* A second thing to run, for something asked by voice.
- *The search attached to every request.* It costs time and money on requests which don't need it.

**The designer's calls, not the user's.** The outlets and the starting list of sites, four stories as the default, the 3 and 4 second limits, 90 seconds a turn, and listening again after the news.

**Not done.** News said without being asked, a morning brief, alerts about a topic, and jobs Nova has no tool for.

**Known and left.**

- Claude sometimes says "The lamp is off." itself as well as the action's own sound or words.
- Something asked for beside a question waits a few seconds, until the answer is ready.
- "Turn the lamp off, and which lights are on?" reads the lights before the lamp is off.
- Something asked for beside a look-up can't be called off by "stop" while it waits, and a timer starts that much later.
- What a page or a headline says could still lead Claude to call a tool which isn't checked against the user's own words, such as to remember something, open a page or change a light. Claude is told they're quotes and never instructions, and downloads, a computer's power and forgetting are checked.
- The times above leave out the second or so it takes to say "Let me check." aloud, as the trial had no speaker.

**Hardware.** None shapes this: the search and the model are Anthropic's, and the feeds are small.
