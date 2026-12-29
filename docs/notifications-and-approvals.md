# Notifications and approvals

This page sets up three things: the hours Nova keeps quiet, ntfy for messages to and from your phone, and the yes Nova waits for before a big action.

## Before you start

- [The brain](install/brain.md) running, with its settings page open at its Tailscale address.
- For ntfy: an ntfy server of your own that the brain and your phone can both reach, and the ntfy app on your phone.
- For approving on your phone: [Tailscale](install/tailscale.md) on the phone, signed in to the same account as the brain.

All of it is optional. Without ntfy Nova says "Notifications need ntfy, which isn't set up. Add your ntfy server on the settings page, under Notifications." when you ask for something that needs it, and everything else works as before.

## Quiet hours

Quiet hours are the night, 23:00 to 07:00 unless you change it. They work with or without ntfy. In them:

- a football alert is not said;
- a battery warning is not said out loud: it goes to your phone, or with no ntfy waits until the morning;
- an alert from ntfy waits for "any notifications?", unless it has ntfy's top priority, 5;
- the weekly note about clean songs waits;
- a satellite that has just connected plays no sound.

Timers, alarms and anything you ask for are never held back.

Set them on the settings page, under Notifications: "Quiet hours start at" and "Quiet hours end at". A change is used straight away.

## ntfy

[ntfy](https://ntfy.sh/) sends notifications to a phone from a server you run yourself. Nova uses it both ways:

- **Alerts read out.** Anything posted to the topics you name is said out loud as it arrives. "Tell me more" reads the whole of the last one (after the news it is about the news instead), and "any notifications?" reads those that waited.
- **Things sent to your phone.** What Nova just said, when you say "send that to my phone"; a reminder nobody answered; a battery warning; a request for your approval; and a note if Nova had to restart itself.

Use a server with access control switched on, so that nothing can be read or posted without a user. On a server anyone can post to, anyone who learns the name of an alerts topic can have Nova say their words out loud in your home.

1. On the ntfy server, make a user for Nova, give it only the access it needs, and make a token for it. Here `alerts` is the topic read out, and `phone` and `reminders` are the topics Nova sends to:

   ```bash
   ntfy user add nova
   ntfy access nova alerts ro
   ntfy access nova phone wo
   ntfy access nova reminders wo
   ntfy token add nova
   ```

   The last line prints the token.
2. Make a user for yourself that can read what Nova sends, and choose its password when asked:

   ```bash
   ntfy user add you
   ntfy access you phone ro
   ntfy access you reminders ro
   ```
3. On the settings page, under Keys, paste the token at "ntfy" and save. It is a password: paste it nowhere else.
4. Under Notifications, fill in the rows and save:
   - "Your ntfy server": its address, such as `https://ntfy.example.com`.
   - "Topics read out as they arrive, separated by commas": `alerts`.
   - "Topic for sending things to your phone": `phone`.
   - "Topic for reminders nobody answered": `reminders`.
   - "Topic for Nova restarting after a problem": `phone`, or a topic of its own that Nova's user can write to.
5. Press Restart Nova when the page offers it. The token and the server's address are used once Nova restarts.
6. On your phone, install the ntfy app, add your server with the user from step 2, and subscribe to `phone` and `reminders`. Nova's own app for Android does not do this job: it shows none of these messages.

**How to tell it worked:** under Status on the settings page, the Notifications tile reads "Listening". Ask Nova a question, then say "send that to my phone": the answer arrives on the phone.

## Approvals

A big action waits for your yes before Nova does it. Today these are big:

- removing an event from your calendar;
- "update Nova", said by voice;
- letting a phone's fingerprint turn on full access in hands-free, once for each phone;
- a download of the third album asked for within the minutes one approval lasts (the number of albums is the setting "Albums that make a download need approval");
- on the settings page, once a way to approve exists: adding or removing a passkey, letting a computer approve, raising one of the approval settings, one of the helper's spending limits or either of hands-free's two times, having your key pay for the helper's code work, letting the page's password address do everything, and changing the ntfy server or the phone's topic.

One yes covers anything else big for the next five minutes. With no answer in two minutes Nova says, for example, "You didn't approve it, so I haven't removed Dentist." and does nothing. Both times are on the settings page, under Approvals: "Minutes one approval lasts" and "Minutes to wait for an answer".

### The three ways to say yes

- **A passkey on your phone.** The phone gets a notification through ntfy, the notification opens a page on the brain, and your fingerprint, face or PIN approves it. This is the strongest of the three: the brain checks the passkey's signature itself.
- **Windows Hello at the PC.** Nova's app on [the PC](install/pc.md) shows a Windows Hello prompt naming the action. It needs Windows Hello set up on that PC. If you answer somewhere else first, the prompt can stay on the PC's screen: close it, as nothing done in it counts any more.
- **Touch ID at the Mac.** Nova's app on [the Mac](install/mac.md) asks for your finger. It needs Touch ID set up, and a reader in reach: a closed lid with no Touch ID keyboard cannot approve.

A computer's yes is only as strong as that computer's own sign-in, and the brain takes the computer's word for it. Anyone who can use your account on that computer can approve.

Every way you have is asked at once, and the first answer settles it. Nova says where to look: "That needs your OK. Check your phone or the PC."

### Setting up the phone

A passkey only counts once the phone's ntfy topic is set, because the notification is the only way the request reaches the phone. So do the ntfy steps above first.

1. On the phone, with Tailscale on, open the settings page at its Tailscale address: `https://`, then the brain's name on your tailnet, such as `https://nova.example.ts.net`. A passkey is added there, not at a public address (unless you [let that do everything](settings-page.md#letting-the-password-address-do-everything)), and the address it is added at is where the notification will send the phone.
2. Under Approvals, type a name such as `Phone` and press Add a passkey.
3. When the phone asks where to save the passkey, choose the phone's own screen lock rather than a password manager app. Approving is then one fingerprint.

Nova keeps up to three passkeys.

### Setting up a computer

The first PC or Mac that connects with Windows Hello or Touch ID ready may approve from then on, if nothing else was set up to approve at that moment. Any later one starts switched off: turn on its "Can approve" on the settings page, under Approvals, which itself asks for a yes from a way you already have.

### What you see on the phone

The notification is titled "Approve?" and says what Nova would do, such as `Remove 'Dentist', Tue 25 Nov 10:00`. Tapping it opens the page, which shows the same words, how long is left ("2 minutes left to answer.") and two buttons, Approve and Refuse. Approve asks for your fingerprint. Refuse needs none.

When you refuse, Nova says "Okay, I won't." A page opened after the request ended says how it ended.

### Full access in hands-free

In [hands-free](install/phone.md#hands-free) nobody can put a finger on the phone each time. So your fingerprint, or the phone's PIN, turns on full access there as you set off, and Nova reads each one back instead: "Remove 'Dentist', Tue 25 Nov 10:00. Shall I?"

- **Only a plain yes does it**, as the very next thing said and within a minute. In the car that is "yes", "yes please" or "yes, do it", with "Nova" or without: a passenger or the radio may say "yeah" or "go ahead". On a walk those do it too. Anything else is a no: silence, a cough, or a yes after Nova has said something else. Ask again if you meant it.
- **It counts at that phone alone**, and only for what somebody says aloud there. What a routine asks for, or something typed in Home Assistant, still goes to your phone for a yes.
- **It stops** when the phone loses the car's Bluetooth, and goes on again if the car is back in time. The end of hands-free turns it off, and so do a restart of the brain and half an hour with nothing heard from the phone. After those it takes your fingerprint again: tap "Full access" on the hands-free screen, once you have stopped.
- **You can turn it off yourself**, by the same switch. Hands-free goes on without it.
- **A yes earlier at home doesn't skip it.** Even in the five minutes one approval lasts, a big action asked for there is read back.
- **Some things are never done this way.** Whatever changes how approving works, or loosens a limit, always needs its own yes in one of the three ways above. Those are the settings in the list at the top, passkeys, and letting a phone's fingerprint in.
- **With full access off**, big actions wait for a yes on your phone as anywhere else.

**Know this before you use it:** Nova doesn't check whose voice says yes. For as long as full access is on, a passenger's yes counts as yours. To have none of it, don't approve the phone's fingerprint, or press "Forget its fingerprint" on the phone's row, under Satellites. [Decision 0057](decisions/0057-driving-mode.md) has the rest of what was weighed.

What is done this way isn't among the recent approvals on the settings page.

### When there is no way to ask

Nova does nothing and says what is missing:

- With no passkey and no computer that approves: "That needs your OK, but there's no way to give it. Add a passkey on the settings page, under Approvals."
- With a passkey but no topic for the phone: "That needs your OK, but I can't send it to your phone. Set the phone's ntfy topic on the settings page, under Notifications."
- With a computer that approves but is not connected: "That needs your OK, but the computer you approve on isn't connected. Wake it, or add a passkey on the settings page, under Approvals."
- If the notification could not be sent and no computer was asked: "I couldn't reach your phone to ask, so I haven't."

## Good to know

- What Nova sends is tagged `nova`, so a message it posts to a topic it also reads is never read back out.
- An alert that arrived while Nova could not reach the ntfy server, or that is more than ten minutes old when it arrives, is kept for "any notifications?" and not said.
- "Send that to my tablet" or "to my Mac" goes through the Home Assistant app on that device, not through ntfy. See [Home Assistant](home-assistant.md).
- Requests waiting for a yes are kept in memory only. If Nova restarts, whatever was waiting is not done.
- "Undo that", for a change Nova itself just made, needs no approval, unless it raises a setting which does.
- Lowering an approval setting needs no yes. Raising one does. Raised by voice, it is refused while there is no way to ask, where the page allows it until you set one up.
- The Approvals section of the settings page only works at the page's Tailscale address. At a public address it says "Approvals are only at the page's Tailscale address.", unless you [let that address do everything](settings-page.md#letting-the-password-address-do-everything).
- The design, and what else was considered, is in [decision 0037](decisions/0037-approval-for-big-actions.md).
