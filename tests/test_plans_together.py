"""
Plans Together Test
A marked conversation from start to end with the real pieces joined as the brain joins them:
OpenConversation hands its turns and its end to Plans, which saves through a real Vault to a
local bare repo (no network). Only the write-up is faked.
"""

import os
import subprocess

from voice_assistant.open_conversation import OpenConversation
from voice_assistant.plans import Plans
from voice_assistant.vault import Vault

IDENT = ["-c", "user.name=Him", "-c", "user.email=him@example.com"]

# How long the writer may take over the whole conversation before the test counts it stuck.
WAIT = 30


def git(*args, cwd=None):
    return subprocess.run(["git", *IDENT, *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout


def make_origin(tmp_path):
    bare = str(tmp_path / "origin.git")
    seed = str(tmp_path / "seed")
    git("init", "--bare", "-q", "-b", "main", bare)
    git("init", "-q", "-b", "main", seed)
    os.makedirs(os.path.join(seed, "notes"))
    with open(os.path.join(seed, "notes", "other.md"), "w") as f:
        f.write("original")
    git("add", ".", cwd=seed)
    git("commit", "-q", "-m", "Start", cwd=seed)
    git("push", "-q", bare, "main", cwd=seed)
    return bare


def test_a_marked_conversation_lands_in_the_vault_as_one_plan_commit(tmp_path):
    origin = make_origin(tmp_path)
    start = git("rev-parse", "main", cwd=origin).strip()
    settings = {"enabled": True, "repository": origin, "key_file": "/nonexistent/key",
                "folder": "plans"}
    written = []

    def write_up(exchanges, previous):
        written.append(len(exchanges))
        return "Garage shelving", f"## Goal\nShelves, from {len(exchanges)} turns."

    told = []
    plans = Plans(Vault(str(tmp_path / "vault"), lambda: settings),
                  str(tmp_path / "vault-waiting"), write_up=write_up,
                  settings=lambda: settings, tell=told.append)
    conversation = OpenConversation(lambda: {}, answered=plans.answered, ended=plans.ended)
    plans.start()
    try:
        assert conversation.start("kitchen") == "started"
        assert plans.mark("kitchen") == "started"
        conversation.answered("Shelves for the garage", "How many?", "a-model", "kitchen")
        conversation.answered("Three, in oak", "Noted.", "a-model", "kitchen")
        assert conversation.end("said", "kitchen")
        assert plans.wait_idle(WAIT)
    finally:
        plans.stop()

    commits = git("rev-list", f"{start}..main", cwd=origin).split()
    assert len(commits) == 1
    assert git("log", "-1", "--format=%s", "main", cwd=origin).strip() == \
        "Add plan: Garage shelving"
    changed = git("diff", "--name-only", start, "main", cwd=origin).split()
    assert len(changed) == 1 and changed[0].startswith("plans/") \
        and changed[0].endswith("-garage-shelving.md")
    text = git("show", f"main:{changed[0]}", cwd=origin)
    assert "Shelves, from 2 turns." in text
    assert written and written[-1] == 2
    assert told == []
