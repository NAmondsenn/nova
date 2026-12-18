# The settings page

Nova serves a page for looking after it from a phone or a laptop. It opens on a list of Nova's sections in four groups - Now (Status, Music, Timers and alarms), Home (Devices, Batteries, Clock displays), Daily (Journeys, Football, Calendars and lists, Routines) and Nova (Satellites, Sound and voice, Claude, Notifications, Memory, Keys, Everything else) - each row with a line on how it is now ("Nothing playing", "Tablet at 14%"), left empty when Nova can't say. A tap opens one section alone; the phone's back gesture or All of Nova returns to the list where you were, and an address ending `#music` opens Music. What needs attention - a restart waiting, Nova's settings file unreadable, the default satellite away, a battery under its mark, Google or Spotify to sign in to, a problem in the last hour - is listed above the list, each row opening its section. The search box narrows the list to the sections which have every word you type, in a setting or a button, and lists what matched; a tap opens it, marked. On a wide screen the list stays down the left with the open section beside it.

Each feature's settings are in its own section, under what it shows (Home Assistant's, MQTT's and privacy's, and any Nova doesn't place, under Everything else), all under one save bar, which shows wherever you are while anything's changed and unsaved and keeps the changes as you move between sections. The star by Nova's name shows whether it's waiting, listening, thinking or speaking, and as a volume's dragged, Nova beeps on its speaker at each new level. Music shows what's playing, and plays something else; Devices switches and dims your lights, sets their colour and warmth, groups them by room, and runs your scripts and scenes - never one whose name says it locks or opens anything, and a script asks first where a scene is one tap; Batteries sets when each warns you and whether it's sent to your phone; Football follows and removes teams; Journeys sets how it works out when to leave; and Satellites mutes the microphone and has a "Travels with me" switch for each, which makes its journeys start from your phone instead of from home. Calendars and lists chooses which of your calendars are in what's on, which are activities and which one new events go to, your main to-do list, the weather entity and which Wake-on-LAN button wakes each PC; Spotify is signed in to under Music, and Google under Calendars and lists. Stop silences whatever rings and what Nova's saying, on every satellite, and a removed alarm, timer or reminder, or a forgotten memory, can be undone for ten seconds. Keys are only ever saved, never shown back. It's on the brain, not the satellites - one page for the whole house - and listens there alone, and only your own Tailscale login gets in:

1. In Tailscale's admin page, turn on HTTPS certificates - under DNS.
2. On the brain, have Tailscale pass the tailnet's requests on to the page, with a certificate for the brain's name (as root, which the brain's setup is run as; anyone else puts `sudo` in front):

   ```bash
   tailscale serve --bg --https=443 http://127.0.0.1:8765
   ```
3. Say who's let in, in the brain's `~/.config/nova/config.yaml`:

   ```yaml
   settings_page:
     allow: ["you@example.com"]
   ```

Then restart the brain, and open `https://` and its name on your tailnet - `tailscale status` shows it - on any of your devices. A change has to come from the page itself, so another website can't make one in your name; settings are saved to the brain's `~/.config/nova/config.yaml`, the one before kept as `config.yaml.bak`. Most are used straight away; under each, the page says whether it's used straight away or once Nova restarts, and when a save waits for a restart, it offers one. A satellite's own settings are changed on the satellite: the brain's address by hand, and its password with `bash setup.sh --new-password`, once New password, under Satellites, has made one.

## At an address of your own, through Nginx Proxy Manager

The page can also be served through Nginx Proxy Manager (NPM), at `https://nova.<your domain>`, so it opens at home on any of your devices without Tailscale on - behind a password of its own, as NPM's requests carry no Tailscale login. The tailnet address stays as it is, with no password.

1. Set the page password first, on the page at its tailnet address: under Keys, Page password (for NPM) - at least 12 characters. It's kept only as a salted hash, never shown again, and a new one logs out every device using the old.
2. In the brain's `~/.config/nova/config.yaml`, give the page a second port and say that only NPM's address may use it, then restart Nova:

   ```yaml
   settings_page:
     proxy_port: 8766
     proxy_from: ["NPM's address"]
   ```

   That port listens on every address of the brain's, but anything but NPM gets a bare 403. With `proxy_from` empty, the port isn't opened at all.
3. In NPM, add a proxy host: domain `nova.<your domain>`, scheme `http`, forward to the brain's address and port 8766, with your wildcard certificate, Force SSL on, and the "LAN + Tailscale" access list. No websockets are needed.

Then open `https://nova.<your domain>`. Until you log in, it shows only a login form, and none of Nova's own is served - only the page's files, which are all in this repository. A login lasts 30 days on that device and can do everything the tailnet address can - keys and settings included. Keys are never shown, but a login can change where Nova finds Home Assistant, Navidrome, ntfy or MQTT, and Nova would send that service's token or password to the new address once it restarts, so a login is worth as much as the keys. On a shared or lost device, use Log out (under Keys, on that address) or Log out everywhere, which ends every login made with the page password, whichever device - from the tailnet address too. Replacing the page password at the NPM address asks for the current one as well. After 5 wrong passwords in a row, a device's tries are refused for a minute; NPM says which device each try is from, in the `X-Real-IP` header it sends by default. A forgotten page password is set again at the tailnet address.
