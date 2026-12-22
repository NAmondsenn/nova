# Home Assistant

## What Home Assistant gives Nova

This is set up on the brain, which is what talks to Home Assistant - a satellite holds no token. Nova asks Home Assistant for things in plain words, through its own Assist, which can only reach the devices you've exposed to it. Besides the lights, that's switches, media players, scripts and scenes - "turn off AdGuard protection", "pause the TV", "is the fan on?", "run goodnight", "activate movie night" - after Nova's own commands, so "pause" is still Nova's music and "turn off the timer" Nova's timer. Dimming is Nova's own: it steps each light's brightness itself. What Assist doesn't understand - "make the lamp warmer" - goes to Claude, which can switch and set any light, exposed or not, run a script or scene exposed to Assist once Nova has checked it as below, and read how things are - "is Navidrome up?", "is the garage door open?" - but nothing else. What Claude reads goes to Anthropic, so Nova leaves out where people and things are, network and hardware addresses, the apps and windows in use, notifications and the batteries (which have their own question), and gives a phone's, a Mac's or the PC's sensors only as numbers and times.

## What Nova will and will not do

Whatever's exposed, Nova never locks, unlocks or opens anything by voice: it checks what Home Assistant says each thing is - a lock, a valve, an alarm panel, or a door, garage door, gate or window - not only the words. Nor does it give Assist anything of the Proxmox integration, nor the PC's HASS.Agent commands, whether each is a button, a switch or anything else, bar the sleep, monitor sleep and lock buttons - through Assist, a shutdown or restart would be done with no yes. Something which acts and isn't in Home Assistant's registry isn't given Assist either, as it could be a new one of Proxmox's: a new one is, once the registry's next read has it - it's read every five minutes - but one with no unique id never is, so it's refused until it has one: `unique_id` in its YAML, or made in the UI. A YAML template or command_line switch and a scene with no id are like that. An old-style `group.*` can't take a unique id at all, so make it a group helper in the UI instead (Settings > Devices & services > Helpers > Group). A script, scene or group is only run once Nova has checked what it does, and a script Home Assistant can't show the contents of - one written in YAML outside `scripts.yaml` - isn't run by voice or offered on the settings page; nor is one that stops or restarts Home Assistant or its host.

## Connecting it

1. In Home Assistant, make a user for Nova - Settings > People > Add person, allowed to log in. It needs to be an administrator for most of this, as Home Assistant only lets administrators ask what's in which room, read its registry (what each thing is and what's exposed) and show a script's contents. As an ordinary user, the wider rule is off - only light sentences go to Assist, without rooms, and only while Assist's sentence debugging doesn't answer either, as without the registry nothing it says they'd act on can be vouched for - there are no batteries, and no script is run at all, by voice, by Claude or from the settings page. An administrator's token can do anything in Home Assistant, so keep it as private as a password: what Nova does with it is kept to the lights, finding and ringing your phone, the PC's own buttons, reading how things are for Claude, and the scripts and scenes you run from the settings page or Claude runs for you, by Nova's own code, not by the token.
2. Log in as that user, and under its profile > Security, make a long-lived access token.
3. Put it under Keys on the settings page, or on the brain add it to `~/.config/nova/.env` yourself - it's a password, so don't paste it anywhere else:

   ```
   HA_TOKEN=the-token
   ```
4. Put Home Assistant's address under Everything else on the settings page, or in `~/.config/nova/config.yaml`:

   ```yaml
   home_assistant:
     url: "http://homeassistant.local:8123"
   ```
5. In Settings > Voice assistants > Expose, choose what Assist may control. Exposing something now means Nova works it by voice, so check what's exposed already - a switch such as AdGuard's protection may well be, from before. Names and areas are what you'll call things. Scripts aren't exposed by default, so expose any you'll ask for, such as goodnight - a routine's "run goodnight" step goes through Assist too. "Run goodnight" runs Home Assistant's script called goodnight; "goodnight routine" (or a routine's own words) is Nova's own routine. Claude isn't limited to these for the lights - it can work any light.

Then restart the brain. Its log says `Home Assistant at ...` once it's on. The calendar isn't Home Assistant's - Nova reads it from Google itself, below.

## Nova as devices in Home Assistant

Nova can also be a device of its own in Home Assistant, set up on the brain, through its MQTT broker (the Mosquitto add-on), so you can see and change things from Home Assistant's dashboards and automations. Its controls are Status, Volume, Alarm volume, Music volume, Next alarm, Timers, Stop, Restart, Speak, Backend, Microphone muted, Conversation and Ask Nova, and with music set up, Playing, Cover, Play or pause, Next track, Previous track and Playlist. Nothing said to Nova, and none of its answers, is sent there - timers show only when they end. Each satellite is a device of its own. Without this, Nova works as it always did, and it carries on if the broker goes down.

1. In Home Assistant, make another user for Nova - Settings > People > Users > Add user, called `nova`, **not** an administrator, and with "Can only log in from the local network" on. The Users tab is only there with Advanced mode on in your profile. The broker accepts Home Assistant's users.
2. Put its password under Keys on the settings page, or on the brain add it to `~/.config/nova/.env` yourself:

   ```
   MQTT_PASSWORD=the-password
   ```
3. Say where the broker is under Everything else on the settings page (its host, port and user, used once Nova restarts), or in the brain's `~/.config/nova/config.yaml`. The host is Home Assistant's own address on your home network, not its web address:

   ```yaml
   mqtt:
     host: "192.168.1.20"
     username: "nova"
   ```
4. Restart the brain, and the device appears in Home Assistant. Put it in an area (its page > the pencil > Area): with an administrator's `HA_TOKEN`, that's how Nova knows what room it's in, so "lights on" means that room's lights. It looks every half a minute until Home Assistant has the device, then every five minutes, so giving it an area or moving it takes a few minutes to be noticed.

The microphone switch works from Home Assistant or the settings page, and stays as it was through a restart. While it's muted, Nova doesn't hear "Hey Nova", but what you send it with Speak is still said.

The Conversation switch is on while a conversation is running at that satellite: turning it on starts one, as saying "let's talk" would, and turning it off ends it, so one can be seen and ended from a phone, or started from a key or an automation. It isn't offered while conversations are switched off on the settings page.

Ask Nova is a box to type a request in, answered out loud on that satellite as if you'd said it, muted or not, once any conversation going on has finished; the reply is never sent back to Home Assistant, and what you type is logged only as what you say is. If Nova asks something back, type the answer within a minute - or, after a spoken request, type it while Nova listens. See [docs/decisions/0027](decisions/0027-ask-nova-by-typing.md).

Say on Nova is a second box beside it: whatever is typed is said out loud on that satellite, word for word, with no sound first, once any conversation going on has finished. Speak, for automations, keeps its sound.

## Finding your phone

With Home Assistant set up, the brain finds every phone, tablet or Mac with the Home Assistant app on it. Ask "where's my phone?" and Nova says whether it's at home, in one of Home Assistant's zones, or near a street and town, with how long ago that was. "Ring my phone", "find my tablet" or "ring the Mac" rings it too, through the app's own notifications: an Android phone says "Nova's looking for your phone" out loud on its alarm volume, an iPhone gets a critical alert, and a Mac a notification with its sound. Where it is goes no further than Nova, however it was asked - even of Claude: Claude's history only has "I said where your phone is.", and "where's my phone?" is still Nova's own while it's listening for an answer.

The one step: on the phone, let the Home Assistant app ring through Do Not Disturb - on Android, add Home Assistant to the apps allowed through Do Not Disturb, in the phone's Do Not Disturb settings; on an iPhone, allow its critical alerts in Settings > Notifications > Home Assistant. Without it, a phone on silent or Do Not Disturb doesn't ring.

## Batteries

With Home Assistant set up, the brain finds every device it has a battery level for - phones, tablets, laptops, remotes - by itself, so a new one is there without telling Nova. Ask "how's my Mac's battery?", "what's my phone on?" or "battery levels", and Nova says each level, with how old the reading is if it's stale.

It also warns you as a battery falls: once at 5% for a phone or tablet, and at 15% and 5% for anything else, each only once until the device has charged. The warning goes to your phone through ntfy (`ntfy.phone`), and is said out loud as well on the default satellite while you're home and it isn't quiet hours (ntfy's `quiet_from` and `quiet_until`). With no ntfy, or if sending fails, it's said instead, and held until the morning if it comes at night. Each device's marks, and its switches for warning you and for sending to your phone, are on the settings page's Batteries section, and take effect straight away. A Mac with Optimised Battery Charging holds at 80% and never says it's charging, so a mark set above 70 never starts over for it, and warns only once. `config.yaml`'s `batteries` section has only the marks each kind of device starts with - one for a phone or tablet, two for anything else - how often the batteries are read and when a reading counts as old. See `docs/decisions/0007-battery-warnings.md`.

## The PC's power commands

With HASS.Agent on a Windows PC and Wake-on-LAN in Home Assistant, Nova can wake the PC, put it to sleep and lock it.

## Good to know

The weather, your lists and football also come through Home Assistant.
