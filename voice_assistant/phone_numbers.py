"""
Phone Numbers Module.

Reads the phone numbers in what Nova says and in what the user says, and tells which of them she may ever call from his phone:
an ordinary UK number, written as such, and nothing else - see docs/decisions/0060.

A number may come from a web page, so it is text by strangers. The phone's app has the same rule and looks for itself: see
mayCall in Calls.kt. Both are held to the numbers in tests/fixtures/protocol_examples.json.

A number is kept in one form: its digits as they're dialled in the UK ("01914980123"), or with a plus and the country's code
for one abroad ("+49301234567").
"""

import re
from typing import List, Optional

# The numbers which may be called: a landline, a UK-wide 03, a mobile or a free one. Not 070 and 076, which are dear and
# pass for mobiles, nor 084, 087, 09 and 118, which are dear as well, nor anything short. [0-9], as \d takes other scripts' digits.
MAY_CALL = re.compile(r"01[1-9][0-9]{8}|02[03489][0-9]{8}|03[0347][0-9]{8}|07[1-57-9][0-9]{8}|080[08][0-9]{7}|0800[0-9]{6}")
# Those of them which are Guernsey's, Jersey's and the Isle of Man's, which cost as a call abroad does: their landlines, and
# the mobiles which Ofcom's list has for their networks (its file S7, read on 30 December 2026).
NOT_THE_UK = re.compile(r"01(?:481|534|624)|07(?:509|781|797|829|839|924|937|4184|452[0-6]|4576|700[378]|911[17])")

# What may stand between two digits of one number: a space, a dot, a dash, or a bracket which closes. Not a full stop and a
# space, or "open from 9 to 5. 0191 ..." would be one number. A bracket opens in front of one, or after the country's code
# and nowhere else, or the hours in "0191 498 0123 (24 hours)" would be more of it.
_BETWEEN = "(?:[ \u00a0]?[)\\-\u2010-\u2013][ \u00a0]?|[ \u00a0.])?"
_CODE = "(?:(?:\\+|00)[0-9]{1,3}[ \u00a0]?\\([0-9]{1,4}\\)[ \u00a0]?)?"
_WRITTEN = re.compile(rf"(?<![\w*#/+]){_CODE}\+?\(?[0-9](?:{_BETWEEN}[0-9])+(?![\w*#/])")
# The least digits of a number which isn't a short one, and the short ones, which are only told by being these.
_LEAST = 9
_SHORT = re.compile(r"999|112|111|101|105|119|116[0-9]{3}|118[0-9]{3}")

# Whoever comes on 999, as he asks for them: by no more than that, as a pub or a police station may have the word in its name.
EMERGENCY = (r"(?:(?:the|an|a) )?(?:ambulances?|police|fire (?:brigade|service|engine)|coast ?guard|paramedics?|"
             r"emergency services?)")

# A digit as it's said, and what has the next one said more than once.
_SAID = {"zero": "0", "oh": "0", "o": "0", "nought": "0", "naught": "0", "one": "1", "two": "2", "three": "3", "four": "4",
         "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "hundred": "00"}
_TIMES = {"double": 2, "triple": 3, "treble": 3}
# And as Nova says each.
_ALOUD = dict(zip("0123456789+", ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "plus")))


def national(written: str) -> str:
    """
    A number in its one form.

    Args:
        written: It as it's written, e.g. "+44 (0)191 498 0123".

    Returns:
        "01914980123", or "+49301234567" for one abroad. Whether it's a real one isn't looked at.
    """
    digits = re.sub(r"[^0-9]", "", written)
    if written.lstrip(" (").startswith("+"):
        code = digits
    elif digits.startswith("00"):
        code = digits[2:]
    else:
        return digits
    return "0" + code[2:].removeprefix("0") if code.startswith("44") else "+" + code


def may_call(number: str) -> bool:
    """
    Whether Nova may ever call a number.

    Args:
        number: It in its one form. In any other it may not be.
    """
    return MAY_CALL.fullmatch(number) is not None and NOT_THE_UK.match(number) is None


def found(text: str) -> List[str]:
    """
    Every phone number in a text, whether it may be called or not, as a yes to a text with two in it could be to either.

    Args:
        text: What is said, e.g. "Their number is 0191 498 0123."

    Returns:
        Each in its one form, in their order and once.
    """
    numbers = []
    for each in _WRITTEN.finditer(text):
        number = national(each.group())
        # A date or a sum of money has no nought in front, and is shorter than any number which has none.
        if _SHORT.fullmatch(number) or len(number.lstrip("+")) >= (_LEAST if number[0] in "0+" else _LEAST + 1):
            numbers.append(number)
    return list(dict.fromkeys(numbers))


def said_by_him(text: str) -> List[str]:
    """As found, of what the user said, in which speech to text may have the digits as words: "Who is oh seven seven ...?"""
    return found(" ".join(_SAID.get(word.lower(), word) for word in text.replace("?", " ").split()))


def heard(words: str) -> Optional[str]:
    """
    The number the user says, in digits or in words.

    Args:
        words: All he says of it, e.g. "oh one nine one 498 oh one two three" or "triple nine".

    Returns:
        It in its one form, or None if anything else is in the words, or if it's too short for one.
    """
    digits, times = "", 1
    for word in re.sub(r"[^a-z0-9+' ]", " ", words.lower()).split():
        if word in _TIMES and times == 1:
            times = _TIMES[word]
            continue
        said = _SAID.get(word) or (word if re.fullmatch(r"\+?[0-9]+", word) else None)
        if said is None or times > 1 and len(said) > 1:
            return None
        digits, times = digits + said * times, 1
    if times > 1 or len(digits) < 3:
        return None
    # The plus of "+44" is lost on the way here.
    return national("+" + digits if re.fullmatch(r"440?[1-9][0-9]{8,9}", digits) else digits)


def said_aloud(text: str) -> str:
    """
    A text with each phone number in it as Nova says one aloud: a digit at a time, with a longer breath between its groups, as the voice
    reads "07700 900 123" in one go. What is shown, and looked for in her words, keeps its digits.

    Args:
        text: What is to be said, e.g. "Their number is 0191 498 0123."

    Returns:
        e.g. "Their number is zero, one, nine, one; four, nine, eight; zero, one, two, three."
    """
    def said(match: "re.Match") -> str:
        written, number = match.group(), national(match.group())
        # Only what can be nothing else: not a sum, a share of one or a short number.
        if number[0] not in "0+" or len(number.lstrip("+")) < _LEAST or re.fullmatch(r"0\.[0-9]+", written):
            return written
        groups = spoken(number).split() if number[0] == "0" else re.findall(r"\+?[0-9]+", written)
        # With less between the digits the voice runs them together: "zero zero, nine" was heard as "and Po nine", by the
        # user and by Nova's own ears, and of six ways to write them only this one was heard right each time.
        return "; ".join(", ".join(_ALOUD[digit] for digit in group) for group in groups)

    return _WRITTEN.sub(said, text)


def spoken(number: str) -> str:
    """
    A number as it's written to be said, in groups short enough not to be read as thousands.

    Args:
        number: It in its one form.
    """
    if number.startswith("02") and len(number) == 11:
        groups = (3, 4, 4)
    elif re.match(r"01(?:1|[2-9]1)|03|08|09", number) and len(number) == 11:
        groups = (4, 3, 4)
    elif re.match(r"01|07", number) and len(number) == 11:
        groups = (5, 3, 3)
    elif number.startswith("0800") and len(number) == 10:
        groups = (4, 3, 3)
    else:
        return number
    parts, at = [], 0
    for size in groups:
        parts.append(number[at:at + size])
        at += size
    return " ".join(parts)
