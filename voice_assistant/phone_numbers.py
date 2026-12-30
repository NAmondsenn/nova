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
# Those of them which are Guernsey's, Jersey's and the Isle of Man's landlines, which cost as a call abroad does.
NOT_THE_UK = ("01481", "01534", "01624")

# What may stand between two digits of one number: a space, a dot, a dash, or a bracket with a space on its other side.
# Not a full stop and a space, or "open from 9 to 5. 0191 ..." would be one number.
_BETWEEN = "(?:[ \u00a0]?[()\\-\u2010-\u2013][ \u00a0(]?|[ \u00a0.])?"
_WRITTEN = re.compile(rf"(?<![\w*#/+])\+?\(?[0-9](?:{_BETWEEN}[0-9])+(?![\w*#/])")
# The least digits of a number which isn't a short one, and the short ones, which are only told by being these.
_LEAST = 9
_SHORT = re.compile(r"999|112|111|101|105|119|116[0-9]{3}|118[0-9]{3}")

# A digit as it's said, and what has the next one said more than once.
_SAID = {"zero": "0", "oh": "0", "o": "0", "nought": "0", "naught": "0", "one": "1", "two": "2", "three": "3", "four": "4",
         "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "hundred": "00"}
_TIMES = {"double": 2, "triple": 3, "treble": 3}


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
    return MAY_CALL.fullmatch(number) is not None and not number.startswith(NOT_THE_UK)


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
