# Football's Home Assistant pieces

These files give Home Assistant the football that [Nova's football](../../docs/football.md) reads: the fixtures, live scores, results, tables and line-ups of any team you ask about, and a sensor for the teams you follow.

| File | What it is |
|---|---|
| `football.py` | The script that fetches the football and answers one question at a time |
| `football.yaml` | A Home Assistant package: the box of team names, the sensor, and the command Nova asks its questions with |
| `football.jinja` | A card for a dashboard. Optional: Nova does not use it |

**Both sources are unofficial.** The script reads the feed behind ESPN's own site, and BBC Sport's web pages for the matches ESPN does not list. Neither has agreed to it, and either may change or stop without notice, which would leave Nova without football until the script is mended. Use it for yourself only.

## Before you start

- Home Assistant OS, or Home Assistant in a container. Both have a `python3` for the script to run with, and keep their configuration in `/config`. On any other install, see "Good to know" below. The package is built and used on Home Assistant 2026.10.2.
- An administrator's login to it.
- A way to edit its files, such as its File editor or Studio Code Server. The folder you want is the one with `configuration.yaml` in it. These steps call it `/config`, though some editors show it as `/homeassistant`.
- Home Assistant able to reach the internet: `site.api.espn.com`, `site.web.api.espn.com` and `www.bbc.co.uk`.
- To follow and ask by voice, Nova [connected to Home Assistant](../../docs/home-assistant.md).

## Setting it up

All of this is in Home Assistant.

1. Make a folder called `scripts` in `/config`, if there isn't one, and copy `football.py` into it. It has to end up as `/config/scripts/football.py`.
2. Make a folder called `packages` in `/config`, if there isn't one, and copy `football.yaml` into it. A package is a file of configuration that Home Assistant adds to its own.
3. Open `/config/configuration.yaml`. If nothing in it starts with `packages:`, tell Home Assistant to read that folder by adding:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

   If the file already has a line that says `homeassistant:`, add only the second line, beneath it.
4. In the same file, keep the sensor out of Home Assistant's history:

   ```yaml
   recorder:
     exclude:
       entities:
         - sensor.football_teams
   ```

   The sensor holds every followed team's matches and is written afresh every minute, as much as 14 KB each time, so its history would fill the database with something nobody looks back at. If the file already has a `recorder:` part, add the sensor to its list instead of starting a second one.
5. Check the configuration, with the button for it on the YAML page of Home Assistant's developer tools. If it finds a mistake it names the file and the line: put that right first.
6. Restart Home Assistant. Reloading is not enough the first time.
7. Follow a team. Say "Hey Nova, follow Liverpool", or type its name under Football on Nova's settings page and press Follow. Without Nova, type it in Home Assistant: find the text box `input_text.football_teams` (called "Football teams", as the sensor is), type the teams with commas between them, such as `Liverpool, Arsenal`, and press Enter.

**How to tell it worked:** within a minute, `sensor.football_teams` says how many teams it found. In the developer tools' list of states, its `teams` attribute has each team with its next matches, `unknown` lists any name that was not found, and there is no `error`.

Then ask Nova about one of the teams: "Hey Nova, when do Liverpool play next?" [Following teams](../../docs/football.md#following-teams) has the rest.

## If it does not work

- **There is no `sensor.football_teams`.** Home Assistant has not read the package: look at step 3, and at whether you restarted.
- **The sensor is there but unavailable or unknown.** The script did not run or did not finish. Home Assistant's log says why; most often `football.py` is not at `/config/scripts/football.py`.
- **The sensor has an `error`.** The script ran and could not get the football. The error says what happened: a name that could not be looked up or a timeout is the network, and anything else that lasts for hours may be a feed that has changed.

## The card

`football.jinja` draws the followed teams' matches as a small table: today's and tomorrow's, then each team's next one within a fortnight. Showing it fetches each team's crest from ESPN's servers (`a.espncdn.com`), from whatever phone or computer the dashboard is open on.

1. Make a folder called `custom_templates` in `/config`, if there isn't one, copy `football.jinja` into it, and restart Home Assistant.
2. Add a card to a dashboard, choose to write it as YAML, and paste:

   ```yaml
   type: markdown
   title: Football
   content: >-
     {% from 'football.jinja' import home_matches %}{{ home_matches() }}
   visibility:
     - condition: numeric_state
       entity: sensor.football_soon
       above: 0
   ```

   The last four lines hide the card when there is no match to show. Leave them out to keep it there.

The package makes two more things a dashboard or an automation can use: `binary_sensor.football_live`, on while a followed team is playing, and `sensor.football_next_match`, the time of the next kick-off.

## Good to know

- **Other installs.** Where Home Assistant does not keep its configuration in `/config`, change the script's path in `football.yaml`, in both places it appears. `python3` there has to be Python 3.9 or newer.
- **A team it finds wrongly, or a women's side.** The box takes ESPN's number for a team as well as a name. It is in the address of the team's page on ESPN's site. A name finds a men's side first where there is one.
- **How often it asks.** The sensor runs every minute, but the script goes back to ESPN each time only while a match is on or about to start. In between it uses what it kept, in `/config/scripts/.football_cache.json`.
- **What is sent.** The names you type or ask about go to ESPN. BBC Sport is asked only for the pages of teams you follow. Every request says it comes from Nova, with the address of this project. The author's own copy differs in that one line, and this form of it has not been run against either site yet.
- **Updating.** Updating Nova does not touch the files in Home Assistant. When a release changes them, copy `football.py` and `football.yaml` across again; a new `football.yaml` needs a restart, a new `football.py` does not.
- **Taking it out.** Delete the files, the sensor's line under `recorder:` and `.football_cache.json`, and restart Home Assistant.
- **Tests.** Nova's own tests run the script on a few made-up matches. The author's fuller tests use saved pages of ESPN's and the BBC's, so they are not published.
