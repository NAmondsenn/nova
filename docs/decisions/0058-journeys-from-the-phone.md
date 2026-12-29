# 0058: Journeys from the phone, and the way there opened

28 December 2026 · Status: In use · Agreed with the user in chat

**Context.** Journeys ([0025](0025-leaving-time.md)) start from home, or from the user's person in Home Assistant at a satellite marked as travelling with him. On his first drive hands-free ([0057](0057-driving-mode.md)) he wanted to ask his phone "how long will it take me to get to ...?" from wherever he is, and to be asked whether to open it in Waze, or in Google Maps on foot and by public transport, already navigating there and not only the app. The same from his Mac, which moves with him, but with nothing opened there.

0025 kept every position in Home Assistant. That place is only as new as the Home Assistant app's last word, which on a drive can be many miles behind.

**Decision.**

1. **The phone says where it is, when it is asked.** The brain sends `where` as a journey needs a start, and as "where am I?" is asked, and at no other time. The phone answers `here` within 4 seconds, or says why not: location is off, it isn't allowed, or there is none to be had. Only a phone whose hello says app 7 or later is asked, and only for what was said aloud there: a routine's step and what is typed go by Home Assistant's place.
2. **It is used for that answer and kept nowhere.** The latitude and longitude are the origin of the one question to Google, through Home Assistant, whose Travel Time action takes them as `latitude,longitude`. They are in no `Action`, reminder, file or log line. The reminder to leave holds only that it was from the phone. Claude has "I said how long the journey takes from where you are.", as 0025 has it. Neither has a plan written up from a conversation, whose turns have the same words in place of his street, a journey from where he is and where his phone is. A test holds a whole turn's log, files and Claude's history to that.
3. **With no answer it starts from the user's person**, as before. That is said if its tracker last reported over 15 minutes ago: "That's from where you were 40 minutes ago." If location isn't allowed Nova says, once a day at most, "Allow location in the Nova app and I can work it out from where you are."
4. **The way there is offered after the time.** "Shall I open it in Waze?" by car, "Shall I open it in Maps?" on foot, by bicycle and by public transport. It is an ordinary question, not one read back as something big is: nothing is lost by a wrong yes. "Open it" is a yes too. It isn't asked where the time to leave is still to come, from a start he named, beside another question, or, in a conversation, in a turn which was about more than the journey. **In the car only a clear yes opens it**: "yes", "yes please", "open it" and "yes, open it". A passenger or the radio says "yeah", "sure" and "go on" too. To one of those Nova says "Say yes and I'll open it.", or nothing in a conversation, where a radio would have her say it over and over. The question stands either way.
5. **"Take me to", "navigate to" and "open Maps to" open it without the question**, once the time is said in one short sentence. With no time to be had it is opened all the same, as the map app works out its own. Claude can ask for that too, but only the user's own words this turn make it so: a page Claude has read can't open an app. If he talks over the time, or says "Hey Nova" or presses within half a second of it, nothing is opened. Nor is it if he does so while the phone still looks the place up. In a conversation, "take me to the shops" with no wake word may be said to somebody else, so there it is Claude's to tell.
6. **The map app gets a point wherever there is one.** "Work" means nothing to Waze, so a zone's latitude and longitude are read from Home Assistant at that moment. If they can't be, nothing is opened. Any other place is looked up by the phone, with Android's Geocoder and the words Google was asked about, in 3 seconds at most: Waze promises to navigate only to a point. It looks both within some 100 km of the phone and anywhere, and **the length of the journey says which is the one**: the brain sends the metres Google gave from where the phone was, and a place is only taken if the straight line to it is no longer than that and no less than a tenth of it. However well a name fits it isn't enough by itself, as "The Station" may be a pub at the other end of the country. If none is left, or several which are over a kilometre apart, or the length or where the phone is isn't known, the app is given the name and he picks.
7. **What Android won't let be opened waits in a notification.** An app which isn't in front may open another only if it may "appear on top". Without that, and with the phone locked, "Open Waze: to Work" stands among the notifications for ten minutes, and Nova says so. Android's switch is shown once, the next time the user opens the app with no drive on and his car not connected. Without Waze, or if Waze won't take the address, it is Maps, and she says that.
8. **No question comes up on a drive.** The permission for location is asked for as a journey first needs it, with the app's first screen in front. On a drive there is only what Nova says. The drive's service is started with the kind `location` as well where it is allowed, and if Android refuses that, without it: a location must never cost him the drive.
9. **A phone and a Mac travel with him until that is switched off.** `journeys.json` now has those switched off (`staying`) beside those switched on (`travelling`), and one in neither was never touched: it travels if it is a phone or a Mac. At a Mac nobody switched on, with the user at home, a journey is from the Home zone, so its reminder to leave is still watched for the traffic.

**Rejected.**

- *Google Play's location library.* Android's own finds the phone as well, and the app has nothing of Google's in it.
- *Sending the place all the time*, so that it is there when wanted. It would be a track of where he goes.
- *The phone's place as Home Assistant's.* The Home Assistant app sends it when it sees fit, not when it is asked.
- *Asking for location as hands-free begins.* It works without, and asks for enough already.

**The designer's calls, not the user's.** "Once a day" for both hints. That the street is looked up only for "where am I?", as Android asks Google for it. That the notification makes no sound. That "where am I?" says the town alone when the place is out by more than 300 metres, and that she only knows roughly where he is with no town to say. That a yes which isn't clear enough in the car is answered with how to say it.

**Known and left.**

- An install from before kept only what was switched on, so a Mac which had been switched off again looks as if it was never touched, and travels. Switch it off once more.
- The phone's look-up and the time Google gave are two answers about one name. The length of the journey tells most wrong places from the right one, but not one which happens to be about as far away, if it is all that was found.
- Location allowed in the middle of a drive counts with another app in front only from the next drive, as Android gives a service its kinds as it starts.
- Android says nothing when it blocks an app from opening. The phone goes by what is allowed, and tells the brain it was opened.
- Reminders to leave set at a phone aren't watched for the traffic, as 0025 has it for whatever travels.

## Hand checks

They are in the [release checklist](../release-checklist.md#hands-free), D14 to D17. None has been run at the time of writing.
