"""Tests for finding which commit the code on this machine is, and how it can be updated."""

import subprocess

from voice_assistant import code_version

COMMIT = "c" * 40


def _git(folder, *args):
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
                        "GIT_COMMITTER_DATE": "2026-11-26T12:00:00", "PATH": "/usr/bin:/bin"})


def _repository(folder):
    """Makes a git repository with one commit, returning its HEAD."""
    _git(folder, "init", "-q")
    (folder / "file").write_text("x")
    _git(folder, "add", "file")
    _git(folder, "commit", "-q", "-m", "first")
    return subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()


def test_a_commit_file_wins_over_git(tmp_path):
    _repository(tmp_path)
    (tmp_path / "COMMIT").write_text(COMMIT + "\n")
    assert code_version.running_version(str(tmp_path)) == COMMIT


def test_a_repository_gives_its_head(tmp_path):
    head = _repository(tmp_path)
    assert code_version.running_version(str(tmp_path)) == head


def test_neither_commit_file_nor_git_gives_none(tmp_path):
    assert code_version.running_version(str(tmp_path)) is None


def test_a_commit_file_holding_junk_falls_back_to_git(tmp_path):
    head = _repository(tmp_path)
    (tmp_path / "COMMIT").write_text("not a commit\n")
    assert code_version.running_version(str(tmp_path)) == head
    (tmp_path / "COMMIT").write_text("C" * 40)
    assert code_version.running_version(str(tmp_path)) == head


def test_a_version_holds_itself_and_whatever_it_came_after(tmp_path):
    first = _repository(tmp_path)
    _git(tmp_path, "checkout", "-q", "-b", "aside")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "aside")
    aside = code_version.running_version(str(tmp_path))
    _git(tmp_path, "checkout", "-q", "-")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "second")
    second = code_version.running_version(str(tmp_path))
    held = {(version, commit): code_version.holds(str(tmp_path), version, commit)
            for version in (first, second, aside) for commit in (first, second, aside)}
    assert {pair for pair, holds in held.items() if holds} == {
        (first, first), (second, first), (second, second), (aside, first), (aside, aside)}
    # Nothing is held by what isn't known.
    assert not code_version.holds(str(tmp_path), None, first) and not code_version.holds(str(tmp_path), first, None)
    assert not code_version.holds(str(tmp_path), COMMIT, first)
    assert not code_version.holds(str(tmp_path), first, "--all")


def test_the_update_format_is_bundle_with_a_git_folder_and_none_on_linux_without(tmp_path):
    assert code_version.update_format(str(tmp_path)) is None
    (tmp_path / "COMMIT").write_text(COMMIT)
    # A COMMIT file alone only means a zip install on Windows.
    assert code_version.update_format(str(tmp_path)) is None
    (tmp_path / ".git").mkdir()
    assert code_version.update_format(str(tmp_path)) == "bundle"


def test_the_update_format_is_zip_on_windows_with_a_commit_file(tmp_path, monkeypatch):
    monkeypatch.setattr(code_version.sys, "platform", "win32")
    assert code_version.update_format(str(tmp_path)) is None
    (tmp_path / "COMMIT").write_text(COMMIT)
    assert code_version.update_format(str(tmp_path)) == "zip"


def test_a_mac_install_with_a_commit_file_takes_a_zip(tmp_path, monkeypatch):
    monkeypatch.setattr(code_version.sys, "platform", "darwin")
    (tmp_path / "COMMIT").write_text(COMMIT)
    assert code_version.update_format(str(tmp_path)) == "zip"


def test_a_git_checkout_on_a_mac_takes_nothing(tmp_path, monkeypatch):
    # A bundle is installed with systemd-run, which a Mac hasn't; it installs only zips.
    monkeypatch.setattr(code_version.sys, "platform", "darwin")
    (tmp_path / ".git").mkdir()
    assert code_version.update_format(str(tmp_path)) is None
    (tmp_path / "COMMIT").write_text(COMMIT)
    assert code_version.update_format(str(tmp_path)) is None


def test_a_mac_without_a_commit_file_takes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(code_version.sys, "platform", "darwin")
    assert code_version.update_format(str(tmp_path)) is None


def test_the_commit_date(tmp_path):
    head = _repository(tmp_path)
    assert code_version.commit_date(str(tmp_path), head) == "2026-11-26"
    assert code_version.commit_date(str(tmp_path), COMMIT) is None
    assert code_version.commit_date(str(tmp_path), None) is None


def test_where_the_code_is_published_is_a_plain_https_address_or_none():
    for written in ("https://github.com/example/nova", " https://github.com/example/nova.git ",
                    "https://github.com/example/nova/"):
        assert code_version.published(written) == "https://github.com/example/nova"
    for written in (None, 7, "", "http://github.com/example/nova", "https://github.com", "https://github.com/a/../b",
                    "https://someone@github.com/example/nova", "https://github.com/example/nova; reboot"):
        assert code_version.published(written) is None


def test_short_is_seven_characters_or_unknown():
    assert code_version.short(COMMIT) == "ccccccc"
    assert code_version.short(None) == "unknown"


def _commit_version(folder, text):
    """Commits a VERSION file with this text, returning the new HEAD."""
    (folder / "VERSION").write_text(text)
    _git(folder, "add", "VERSION")
    _git(folder, "commit", "-q", "-m", "version")
    return subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()


def test_the_release_is_the_version_file_at_that_commit(tmp_path):
    before = _repository(tmp_path)
    first = _commit_version(tmp_path, "0.9.0\n")
    second = _commit_version(tmp_path, "0.10.2\n")
    assert code_version.release(str(tmp_path), first) == "0.9.0"
    assert code_version.release(str(tmp_path), second) == "0.10.2"
    # Before VERSION existed, and a commit this checkout doesn't have, and none at all.
    assert code_version.release(str(tmp_path), before) is None
    assert code_version.release(str(tmp_path), COMMIT) is None
    assert code_version.release(str(tmp_path), None) is None


def test_a_version_file_which_is_not_a_plain_release_is_no_release(tmp_path):
    _repository(tmp_path)
    for junk in ("", "1.0\n", "v1.0.0\n", "1.0.0-beta\n", "1.0.0\n2.0.0\n", "hello\n"):
        head = _commit_version(tmp_path, junk)
        assert code_version.release(str(tmp_path), head) is None, junk


def _head(folder):
    return subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()


def test_a_commit_which_is_exactly_its_releases_tag_says_the_tag(tmp_path):
    _repository(tmp_path)
    release = _commit_version(tmp_path, "1.0.1\n")
    # No tag yet: the release is known, but nothing says this commit is it.
    assert code_version.release_tag(str(tmp_path), release) is None
    # A tag of the clone's own, as a fresh clone of a release has, and an annotated one.
    _git(tmp_path, "tag", "v1.0.1")
    assert code_version.release_tag(str(tmp_path), release) == "v1.0.1"
    _git(tmp_path, "tag", "-d", "v1.0.1")
    _git(tmp_path, "tag", "-a", "-m", "the release", "v1.0.1")
    assert code_version.release_tag(str(tmp_path), release) == "v1.0.1"
    # A commit after the release still says 1.0.1 in its VERSION file, and is not the release.
    (tmp_path / "file").write_text("y")
    _git(tmp_path, "commit", "-q", "-a", "-m", "work since")
    after = _head(tmp_path)
    assert code_version.release(str(tmp_path), after) == "1.0.1"
    assert code_version.release_tag(str(tmp_path), after) is None
    # A commit this clone doesn't have, and none.
    assert code_version.release_tag(str(tmp_path), COMMIT) is None
    assert code_version.release_tag(str(tmp_path), None) is None


def test_a_tag_origin_had_at_the_last_update_counts_as_the_clones_own_does(tmp_path):
    _repository(tmp_path)
    release = _commit_version(tmp_path, "1.0.1\n")
    # Where Update Nova keeps what origin held (scripts/update_target.sh), with no tag in the clone itself.
    _git(tmp_path, "update-ref", "refs/nova/update/tags/v1.0.1", release)
    assert code_version.release_tag(str(tmp_path), release) == "v1.0.1"


def test_a_tag_which_names_another_release_or_another_commit_is_not_this_commits(tmp_path):
    first = _repository(tmp_path)
    release = _commit_version(tmp_path, "1.0.1\n")
    # A tag for another number on this commit, and this number's tag on another commit.
    _git(tmp_path, "tag", "v1.0.2")
    assert code_version.release_tag(str(tmp_path), release) is None
    _git(tmp_path, "tag", "v1.0.1", first)
    assert code_version.release_tag(str(tmp_path), release) is None
