# The settings page

The brain serves one page for looking after Nova from a phone or a laptop: how it is doing, what is playing, and every setting you are likely to change. This page says how to open it, what is on it, how a change is saved, and how to put it at a public address.

## Before you start

- The brain is set up and Tailscale passes its page on: steps 7 and 8 of [The brain](install/brain.md).
- The device you open it on is on your tailnet: see [Tailscale](install/tailscale.md).

## Opening it

Go to `https://` and the brain's full name on your tailnet, such as `https://nova.example.ts.net`. Set-up printed the address when it finished.

Only the Tailscale logins you named get in. Set-up asked for yours. If the page says your login "isn't let in", [The brain](install/brain.md#if-something-stops-you) says how to add it. There is no password at this address: Tailscale has already said who you are.

It is one page for the whole house, served by the brain. A satellite has no page of its own.

**In the phone's app.** The gear in [Nova's app for Android](install/phone.md) opens this same page inside the app, and it works as it does in a browser. Three things open in the phone's browser from there: passkeys, your Wrapped, and signing in to Google or Spotify.

## What is on it

The page opens on a list of sections in four groups. Each row has a line on how that part is now, and a tap opens the section. The search box finds a setting or a button by its words.

**Now**

- **Status**: whether each part of Nova is working, and recent problems.
- **Music**: what is playing, Find music, the player and its sign-in, downloads and clean songs, and under Wrapped, your listening's Wrapped.
- **Timers and alarms**: what is set, and removing one, and how long a snooze lasts.

**Home**

- **Devices**: your lights by room, and Home Assistant's scripts and scenes.
- **Batteries**: each device's level, and when it warns.
- **Clock displays**: the clocks that show Nova, and their passwords.

**Daily**

- **Journeys**: how leaving times are worked out.
- **Football**: the teams you follow and what is said for each.
- **News**: which feeds are read, how many stories, and the sites searched for a topic's news.
- **Daily article**: whether Nova writes one at your first talk of the day, from when (weekdays and weekends), which parts, and whether she asks if you want to hear a short version, with a button to the article page.
- **Calendars and lists**: the Google sign-in, which calendars count, your main list, and where the weather comes from.
- **Routines**: making, changing and running them.

**Nova**

- **Satellites**: each one's microphone, names and room, whether its journeys start from where you are ("Travels with me", on for a phone and a Mac until you switch it off), and adding or removing one. On a phone's row, for [hands-free](install/phone.md#hands-free): "Your car", which of its Bluetooth devices that is, and "Forget its fingerprint".
- **Set-up**: the lines to type on a new Pi, PC or Mac to make it a satellite, and Nova's app for an Android phone.
- **Approvals**: your passkeys, which computers may approve, and recent approvals.
- **Updates**: how each machine's last update went, a new version of the phone's app, Update Nova, and "Updates follow".
- **Sound and voice**: under Voice, how fast Nova speaks; under Sounds, its blips and chimes, and which alarm, timer, announcement, chime and volume beep it plays, each with a "Hear it" that plays it on the satellite you are looking at, and how loud the chime for done is beside Nova's own volume; under Listening, how long it waits and how sure it must be of the wake word.
- **Claude**: whether Nova may search the web when it needs to, the daily spending alert, and the prices Nova counts with.
- **Helper**: the helper's address and key, the most one job may cost and the most it may spend in a day, who pays for code work and the most that may cost, whether it may use websites at all and the first half of your postcode for those, how it stands (Working, Can't reach it or Not set up) with how many jobs need you and what it has spent today, and a button to the Jobs page, where each job is shown step by step and a change asks you what it needs to.
- **Conversation**: how a conversation listens, and the bigger model.
- **Hands-free**: that mode of Nova's app on an Android phone: how long a stop may last, how long a walk lasts before Nova asks, and how sure the phone must be that it heard "Hey Nova". All three reach the phone at once, or when it next connects. Making either time longer asks for your approval.
- **Plans**: your plans, and the notes vault they go to.
- **Notifications**: your ntfy server, its topics and the quiet hours.
- **Memory**: what Nova remembers about you, and forgetting it.
- **Keys**: each service's key or password, and the page password.
- **Everything else**: under Home, Home Assistant's and MQTT's addresses; under Privacy, "Keep what's said in the logs"; under Other, this page's own address.

Above the list the page names what needs you, each row opening its section: a part of Nova that is not working, a restart that is waiting, saved settings Nova cannot read, no satellite set up yet, a satellite that is not connected, a battery under its mark, Google or Spotify to sign in to, an update that needs you, or a problem in the last hour.

## How a change is saved

1. Change a setting. A bar appears at the foot of the page, and it stays while you move between sections.
2. Press "Save settings". Most settings are used straight away.
3. A setting that says "Used once Nova restarts" under its label waits. After a save the bar offers "Restart Nova", which takes about half a minute.

Settings are saved to the brain's own settings file, with the one before kept beside it: [Settings reference](configuration.md) says where. A key under Keys is saved on its own, is never shown back, and is used once Nova restarts, but for the Google Places key, which is used straight away.

Most settings can also be changed by saying so: see [What it can do](what-it-can-do.md#novas-own-settings).

**Check the address before you save a key.** Nova sends each key to whatever address is saved for its service, so a wrong address gets the key. If you change a service's address later, Nova forgets that service's keys and asks you to type them again.

<a id="at-an-address-of-your-own-through-nginx-proxy-manager"></a>

## At a public address, through a reverse proxy

The page can also be served through a reverse proxy of your own, such as Nginx Proxy Manager, at an address like `https://nova.example.com`. It then opens on devices that are not on your tailnet. Tailscale is not there to say who you are, so this address has a password of its own. The Tailscale address stays as it is, with no password.

"Public" here means outside your tailnet. Who can reach the address is your proxy's business: keep it to your own network unless you mean otherwise.

1. Set the page password first. At the page's Tailscale address, under Keys, fill in "Page password (for the public address)": at least 12 characters. It is kept only as a salted hash.
2. In the brain's settings file, give the page a second port and say which address may use it. As root on the brain:

   ```bash
   runuser -u nova -- nano /home/nova/.config/nova/config.yaml
   ```
   ```yaml
   settings_page:
     proxy_port: 8766
     proxy_from: ["192.168.1.30"]
   ```

   `proxy_from` is your proxy's own address. The port listens on every address of the brain's, and anything that is not the proxy is refused.
3. Restart Nova: `systemctl restart nova-backend`.
4. In the proxy, add a host for your address that forwards to the brain's address and port 8766 over plain `http`, with a certificate so that the public side is `https`, and an access list that allows your network. Have it pass the visitor's address on in the `X-Real-IP` header, which Nginx Proxy Manager does by default.
5. Open the address. It shows a login form and nothing of Nova's until you log in.

A login lasts 30 days on that device. After five wrong passwords in a row a device's tries are refused for a minute.

**What is not offered there.** A password is weaker proof than your Tailscale login, so these work only at the Tailscale address, whatever the login, unless you [let the password address do everything](#letting-the-password-address-do-everything):

- Approvals: passkeys, which computers may approve, the approval settings, and where your phone's approval requests go (the ntfy server and the phone's topic).
- What the helper changes: answering a question about a change, saying it isn't right, dropping it, stopping it, carrying it on in Claude and putting it back. It can be read there, and Put it live leads away from Nova, to the helper's own page.
- Adding or removing a satellite, giving one a new password, and the Set-up section.
- The addresses Nova sends a key to (Home Assistant's, Navidrome's, SoulSync's, MQTT's, ntfy's and the helper's), the plans vault's address, this page's own address, and Spotify's redirect address.
- "Updates follow", which says whether an update brings releases or every change. Update Nova itself works there.

Everything else can be changed there, keys included, so treat the page password as you would the keys.

### Letting the password address do everything

If your proxy lets in only your home network and your tailnet, the password address is about as private as the Tailscale one, and you can use it for everything. Do not do this for an address the internet can reach: the password would be all there is in the way.

1. At the page's Tailscale address, under Everything else, switch on "Let the password address do everything" and save. If you already have a way to approve, Nova asks for your OK first.
2. In the proxy, give Nova longer to answer, as a change can wait minutes for your OK and a proxy gives up after one. In Nginx Proxy Manager, put `proxy_read_timeout 300s;` in the host's Advanced tab.
3. On your phone, open the password address and [add a passkey there](notifications-and-approvals.md#setting-up-the-phone). A passkey works only at the address it was added at. From then on approval notifications open the password address. Keep the passkey you added at the Tailscale address: if this is ever switched off, approvals go back to it.
4. Under Everything else, set "This page's address" to the password address, so the computers' menus and Nova's other notifications open it too.

The Tailscale address goes on working. Nova's app for Android phones uses it, and it is where a forgotten page password is set again. Anyone with the password can switch this off, and only the Tailscale address can switch it on. If you switch it off with no passkey from the Tailscale address, the notification opens a page that cannot approve: at the Tailscale address, under Approvals, remove the other passkey and add one there.

On a shared or lost device, use "Log out" under Keys, or "Log out everywhere", which ends every login made with the page password. Replacing the password at the public address asks for the current one. A forgotten one is set again at the Tailscale address, and a new password logs out every other device.

The reasons, and what else was considered, are in [decision 0049](decisions/0049-the-pages-password.md).

## Good to know

- A change has to come from the page itself, so another website cannot make one in your name.
- A removed alarm, timer or reminder, or a forgotten memory, can be put back for ten seconds.
- An address ending in a section's name, such as `#music`, opens that section.
- A satellite's own settings (its brain's address, its wake word) are changed on the satellite: see its install page.
