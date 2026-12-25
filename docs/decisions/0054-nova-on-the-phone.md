# 0054: Nova on an Android phone

23 December 2026 · Status: In use · Agreed with the user in chat

**Context.** Nova could be talked to at a Pi, a PC and a Mac, and none of them leaves the house in a pocket. For something quick a phone is already faster by hand, so he wants Nova there for when his hands are busy: out walking, or on the road. The two things that matter most to him there are talking a project through and, later, his other work by voice. This record is the first piece: an app which is tapped and talked to, and which rings what was set at it. A small test app came first and was thrown away. It showed that a phone's own microphone hears a wake word over music and road noise most of the time and misses some when the music is loud, so the wake word waits for a piece of its own.

**Decision.**

1. **The phone is one more satellite**, of a new kind, `phone`. The app is Kotlin, in `android/`, and speaks the protocol the Pi, the PC and the Mac speak. The brain goes on doing all the understanding, thinking and speech, so what Nova answers at a Pi she answers here, apart from what 9 says. One file of example messages, `tests/fixtures/protocol_examples.json`, is read by the brain's tests and the app's, so the two can't drift apart. Android 15 or later.
2. **You tap to talk.** The screen is Nova's orb and a few words. A tap opens the microphone, a second ends what is being said, a tap over a reply stops it and listens, and a tap while something rings stops that. It is always the phone's own microphone: a headset's would turn Bluetooth down to call quality and spoil what is playing. With headphones on, a voice can cut in on a reply; on the phone's own speaker only a tap can, as at a computer playing out loud. An open conversation carries on with the phone locked.
3. **With the app closed, nothing runs.** The link to the brain is there while the app is open, for 30 seconds after, and through a talk or a ring. An answer which comes later goes to the phone's notifications, as for any satellite which has gone.
4. **Other sound pauses until the answer is over**, and a phone call comes before everything: Nova is silent in one and doesn't listen.
5. **Timers ring where they will be heard.** Set at home they go to an always-on satellite, as a computer's do. Away from home, or with no other satellite, they ring on the phone, from a copy it keeps, by Android's own exact alarms: with the app closed, the phone locked and no signal. They ring after the phone has restarted too, before anyone has unlocked it, as a phone can restart by itself in the night. The phone first tries to ask the brain whether the timer still stands, for 4 seconds. The app works out for itself whether it is at home, from the network it is on.
6. **Adding a phone types nothing long.** The app asks for the brain's name, with `nova` in the box, and finds its full name through Tailscale. The settings page then opens inside the app, and "Add this phone" there makes the password and hands it straight to the app. The page can speak to the app only from the brain's own address. The password is sealed with a key which never leaves the phone, and Android's backup takes nothing of the app's.
7. **The settings are Nova's own page**, inside the app. A passkey and a sign-in to Google or Spotify open in the phone's browser, as a page inside an app has no passkeys. So does a Wrapped, whose picture couldn't be saved there.
8. **The app is a file from the repository's releases**, built and signed by GitHub, with releases of its own tagged `phone-` and a number. Android knows it by the id `io.github.namondsenn.nova`, the same as the Mac's, which can't change after the first release: Android would take it for another app. Android asks a phone's owner about every app, so Update Nova can't install it: Nova says that there is a new one, and the page and the app both link to it. This changes [0040](0040-update-once-everything-updates.md), where one press updates every machine. A release is signed only from `main`, and only once the user has approved that run.
9. **What a phone can't do yet, Nova says.** Asked for music there: "I can't play music on the phone yet." Opening apps and saving notes stay a computer's.

**Turned down.**

- *Nova's web page with a microphone button.* Quick to make, but a page can't ring with the browser closed, listen for a wake word with the screen off, or show over another app.
- *Home Assistant's own app and its Assist button.* Nothing to build, but it goes through Home Assistant's voice and not Nova's, with no conversations.
- *Other sound turned down under the answer, not paused.* The test app showed that Android turns it down so far that it can't be heard anyway.

**The designer's calls, not the user's.** No link with the app closed. The orb's whole square is the button, which is as wide as the phone. "Tap to stop" while something rings, and that a stray tap then stops it. A first tap which waits up to 3 seconds for the link before Nova says she can't be reached. Rings at the alarm volume and from the phone's own speaker with headphones on, as Android's own are. A timer due in a call kept silent, with a notification, until the call ends. Nova's full name looked up only while a VPN is on, so that a stranger's Wi-Fi can't send the app to a page of its own. "Use phone again" offered only to a phone the brain has refused, or one which knows no name. The word "phone" never taken as the place to open, close or search something, so "Google" something "on my phone" stays the search it was. Set-up opening on "Android phone" in an Android browser. The app never saying that it restarted by itself, as Android ends apps all the time. The build signed at every push with a key that is thrown away, by the same lines which use the real one.

**Not done.** A wake word on the phone, and with it talking hands-free; Nova showing over other apps; music on the phone; a conversation which outlasts a lost signal; an iPhone app.

**Known and left.**

- When this was written the app had passed its tests on GitHub and had not yet been on a real phone. The checks by hand are in the [release checklist](../release-checklist.md#at-an-android-phone).
- To ring before the first unlock after a restart, the phone's copy is kept outside what the lock protects: when each is due, whether it is a timer or an alarm, its sound, how loud they ring, and which have rung or been stopped. The address, the name and the password stay behind the lock. So until that unlock the phone can't ask the brain, and one cancelled elsewhere rings if the phone hadn't heard of it.
- The copy covers seven days, and is renewed only while the app is linked to the brain.
- A network elsewhere on the very range of the home's counts as home, so a timer or an alarm set there rings at home and not at the phone.
- An ordinary call ringing silently isn't noticed until it is answered: seeing it needs one more permission.
- A change of network in the middle of a talk leaves the link as it is, for Tailscale to carry over. If it doesn't, that is up to 15 seconds of silence.
- If the brain opens the microphone with no tap before it, locking the phone loses that answer. After a tap it doesn't.
- Music on the phone plays on under a ring the brain plays there. It stops for the phone's own.
- At home, "pause" said at the phone gets the sentence about music too, though a Pi beside it is playing.
- If the brain's Tailscale name changes, the app's data is cleared and the phone added again.
- From 2027 Google plans to have Android make it longer to install an app which isn't from a [registered developer](https://developer.android.com/blog/posts/android-developer-verification-rolling-out-to-all-developers-on-play-console-and-android-developer-console), known by the app's id and the key it is signed with. Such an app then goes on only from a computer, by ADB, or by what Google calls the advanced flow. An account is free for hobbyists, for a limited number of devices, and once this reaches the UK the user needs one or takes the longer way.
- Nova doesn't tell people apart, so the daily article ([0053](0053-the-daily-article.md)) is said to whoever talks to her first, at a phone too.

**Hardware.** None shapes this piece: the phone records and plays, and the brain does the rest. Two people talking at once share the brain's speech-to-text, which has no graphics card, so both would wait longer.
