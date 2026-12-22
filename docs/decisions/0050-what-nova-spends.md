# 0050: What Nova spends on Claude, recorded and watched

12 November 2026 · Status: In use · Agreed with the user in chat

Written up on 22 December 2026, before 1.0.0, from its design and the code: it was built without a record of its own.

**Context.** Claude is the one part of Nova which costs money each time it is used. Nothing recorded what it cost: the log had some of the tokens and no price, and the only figure was Anthropic's bill. The user wanted to see all of it in one place, and to hear about it if the spending ran away.

**Decision.**

1. **Every call to Claude is recorded as it is made** (`voice_assistant/usage.py`): when, which model, its tokens (written, read, and to and from the cache), its web searches, what kind of request it was and what it cost. Never what was said or answered, as [0005](0005-nova-in-home-assistant.md) has it. It is written on a thread of its own, so no reply waits for it.
2. **The kind comes from what the call did, never from the words:** Music, Lights and devices, Timers and alarms, Calendar and lists, Web search, Plans, Other, or Chat and questions when Claude used no tool. A web search wins over a tool, and of several tools the first decides.
3. **The cost is worked out here,** from the tokens and Claude's list prices in dollars, then turned into pounds at a rate set on the page. It is fixed when the call is recorded, so a changed price doesn't rewrite what was already spent. It is Nova's own sum: Anthropic's bill is the real one.
4. **An alert, once a day.** The first time a day's spending passes the limit, the phone is told through ntfy, in one sentence with what has been spent and the limit. The limit starts at 25p and 0 switches it off. It only tells: nothing stops Nova asking Claude.
5. **It shows in Home Assistant** as a device of the brain's own, "Nova usage", and not of a satellite's, which would come and go and be there twice with two satellites. It has what was spent today and this month, the tokens of the last 24 hours, 7 days and 30 days, the spending by hour and by day, and the models used.
6. **Forty days are kept,** a little over the thirty shown, in one file which is cut back each day.
7. **All of it is set on the page,** under Claude: the limit, the rate and the prices, used straight away.

**Turned down.**

- *Asking Anthropic for the real bill.* Nova's figure is worked out from the tokens, and the bill stays the official one.
- *Fetching the exchange rate.* It is a number on the page.

**The designer's calls, not the user's.** The limit's 25p, the fixed rate, the kinds and the device of its own.

**Not part of Nova.** The dashboard the user reads this on is his own, in his Home Assistant. The sensors are what Nova gives, for a dashboard of anyone's.

**Hardware.** None shapes this.

**Since.** [0039](0039-conversation-mode.md) let a conversation move up to a bigger model, so a call has that model's prices when that model answered it: two of Claude's are priced in the code, and any other by two more settings. [0042](0042-plans-into-the-vault.md) added the kind Plans.
