"""
Vault Test
The brain's own clone of the vault, against real local bare repos (no network).
"""

import base64
import hashlib
import os
import shlex
import subprocess

import pytest

from voice_assistant import vault as vault_module
from voice_assistant.vault import Vault

IDENT = ["-c", "user.name=Him", "-c", "user.email=him@example.com"]


def git(*args, cwd=None):
    return subprocess.run(["git", *IDENT, *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout


def write(folder, name, text):
    path = os.path.join(folder, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


@pytest.fixture
def origin(tmp_path):
    bare = str(tmp_path / "origin.git")
    seed = str(tmp_path / "seed")
    git("init", "--bare", "-q", "-b", "main", bare)
    git("init", "-q", "-b", "main", seed)
    write(seed, "plans/old.md", "# Old")
    write(seed, "notes/other.md", "original")
    git("add", ".", cwd=seed)
    git("commit", "-q", "-m", "Start", cwd=seed)
    git("push", "-q", bare, "main", cwd=seed)
    return bare


@pytest.fixture
def vault_settings(origin):
    return {"repository": origin, "key_file": "/nonexistent/key", "folder": "plans"}


@pytest.fixture
def vault(tmp_path, vault_settings):
    return Vault(str(tmp_path / "vault"), lambda: vault_settings)


@pytest.fixture
def other_clone(tmp_path, origin):
    folder = str(tmp_path / "other")
    git("clone", "-q", origin, folder)
    return folder


def files_in(origin, folder):
    out = git("ls-tree", "--name-only", "main", folder + "/", cwd=origin)
    return {line.split("/", 1)[1] for line in out.split()}


def read_in(origin, path):
    return git("show", f"main:{path}", cwd=origin)


def author_of_last(origin):
    return git("log", "-1", "--format=%an", "main", cwd=origin).strip()


def test_clone_then_save_pushes_only_the_plan(vault, origin):
    assert vault.ensure_clone()
    write(vault.plans_folder, "2026-11-28-garage.md", "# Garage")
    write(vault.folder, "notes/other.md", "changed")
    assert vault.save("2026-11-28-garage.md", "Add plan: Garage")
    assert files_in(origin, "plans") == {"old.md", "2026-11-28-garage.md"}
    assert read_in(origin, "notes/other.md") != "changed"
    assert author_of_last(origin) == "Nova"
    assert vault.last_ok is not None


def test_ensure_clone_replaces_a_half_made_folder(vault):
    write(vault.folder, "junk.txt", "x")
    assert vault.ensure_clone()
    assert os.path.isdir(os.path.join(vault.folder, ".git"))
    assert not os.path.exists(os.path.join(vault.folder, "junk.txt"))


def test_save_rebases_over_his_commit(vault, origin, other_clone):
    assert vault.ensure_clone()
    write(other_clone, "notes/his.md", "his")
    git("add", "notes/his.md", cwd=other_clone)
    git("commit", "-q", "-m", "His note", cwd=other_clone)
    git("push", "-q", cwd=other_clone)
    write(vault.plans_folder, "2026-11-28-garage.md", "# Garage")
    assert vault.save("2026-11-28-garage.md", "Add plan: Garage")
    log = git("log", "--format=%an|%P", "main", cwd=origin).split("\n")
    assert [line.split("|")[0] for line in log if line] == ["Nova", "Him", "Him"]
    assert all(len(line.split("|")[1].split()) <= 1 for line in log if line)
    assert "his.md" in git("ls-tree", "--name-only", "main", "notes/", cwd=origin)


def test_conflict_on_same_name_moves_to_next(vault, origin, other_clone):
    assert vault.ensure_clone()
    write(other_clone, "plans/2026-11-28-garage.md", "# His garage")
    git("add", "plans/2026-11-28-garage.md", cwd=other_clone)
    git("commit", "-q", "-m", "His plan", cwd=other_clone)
    git("push", "-q", cwd=other_clone)
    write(vault.plans_folder, "2026-11-28-garage.md", "# Our garage")
    assert vault.save("2026-11-28-garage.md", "Add plan: Garage")
    assert vault.last_name == "2026-11-28-garage-2.md"
    assert files_in(origin, "plans") == {"old.md", "2026-11-28-garage.md",
                                         "2026-11-28-garage-2.md"}
    assert read_in(origin, "plans/2026-11-28-garage.md") == "# His garage"
    assert read_in(origin, "plans/2026-11-28-garage-2.md") == "# Our garage"


def test_push_fails_keeps_commit_and_reports(vault, origin):
    assert vault.ensure_clone()
    hook = os.path.join(origin, "hooks", "pre-receive")
    write(origin, "hooks/pre-receive", "#!/bin/sh\nexit 1\n")
    os.chmod(hook, 0o755)
    write(vault.plans_folder, "2026-11-28-garage.md", "# Garage")
    assert not vault.save("2026-11-28-garage.md", "Add plan: Garage")
    assert vault.last_error
    assert vault.ahead()
    assert files_in(origin, "plans") == {"old.md"}
    os.remove(hook)
    assert vault.save("2026-11-28-garage.md", "Add plan: Garage")
    assert not vault.ahead()
    assert "2026-11-28-garage.md" in files_in(origin, "plans")


def _empty(tmp_path):
    """A brand-new repository with nothing in it, and a vault cloned from it."""
    empty = str(tmp_path / "empty.git")
    git("init", "--bare", "-q", "-b", "main", empty)
    vault = Vault(str(tmp_path / "vault"), lambda: {"repository": empty, "key_file": "/nonexistent/key"})
    assert vault.ensure_clone()
    return empty, vault


def test_a_brand_new_empty_repository_takes_the_first_plan(tmp_path, caplog):
    # Every pull failed, as there was nothing on the remote to pull, so the push was never
    # tried: "git failed" every ten minutes, for good.
    empty, vault = _empty(tmp_path)
    assert vault.pull()
    # The vault's own lines only: caplog catches every thread's, another test's left running included.
    assert not [record for record in caplog.records if record.name == vault_module.logger.name]

    write(vault.plans_folder, "2026-12-13-garage.md", "# Garage")
    assert vault.save("2026-12-13-garage.md", "Add plan: Garage")
    assert files_in(empty, "plans") == {"2026-12-13-garage.md"}
    assert not vault.ahead()
    # And from then on as any other.
    write(vault.plans_folder, "2026-12-13-shed.md", "# Shed")
    assert vault.save("2026-12-13-shed.md", "Add plan: Shed")
    assert files_in(empty, "plans") == {"2026-12-13-garage.md", "2026-12-13-shed.md"}


@pytest.mark.parametrize("said, reason", [
    # A vault on another host, which Nova has no key for: its own key was never tried, so it wasn't refused.
    ("No ED25519 host key is known for git.example.com and you have requested strict checking.\n"
     "Host key verification failed.\nfatal: Could not read from remote repository.", "the vault's address isn't GitHub's"),
    ("git@github.com: Permission denied (publickey).\nfatal: Could not read from remote repository.", "key refused"),
], ids=["another host", "the key"])
def test_a_vault_which_isnt_on_github_isnt_called_a_refused_key(said, reason):
    assert Vault._reason(said) == reason


def test_a_repository_which_cant_be_reached_still_fails_the_pull(vault, origin, tmp_path):
    # Only a remote seen to have no branches at all counts as nothing to pull.
    assert vault.ensure_clone()
    os.rename(origin, origin + ".gone")
    assert not vault.pull()
    assert vault.last_error == "couldn't reach GitHub"
    empty, new = _empty(tmp_path / "new")
    os.rename(empty, empty + ".gone")
    assert not new.pull()
    assert new.last_error == "couldn't reach GitHub"


def test_an_empty_repository_given_its_first_commit_elsewhere_is_pulled_as_usual(tmp_path):
    empty, vault = _empty(tmp_path)
    seed = str(tmp_path / "seed")
    git("clone", "-q", empty, seed)
    write(seed, "plans/old.md", "# Old")
    git("add", ".", cwd=seed)
    git("commit", "-q", "-m", "Start", cwd=seed)
    git("push", "-q", "origin", "HEAD:main", cwd=seed)

    assert vault.pull()
    assert os.path.isfile(os.path.join(vault.plans_folder, "old.md"))


def test_leftovers_untracked_only(vault):
    assert vault.ensure_clone()
    write(vault.plans_folder, "new.md", "# New")
    write(vault.plans_folder, "old.md", "# Old edited")
    write(vault.plans_folder, "sub/deep.md", "# Deep")
    write(vault.plans_folder, "note.txt", "x")
    assert vault.leftovers() == ["new.md"]


def test_not_set_up_does_nothing(tmp_path):
    calls = []
    vault = Vault(str(tmp_path / "vault"), lambda: {"repository": "", "key_file": "k",
                                                    "folder": "plans"},
                  run=lambda *a, **k: calls.append(a))
    assert not vault.set_up
    assert not vault.ensure_clone()
    assert not vault.pull()
    assert not vault.save("x.md", "m")
    assert vault.leftovers() == [] and not vault.ahead()
    assert calls == []


def test_folder_setting_cannot_escape(tmp_path, vault_settings):
    for bad in ("../x", "..", "a/b", "", "/etc"):
        vault = Vault(str(tmp_path / "v"), lambda bad=bad: {**vault_settings, "folder": bad})
        assert vault.plans_folder == os.path.join(str(tmp_path / "v"), "plans")
    vault = Vault(str(tmp_path / "v"), lambda: {**vault_settings, "folder": "ideas"})
    assert vault.plans_folder.endswith("/ideas")


def test_save_refuses_a_name_that_is_not_plain(vault):
    assert vault.ensure_clone()
    assert not vault.save("../notes/other.md", "m")
    assert not vault.save("a/b.md", "m")
    assert not vault.save("..", "m")


def test_git_timeout_is_a_failure(tmp_path, vault_settings):
    def run(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 60)

    vault = Vault(str(tmp_path / "vault"), lambda: vault_settings, run=run)
    assert not vault.ensure_clone()
    assert vault.last_error == "git took too long"


def test_every_git_call_has_the_key_and_a_timeout(tmp_path, vault_settings):
    seen = []

    def run(args, **kwargs):
        seen.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0, "", "")

    vault = Vault(str(tmp_path / "vault"), lambda: vault_settings, run=run)
    vault.ensure_clone()
    args, kwargs = seen[0]
    # The clone alone may take longer: a whole vault can be slow to fetch.
    assert "clone" in args and kwargs["timeout"] == 300 and "shell" not in kwargs
    os.makedirs(os.path.join(vault.folder, ".git"))
    vault.pull()
    assert len(seen) > 1 and all(kwargs["timeout"] == 60 for _, kwargs in seen[1:])
    assert "-i /nonexistent/key" in kwargs["env"]["GIT_SSH_COMMAND"]
    assert "IdentitiesOnly=yes" in kwargs["env"]["GIT_SSH_COMMAND"]
    assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"


def test_key_and_known_hosts_paths_are_quoted(tmp_path, vault_settings):
    seen = []

    def run(args, **kwargs):
        seen.append(kwargs["env"]["GIT_SSH_COMMAND"])
        return subprocess.CompletedProcess(args, 0, "", "")

    settings = {**vault_settings, "key_file": "/my keys/key; touch x"}
    Vault(str(tmp_path / "a vault"), lambda: settings, run=run).ensure_clone()
    assert f"-i {shlex.quote('/my keys/key; touch x')} " in seen[0]
    assert f"-o UserKnownHostsFile={shlex.quote(vault_module.KNOWN_HOSTS)} " in seen[0]


def test_githubs_host_key_is_pinned_from_the_shipped_file(tmp_path, vault_settings):
    seen = []

    def run(args, **kwargs):
        seen.append(kwargs["env"]["GIT_SSH_COMMAND"])
        return subprocess.CompletedProcess(args, 0, "", "")

    Vault(str(tmp_path / "vault"), lambda: vault_settings, run=run).ensure_clone()
    words = shlex.split(seen[0])
    assert f"UserKnownHostsFile={vault_module.KNOWN_HOSTS}" in words
    assert "StrictHostKeyChecking=yes" in words
    assert not any("accept-new" in word for word in words)
    # Nothing learnt on first use: no known_hosts of the clone's own is named.
    assert not any("vault-known_hosts" in word for word in words)
    assert os.path.isfile(vault_module.KNOWN_HOSTS)


def test_the_shipped_host_keys_are_githubs_published_ones():
    # GitHub's published fingerprints, as on api.github.com/meta and its docs.
    published = {"ssh-ed25519": "+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU",
                 "ecdsa-sha2-nistp256": "p2QAMXNIC1TJYWeIOttrVc98/R1BUFWu3/LiyKgUfQM",
                 "ssh-rsa": "uNiVztksCsDhcc0u9e8BujQXVUpKZIDTMczCvj3tD2s"}
    with open(vault_module.KNOWN_HOSTS) as f:
        lines = [line.split() for line in f.read().splitlines() if line.strip()]
    found = {}
    for host, kind, key in lines:
        assert host == "github.com"
        digest = hashlib.sha256(base64.b64decode(key)).digest()
        found[kind] = base64.b64encode(digest).decode().rstrip("=")
    assert len(lines) == 3 and found == published


def failing(fail, wrapped=subprocess.run):
    """A run which gives fail(count of this git command, command) a chance to fake a result."""
    counts = {}

    def run(command, **kwargs):
        word = next((a for a in command if a in ("pull", "push")), "")
        counts[word] = counts.get(word, 0) + 1
        fake = fail(word, counts[word])
        return fake or wrapped(command, **kwargs)

    return run, counts


def test_failed_retry_after_rename_still_names_the_new_file(tmp_path, vault_settings, origin,
                                                            other_clone):
    def fail(word, count):
        if word == "pull" and count == 3:
            return subprocess.CompletedProcess([], 1, "", "fatal: unable to access")

    run, _ = failing(fail)
    vault = Vault(str(tmp_path / "vault"), lambda: vault_settings, run=run)
    assert vault.ensure_clone()
    write(other_clone, "plans/2026-11-28-garage.md", "# His garage")
    git("add", "plans/2026-11-28-garage.md", cwd=other_clone)
    git("commit", "-q", "-m", "His plan", cwd=other_clone)
    git("push", "-q", cwd=other_clone)
    write(vault.plans_folder, "2026-11-28-garage.md", "# Our garage")
    assert not vault.save("2026-11-28-garage.md", "Add plan: Garage")
    assert vault.last_name == "2026-11-28-garage-2.md"


def test_push_retried_only_when_the_remote_moved(tmp_path, vault_settings, origin):
    def refuse(text):
        def fail(word, count):
            if word == "push" and count == 1:
                return subprocess.CompletedProcess([], 1, "", text)
        return fail

    run, counts = failing(refuse("! [rejected] main -> main (fetch first)"))
    vault = Vault(str(tmp_path / "v1"), lambda: vault_settings, run=run)
    assert vault.ensure_clone()
    write(vault.plans_folder, "2026-11-28-a.md", "# A")
    assert vault.save("2026-11-28-a.md", "Add plan: A")
    assert counts["push"] == 2

    run, counts = failing(refuse("! [remote rejected] main -> main (pre-receive hook declined)"))
    vault = Vault(str(tmp_path / "v2"), lambda: vault_settings, run=run)
    assert vault.ensure_clone()
    write(vault.plans_folder, "2026-11-28-b.md", "# B")
    assert not vault.save("2026-11-28-b.md", "Add plan: B")
    assert counts["push"] == 1
    assert vault.last_error == "git failed"


def test_parked_plan_comes_back_as_a_leftover(vault):
    assert vault.ensure_clone()
    write(vault.plans_folder, "2026-11-28-garage.md.moving", "# Garage")
    assert vault.leftovers() == ["2026-11-28-garage.md"]
    assert os.path.exists(os.path.join(vault.plans_folder, "2026-11-28-garage.md"))
    write(vault.plans_folder, "2026-11-28-garage.md.moving", "# Another")
    assert vault.leftovers() == ["2026-11-28-garage-2.md", "2026-11-28-garage.md"]


def test_plan_is_put_back_if_the_rename_breaks(vault, monkeypatch):
    assert vault.ensure_clone()
    write(vault.plans_folder, "2026-11-28-garage.md", "# Garage")
    assert vault._commit("2026-11-28-garage.md", "Add plan: Garage")

    def boom(name):
        raise RuntimeError("boom")

    monkeypatch.setattr(vault, "_free", boom)
    assert vault.rename_on_conflict("2026-11-28-garage.md") == ""
    assert os.listdir(vault.plans_folder).count("2026-11-28-garage.md") == 1
    assert not [n for n in os.listdir(vault.plans_folder) if n.endswith(".moving")]


def test_ahead_names_and_push(vault, origin):
    assert vault.ensure_clone()
    hook = os.path.join(origin, "hooks", "pre-receive")
    write(origin, "hooks/pre-receive", "#!/bin/sh\nexit 1\n")
    os.chmod(hook, 0o755)
    write(vault.plans_folder, "2026-11-28-garage.md", "# Garage")
    assert not vault.save("2026-11-28-garage.md", "Add plan: Garage")
    # A commit of something else ahead too, which isn't a plan.
    write(vault.folder, "notes/other.md", "changed")
    git("add", "notes/other.md", cwd=vault.folder)
    git("commit", "-q", "-m", "Other", cwd=vault.folder)
    assert vault.ahead_names() == ["2026-11-28-garage.md"]
    assert not vault.push()
    assert vault.last_error
    os.remove(hook)
    assert vault.push()
    assert vault.last_ok is not None
    assert not vault.ahead() and vault.ahead_names() == []
    assert "2026-11-28-garage.md" in files_in(origin, "plans")


def test_push_and_ahead_names_not_set_up(tmp_path):
    vault = Vault(str(tmp_path / "vault"), lambda: {})
    assert not vault.push()
    assert vault.ahead_names() == []


def test_a_failed_git_call_logs_no_commit_subject(tmp_path, vault_settings, caplog):
    # On a rebase conflict git names the commit it couldn't apply, title and all.
    def fail(word, count):
        if word == "pull":
            return subprocess.CompletedProcess(
                [], 1, "", "error: could not apply 1a2b3c4... Add plan: Shed roof\n"
                           "CONFLICT (add/add): Merge conflict in plans/2026-11-28-shed-roof.md")

    run, _ = failing(fail)
    vault = Vault(str(tmp_path / "vault"), lambda: vault_settings, run=run)
    assert vault.ensure_clone()
    caplog.set_level("DEBUG")
    assert not vault.pull()
    assert "git pull failed" in caplog.text and "pull conflict" in caplog.text
    assert "Shed roof" not in caplog.text and "could not apply" not in caplog.text
    assert "shed-roof" not in caplog.text


def test_a_changed_repository_setting_is_used_by_an_existing_clone(tmp_path, vault_settings,
                                                                    vault, origin):
    assert vault.ensure_clone()
    moved = str(tmp_path / "moved.git")
    git("clone", "--bare", "-q", origin, moved)
    vault_settings["repository"] = moved
    # Saved straight away, with no new ensure_clone() first.
    write(vault.plans_folder, "2026-11-28-garage.md", "# Garage")
    assert vault.save("2026-11-28-garage.md", "Add plan: Garage")
    assert "2026-11-28-garage.md" in files_in(moved, "plans")
    assert "2026-11-28-garage.md" not in files_in(origin, "plans")
