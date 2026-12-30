# The calendar and journeys

This page connects Nova to your Google calendars, and sets up journey times and "when do I leave?" through Home Assistant.

## Before you start

- [The brain](install/brain.md) running, with its settings page open.
- For the calendar: a Google account, and a few minutes in Google Cloud's console. It costs nothing.
- For journeys: [Home Assistant](home-assistant.md) connected to Nova, and a Google Cloud project with billing switched on. Google gives a number of free requests each month and Nova stops itself well short of it.

The two are separate. The calendar works without Home Assistant, and journey times work without the calendar. Both are optional: until the calendar is set up, Nova says "The calendar needs Google, which isn't set up. Add its client ID and secret on the settings page, under Keys."

## Google Calendar

Nova reads your calendars straight from Google with a sign-in of its own. The sign-in is kept on the brain, readable by Nova's user only, and never on a satellite. No event is kept on the brain, only which calendars you switched on.

Google's console changes its labels from time to time, so each step says what it does. The labels in brackets are the ones at the time of writing.

1. In [Google Cloud's console](https://console.cloud.google.com/), make a project for Nova.
2. **Switch on the Google Calendar API for that project** (APIs & Services > Library, search for Google Calendar API, Enable). The sign-in works without this, so it is easy to miss: if Nova later says "The Google Calendar API isn't switched on in your Google Cloud project. Switch it on there, then ask again.", this is the step.
3. Set up the project's sign-in screen (OAuth consent screen, or Google Auth Platform) for users outside an organisation (External).
4. Add the three permissions Nova asks for (its scopes): `calendar.calendarlist.readonly`, `calendar.events.readonly` and `calendar.events.owned`.
5. Publish the sign-in screen, so that it is in production and not in testing. In testing, Google ends the sign-in after a week.
6. Make a client for Nova to sign in with (Credentials, or Clients > Create OAuth client ID) of the type Desktop app. Google shows a client ID and a client secret.
7. On the settings page, under Keys, paste them at "Google client ID" and "Google client secret" and save each. The secret is a password: paste it nowhere else.
8. Press Restart Nova when the page offers it.
9. Under Calendars and lists, press Sign in to Google. Google's page opens in a new tab. It may warn that the app isn't verified: it is your own, so carry on. Tick every box it offers.
10. Google then sends the tab to an address that does not load. That is expected. Copy that address from the browser's address bar and paste it into the box on the settings page, then press Sign in.

**How to tell it worked:** the section says "Signed in to Google" and lists your calendars by name. Ask "what's on tomorrow?"

## What Nova does with your calendar

- **Reads** every calendar in your Google account's list, repeating events included. A calendar added in Google later turns up by itself within five minutes. "What's on today?", "when's my MOT?".
- **Adds** an event: "put the dentist on Thursday at 3". It lasts an hour unless you say when it ends, and a day with no time is all day.
- **Moves and renames** an event: "move the dentist to Friday", "change gym to 6".
- **Removes** an event: "cancel the dentist on Thursday". **Removing asks for your approval first**, on your phone or at a computer, and nothing is removed until you say yes. [Notifications and approvals](notifications-and-approvals.md) has how to set that up; until it is, Nova says so and removes nothing.

Nova only changes events on calendars you own, never an invite from someone else, and no guest is emailed. "Undo that", said straight afterwards, puts back the change Nova just made.

A change is sent to Google once. If Google does not answer in time, Nova says it cannot tell whether the change was made, so you can look before asking again.

### Which calendar counts as what

On the settings page, under Calendars and lists, each calendar has two switches and there is one choice below them:

- **"In what's on"**: whether its events are read out for "what's on".
- **"An activity"**: whether the calendar is something you do, asked about by its name. With a calendar called Work, "what time do I have work tomorrow?" reads that calendar alone, and every event on it counts as work whatever it is called. A calendar called Gym answers "when's gym tomorrow?".
- **"New events go to"**: the calendar a new event is added to when you name none. It starts as your own main calendar.

Every extra calendar starts as an activity. Your own main calendar, Google's own (holidays, birthdays) and a calendar named by an email address (someone's own, shared with you) do not. Switch any of them either way.

"Working" and "shifts" also mean a calendar called Work, and "lectures" and "classes" one called Uni.

## Journeys and leaving time

With Home Assistant connected, Nova works out journeys with Google Maps through Home Assistant: "how long's the drive to Work?", "how long to walk to the station?", and "what time do I leave for work?", which takes the start of your next work event from the calendar. A leaving time ends with "Want a reminder?", and a yes sets one.

A journey starts from home, or from where you are at a phone or a Mac ([Travels with me](#travels-with-me)), unless you name another start: "how long's the drive from my gran's to Work?", or "when do I leave my gran's to be at Work for 9?" Nova says the start back.

1. In [Google Cloud's console](https://console.cloud.google.com/), in a project with **billing switched on**, switch on the Routes API and make an API key. Google's free allowance was 5,000 requests a month at the time of writing. Nova counts its own and stops at 3,000 a month ("Most journeys Nova asks Google for in a month", on the settings page under Journeys).
2. In Home Assistant, add the [Google Maps Travel Time](https://www.home-assistant.io/integrations/google_travel_time/) integration with that key (Settings > Devices & services > Add integration). It asks for an origin and a destination: any will do, such as `zone.home` for both, because Nova gives its own each time.
3. Switch off polling for that integration (its three-dot menu > System options). Left on, its sensor asks Google every few minutes and uses up most of the free requests. Nova does not need the sensor.
4. Add your places as zones in Home Assistant (Settings > Areas, labels & zones > Zones), named as you say them: Work, Uni, Gran's. Name a zone the same as its calendar, so that "what time do I leave for work?" finds both.

**How to tell it worked:** ask "how long's the drive to Work?" Nova says a time and a distance. Without the integration it says "Journeys need Google Maps Travel Time, which isn't set up in Home Assistant."

### Places

- **A zone is found by its name.** Home Assistant always has a Home zone, and journeys start from it at a satellite which stays at home, unless you name another start.
- **A start is found the same way** as where you are going: a zone, or anything else as you said it.
- **Someone's house is found with or without "house".** "My gran's house" finds a zone called Gran's, and "my gran's" one called Gran's house. If you have both, the exact name is used.
- **Your own home** is the Home zone, whether you call it "home", "my house", "my place" or "our house".
- **"Work" and "home" need a zone.** With a Work calendar and no Work zone, Nova does not guess: "I don't know where work is. Add it as a zone in Home Assistant." The same goes for anything said as "my ...", such as "my gran's".
- **With no Work calendar and no Work zone, "work" is sent to Google as a word**, and Google answers for wherever it takes that to be. Add the zone before you ask.
- **Anything else you name**, such as a park, a town or an address, Nova first asks Claude about, as speech to text writes names as they sound and Google finds some place for nearly any. Claude is told the town you are in, never your street or where on the map you are, and picks the place there which sounds like it, or else one further off. Leeds is Leeds wherever you are. Nova says its proper name, with its town if that isn't yours and you said it or Google found it there. A postcode goes to Google as you said it.
- **"The closest Asda", "the nearest petrol station" or "the nearest Tesco to my gran's"** needs [a Google Places key](#a-google-places-key). For the usual kinds, such as a petrol station, a cash machine, a chemist, a car park or a pub, only what Google has down as one counts, and with none about Nova says "I couldn't find a petrol station near you." "The station" is the nearest railway station.
- **The closest Asda is a big one.** Where a small one is a lot nearer, and you would be there a lot sooner, Nova says both: "The closest big Asda is on Example Road, 9 minutes. There's an Asda Express on Mill Lane, 3 minutes away. Which one?" Say "the big one", "the Express", "the first" or the street, or "neither". Ask for "the closest Asda Express", "a Tesco cash machine" or "the closest Asda petrol station" and you get that. So it is with every chain.
- **When Nova isn't sure of the place**, she names it with its town and asks: "The nearest I found is Hitch Park, Exeter, 170 miles, 3 hours by car. Is that the one?" Nothing is opened before you say yes, and your yes holds for the day. She is sure of a zone, a postcode, a whole address and a town, and of a place which Google found by its name in the town you said, or within 50 km of where you set off.
- **On foot over two hours, or by bike over four**, Nova asks first: "The nearest I found is Whitby, 15 miles, 5 hours on foot. Is that the one?" Say yes for the rest, or say which one: "No, the one in York." She asks the same where the closest shop she found isn't of the chain you said.

A phone knows the town it is in. For your satellites at home, put yours in "Your town", on the settings page under Journeys. Without it Claude is told your country alone, and is likelier to pick a place far away. With no Claude key, or no answer within eight seconds, Google is asked with your words as they are.

### A Google Places key

With a key for Google's place search, a place you name is found on the map before the journey is asked for, and the closest of a shop's branches or of a kind can be found at all. Without one Nova says "To find the closest one I need a Google Places key. It goes under Keys, in the settings."

1. In [Google Cloud's console](https://console.cloud.google.com/), in a project with **billing switched on**, switch on the Places API (New) and make an API key. Limit the key to that API.
2. On the settings page, under Keys, paste it at "Google Places key" and save. It is used straight away.

Google's free allowance was 5,000 searches a month at the time of writing. Nova counts her own, two for each closest shop of a chain, or of a kind the first search finds none of, and stops at 1,000: places you name still work then, and the closest one doesn't until the month ends. What a search finds is used for that one answer and isn't kept.

The same key finds the number of a place [you ask your phone to call](install/phone.md#calling). Google charges for that by itself: 1,000 a month were free, and 1,000 more cost $20. Nova stops at 500.

### Who "you" are

Nova takes the first person Home Assistant lists as you. That person's place decides when you have left the house, which drops a leave reminder, and is where a journey starts from with "Travels with me" below. With more than one person in Home Assistant the first may not be you, and there is no setting to choose another.

### Travels with me

On the settings page, under Satellites, "Travels with me" beside a satellite makes journeys asked from it start from where you are, not from home, unless you name a start. **It is on for a phone and a Mac until you switch it off**, and off for everything else until you switch it on.

- **At a phone** Nova asks the phone where it is, if you allow the app location, and which town that is if you name a place. If the phone can't say, it is as at any other satellite, and Nova says so when that place is over 15 minutes old.
- **Anywhere else** Home Assistant works out your position from your person there. Nova tells it only which person to start from, and with [a Google Places key](#a-google-places-key) reads where that person is, to look for a place you name near you.

Nova never keeps or logs where you are, but Home Assistant's own recorder keeps what the phone said for ten days, unless you tell it not to: see [Privacy](privacy.md#on-an-android-phone). If you had switched this on for a Mac and off again before version 1.0.0, switch it off once more: Nova used to keep only what was on.

### Opening the way there

At a phone Nova asks "Shall I open it in Waze?" after the time a drive takes, and "Shall I open it in Maps?" for a walk, a cycle or public transport. "Take me to work" opens it without asking. [Journeys on the phone](install/phone.md#journeys) has the rest. At other satellites nothing is opened.

To tell which place you mean, Claude is told the town you are in when you name one. What Nova says of a journey is in Claude's history word for word, so you can ask "how far was that one?". Where you are is not: Claude never has the street, the point or the answer to "where am I?", and a leave reminder set from where you are is known to it by its name and not its time.

## Good to know

- Distances are said in miles. "Distances said in", on the settings page under Journeys, changes that to kilometres. Other units are British for everyone: see [What it can do](what-it-can-do.md).
- The leaving time has ten minutes to spare taken off, and the reminder rings five minutes before it. Both are settings under Journeys.
- A reminder to leave somewhere other than home is called by its start, "Leave Gran's for Work", and is not moved when the traffic changes.
- For a drive from home, Nova looks at the traffic through the 45 minutes before the time to leave, and if the time moves by five minutes or more it moves the reminder and tells you, on the satellite and on your phone. So it does for one asked for at your phone while that is at home. One from where the phone is elsewhere stays as it was set, as Nova keeps no place to look from.
- Public transport gets a journey time only. Google does not say which one to catch, so Nova gives no time to leave.
- Nova cannot name an accident or roadworks: Google through Home Assistant gives only times.
- Name a time to be there ("what time do I leave to be at Gran's for 6?") and that is used in place of the calendar.
- A calendar named by an email address is never said by that address or told to Claude. Yours is "your calendar" and any other "a shared calendar".
- If Google needs the sign-in done again, Nova says so. "Sign in again", under Calendars and lists, does it, and also signs in as a different account.
- With Google out of reach Nova says "I can't reach Google's calendar right now."
- The designs are in decisions [0008](decisions/0008-home-assistant-first.md) (the calendar), [0030](decisions/0030-changing-playlists-and-the-calendar.md) (changing events), [0037](decisions/0037-approval-for-big-actions.md) (approvals) and [0025](decisions/0025-leaving-time.md) (journeys, and what they do not do) and [0058](decisions/0058-journeys-from-the-phone.md) (journeys from the phone).
