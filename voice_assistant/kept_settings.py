"""
Kept Settings Module
An update which changes a shipped default keeps an existing install's settings as they were.

An install has config.yaml's default for every setting its own settings file doesn't name, so
changing a default would change every install which never named it. So where one changes, the
value it shipped with before goes in OLD_DEFAULTS, and as the brain starts, keep_old_defaults
writes that value into the install's own settings file - once, and only for an install which
ran before the change - so it goes on as it did, while a new install gets the new default.

Only a setting whose name the version before knows may be written here: the update's take-back
moves only the code back, and that version refuses a name it doesn't know, so it would never start
again. Today's three are names it knows; a new name waits until the update can no longer be taken
back, as clean_check.keep_switched_on does.

An install is taken for one from before by anything saved in its data folder, so a new brain whose
Spotify sign-in was made from the command line before its first start, which leaves its token
there, keeps the old defaults too.

The clean songs switch has a step of its own, clean_check.keep_switched_on, as its evidence is
narrower: the clean songs file showing the check was used, not the install having run.
"""

import json
import logging
import os
import shutil
from typing import Any, Dict, Optional, Tuple

import yaml

from voice_assistant import paths, storage

logger = logging.getLogger(__name__)

# Each setting whose shipped default has changed, to the value it shipped with before.
OLD_DEFAULTS: Dict[Tuple[str, str], Any] = {
    # What's said, and the replies, kept in the logs: on until 1.0.
    ("logging", "log_transcripts"): True,
    # The music player: Spotify until 1.0, none until one is chosen since.
    ("music", "player"): "spotify",
    # Top artists followed on SoulSync each month: 25 until 1.0, none until asked since.
    ("new_music", "follow_top_artists"): 25,
}

# Which of them an install has been through already, in its data folder: {"kept": ["section.name", ...]}.
MARK = "kept_settings.json"

# What's in a data folder before the brain has ever run: the folders setup makes, the logs this
# start has begun, and the mark. Anything else is saved state, so the install ran before.
NOT_STATE = {"logs", "update", MARK}


def ran_before(folder: str) -> bool:
    """Whether an install's data folder holds anything the brain saved as it ran."""
    try:
        return any(entry not in NOT_STATE for entry in os.listdir(folder))
    except FileNotFoundError:
        return False


def keep_old_defaults(config, path: Optional[str] = None, folder: Optional[str] = None,
                      table: Optional[Dict[Tuple[str, str], Any]] = None):
    """
    Keeps an install which ran before a default changed as it was: for each setting in the table
    not yet in the data folder's mark, an install whose data folder holds saved state has the old
    value written into its own settings file, as the settings page writes it, unless that file
    names the setting already; a new install is only marked. Each is marked once taken, so turning
    the setting back to its default on the page later, which takes the line out, is never undone.
    What fails is logged, and nothing is marked, to be tried again at the next start.

    Args:
        config: The running settings, which are changed too.
        path: The install's own settings file, ~/.config/nova/config.yaml unless given.
        folder: The install's data folder, ~/.local/share/nova unless given.
        table: The settings and their old values, OLD_DEFAULTS unless given.
    """
    path = path or paths.CONFIG_FILE
    folder = folder or paths.DATA_DIR
    table = OLD_DEFAULTS if table is None else table
    mark = os.path.join(folder, MARK)
    try:
        found = storage.load_json(mark, {"kept": []})
        kept = found.get("kept") if isinstance(found, dict) else None
        if not isinstance(kept, list):
            raise ValueError("it isn't a list of settings")
    except (OSError, ValueError) as e:
        logger.error(f"Couldn't read {mark}, so settings an update changed aren't kept as they were yet: "
                     f"{type(e).__name__}")
        return
    waiting = {f"{section}.{name}": (section, name) for section, name in table if f"{section}.{name}" not in kept}
    if not waiting:
        return
    if ran_before(folder):
        try:
            with open(path) as file:
                settings = yaml.safe_load(file) or {}
            existed = True
        except FileNotFoundError:
            settings, existed = {}, False
        except (OSError, yaml.YAMLError) as e:
            logger.error(f"Couldn't read {path} to keep settings as they were: {type(e).__name__}")
            return
        if not isinstance(settings, dict) or not all(isinstance(settings.get(section) or {}, dict)
                                                     for section, _ in waiting.values()):
            logger.error(f"Couldn't keep settings as they were: {path} isn't settings as Nova writes them")
            return
        changes = {}
        for section, name in waiting.values():
            if name not in (settings.get(section) or {}):
                changes[(section, name)] = table[(section, name)]
                settings[section] = {**(settings.get(section) or {}), name: table[(section, name)]}
        if changes:
            # The settings page's own header: imported here, as the page imports most of Nova.
            from voice_assistant.settings_page import SETTINGS_HEADER
            try:
                if existed:
                    shutil.copyfile(path, path + ".bak")
                    os.chmod(path + ".bak", 0o600)
                storage.save_text(path, SETTINGS_HEADER + yaml.safe_dump(settings, sort_keys=False, allow_unicode=True))
            except OSError as e:
                logger.error(f"Couldn't keep settings as they were, in {path}: {type(e).__name__}")
                return
            config.apply(changes)
            for (section, name), value in changes.items():
                logger.info(f"{section}.{name} is kept as it was before the update: {json.dumps(value)}")
    try:
        storage.save_json(mark, {"kept": kept + list(waiting)})
    except OSError as e:
        logger.error(f"Couldn't note the settings kept as they were: {type(e).__name__}")
