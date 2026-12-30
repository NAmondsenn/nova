# Home Assistant

This page connects Nova to Home Assistant, says what Nova will and will not do there, and makes each satellite a device in Home Assistant.

## What Home Assistant gives Nova

- **Lights and other devices**: lights, switches, fans and media players, through Home Assistant's own Assist. Dimming, and lights by room.
- **Scripts and scenes**, by voice and from the settings page.
- **Lists**: your to-do lists, read and added to.
- **The weather**, from a weather integration.
- **Batteries**: every battery level Home Assistant has, and a warning as one runs low.
- **Finding your phone**, tablet or Mac, and ringing it.
- **Journeys** and when to leave: see [The calendar and journeys](calendar-and-journeys.md).
- **Football**: see [Football](football.md).
- **The PC's power**: waking it, putting it to sleep and the rest.
- **Rooms**: which room each satellite is in.

Without Home Assistant, timers and alarms, music, the calendar, questions for Claude, notifications and the commands a PC or Mac does for itself all work. Asked for something above, Nova says "That needs Home Assistant, which isn't set up. Add its address on the settings page, under Everything else, and its token under Keys."

## Before you start

- [The brain](install/brain.md) running, with its settings page open.
- A Home Assistant server the brain can reach on your home network. Nova is built and used on Home Assistant 2026.10.2. It calls `weather.get_forecasts`, `todo.get_items` and Google Maps Travel Time's `get_travel_times` and `get_transit_times`, which an older Home Assistant may lack.
- To be an administrator of that Home Assistant yourself.

All of this is set up on the brain. A satellite holds no token.

## Connecting it

1. In Home Assistant, make a user for Nova (Settings > People > Users > Add user) and make it an **administrator**. Home Assistant only tells an administrator which room each thing is in, what each thing is and what a script does, and Nova needs all three.
2. Log in to Home Assistant as that user, open its profile, and under Security make a long-lived access token. Copy it: it is shown once.
3. On Nova's settings page, under Keys, paste it at "Home Assistant (an administrator's token)" and save. It is a password, and an administrator's token can do anything in Home Assistant: paste it nowhere else.
4. Under Everything else, at "Home Assistant's address", type the address with its port, such as `http://192.168.1.20:8123`, and save. An IP address is the safe choice: a name ending `.local` often does not resolve from a server or a container.
5. Press Restart Nova when the page offers it.
6. In Home Assistant, under Settings > Voice assistants > Expose, choose what Assist may control. **Exposing something means Nova can work it by voice**, so look at what is exposed already. Scripts are not exposed by default: expose each one you will ask for.

**How to tell it worked:** on the settings page, Devices lists your lights. Say "Hey Nova, turn on the lamp", by a light's name in Home Assistant.

### Which user each part needs

| Part | The user it needs |
|---|---|
| Everything on this page, by the token | An administrator. With an ordinary user's token Nova says "Home Assistant only lets an administrator do that. My user there needs to be one." for most of it. |
| Nova as devices, by MQTT | A second user that is **not** an administrator, for the broker only. |
| A satellite's room | Both: the administrator's token and MQTT. Until then each satellite is a room of its own. |

## What Nova will and will not do

Nova asks Assist in plain words, and Assist reaches only what you exposed. What Assist does not understand goes to Claude, which can set any light, run an exposed script or scene that passes the check below, and read how things are. Nova's own code, not the token, keeps it to that.

- **Locks and doors.** Nova does not lock, unlock or open anything by voice. It goes by what Home Assistant says a thing is, not by its name: every lock, valve and alarm panel, and every cover that is a door, garage door, gate or window. A request with the words for it is refused too. Nova says "I don't lock, unlock or open anything by voice." Blinds, curtains and shades open and close as normal, and "lock my PC" is allowed.
- **Machines.** Through Assist, Nova does not work anything of the Proxmox integration, or a PC's HASS.Agent commands other than sleep, monitor sleep and lock, and it does not run a script that stops or restarts Home Assistant or its host. It says "I don't shut down or restart machines by voice." The PC's own power commands, below, are a separate route.
- **Scripts are read before they are run.** Nova reads what a script does, and every script it calls, and does not run one that works anything above. This goes for a script made in the UI, written in YAML or made from a blueprint, and for the members of a scene or a group.
- **Scripts Nova does not run:** one whose contents it cannot read ("I can't see what Bedtime does, so I don't run it by voice."), one that triggers an automation, one that hands a sentence to Assist, and one that publishes to MQTT.
- **What the check cannot see.** A script that picks its targets with a template, or works something through an integration's own action (an ESPHome action, a `rest_command`, a `shell_command`), is run as you exposed it, because its text does not say what it will reach. So do not expose a script that unlocks or opens anything that way.
- **Scenes from an integration are not run.** A scene an integration brings, such as a Philips Hue scene, has no list of members for Nova to check, so it is not run by voice or from the settings page: "I can't set Relax, as Home Assistant can't tell me what's in that scene." A scene you made in Home Assistant is fine.
- **New things wait five minutes.** Nova re-reads what Home Assistant has every five minutes. Until then, and for good for something with no unique id, it says "I can't work Fish tank by voice yet. It's either new to Home Assistant, or needs a unique id there."
- **The weather** comes from a weather integration, such as Met.no, which Home Assistant sets up by itself. Nova uses its daily forecast, or a twice-daily or hourly one where there is no daily. With more than one integration, choose at "Weather from" on the settings page, under Calendars and lists.
- **"Battery levels"** says each battery when there are five or fewer. With more it names the three lowest, lowest first, and sums up the rest.

## Nova as devices in Home Assistant

Each satellite can be a device in Home Assistant, with controls for dashboards and automations. It goes through an MQTT broker. Without this Nova works as before, and it carries on if the broker goes down.

1. In Home Assistant, install and start the [Mosquitto broker app](https://github.com/home-assistant/addons/blob/master/mosquitto/DOCS.md) (Settings > Apps, which Home Assistant called Add-ons before February 2026), then add the [MQTT integration](https://www.home-assistant.io/integrations/mqtt/) (Settings > Devices & services). Home Assistant Container and Core have no apps: run a broker of your own, make a user in it for Nova, and point the MQTT integration at it.
2. Make a second Home Assistant user for Nova, called `nova`, **not** an administrator, with "Can only log in from the local network" on. The Mosquitto app accepts Home Assistant's users.
3. On Nova's settings page, under Keys, paste that user's password at "Home Assistant's MQTT" and save.
4. Under Everything else, fill in "Home Assistant's MQTT host" (Home Assistant's IP address on your home network, such as `192.168.1.20`, not its web address), "Its port" (1883 unless you changed it) and "Nova's MQTT user" (`nova`), and save.
5. Press Restart Nova when the page offers it.
6. In Home Assistant, under Settings > Devices & services > MQTT, each connected satellite is now a device called Nova. Open each and give it an area. That is how Nova learns the satellite's room, so "turn on the lights" means that room's lights.

**How to tell it worked:** the device's Status changes to listening when you say "Hey Nova" at that satellite. A new area is noticed within five minutes.

### The controls

Status, Volume, Alarm volume, Music volume, Next alarm, Timers, Stop, Restart this satellite, Speak, Brain, Microphone muted, Conversation, Ask Nova, Say on Nova, Add timer and Add alarm. With music set up there are also Playing, Cover, Play or pause, Next song, Previous song and Playlist, and on a satellite with a wake word a button and a cover for each of your first twelve playlists. A phone has the music ones too, for what Symfonium plays there, while Nova is linked to it: with the app closed the whole device is unavailable. Its Music volume can't be changed.

- **Ask Nova** is a box to type a request in. It is answered out loud at that satellite as if you had said it.
- **Say on Nova** says whatever is typed, word for word. **Speak** does the same for automations, with a sound first.
- **Conversation** is on while a conversation is running there, and starts or ends one. It is not offered while conversations are switched off on the settings page.
- **Microphone muted** stays as it was through a restart. While muted Nova does not hear the wake word, but Speak and Ask Nova still work.

A new satellite's entities carry its name, so two never share an id: a satellite called `kitchen` has `sensor.nova_kitchen_status`, `text.nova_kitchen_ask` and so on.

The brain has two devices of its own: Nova usage, with what Claude has cost, and Nova music, with your listening and the Find music search ([Music](music.md)).

### What Home Assistant keeps of what you type

Nova's devices never show what you said or what Nova answered, and the two boxes always read as empty. (A request Nova hands to Assist is sent to your Home Assistant in your words, as any Assist request is.) But typing into Ask Nova or Say on Nova is an action inside Home Assistant, and Home Assistant's own recorder keeps every action with its data, the typed words included, for as long as it keeps events. To stop that, add this to Home Assistant's `configuration.yaml` and restart it:

```yaml
recorder:
  exclude:
    event_types:
      - call_service
```

It applies to the whole house: the logbook no longer names the action behind an entry.

### What Home Assistant keeps of your journeys

A journey is an action inside Home Assistant as well, so its recorder keeps where each one started and went, for ten days unless you have changed that. For one asked for at your phone, the start is the latitude and longitude the phone gave. The same lines as above stop it.

### Tidying up

- **Removing a satellite** on Nova's settings page takes its device out of Home Assistant too. If nothing of Nova's is connected to the broker at that moment, delete the device in Home Assistant yourself (Settings > Devices & services > MQTT, the device, Delete).
- **Renaming a satellite's machine, moving the brain to a machine with another name, or changing `mqtt.name`** in the brain's `config.yaml` makes a new device and leaves the old one. Delete the old one first, or the new entities come up with `_2` on their ids.

Nova ships no dashboard. The author's own dashboard for these controls is not part of Nova.

## Finding your phone

Nova finds every phone, tablet or Mac with the [Home Assistant app](https://companion.home-assistant.io/) on it. "Where's my phone?" says whether it is at home, in one of your zones, or near a street and town, with how long ago that was. "Ring my phone" or "find my tablet" rings it through the app's notification: an Android phone says "Nova's looking for your phone." out loud at its alarm volume, an iPhone gets a critical alert, and a Mac a notification with its sound.

One step on the phone: let the Home Assistant app through Do Not Disturb. On Android, add it to the apps allowed through in the phone's Do Not Disturb settings. On an iPhone, allow its critical alerts under Settings > Notifications > Home Assistant. Without this a phone on silent does not ring.

**Google Find My Device is optional.** With the Google Find My Device integration from [HACS](https://hacs.xyz/) in Home Assistant, Nova finds it by itself and:

- rings a phone or tablet through Find My first, which is louder and can be stopped;
- stops the ringing when you say "stop ringing" or "found it";
- finds things the app is not on, such as a tracker tag: "where's my wallet?" A tag is only ever said as at home, or by how long ago it was last seen, never as a place.

Where a device is goes no further than Nova. Claude is told only that it was said.

## Batteries

Nova finds every device Home Assistant has a battery level for, so a new one is there without telling Nova. Ask "how's my phone's battery?" or "battery levels".

It also warns you as a battery falls: once at 5% for a phone or tablet, and at 15% and 5% for anything else, each once until the device has charged. The warning is said out loud while you are home and it is not [quiet hours](notifications-and-approvals.md#quiet-hours), and goes to your phone through ntfy otherwise. With no ntfy, a warning at night waits until the morning.

On the settings page, under Batteries, each device has its marks, "Warn me" and "Send to my phone". [Decision 0007](decisions/0007-battery-warnings.md) has the rules.

## The PC's power commands

Nova can wake a Windows PC, put it to sleep, turn its screen off, lock it, shut it down and restart it, and say whether it is on. It takes two things in Home Assistant, both through the administrator's token:

- **[HASS.Agent](https://github.com/hass-agent/HASS.Agent)**, a program on the PC that gives Home Assistant buttons for it, through the MQTT broker above. In it, add a button command for each thing you want and name each for what it does: Shutdown, Restart, Sleep, MonitorSleep and Lock. Nova tells the buttons apart by those names and finds the PC by its maker, HASS.Agent, never by an entity id, so you can rename the entities in Home Assistant afterwards.
- **[Wake on LAN](https://www.home-assistant.io/integrations/wake_on_lan/)**, a Home Assistant integration that makes a button which wakes the PC over the network. With one PC and one such button Nova uses it. With more, choose at "Wake ... with" on the settings page, under Calendars and lists.

Nova presses only those buttons, and each is confirmed with a chime. In a conversation, or when Claude chose the command, shutting down and restarting ask first and wait for a yes.

## Good to know

- Each "Hey Nova" is tried as one of Nova's own commands first, so "pause" is still Nova's music and "turn off the timer" Nova's timer.
- What Claude reads of your home goes to Anthropic. Nova leaves out where people and things are, network and hardware addresses, the apps and windows in use, notifications and batteries.
- "Run goodnight" runs Home Assistant's script called goodnight. "Goodnight routine" is Nova's own routine, set on the settings page under Routines.
- Something with no unique id is never worked by voice: a YAML template switch, a scene with no id, an old-style group. [Troubleshooting](troubleshooting.md#a-switch-media-player-script-or-scene-doesnt-work) says how to give it one.
- Make a PC's commands as buttons. A HASS.Agent command made as a light and put in a room is switched by a script that switches that room's lights by area.
- A satellite that was in Home Assistant before entities were named after their satellite keeps the ids it had, and four older names: Restart, Backend, Next track and Previous track.
- The designs are in decisions [0008](decisions/0008-home-assistant-first.md) (Home Assistant first, and the guard), [0005](decisions/0005-nova-in-home-assistant.md) (Nova as devices), [0027](decisions/0027-ask-nova-by-typing.md) (Ask Nova) and [0048](decisions/0048-music-search-in-home-assistant.md) (Find music).
