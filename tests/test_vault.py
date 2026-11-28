"""
Vault Test
The brain's own clone of the vault, against real local bare repos (no network).
"""

import os
import subprocess

import pytest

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
    assert kwargs["timeout"] == 60 and "shell" not in kwargs
    assert "-i /nonexistent/key" in kwargs["env"]["GIT_SSH_COMMAND"]
    assert "IdentitiesOnly=yes" in kwargs["env"]["GIT_SSH_COMMAND"]
    assert kwargs["env"]["GIT_TERMINAL_PROMPT"] == "0"
