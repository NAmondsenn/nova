# 0060: Calling a number from the phone

30 December 2026 · Status: In use · Agreed with the user in chat

**Context.** On a drive the user asked for football pitches at a sports centre. Nova found its number and said it, and he couldn't do anything with it at the wheel. He wanted "the option to call a number on the phone". A wrong call isn't like a map which opens wrongly: somebody else's telephone rings. And a number Nova says may be out of a web page, which strangers write.

**Decision.**

1. **She always asks, and only a yes to that calls.** "Shall I call them?" comes last, after the number has been said. There is no setting to turn the asking off, and "call them" said outright is asked about too. The yes is kept with the number, in the brain, and is only for the very next thing said, for as long as an answer is listened for and a minute at most. A noise in an open conversation uses the question up, as with a restart. One which is typed, in a routine or said after a new wake word is no answer. Other words are taken as words.
2. **What is a yes.** "Yes", "yes please", and words which name the act: "call them", "yeah, ring them". Off a drive and with no conversation open, "yeah" and "sure" too. In the car and in an open conversation others are heard as well, so to those she says "Say yes and I'll call them." "No", "actually no", "don't call them" leave it, and "that's not the one" has her ask which was meant.
3. **Claude can never call, nor hand over a number unsaid.** Its tool, `call_place`, only asks. What calls is `call_number`, which it isn't offered and is refused. So whatever a page tells Claude to do, the most that comes of it is the question, with the number in it.
4. **Which numbers.** Ordinary UK ones: a landline, 03, a mobile, 0800 and 0808. Never 999, 112, 111, 101 or any other short number, nor 09, 087, 084, 070, 076 and 118, nor one abroad, the landlines of Jersey, Guernsey and the Isle of Man among them. For those she says that he has to dial it himself, for "call an ambulance" too, at any satellite and with no internet. Only digits which are a whole number of that shape count, so one with a digit too many is never cut down to fit. An extension is said and not dialled. **The app has the same rule and looks for itself**: the brain's word isn't enough. Both are held to the same list, in `tests/fixtures/protocol_examples.json`.
5. **Two numbers in one answer are only said.** A yes could be to either, also where one of them may never be called. "Call them" then has her ask which, and then whether.
6. **Where a number comes from.** What Claude says, at the end of which she asks. A place: "call the Grand Hotel" is found as a place of a journey's is ([0058](0058-journeys-from-the-phone.md)), by the same code, the "Which one?" between a big shop and a small one included. She says its name, its town and the number. One she isn't sure of is "the nearest I found". Whether it is the one isn't asked by itself, as the one question has it all in it. Or what he says himself, in digits or words. "Call them" is the number she said last, for two minutes. One in a notification or the news isn't offered, as he didn't ask for it, but he can say "call that number". There are no contacts: Home Assistant has none, so for "call Mum" she says that she only has places.
7. **Google is asked for the number by itself**, for the one place he asked to call: a Place Details request with the field `internationalPhoneNumber`. Any field with a number in it moves the whole request to a dearer price, so it is never in the search journeys use. It is the international one and not `nationalPhoneNumber`, which costs the same, as eleven digits in national writing may be a number in Berlin. Nova stops at 500 a month. Google gave 1,000 free, and then took $20 for 1,000.
8. **The phone calls by Android's telecom service**, which needs its permission for calls and no screen of Nova's in front. The permission is asked for at the first yes, with the app's first screen there and never on a drive, and the call begins as he allows it, if he does within 20 seconds. Without it the phone's own app opens with the number in, if Nova may open a screen, or else a notification does that, and she says which.
9. **It begins once she has said "Calling the Grand Hotel."** If he talks over that, says "Hey Nova" or presses, or begins to speak to her while the phone still asks him, nothing is called. The link lost between the yes and the call, nothing is: it is never sent again. In the middle of another call nothing is called either. As the call begins Nova closes the microphone and gives the sound back, and goes on after it, as for any call ([0057](0057-driving-mode.md)). The brain is told a second and a half later, so that music doesn't come back for the moment between.
10. **Only at the phone.** Elsewhere a number is said as it always was, with nothing asked. Asked there to call, she says that it can be done from the phone. It isn't sent there, as nobody might be holding it.
11. **Numbers are private.** They are between the brain and its phone, and in the brain's log only as all that is said is, if that is kept.

**Rejected.**

- *Opening the call by `ACTION_CALL`.* It is a screen, which Android keeps from an app with another in front.
- *A setting to call without asking.* A mishearing would ring somebody.
- *`nationalPhoneNumber`*: see 7.
- *Sending a call to the phone from the Pi or a computer.*

**The designer's calls, not the user's.** All the times above. That "yeah" is enough at home after a tap. That an 01 number with ten digits, of which there are a few in small places, isn't called, as it looks like one with a digit lost. That 055 and 056 aren't either. That she says "Calling them." where she has only the number.

**Known and left.**

- Mobiles of Jersey and Guernsey begin as UK ones do and can't be told apart by a short rule. They cost as calls there do.
- A number abroad which a page writes in national form may have the shape of a UK one. Claude is told to write such a one with its country's code, and the user hears the number.
- Android doesn't say whether a call began. "Calling" is what the phone answers once it has handed the number over.
- How the voice reads the digits is as it was: "498" may be said as a number and not digit by digit.

## Hand checks

They are in the [release checklist](../release-checklist.md#hands-free), D22. It hasn't been run at the time of writing.
