"""
Phone App Module.

Which of Nova's apps for the phone goes with this code, and where it is fetched from. The brain can't
update a phone as it does its other satellites: Android asks the user about every app it installs. So
the brain only says that there is a newer one, and where it is, and he installs it himself.
"""

import logging
import os
import re
from typing import Optional

from voice_assistant import code_version

logger = logging.getLogger(__name__)

# The app's own number, as the file its build reads has it. Nine digits at the most, as Android
# takes no number much longer.
_NUMBER = re.compile(r"^number=([1-9][0-9]{0,8})\s*$", re.MULTILINE)


def newest(project: str) -> Optional[int]:
    """
    The number of the app this code is for, which its release on GitHub is named by.

    Args:
        project: The project's folder.

    Returns:
        E.g. 2, or None if android/app.properties isn't there or has no number in it.
    """
    try:
        with open(os.path.join(project, "android", "app.properties"), encoding="utf-8") as file:
            found = _NUMBER.search(file.read())
    except (OSError, UnicodeDecodeError) as e:
        logger.warning(f"Couldn't read the phone app's number from app.properties: {e}")
        return None
    return int(found.group(1)) if found else None


def link(repository: Optional[str], number: int) -> Optional[str]:
    """
    Where the app of a number is fetched from.

    Args:
        repository: Where Nova's code is published, as the settings have it.
        number: The app's number.

    Returns:
        The address of its file in its release, or None if the repository isn't a plain https
        address. Whether there is such a release isn't looked at: see android/app.properties.
    """
    address = code_version.published(repository)
    return None if address is None else f"{address}/releases/download/phone-{number}/nova-phone.apk"
