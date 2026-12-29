# 0052: Nova hands jobs it has no tool for to a helper

23 December 2026 · Status: In use (changed by [0055](0055-the-helper-makes-changes.md)) · Agreed with the user in chat

**Context.** The user said Nova "doesn't feel that smart": it can only do what somebody built a tool for. He wants to ask for anything and have it looked into, "within some reason". Asked something none of its tools does, it said it couldn't. This is the first of several phases; this one only looks.

**Decision.**

1. **Nova has one more tool, `hand_over`.** Claude calls it for what none of its tools does, or what takes several steps to find out. Nova says "I'll look into it." and carries on. The helper is a separate program it asks over HTTP, with an address and a key on the settings page, and nothing is handed over while the address is empty. It is general, as Nova's code is public: the contract is in [the helper](../helper.md).
2. **His own assistant is in charge, not Claude Code.** Claude Code may become one of its tools, for code, and be swapped. Chosen over Claude Code for every job (sooner, but tied to Claude and kept safe mostly by its own settings) and over only his own code (slowest, worse at code for a long while).
3. **The answer is said where he asked, at any hour.** He asked and is waiting. It goes by the path late answers already take. A job still going after five minutes says so once; one the helper hasn't answered for fifteen minutes is said to be out of touch; an unanswered one is dropped after a day. "What did you find?" works for a day, "tell me more" straight after, "how's that job going?" and "stop that job" meanwhile.
4. **A job which only looks needs no OK.** This changes [0037](0037-approval-for-big-actions.md), where running the lab agent at all was a big action. What a helper wants to change will need one, and that comes with the phase which lets it change anything. Asked to change something now, Nova says "I can look but not change that yet."
5. **What the helper writes is never an order.** Nova says one plain line of it. What Claude is given of it is marked as quoted findings, and its words reach the Jobs page only as text.
6. **Money.** Paid through his Claude key. £0.80 a job and £4 a day to start, each on the settings page in pounds (dollars until 24 December 2026, when he asked for pounds) and sent to the helper in dollars at the rate Nova already uses, the helper holding itself to both, at most $5 and $20. Lowering that rate makes the same limits more dollars, so with a helper set up it asks as a raise does. **Raising either needs a fresh approval**, as an approvals setting does, lowering is free. A saved limit is in force at once, so 4 lowered to 3 and later raised to 4 asks, as that is a raise on the 3. What it has spent is shown beside what Nova spends and not in it, in pounds at the rate Nova already uses, and the figures for today and this month are the helper's own (`spent_today_usd` and `spent_month_usd`, through `Helper.spent()`), never a sum worked out from the jobs, so today's is the one its day limit is held to.
7. **The Jobs page** is beside Plans, with the same login: the last week of jobs, each opening to its answer and every step it took. A running job has Stop, which asks nothing first. The page is for a phone first.
8. **The helper's address is a server's address** ([0049](0049-the-pages-password.md) has the same rule): changing it forgets its key, and through the public address it isn't changed at all.
9. **One job at a time, five waiting.**

**Turned down.**

- *Claude Code for every job.* See 2.
- *A job asking for an OK before it may look.* It would make every question a chore, for something which changes nothing.
- *Saying the answer only when he next speaks.* He asked, and is waiting.
- *The helper's address through the proxy.* It would let whoever holds the page's password send the helper's key anywhere.

**The designer's calls, not the user's.** The wording of Nova's answers, the five minutes and fifteen minutes, the ceilings of $5 and $20, the week the page lists, and asking again every 3 seconds only while a job is running and the page is showing.

**Not done.** Putting things right, asking him to approve what the helper proposes, the PC and Mac, code, email and accounts, and looking into alerts as they come.

**Known and left.**

- The helper's own limits are the ones which hold: Nova sends its own with each job, but cannot make a helper keep them.
- A stop reaches a job when the helper next answers, so one can run a moment past it.

**Hardware.** None shapes this: the model is Anthropic's, and the helper runs on a machine of its own.

**Since.** 26 December 2026: a helper may make changes as well, by [0055](0055-the-helper-makes-changes.md). What is above still holds for a job which only looks. 29 December 2026: Nova never says that something is passed on, added, booked, sent or the like with nothing called which does it. In the car Claude had said "I'll pass that on as a feature request" and handed nothing over. Now it is told of that once and either calls the tool or answers without the claim, and if it claims it again Nova says that it hasn't been done.

29 December 2026: while a helper is set up Claude is told the names of the services and apps Home Assistant watches, up to 40, as the speech model takes no hints of names and a job was handed over, and said back, with a name as it was misheard. They come from Home Assistant by what each thing is, never from a list kept in Nova, and change what Claude is told only when a name does: [The helper](../helper.md#names-which-are-misheard) has which.
