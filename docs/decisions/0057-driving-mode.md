# 0057: Hands-free

27 December 2026 · Status: In use · Agreed with the user in chat

**Context.** The phone app ([0054](0054-nova-on-the-phone.md)) is tapped to talk, and he wanted it most for when his hands are busy. In a car nobody can tap, look at a screen or give a fingerprint for each big action ([0037](0037-approval-for-big-actions.md)). A test app, thrown away since, had shown that a phone's own microphone can hear "Hey Nova" in a car, and that Nova's own voice has to be taken out of what it hears.

**The name.** It was called driving mode at first, which is why this file is. The user changed that on 28 December, after his first drive with it: it is for walks too, and he couldn't tell from the name what it did. What his fingerprint gives is called full access since then, as the name before said nothing to him either. The code and what the phone and the brain say to each other keep the older words, so that an older app and a newer brain go together. Saying "end" with the first name still ends it.

**Decision.**

1. **A drive is started by hand, and touched no more.** "Hands-free mode", one fingerprint, and from then on "Hey Nova", with another app in front or the screen off. With no drive on, the app is as 0054 has it: the microphone closed, and nothing running once it is left.
2. **The wake word is heard on the phone.** openWakeWord's two shared models and a "Hey Nova" one run there, and no sound leaves the phone until they hear it. The brain gives the phone the three files and the phone keeps them, so a drive can start with no signal. The "Hey Nova" one is put on the brain by hand, as Nova has none it may pass on.
3. **In the car it is always the phone's own microphone.** The car's would turn Bluetooth down to call quality, and spoil the music for the whole drive.
4. **Nova's own voice is taken out of what is heard**, so that "Hey Nova" can stop an answer that comes from the car's speakers. The phone knows exactly what it plays, finds how late and how loud that comes back, and takes it away. The wake word is judged with and without her voice, and what is sent is without.
5. **One fingerprint does for the drive.** The phone makes a key in Android's keystore, which signs only just after a fingerprint or the phone's PIN. The brain keeps the public half, once that has been approved by the usual way. At the start it sends 32 bytes, good for one minute and one use, and the signature over them turns on full access for this drive, at this phone. A switch on the screen shows whether it is on, and turns it off with no question, as that only makes things safer.
6. **Big actions are read back.** "Remove 'Dentist', Tue 25 Nov 10:00. Shall I?" A plain yes as the very next thing said, within a minute, does it, and anything else is a no. In the car that is "yes", "yes please" or "yes, do it" alone, as a passenger or the radio says "yeah" and "go ahead", and this can't be undone as a map can be closed.
7. **Changes to security are never covered.** Approval settings, limits, passkeys and a phone's key always need an answer of their own.
8. **It ends by itself.** The car's Bluetooth gone closes the microphone and suspends full access at once. The same car back within 15 minutes carries on, with full access as it was. A longer stop ends it, and so do "End hands-free", on the screen or said, and swiping the notification away. A lost link doesn't end it: the brain keeps full access for half an hour. A restarted brain has forgotten it, and Nova says so.
9. **The user picks his car**, on the settings page, from the devices the phone is paired with. Android doesn't always know a car for one, as some say that they are headphones. The brain is given the names and an id made from each address with a salt which stays on the phone, never the address.
10. **With no car connected it is a walk.** The link stays up and he presses his headphones to talk, as 15 has it, since a phone in a pocket hears little. With none on he taps. It ends as the headphones go or after an hour, five minutes before which Nova asks. The car connecting makes it a drive.
11. **The brain listens on its Tailscale address itself.** Until now `tailscale serve` passed the satellites' connections on, and a phone which went from Wi-Fi to mobile data, as every drive does, sounded patchy for a long while after. A second listener on Tailscale's own interface is level again within seconds. It is kept to that interface, so nothing on the home network reaches it.
12. **ONNX Runtime is held at 1.28.0.** It runs the models. From 1.29 its build for Android reports how it is used to Microsoft by default, with an id of the phone's, and starts something for that with the app. Nova has no telemetry, so a newer one waits until that is seen to.
13. **Only the car speaks in the car.** Android plays an alarm through the phone's own speaker and over Bluetooth at once, and everything Nova says by herself was played as one, so his article on the first drive came from the phone with a whisper of it from the car. Since 28 December only what the clock says is a ring: a timer, an alarm or a reminder, its sound and its words. All else, such as the article, an alert or a job's answer, is played as her voice, on a drive or not. In the car a ring is too, so that it comes from the car alone. It is as loud as Nova's alarm volume makes it within the car's own, which is all that Android gives. If the phone's sound isn't going to the car, or its media volume is below a quarter, it stays an alarm. So it becomes one again, from its next round, once it has rung for 30 seconds with nobody stopping it, as the car may be on its radio. An echo is better than a ring nobody hears. The user's music waits for a ring on a drive, whoever rings it, and so it does for whatever else Nova says by herself there, on a walk too.
14. **In the car a conversation takes him at his word, and gives way to his music.** What begins within 20 seconds of the end of Nova's words is put to Claude as said to her, unless it is plainly for somebody else, and a lone word is answered there. The phone says when another app begins to play, and three seconds of that end the conversation. Both are in [0039](0039-conversation-mode.md)'s "Since".
15. **On a walk a press on the headphones talks to Nova**, with the phone locked, by the headphones' own microphone. It was tried first in the test app, on the user's phone and headphones. Bluetooth can't carry that microphone and good sound at once, so the headphones are taken only while he speaks, which takes about a second to begin, and are let go of before the answer. A conversation keeps them, as a second before each turn would spoil it. What Nova plays waits while they change over, so that no first word is lost. If they don't come within five seconds the phone's own microphone does, but not in a conversation, which ends instead, as the phone is in a pocket. While they are taken Android and the headphones see a call, so a press then hangs up and never comes as one. The headphones' microphone gone by itself, with them still connected and no call, is therefore taken for his press: it ends what he says, stops an answer, or ends a conversation in which he has said nothing. The press is Android's own call for an assistant, and Android has him choose once which app it is for. In the car it does what "Hey Nova" does, and with hands-free off it opens Nova, but never over the lock screen. An app in this state looks to Android as if it were in a call, so Nova knows her own from a real one, to which she gives way at once.
16. **Over a map the whole edge of the screen glows while he talks to Nova.** He picked it from pictures on 30 December, with her orb at the bottom, a little raised. It is there on a drive or not, over any app but Nova's own screens, from the short sound to the end of the answer or the conversation, and whenever she speaks by herself. In a stop, a call, on the lock screen and without a link there is none.
    - It is two windows. The large one takes no touch, and is as a whole 80% opaque, which is the most through which Android lets a touch go on to another app. The orb's small one takes a tap: it stops her while she speaks, and else opens the app.
    - A glow left over the map would be the worst that could go wrong. So it goes with the talk, by a clock of its own and not as an animation ends, and after 30 seconds with no word that she still hears or speaks. While she thinks it is two minutes, as he may wonder by then whether she is still there. A longer thought loses it until she answers.
    - What is soft of it is painted once, small, and only its strength changes with each frame, as the phone is warm in its holder already.
    - In a conversation the orb in the app says that she listens even while she speaks, as the microphone is open. The glow shows that she speaks.
    - Android's switch for it is asked for once, with why, as he first starts hands-free away from the car. The drive begins with his next press, and not by itself as he comes back, as he may be away for any time.

**Turned down.**

- *The car's own microphone.* See 3. It is what is left to try, with a tap in place of the wake word, should the phone's not hear well enough.
- *Judging the sound twice as often*, 40 ms apart. Tried, it hardly helped. Taking Nova's voice out did, and so did a model taught with the sound of a car.
- *The newest ONNX Runtime.* See 12.

**The look.** Both screens have one large button, nearly black with a hairline for its edge, as the user picked from pictures on 28 December. The first one's was gold, and outshone the orb. Between the words and that button is one place which holds one thing at a time: what has to be done first, or else the switch.

**The designer's calls, not the user's.** The 15 minutes of a stop, the half an hour without a signal, and that a walk ends as the headphones go. The minute a yes counts for, and that a cough lets go of what was read back. That the same car within the stop needs no second fingerprint. A mute from before is let go as a drive joins the car, as nobody could undo it there. "Hey Nova" stops a ring with the phone locked too. A drive counts as away from home from its start, so timers set on one ring on the phone. The satellites at home and a phone on a drive never quiet each other. A drive which ended by a long stop leaves one quiet notification. A second press before the short sound is passed over, as whoever hears nothing for a second presses again.

**Not done.** Starting by itself as the car connects; music on the phone; a conversation which outlasts a lost signal; telling the user's voice from a passenger's; Android Auto.

**Known and left.**

- Nova doesn't know whose voice says yes, so anyone in the car can say it.
- Somebody who had both the phone's satellite password and a way onto the tailnet could take its place on a drive which is unlocked already, as a lost link doesn't end one. A new password ends it.
- Only the app ends a walk. The brain has no limit of its own for one, so it goes by the half an hour of quiet and what the app says.
- Another fingerprint added to the phone doesn't undo the key, as the phone's PIN may sign too. Taking the phone's screen lock off does, and the next key needs an approval.
- That the car has gone is known from Android's word of it. As that can be missed around the start of a drive, the phone looks ten seconds later whether anything that plays is still connected by Bluetooth. With earbuds connected it can't tell, and would then listen until the drive is ended by hand.
- If earbuds have the phone's sound as the drive starts, with the car connected already, it begins as a walk.
- A mute made at another satellite during the walk part is let go too as the car joins, as the brain can't tell it from an old one.
- Two big actions asked in one breath are both read back, and a yes does neither. What is done by a yes isn't in the page's list of recent approvals.
- Music another app plays isn't taken out of what is heard, so loud music makes the wake word harder to hear.
- Music on the car's own radio, or from another phone, isn't known to this one. It doesn't pause for Nova or end a conversation, which then ends as elsewhere: after three turns not meant for her, or five minutes with none answered. A voice on it within 20 seconds of Nova's own is only told from the user's by its words, so she may answer that.
- With the car switched to its radio, what the phone plays may not be heard at all. That goes for all of Nova's answers, and for the first 30 seconds of a ring. What is said once only, such as a timer which came due while the brain was off, has no next round.
- Between the rounds of a ring the brain rings, and for a moment between its sound and its words, the user's music comes back.
- With no drive on, what Nova says by herself outside a request doesn't pause the user's music, which never did. The two now have the same volume, so loud music is spoken over at that. On a drive or a walk it does pause.
- A short fault of Bluetooth's while the headphones listen can't be told from a press.
- Android refuses a second press within five seconds of the last, and one while a call or the headphones' microphone goes on.
- With Nova chosen for the press, no other assistant answers it, with hands-free off either. Android has one app for it.
- An internet call which starts while Nova has the headphones is known by its sound, as Android says nothing of it. One which makes none yet isn't, until it does.
- An alarm which rings while the headphones are taken most likely comes from them alone, as in a call.
- In reach of a satellite with the same wake word, as in the car just outside the house, both may answer.

**Hardware.** None shapes this. The phone hears the wake word, and the brain does the rest as it does for any satellite.

## Hand checks

They are in the [release checklist](../release-checklist.md#hands-free), D1 to D13, D18 to D20 for point 15, and D21 for point 16. None has been run at the time of writing. The first drive, on 28 December 2026, was made with the app and the brain from before points 13 to 15.
