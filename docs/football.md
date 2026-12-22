# Football

Nova answers questions about any football team or competition, and speaks up by itself when a team you follow is about to play, scores or finishes.

## Setting it up

Nova gets football from Home Assistant, which needs a script and a package that come with Nova. **[Copy them across by these steps](../home-assistant/football/README.md)**, then ask Nova about a team. Nova itself has nothing to set up beyond being [connected to Home Assistant](home-assistant.md).

Until then Nova says "Football needs Home Assistant's football sensor, which isn't set up." when asked, and otherwise leaves football alone. Once the sensor is there you can ask straight away, and Nova starts watching the matches of the teams you follow within ten minutes.

The football comes from ESPN and BBC Sport, read without any agreement with either: it is unofficial, may change or stop without notice, and is for personal use.

## What you can ask

| Say | What you get |
|---|---|
| "When do Liverpool play next?" | The next match, by your own day and time |
| "What's the Arsenal score?" | The score and the minute, or the last result |
| "Is there any football today?" | The teams you follow: today's matches, the next and the last |
| "Is the Champions League on next week?" | A competition's matches, for up to a month |
| "Where are Liverpool in the table?" | The league table |
| "Who's left in the Carabao Cup?" | The teams still in a cup |
| "What's the starting eleven for Liverpool?" | The line-up, formation and bench, once they are out |
| "What happened in the England match on Sunday?" | Goals, penalties and red cards, with who and when |
| "When did Liverpool last play Newcastle?" | The last match between two teams |
| "What are the odds for Liverpool's next match?" | Bookmakers' prices as percentages, where ESPN lists any |

You need not follow a team to ask about it. Claude answers all of these, from what Home Assistant returns and never from memory, so each one is a request to Claude. If Nova hears a name wrongly in the last-match question, it may offer the nearest of the team's opponents: say yes, or say the name again.

## Following teams

- **By voice:** "follow Newcastle", "unfollow Newcastle".
- **On the settings page:** under Football, in the Daily group. Type a name and press Follow. Remove takes a team off, with an Undo for ten seconds.

Either usually takes a few seconds, and can take up to a minute while Home Assistant looks the team up. Nova says the full name of the team it found, so you can tell if it is the wrong one.

The list itself is a text box in Home Assistant, and typing in it there does the same. A name Home Assistant could not find shows under Football on the settings page, where you can remove it.

## What Nova says by itself

For each team you follow, on the default satellite (the first you added, unless you made another the default on the settings page):

- its match is about to start, 15 minutes before;
- a goal, by either side;
- half time;
- the second half starting;
- full time, with the score.

Each is a switch for each team on the settings page, under Football, and all are on for a new team. The 15 minutes is there too: "Minutes before kick-off that Nova says a match is starting". A match postponed, cancelled or abandoned is said once, by the same switch as the start.

A goal is said within about two minutes of being scored. One that is then ruled out is said about two minutes after the score goes back, to be sure of it.

Nothing is said:

- in quiet hours, which are set for [all of Nova's notifications](notifications-and-approvals.md#quiet-hours);
- while Home Assistant says you are out. "You" is the first person Home Assistant lists, as it is for [journeys](calendar-and-journeys.md#who-you-are);
- about anything that happened while Nova could not see the match for more than five minutes, such as when Home Assistant was down.

What is not said then is dropped: it is not kept for later, or sent to your phone.

## What Home Assistant holds

Nova reads three things in Home Assistant, by these exact names, and never calls ESPN or the BBC itself. [The package](../home-assistant/football/README.md) makes all three.

- **`sensor.football_teams`** holds each team you follow in its `teams` attribute: the match today, the next few and the last few, with scores, and whether the team's data is an old copy. It is written every minute. If it is more than five minutes old, or has an `error`, Nova says "I can't get football right now."
- **`input_text.football_teams`** is the text box: the names of the teams you follow, with commas between them, up to 255 characters. Nova writes to it when you follow or unfollow a team.
- **`shell_command.football_ask`** answers one question about any team or competition, and Nova waits up to 20 seconds for it. It takes `what` (`team`, `competition`, `table`, `left`, `lineups` or `match`), `name`, `date`, `days` and, for the last match between two teams, `against`. It returns one JSON object.

What each field means, and why it is so, is in the [football decisions](decisions/README.md), starting from [0014](decisions/0014-football.md).

## Good to know

- **"I can't get football right now."** Look at `sensor.football_teams` in Home Assistant: [the steps](../home-assistant/football/README.md#if-it-does-not-work) say what each thing you may find there means.
- **Live scores** can be up to a minute behind the match.
- **Line-ups** usually come out about an hour before kick-off.
- **Smaller leagues.** For a team you follow, matches ESPN does not list, such as a non-league club's league games, are filled in from BBC Sport. They have scores and scorers but no table, odds, ground or line-ups. For a team you do not follow there is only ESPN.
- **Not there at all:** yellow cards and substitutions.
- **How far back.** The last match between two teams is looked for in this season and the five before it. If there is none, Nova says how far it looked, not that they have never played.
- **Competitions** go by ESPN's names for them, so the EFL Cup comes back as the Carabao Cup.
- **A women's team** is followed by ESPN's number for it, typed in Home Assistant's box: a name finds the men's side first.
