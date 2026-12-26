# An Android phone

This page takes an Android phone from nothing to "Tap to talk". Nova's app makes the phone one more place to talk to Nova, at home and away. There is no wake word on it: you tap, speak, and Nova answers.

## Before you start

- A phone with Android 15 or later. Android's Settings says which it has, under About phone. The app also needs a 64-bit Arm processor, which nearly every phone has. There is no app for an iPhone.
- [The brain](brain.md) running, with its settings page open. If Set-up on that page has no "Android phone", press Update Nova there first, under Updates.
- [Tailscale](tailscale.md) on the phone, switched on, and signed in to the same account as the brain. It has to stay on, at home too: it is the only way the app reaches Nova.

You need no password. The page gives the phone its own.

## Steps

Do these on the phone.

1. Open the settings page in the phone's browser, at its Tailscale address, such as `https://nova.example.ts.net`. Open Set-up. "Android phone" is already chosen.
2. On a Samsung phone, switch Auto Blocker off first: Settings, Security and privacy, Auto Blocker. It can refuse the app. Switch it on again once Nova is installed.
3. Press "Download Nova's app". Android asks whether your browser may install apps: allow it. Then open the file, `nova-phone.apk`, and install it.
4. Open Nova. It says "Hello. Where's Nova?" and has `nova` in the box. Press Connect. If your brain has another name on your tailnet, type that name first.
5. Nova's settings open inside the app. Press "Add this phone". Wait for "This phone is added. Go back and tap the orb to talk."
6. Go back. The screen shows the orb, with "Tap to talk" under it.
7. Tap the orb. The first time, Android asks you three questions, which are listed below. Allow all three. A page about full screen notifications opens next. Switch it on for Nova and go back.
8. Tap the orb again and ask "What time is it?"

## What Android asks

| Android asks about | Why Nova wants it | If you say no |
|---|---|---|
| Installing apps from your browser | Nova is not in Google's Play Store. The file comes from Nova's own page on GitHub. | The app can't be installed. |
| The microphone | To hear you, once you have tapped. | "Nova isn't allowed to use the microphone." Tap the orb, and Android's page for the app opens. Allow it there. |
| Nearby devices | To tell Bluetooth headphones from a speaker or a car. | Your voice can't cut in on a reply with Bluetooth headphones on. A tap still does. |
| Notifications | To show Stop while you talk, and Stop and Snooze while something rings. | A timer still rings, but with no Stop on the lock screen. Open Nova and tap to stop it. |
| Full screen notifications | To light the screen up with Snooze and Stop when something rings and the phone is locked. | A timer still rings, with a notification alone. |

Android asks about Nearby devices and notifications only once, with the microphone. To allow them later, open the phone's Settings, Apps, Nova. Notifications is there, and Nearby devices is under Permissions.

## How to tell it worked

- The screen says "Tap to talk".
- You tap, ask "what time is it?", and Nova answers.
- On the settings page, the phone is under Satellites, as "Your phone".

Next: [What it can do](../what-it-can-do.md).

## Using it

**Talking**

- Tap the orb and speak. It says "Listening".
- Stop speaking, and Nova answers. A second tap also ends what you're saying.
- Tap while Nova is speaking to stop the reply. Nova listens again straight away.
- Music or a podcast on the phone pauses while you talk. It comes back after the answer, or at the end of a conversation.
- With headphones on, you can also cut in with your voice. On the phone's own speaker, only a tap does.
- Nova always uses the phone's own microphone, even with a headset on. So keep the phone where it can hear you.

**When Nova listens without a tap**

- When Nova asks you something, just answer.
- After the news or the daily article, Nova listens for a few seconds. You can say "tell me more".
- "Let's talk" starts a conversation. You talk in turns, with no taps. It carries on with the phone locked. It ends when you say "that's all".

**The notification.** "Talking to Nova" shows from your tap until half a minute after you finish. Press Stop on it to end everything at once. Swiping the app away ends it too. A timer or an alarm which is ringing carries on.

**The settings.** The small gear in the corner opens Nova's settings inside the app. Passkeys, your Wrapped, and signing in to Google or Spotify open in the phone's browser instead.

**The app closed.** Half a minute after you leave the app, it lets go of the brain. Then nothing runs and nothing listens. An answer which comes later goes to the phone's ntfy notifications, if you have [set them up](../notifications-and-approvals.md).

## Timers and alarms

**Where they ring**

- **At home**, on the home's Wi-Fi, Nova sets it and asks "Should it go off on the Pi or your phone?" Just answer. The time runs from when you first asked. If you say nothing, it goes off on the phone.
- **Away from home**, or with the phone's Wi-Fi off, it goes off on the phone, and Nova doesn't ask.
- **To choose without being asked**, say where: "set a timer for ten minutes on the Pi". That works anywhere, and at your other satellites too: "set an alarm for seven on my phone". If the one you name isn't connected to Nova at that moment, as a phone with the app closed isn't, Nova sets it all the same and says where it will go off.
- Nova asks about each satellite which is always on and connected, by what you call it on the settings page. With none, it goes off on the phone.
- To change your mind within five minutes, say "actually, put that on the Pi". It moves what you set in that one request. If Nova asked about some of it, it moves only that.
- The reminder to leave for a journey isn't asked about, and can't be moved. At home it rings on a satellite that is always on, and away on the phone.

**When it rings on the phone**

- It rings with the app closed, with the phone locked and with no signal.
- The screen lights up with "Timer" or "Alarm", Snooze and Stop, even when the phone is locked. Nothing else of Nova shows until you unlock.
- Snooze stops it, and it rings again on the phone ten minutes later. It works with no signal too. To change the ten minutes, say "change the snooze to 15 minutes", or use Timers and alarms on the settings page. The phone hears of the change the next time it connects to Nova.
- If you are using the phone, a notification with Stop and Snooze comes up over the screen instead. Or open Nova and tap: the orb says "Tap to stop".
- That is decided as it starts to ring. If you lock the phone during a ring, the screen doesn't light up for it: open Nova and tap.
- If the screen never lights up, open the phone's Settings and search for "full screen". Nova has to be allowed there. Android switches it off each time you install an app from a file, a new version too.
- It uses Android's alarm volume. It sounds from the phone's own speaker, even with headphones on.
- While one is waiting on the phone, Android shows its alarm clock mark, as it does for its own.
- With no signal it can be a few seconds late. The phone first tries to ask the brain whether you cancelled it.
- After the phone restarts it rings too, even before you unlock it. Stop and Snooze work on the lock screen then as well. Until you unlock it the phone can't ask the brain, so one you cancelled elsewhere may still ring.

**Know these before you rely on it to wake you**

- **A phone that is off can't ring.** If it was off, or still starting, for more than ten minutes after a timer or an alarm was due, that one doesn't ring and nothing says so.
- **Open Nova at least once a week.** The phone keeps a copy of what is due in the next seven days, and the copy is renewed while the app is open.
- **Let Nova run in the background.** That is in the phone's battery settings. Some makers' phones close apps hard, or keep them from starting with the phone. Then nothing rings.
- **A network elsewhere that uses the same range as yours counts as home.** An alarm you set there rings at home, and not on the phone.
- **During a phone call, the phone buzzes twice, then twice again, and makes no sound.** A notification says that a timer went off. Its sound starts when the call ends. Nothing buzzes if vibration is off in the phone's settings.

## If something stops you

- **"Is Tailscale on?"** Open Tailscale and switch it on. If it is on already, a second box asks for the settings page's address. Type it as your browser shows it.
- **"Nova's address ends in .ts.net".** The address you typed is not the Tailscale one. Set-up printed the right one on the brain when it finished.
- **"Can't reach Nova".** Check that the phone has a signal and that Tailscale is on. If other satellites can't reach the brain either, see [Troubleshooting](../troubleshooting.md#a-satellite-or-a-computer-cant-reach-nova).
- **The page says your login "isn't let in".** Tailscale on the phone is signed in with another login. [The brain](brain.md#if-something-stops-you) says how to add it.
- **"Nova doesn't know this phone. Add it again in settings."** Press the gear, then the button at the top of the page.
- **"This Nova has no address for its app."** The `repository` setting on the brain is not a web address: see [Settings reference](../configuration.md).
- **Android won't install it.** On a Samsung phone, switch Auto Blocker off, as in step 2, and open the file again. If that isn't it, the phone has an Android older than 15, or another kind of processor.

## A second phone

Install the app on it and press "Add this phone", as above. Two things are different.

- **Open Nova on the first phone, and leave it open.** Then add the second.
- The second phone gets the name `phone-2`. The first is `phone`.

Why the first has to be open: the page only knows that a phone is in use while it is connected. With the first one closed, it takes the second for it. The button then says "Use phone again", which means the phone named `phone`. Don't press that on the second phone: the first would stop working.

**When "Use phone again" is right.** You cleared the app's data, or installed the app again, on the same phone. The page asks "The phone added before as phone stops working. Go on?" Say yes: the phone is given a new password and carries on.

## If you lose the phone

1. Remove it in Tailscale's admin console. This is the one that matters: while it is on your tailnet, it can open the settings page.
2. On the settings page, under Satellites, press Remove beside it.

## Updating

Update Nova does not install a new app: Android asks you about every app itself. When there is a new one, the app shows "New version" at the bottom of its screen.

1. On a Samsung phone, switch Auto Blocker off, as you did the first time.
2. Press "New version". The phone's browser downloads the file.
3. Open the file and install it. It goes over the old one and keeps everything.
4. Open Nova. A page about full screen notifications opens. Switch it on for Nova again and go back: Android switches it off with each install.

The phone's row on the settings page, under Updates, says the same: "New app to install on the phone".

## Removing it

1. Uninstall Nova on the phone, as you would any other app.
2. On the settings page, under Satellites, press Remove beside the phone. Until you do, the brain goes on letting its password in.

## What it can't do yet

- **Hear "Hey Nova".** You tap instead.
- **Play music on the phone.** Asked to, Nova says "I can't play music on the phone yet."
- **Open apps or save notes on the phone.** Those are for [a computer](../what-it-can-do.md#at-a-computer).

## Good to know

- **The first satellite you add is the default one.** Nova says its alerts there. If that is your phone, it hears them only while the app is open. To change it, press Make default beside another one, under Satellites.
- **A phone knows whether it is at home** by the network it is on. Home is the brain's own network, unless you set "Home network, for telling when a computer is away", under Satellites. The phone works this out itself, without its position.
- **Whoever talks first hears the daily article.** Nova doesn't tell people apart. If somebody else talks to Nova first that day, it is said to them.
- **Whoever has your phone unlocked can talk to Nova**, as at any satellite. Big actions can ask for your fingerprint first: see [Notifications and approvals](../notifications-and-approvals.md#approvals).
- **What the phone sends and keeps** is on [the privacy page](../privacy.md#on-an-android-phone). Why it works this way is in [decision 0054](../decisions/0054-nova-on-the-phone.md).
