# An Android phone

This page takes an Android phone from nothing to "Tap to talk". Nova's app makes the phone one more place to talk to Nova, at home and away. You tap, speak, and Nova answers. In the car it can also listen for "Hey Nova", with nothing to touch, and on a walk you press your headphones: see [Hands-free](#hands-free).

## Before you start

- A phone with Android 15 or later. Android's Settings says which it has, under About phone. The app also needs a 64-bit Arm processor, which nearly every phone has. There is no app for an iPhone.
- Room for the app, which is about 45 MB to download.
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
| The microphone | To hear you, once you have tapped or pressed, and in the car for as long as hands-free is on. | "Nova isn't allowed to use the microphone." Tap the orb, and Android's page for the app opens. Allow it there. |
| Nearby devices | To tell Bluetooth headphones from a speaker or a car, and to know when your car is there. | Your voice can't cut in on a reply with Bluetooth headphones on. A tap still does. Hands-free doesn't start. |
| Location | To work out a journey from where you are, and to tell your helper which town you are in for [something only a website can say](../helper.md#jobs-for-websites). Asked only as the first [journey](#journeys), or the first such job, needs it. | Journeys start from where Home Assistant has you, and your helper isn't told a town. |
| Appearing on top | To show you [a glow](#over-your-other-apps) while you talk to Nova with another app in front, and to open Waze or Maps for you there. Nova asks once, the first time you start hands-free away from your car. Android's page also opens once if she couldn't open a map, the next time you open Nova. | There is no glow. The map waits in a notification to be tapped. |
| Notification access | To see what plays on the phone, so that Nova can move your music to and from it. Android gives that away only together with your notifications, and Nova reads none of them. Nova asks the first time music on the phone is spoken of, and never in hands-free. | Nova can't see what plays there, start a playlist or move your music. "Pause" and "skip" still work, for whichever app has the buttons. |
| Making and managing phone calls | To [call a number](#calling) you have said yes to. Asked only at the first one, with Nova in front. Nova sees neither your calls nor your contacts. | The number waits in your phone app or in a notification, for you to press. |
| Notifications | To show Stop while you talk, Stop and Snooze while something rings, and End hands-free while that is on. | A timer still rings, but with no Stop on the lock screen. Open Nova and tap to stop it. |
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
- Nova uses the phone's own microphone, even with a headset on. So keep the phone where it can hear you. Only [on a walk](#on-a-walk) in hands-free does it use your headphones'.

**When Nova listens without a tap**

- When Nova asks you something, just answer.
- After the news or the daily article, Nova listens for a few seconds. You can say "tell me more".
- "Let's talk" starts a conversation. You talk in turns, with no taps. It carries on with the phone locked. It ends when you say "that's all".

**The notification.** "Talking to Nova" shows from your tap until half a minute after you finish. Press Stop on it to end everything at once. Swiping the app away ends it too. A timer or an alarm which is ringing carries on.

**The settings.** The small gear in the corner opens Nova's settings inside the app. Passkeys, your Wrapped, and signing in to Google or Spotify open in the phone's browser instead.

**The app closed.** Half a minute after you leave the app, it lets go of the brain. Then nothing runs and nothing listens, unless hands-free is on. An answer which comes later goes to the phone's ntfy notifications, if you have [set them up](../notifications-and-approvals.md).

### Over your other apps

With a map or any other app in front, the edge of the whole screen glows while you talk to Nova, and her orb is at the bottom. It is purple while she listens, fainter and blue while she thinks, and at its strongest while she speaks. A few moments after the talk it is gone.

- **Everything under it still takes your touch**, but for the orb itself. Tap the orb while Nova speaks to stop her, and she listens. At any other time a tap opens Nova. For a second after her last word it does nothing, in case you meant to stop her.
- It comes for whatever she says by herself too, such as an alert or the daily article.
- It isn't there on Nova's own screen, on the lock screen, in a phone call or without a link to the brain.
- With Android's animations switched off it stands still.
- It needs "Appear on top". If you said no, open Android's Settings, Apps, Special access, Appear on top, and switch Nova on. If the switch is grey, see [If something stops you](#if-something-stops-you). All else works without it.

## Timers and alarms

**Where they ring**

- **At home**, on the home's Wi-Fi, Nova sets it and asks "Should it go off on the Pi or your phone?" Just answer. The time runs from when you first asked. If you say nothing, it goes off on the phone.
- **Away from home**, or with the phone's Wi-Fi off, it goes off on the phone, and Nova doesn't ask.
- **To choose without being asked**, say where: "set a timer for ten minutes on the Pi". That works anywhere, and at your other satellites too: "set an alarm for seven on my phone". If the one you name isn't connected to Nova at that moment, as a phone with the app closed isn't, Nova sets it all the same and says where it will go off.
- Nova asks about each satellite which is always on and connected, by what you call it on the settings page. With none, it goes off on the phone.
- To change your mind within five minutes, say "actually, put that on the Pi". It moves what you set in that one request. If Nova asked about some of it, it moves only that.
- In [hands-free](#hands-free) the phone counts as away from home from the start, though it may still be on your Wi-Fi: what you set goes off on the phone, with no question.
- The reminder to leave for a journey isn't asked about, and can't be moved. At home it rings on a satellite that is always on, and away on the phone.

**When it rings on the phone**

- It rings with the app closed, with the phone locked and with no signal.
- The screen lights up with "Timer" or "Alarm", Snooze and Stop, even when the phone is locked. Nothing else of Nova shows until you unlock.
- Snooze stops it, and it rings again on the phone ten minutes later. It works with no signal too. To change the ten minutes, say "change the snooze to 15 minutes", or use Timers and alarms on the settings page. The phone hears of the change the next time it connects to Nova.
- If you are using the phone, a notification with Stop and Snooze comes up over the screen instead. Or open Nova and tap: the orb says "Tap to stop".
- That is decided as it starts to ring. If you lock the phone during a ring, the screen doesn't light up for it: open Nova and tap.
- If the screen never lights up, open the phone's Settings and search for "full screen". Nova has to be allowed there. Android switches it off each time you install an app from a file, a new version too.
- It uses Android's alarm volume. It sounds from the phone's own speaker, even with headphones on. In [hands-free](#hands-free) in the car it comes from the car alone, at the volume of your music there, and your music waits for it. If nobody stops it for half a minute, or the phone's media volume is below a quarter, it comes from the phone's own speaker as well.
- Only a timer, an alarm or a reminder is that loud. Whatever else Nova says by itself, such as an alert or your daily article, has the volume of your music, and is heard where that is.
- It rings through Do Not Disturb, as the phone's own alarms do, unless you have told Do Not Disturb to silence alarms too.
- **On a newer Samsung the volume buttons may leave alarms alone.** The alarm volume can be kept in the Clock app instead: open Clock, its Settings, Volume. Try a one-minute timer once you have set it.
- While one is waiting on the phone, Android shows its alarm clock mark, as it does for its own.
- With no signal it can be a few seconds late. The phone first tries to ask the brain whether you cancelled it.
- After the phone restarts it rings too, even before you unlock it. Stop and Snooze work on the lock screen then as well. Until you unlock it the phone can't ask the brain, so one you cancelled elsewhere may still ring.

**Know these before you rely on it to wake you**

- **A phone that is off can't ring.** If it was off, or still starting, for more than ten minutes after a timer or an alarm was due, that one doesn't ring and nothing says so.
- **Open Nova at least once a week.** The phone keeps a copy of what is due in the next seven days, and the copy is renewed while the app is open.
- **Let Nova run in the background.** That is in the phone's battery settings. Some makers' phones close apps hard, or keep them from starting with the phone. Then nothing rings.
- **A network elsewhere that uses the same range as yours counts as home.** An alarm you set there rings at home, and not on the phone.
- **During a phone call, the phone buzzes twice, then twice again, and makes no sound.** A notification says that a timer went off. Its sound starts when the call ends. Nothing buzzes if vibration is off in the phone's settings.

## Journeys

This needs [journeys](../calendar-and-journeys.md#journeys-and-leaving-time) set up in Home Assistant.

- **"How long will it take me to get to the station?"** is worked out from where the phone is. The first time you ask for a journey, or for [something only a website can say](../helper.md#jobs-for-websites), Android asks whether Nova may use your location: "While using the app" is enough, exact or not. Without it Nova goes by where Home Assistant has you.
- **"Shall I open it in Waze?"** comes after the time, and "Shall I open it in Maps?" for a walk, a cycle, a bus or a train. Say "yes" or "open it". In the car it has to be a clear yes, or words which say what to do: "yes", "open it", "open it in Waze" or "open Maps". "Yeah" or "sure" alone opens nothing, as a passenger or the radio may have said it: Nova says "Say yes and I'll open it.", in a conversation once for each question. Without Waze on the phone it is Google Maps. A place whose way you have had opened, or said no to, isn't offered again on the same drive or walk. Ask to be taken there and it opens.
- **"Take me to work"**, "navigate to the station" and "open Maps to my gran's" open it without asking. Nova says how long it takes first. Say "Hey Nova, stop" over that, or straight after it, and nothing is opened. A press on your headphones, or a tap on the orb, does the same. So it is while the phone still looks the place up. In a conversation with headphones on your voice alone stops it over the time, and just after it only "Hey Nova" or a press does. If the place could be more than one, or Nova couldn't work out how far it is, the map app shows what it finds, for you to pick.
- **"Take me to the closest petrol station"** needs [a Google Places key](../calendar-and-journeys.md#a-google-places-key). With one, any place you name is opened at its point on the map.
- **If it is the wrong place**, say which: "No, the one in York."
- **On a walk with headphones on, a journey is on foot** unless you say how you're going: "take me to the station by bus", "how long is the drive to work?" With no headphones it is by car, as you may only be on your way to it.
- **"When do I leave for work?" asked at home** is worked out from your home, wherever the phone has you, and the reminder is moved with the traffic as one set on any other satellite is. Away from home it is from where the phone is, and stays as it was set.
- **"Where am I?"** says the street and the town, or the town alone if the phone isn't sure enough of the street. With no town either it is "I only know roughly where you are."

With another app in front, Android lets Nova open Waze only if she may appear on top. Until then "Open Waze: to Work" is among your notifications for ten minutes, to be tapped, and so it is with the phone locked. The next time you open Nova after that, away from your car, Android's page for it opens, once: pick Nova and switch it on.

In [hands-free](#hands-free) all of this works by voice, and Android asks you nothing on the way. To have your journeys start from where you are with the map in front, allow location before you set off: ask Nova for a journey once with hands-free off. [Privacy](../privacy.md#on-an-android-phone) says what is done with where you are.

## Calling

This needs version 8 or later of Nova's app.

- **When Nova says a phone number here, she asks "Shall I call them?"** Say "yes" or "call them", and she says who she is calling and calls. "No", or anything else, calls nothing. She always asks first, and there is no setting for that. In the car, or in a conversation, it has to be a clear yes, or words which name the call, such as "yeah, give them a ring": to "yeah" alone she says "Say yes and I'll call them." If anything else is said or rings after the question, say "call them".
- **"Call the Grand Hotel"**, "ring the nearest garage": Nova looks the number up, says which place it is and in which town, and asks. This needs [a Google Places key](../calendar-and-journeys.md#a-google-places-key). If it is the wrong place, say which you meant.
- **"Call them"**, within two minutes of a number she said, asks about that one. If she said two, she asks which.
- **Say "Hey Nova, stop"** over "Calling ...", or tap the orb, and nothing is called.
- **Some numbers Nova never calls**: 999, 112, 111, 101 and other short ones, premium and other dear ones (09, 087, 084, 070, 118), and numbers abroad. So are those of Jersey, Guernsey and the Isle of Man. She says the number, and you dial it yourself. **In an emergency dial 999 yourself**, on the phone's own keypad.
- **People by name** she can't call, as Nova has no contacts.

The first time, Android asks whether Nova may make phone calls. Allow it within 20 seconds and the call begins. Otherwise, and on a drive before you have allowed it, the number is in your phone app or among your notifications, to be pressed. So allow it once with hands-free off before you count on it in the car. While you are on the phone Nova hears nothing, and she goes on after it.

Only the phone calls. At a Pi or a computer Nova just says the number. Why it works this way is in decision [0060](../decisions/0060-calling-from-the-phone.md).

## Hands-free

You press "Hands-free mode" as you set off in the car. From then until you end it you say "Hey Nova" and touch nothing, with your map in front or the screen off. It is for a walk too, with one difference: [you press your headphones to talk](#on-a-walk).

### What it needs first

- **Your car paired with the phone over Bluetooth.** That is how the app knows that you are in it, and when you have got out.
- **A model for "Hey Nova" on the brain.** Nova comes with none: [The wake word](../wake-word.md#making-hey-nova-or-any-phrase) says how to get one. The phone listens for "Hey Nova" whatever your other satellites listen for. [Putting the model on the brain](#putting-the-model-on-the-brain) is below.
- **A way to approve**, such as [a passkey on the phone](../notifications-and-approvals.md#setting-up-the-phone). It is asked for once, to let your fingerprint in.
- **A screen lock on the phone.**

The last two are only for [full access](#full-access), which lets you say yes aloud to something big, such as removing an event from your calendar. The rest works without them.

Without the model, everything here works but the listening. The screen says "Can't listen yet", and you tap the orb to talk.

### Putting the model on the brain

The file goes into the folder `phone-wake` of Nova's data folder, and has to be called `hey_nova.onnx`. Copy it there under another name and then rename it, so that no phone is ever given half a file.

1. Copy the model to the brain, for example into `/root`.
2. On the brain, as root:

   ```bash
   cd /home/nova/.local/share/nova
   install -d -o nova -g nova -m 700 phone-wake
   install -o nova -g nova -m 600 /root/hey_nova.onnx phone-wake/hey_nova.new
   mv phone-wake/hey_nova.new phone-wake/hey_nova.onnx
   ```
3. Close Nova on the phone for a minute, then open it and leave it open for another. The phone fetches the model from the brain, with the two shared ones that every wake word needs. It keeps them, so hands-free can start with no signal.

Nova needs no restart. To change the model, do the same again: the phone fetches the new one the next time it hears from the brain.

### The first time

Do this in the car, parked, with its Bluetooth on and the phone connected to it. You need a signal.

1. Open Nova and press "Hands-free mode". If Android asks for the microphone, nearby devices or notifications, allow them.
2. Nova's settings open. Go to Satellites. On the phone's row, at "Your car", pick your car.
3. Go back, and press "Hands-free mode" again.
4. The hands-free screen opens. It says "Say Hey Nova". Ask "Hey Nova, what time is it?"
5. Under the words it says "Approve this phone's fingerprint in the notification". Open the notification "Approve?" and approve it, as you would any big action. Nova says "Your fingerprint on that phone turns on full access in hands-free now."
6. A switch, "Full access", is there instead. Tap it and give your fingerprint, or the phone's PIN.

If you don't approve it in time, tap "Full access" to be asked again. Until you do, something big waits for your OK on the phone, as it does at home.

### A drive

1. Press "Hands-free mode". You can do that before you start the engine. Until the phone's Bluetooth has the car, the screen says "Tap to talk", and nothing is listened for. Under it is "Your car isn't connected yet", until you have given your fingerprint.
2. Give your fingerprint when "Full access" comes up. Leave it, and everything goes on with full access off.
3. Say "Hey Nova" and what you want, in one breath or after the short sound.

- **It listens on the phone's own microphone**, never the car's, so your music keeps its quality. Keep the phone where it can hear you.
- **Music pauses while you talk**, and comes back after the answer. It pauses too for what Nova says by herself, such as an alert or the daily article, on a walk as well.
- **"Hey Nova" stops an answer** and listens. Your voice alone doesn't.
- **"Hey Nova, let's talk"** starts a conversation, with no "Hey Nova" between turns. What you say within 20 seconds of Nova's own words is answered, unless it is plainly for somebody else in the car.
- **Your music ends a conversation.** Play some on the phone, and after three seconds you hear the falling sound and Nova stops listening for turns. Music that begins within the first ten seconds of a conversation doesn't end it: pause it and play it again, or say "that's all". "Hey Nova" goes on working over it. The car's own radio doesn't end one, as the phone can't tell that it plays: say "that's all".
- **The map comes first.** While it gives a direction Nova waits, and doesn't take its words for yours.
- **During a phone call** Nova is silent and doesn't listen. It listens again by itself afterwards.
- **"Hey Nova, stop"** or "snooze" does that to a timer or an alarm, with the phone locked too. With no signal, "Hey Nova" alone stops it.
- **The app can be away.** Go back to your map, turn the screen off, or swipe the app away: hands-free goes on. Over your map [a glow round the screen](#over-your-other-apps) shows when Nova hears you. With its screen in front, the phone's screen stays lit.
- **The phone stays awake for all of it**, which uses more of its battery. Charge it on a long drive.

### What the notification says

It is there from start to end, on the lock screen too, with "End hands-free" on it.

| It says | What it means |
|---|---|
| "Listening for Hey Nova" | All is well. |
| "Waiting for the car" | The car has gone. The microphone is closed. |
| "Walking: press to talk" | No car is connected. Press your headphones, or tap the orb. |
| "Walking: tap to talk" | The same, with no headphones connected. |
| "Can't listen yet", "Not hearing anything", "Muted" or "You're on a call" | It isn't listening: see [Troubleshooting](../troubleshooting.md#hands-free). |

### Full access

As you drive you can't put a finger on the phone for each big action. So your fingerprint at the start turns on full access, until you end hands-free. Asked for something big, Nova then says what it is about to do and asks "Shall I?" Only a plain yes, as the very next thing said, does it, and in the car "yeah" isn't one. [Notifications and approvals](../notifications-and-approvals.md#full-access-in-hands-free) has the rules.

The switch "Full access" on the hands-free screen shows whether it is on. Tap it to turn it on, when you have stopped: it asks for your fingerprint. Tap it again to turn it off, which asks nothing. Everything that isn't big works either way.

While full access is on, the switch is always there to turn it off, unless Nova can't be reached. While it is off, something else may stand in its place which has to come first, such as "Your car isn't connected yet".

To have your fingerprint count for nothing again, press "Forget its fingerprint" on the phone's row, under Satellites.

### When you stop

When the phone loses the car's Bluetooth, the microphone closes at once and nobody can say yes to anything big. Nothing is said. If the car is back within 15 minutes, as after filling up, it all carries on by itself, with full access as it was. After that hands-free is over, and a quiet notification says "Hands-free is off".

The 15 minutes is "Minutes a stop may last before hands-free ends", on the settings page, under Hands-free.

### When there is no signal

- **At the start.** Hands-free starts and listens all the same. The screen says "Can't reach Nova". When there is a signal Nova says "Full access is off. Turn it on when you've stopped."
- **On the way.** "Hey Nova" gets "Sorry, I can't reach Nova right now.", once until the signal has been back. A conversation ends when the signal goes. Hands-free doesn't.
- **For more than half an hour**, or if the brain restarts, full access goes off. Nova says "Full access needs your fingerprint again. Turn it on when you've stopped."
- Timers and alarms set on the phone still ring.

### What ends it

- "Hey Nova, end hands-free." Nova says "Hands-free is off."
- "End hands-free", on the screen or on the notification. Nova says the same.
- Swiping the notification away.
- A stop that lasts too long, as above.

### On a walk

"Hands-free mode" with no car connected counts as a walk. The phone keeps its link to the brain, with the screen off too, but **it doesn't listen for "Hey Nova"**. Connect the car, and it listens by itself.

You have to have picked your car once, even for a walk.

**With headphones or earbuds connected**, the screen says "Press your headphones to talk". The phone can stay locked in your pocket.

1. Press the headphones, the way that calls the phone's assistant: often a long press. [Which app the press is for](#which-app-the-press-is-for) has to be set once.
2. Wait for the short sound, about a second later, and speak. Nova hears you by the headphones' own microphone.
3. Stop speaking, and Nova answers in the headphones.

- Your music pauses at the press. While you speak, Bluetooth turns all sound to the quality of a phone call. It is back to normal for the answer, and for your music after it.
- **In a conversation** ("let's talk") the headphones stay at that quality until it is over, and Nova's voice too. She has the volume of a phone call then, which the volume keys change while it lasts.
- **While the headphones listen, they and Android take it for a phone call.** So the button you press then is the one which hangs up a call. On some headphones that is another press than the one which starts Nova.
  - While you speak, it means that you have finished, and Nova answers.
  - While Nova speaks in a conversation, she stops and listens again. Wait for the short sound.
  - While a conversation waits and you have said nothing, it ends the conversation. You hear the falling sound.
- **Press once and wait for the short sound.** Android passes on a press at most every five seconds, and one before the sound can cost you the headphones' microphone for that request.
- Outside a conversation, a press stops a timer or an alarm.
- If the headphones' microphone hasn't come after five seconds, the phone uses its own. You hear the same short sound. In a conversation it doesn't, as the phone may be in your pocket: the conversation ends.
- Put them in half way through a conversation, and they hear you from your next turn on.
- A bad moment of Bluetooth in which the headphones drop out while they listen looks the same as a press.
- During a phone call a press does nothing to do with Nova.
- A tap on the orb does the same as a press.

**With none connected**, the screen says "Tap to talk". You tap the orb, and Nova hears you by the phone's own microphone. So she does with headphones that have none.

A walk ends when your headphones disconnect, or after an hour. Five minutes before, Nova asks "Shall I keep going?" A yes gives you another hour. The hour is "Minutes a walk lasts before Nova asks", under Hands-free. The rest of "What ends it" ends a walk too, but for the stop.

### Which app the press is for

The press is Android's own way to call an assistant, and one app has it. Do this once, with the phone unlocked and your headphones connected.

1. **Have the press reach the phone.** In the app of your headphones, set the button or the touch to the phone's own assistant. In Sony's app that is "Voice Assist Function of Mobile Device", under the voice assistant. Set to one by name, such as Google's, or to none, the press never reaches Nova.
2. Press "Hands-free mode", and then the headphones. Android asks which app to use. Pick Nova, and "Always".
3. Lock the phone and press again. You hear the short sound.

From then on **Google's or Samsung's assistant no longer answers that press**, with hands-free off too. With hands-free off, a press opens Nova if the phone is unlocked and does nothing if it is locked. "Hey Google", the side button and the rest of the phone stay as they are. In the car a press, or the car's own button for talking, does the same as "Hey Nova".

**To undo it**, open Android's Settings, Apps, Nova, "Set as default" (on some phones "Open by default"), and press "Clear defaults". Android asks again at the next press.

If Android doesn't ask, another app has it already: clear the defaults of that one in the same place, such as Google's or Bixby's.

### Which app has the microphone

Android usually lets one app hear at a time, and gives another only silence. To see which one has the microphone:

- **Now:** swipe down from the top of the screen and tap the green microphone mark in the corner. Android names the app.
- **Earlier:** open Android's Settings, then Security and privacy, and look for the privacy dashboard, or "Permissions used in last 24 hours". Under Microphone it lists which apps used it, and when.

## If something stops you

- **"Is Tailscale on?"** Open Tailscale and switch it on. If it is on already, a second box asks for the settings page's address. Type it as your browser shows it.
- **"Nova's address ends in .ts.net".** The address you typed is not the Tailscale one. Set-up printed the right one on the brain when it finished.
- **"Can't reach Nova".** Check that the phone has a signal and that Tailscale is on. If other satellites can't reach the brain either, see [Troubleshooting](../troubleshooting.md#a-satellite-or-a-computer-cant-reach-nova).
- **The page says your login "isn't let in".** Tailscale on the phone is signed in with another login. [The brain](brain.md#if-something-stops-you) says how to add it.
- **"Nova doesn't know this phone. Add it again in settings."** Press the gear, then the button at the top of the page.
- **"This Nova has no address for its app."** The `repository` setting on the brain is not a web address: see [Settings reference](../configuration.md).
- **Something on the hands-free screen says that all is not well.** [Troubleshooting](../troubleshooting.md#hands-free) has each line.
- **"Restricted setting", or Nova's switch is grey.** This is about two switches: "Notification access" and "Appear on top". Android locks both for an app installed from a file. Press the switch once, so that Android says so. Then open the phone's Settings, Apps, Nova. Press the three dots at the top, then "Allow restricted settings". Go back and press the switch again.
- **You said "Not now" to Nova's question about the music.** She doesn't ask again. Open the phone's Settings and search for "notification access". Switch Nova on there.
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

Update Nova does not install a new app: Android asks you about every app itself. When there is a new one, the app shows "New version" near the bottom of its first screen, above "Hands-free mode".

1. On a Samsung phone, switch Auto Blocker off, as you did the first time.
2. Press "New version". The phone's browser downloads the file.
3. Open the file and install it. It goes over the old one and keeps everything.
4. Open Nova. A page about full screen notifications opens. Switch it on for Nova again and go back: Android switches it off with each install.

The phone's row on the settings page, under Updates, says the same: "New app to install on the phone".

## Removing it

1. Uninstall Nova on the phone, as you would any other app.
2. On the settings page, under Satellites, press Remove beside the phone. Until you do, the brain goes on letting its password in.

## Your music

Nova plays music on the phone in [Symfonium](https://symfonium.app), from the same Navidrome server as everywhere else. You need Symfonium on the phone, signed in to that server as the user Nova has.

**To set it up**, once:

1. Update Nova's app to version 8 or later: see [Updating](#updating).
2. Open Nova on the phone. Tap the orb and ask "What's this song?"
3. Nova asks "Let Nova see what's playing?" Press "Open settings".
4. Press the switch for Nova. The first time, Android refuses it. That is normal.
5. Open the phone's Settings, Apps, Nova. Press the three dots at the top.
6. Press "Allow restricted settings".
7. Still in Settings, search for "notification access". Switch Nova on there.

Stopped half way? Close Nova and open it again. She asks once more.

**How to tell it worked:** play something in Symfonium, and ask Nova "What's this song?" She says its name.

**What you can say**

- **At the phone**, "play my Gym playlist", "play Dreams by Fleetwood Mac", "skip", "go back", "pause", "carry on" and "what's this?" are about the phone's music. It begins once Nova has finished speaking. From anywhere else, say "play Gym on my phone".
- **"Move this to my PC"** carries the same song on there, from the same second. What comes after is what you were playing: Nova works out which playlist or album it is, or that you shuffle your whole library, and puts what you have just heard last. If she can't tell, she says so and carries on with songs like it.
- **"Move this to my phone"**, at the PC, the Mac or the Pi, or "bring it here" at the phone. The music pauses there at once, and goes on at the phone after a few seconds, from the same place and with the queue that was coming up. If it doesn't work, it stays paused where it was.
- **Nova has to be open on the phone**, or in hands-free. With the app closed she says "Open Nova on your phone and I'll move it.", and does so if you open it within two minutes. The music pauses meanwhile.
- **If Nova can't see your music yet**, she says so when you ask for some. Switch the access on within two minutes, and what you asked for begins by itself, music you were moving there too.

In your Navidrome there is then a playlist called "From Nova". It is Nova's own and private, and she changes it each time music goes to the phone. Leave it be: if you delete it, she makes another. [Music](../music.md#music-on-the-phone) has the rest.

## What it can't do yet

- **Hear "Hey Nova" anywhere but in the car.** At home you tap instead, and on a walk you press your headphones.
- **Change how loud the phone's music is.** The buttons on its side do that. "Louder" with no music playing is Nova's own voice.
- **Play music in any app but Symfonium.** [Your music](#your-music) says what it needs.
- **Open apps or save notes on the phone.** Those are for [a computer](../what-it-can-do.md#at-a-computer). The only things Nova opens are Waze or Google Maps, [for a journey](#journeys), and the phone app, [for a call](#calling).
- **Call people by their name**, or read and send your messages. She [calls numbers and places](#calling).

## Good to know

- **The first satellite you add is the default one.** Nova says its alerts there. If that is your phone, it hears them only while the app is open or hands-free is on. To change it, press Make default beside another one, under Satellites.
- **A phone knows whether it is at home** by the network it is on. Home is the brain's own network, unless you set "Home network, for telling when a computer is away", under Satellites. The phone works this out itself, without its position.
- **Whoever talks first hears the daily article.** Nova doesn't tell people apart. If somebody else talks to Nova first that day, it is said to them.
- **Whoever has your phone unlocked can talk to Nova**, as at any satellite. In the car anyone in it can, with the phone locked too. Big actions can ask for your fingerprint first: see [Notifications and approvals](../notifications-and-approvals.md#approvals).
- **What the phone sends and keeps** is on [the privacy page](../privacy.md#on-an-android-phone). Why it works this way is in decisions [0054](../decisions/0054-nova-on-the-phone.md), for hands-free [0057](../decisions/0057-driving-mode.md) and for the music [0059](../decisions/0059-music-on-the-phone.md).
