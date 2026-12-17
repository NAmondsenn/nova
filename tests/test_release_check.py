"""
Release Check Test
Runs scripts/release_check.sh, which the release workflow runs before anything is published,
against a scratch origin and a clone of it at a tag, as GitHub's checkout leaves one: it must
let through only a tag Update Nova would move a brain to, newest and after the release before
it on main, and take the notes from that version's section of CHANGELOG.md. The rule for which
tag counts is scripts/update_target.sh's, the updater's own; the tests which need it run once
it is in the tree.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "release_check.sh"
RULE = ROOT / "scripts" / "update_target.sh"
# The updater's rule, which the release check sources rather than repeats.
needs_rule = pytest.mark.skipif(not RULE.exists(), reason="scripts/update_target.sh, the updater's rule, isn't in the tree yet")

GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
           "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid"}
FOOTER = "Nova is installed only from this repository's own address on GitHub, by the steps in its README."


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, text=True,
                          env=GIT_ENV).stdout.strip()


def changelog(*versions):
    """A CHANGELOG.md with a section for each version given, newest first."""
    return "# Changelog\n\n" + "".join(f"## {version}\n\n- What changed in {version}.\n\n" for version in versions)


class World:
    """A seed repository which pushes to a bare origin, as the owner's own clone pushes to GitHub."""

    def __init__(self, tmp_path, with_rule=True):
        self.tmp_path = tmp_path
        self.seed = tmp_path / "seed"
        self.seed.mkdir()
        git(self.seed, "init", "-q", "-b", "main")
        (self.seed / "scripts").mkdir()
        shutil.copy(SCRIPT, self.seed / "scripts" / "release_check.sh")
        # The rule, when the tree has it: the checks before it need nothing from it.
        if with_rule and RULE.exists():
            shutil.copy(RULE, self.seed / "scripts" / "update_target.sh")
        self.origin = tmp_path / "origin.git"
        self.commit("0.9.12", changelog("0.9.12"))
        subprocess.run(["git", "clone", "-q", "--bare", str(self.seed), str(self.origin)], check=True, env=GIT_ENV)
        git(self.seed, "remote", "add", "origin", str(self.origin))

    def commit(self, version, log=None, branch="main"):
        """A commit on the seed's branch, named, whose VERSION says the version given; pushed. Returns it."""
        (self.seed / "VERSION").write_text(version + "\n")
        (self.seed / "CHANGELOG.md").write_text(log if log is not None else changelog(version))
        git(self.seed, "add", "-A")
        git(self.seed, "commit", "-q", "-m", f"Version {version}")
        if self.origin.exists():
            git(self.seed, "push", "-q", "origin", "HEAD:" + branch)
        return git(self.seed, "rev-parse", "HEAD")

    def tag(self, name, commit):
        git(self.seed, "tag", "-f", name, commit)
        git(self.seed, "push", "-q", "-f", "origin", f"refs/tags/{name}")

    def check(self, name, commit, notes_name="notes.md"):
        """The release check as the workflow runs it: in a whole clone of origin at the commit."""
        clone = self.tmp_path / f"clone-{len(list(self.tmp_path.glob('clone-*')))}"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(clone)], check=True, env=GIT_ENV)
        git(clone, "checkout", "-q", "--detach", commit)
        notes = self.tmp_path / notes_name
        process = subprocess.run(["bash", str(clone / "scripts" / "release_check.sh"), name, commit, str(notes)],
                                 capture_output=True, text=True, env=GIT_ENV, cwd=self.tmp_path)
        return process, notes


def refused(process, notes, why):
    assert process.returncode == 1, process.stderr
    assert process.stderr.strip() == "No release was made: " + why
    assert not notes.exists()


# What the check does before it asks the updater's rule, which needs nothing from it.

@pytest.mark.parametrize("name", ["v1.0", "v1.0.0-rc1", "1.0.0", "main", "v1.0.0;touch x", "v1.0.0\nv2.0.0", ""])
def test_a_tag_not_shaped_like_a_release_is_refused_before_anything_is_read(tmp_path, name):
    world = World(tmp_path)
    one = world.commit("1.0.0")
    process, notes = world.check(name, one)
    refused(process, notes, "the tag isn't v and three numbers.")
    assert not (tmp_path / "x").exists()


def test_a_version_with_no_section_in_the_changelog_is_refused_and_says_how_to_put_it_right(tmp_path):
    world = World(tmp_path)
    one = world.commit("1.0.0", changelog("0.9.12"))
    world.tag("v1.0.0", one)
    process, notes = world.check("v1.0.0", one)
    refused(process, notes, "CHANGELOG.md at its commit has no section for 1.0.0, which the release's notes are "
                            "taken from. Add one, headed \"## 1.0.0\", in a commit on main, and tag that commit instead.")


def test_a_section_with_nothing_in_it_counts_as_none(tmp_path):
    world = World(tmp_path)
    one = world.commit("1.0.0", "# Changelog\n\n## 1.0.0\n\n\n## 0.9.12\n\n- Before.\n")
    world.tag("v1.0.0", one)
    process, notes = world.check("v1.0.0", one)
    assert process.returncode == 1 and "has no section for 1.0.0" in process.stderr


def test_a_changelog_heading_for_another_version_beginning_with_the_same_numbers_isnt_taken(tmp_path):
    world = World(tmp_path)
    one = world.commit("1.0.0", "# Changelog\n\n## 1.0.01\n\n- Not this one.\n\n## 1.0.0.1\n\n- Nor this.\n")
    world.tag("v1.0.0", one)
    process, notes = world.check("v1.0.0", one)
    assert process.returncode == 1 and "has no section for 1.0.0" in process.stderr


def test_without_the_updaters_rule_no_release_is_made(tmp_path):
    world = World(tmp_path, with_rule=False)
    one = world.commit("1.0.0")
    world.tag("v1.0.0", one)
    process, notes = world.check("v1.0.0", one)
    refused(process, notes, "this commit has no scripts/update_target.sh, which says which tags Update Nova moves "
                            "a brain to, so whether v1.0.0 is one can't be told.")


def test_a_commit_which_isnt_forty_hex_digits_or_no_notes_file_is_a_mistake_in_the_call(tmp_path):
    world = World(tmp_path)
    one = world.commit("1.0.0")
    for arguments in (["v1.0.0", "HEAD", str(tmp_path / "notes.md")], ["v1.0.0", one, ""], ["v1.0.0", one]):
        process = subprocess.run(["bash", str(SCRIPT), *arguments], capture_output=True, text=True, cwd=tmp_path)
        assert process.returncode == 2 and process.stderr.startswith("Usage: bash scripts/release_check.sh")
    assert not (tmp_path / "notes.md").exists()


# With the updater's rule.

@needs_rule
def test_the_first_release_is_published_with_its_sections_notes_and_the_footer(tmp_path):
    world = World(tmp_path)
    one = world.commit("1.0.0", "# Changelog\n\n## [1.0.0] - 2027-01-04\n\n- The first release.\n- Its second line.\n\n## 0.9.12\n\n- Before.\n")
    world.tag("v1.0.0", one)
    process, notes = world.check("v1.0.0", one)
    assert process.returncode == 0, process.stderr
    assert notes.read_text() == "- The first release.\n- Its second line.\n\n---\n\n" + FOOTER + "\n"
    assert "v1.0.0 is the newest release Update Nova would move a brain to" in process.stdout


@needs_rule
def test_the_check_run_again_for_the_same_tag_says_the_same(tmp_path):
    world = World(tmp_path)
    one = world.commit("1.0.0")
    world.tag("v1.0.0", one)
    first, notes = world.check("v1.0.0", one)
    text = notes.read_text()
    notes.unlink()
    second, notes = world.check("v1.0.0", one)
    assert first.returncode == second.returncode == 0 and notes.read_text() == text


@needs_rule
def test_a_later_release_after_the_one_before_on_main_is_published(tmp_path):
    world = World(tmp_path)
    one = world.commit("1.0.0")
    world.tag("v1.0.0", one)
    two = world.commit("1.1.0")
    world.tag("v1.1.0", two)
    process, notes = world.check("v1.1.0", two)
    assert process.returncode == 0, process.stderr
    assert notes.read_text().startswith("- What changed in 1.1.0.\n")


@needs_rule
@pytest.mark.parametrize("name, version", [("v0.9.13", "0.9.13"), ("v1.01.0", "1.01.0")])
def test_a_tag_the_updater_doesnt_count_as_a_release_is_refused(tmp_path, name, version):
    world = World(tmp_path)
    one = world.commit(version)
    world.tag(name, one)
    process, notes = world.check(name, one)
    refused(process, notes, f"Update Nova wouldn't count {name} as a release: a release is v and three numbers "
                            "written plainly, 1.0.0 or later.")


@needs_rule
def test_a_tag_whose_version_file_says_otherwise_is_refused(tmp_path):
    world = World(tmp_path)
    one = world.commit("1.0.1", changelog("1.0.0", "1.0.1"))
    world.tag("v1.0.0", one)
    process, notes = world.check("v1.0.0", one)
    refused(process, notes, "Update Nova wouldn't count v1.0.0: the VERSION file at its commit doesn't say 1.0.0.")


@needs_rule
def test_a_tag_off_main_is_refused(tmp_path):
    world = World(tmp_path)
    world.commit("1.0.0")
    git(world.seed, "checkout", "-q", "-b", "side")
    side = world.commit("1.1.0", branch="side")
    world.tag("v1.1.0", side)
    process, notes = world.check("v1.1.0", side)
    refused(process, notes, "Update Nova wouldn't count v1.1.0: its commit isn't on main.")


@needs_rule
def test_a_tag_numbered_below_a_release_already_there_is_refused(tmp_path):
    world = World(tmp_path)
    one = world.commit("1.0.0")
    two = world.commit("1.1.0")
    world.tag("v1.1.0", two)
    world.tag("v1.0.0", one)
    process, notes = world.check("v1.0.0", one)
    refused(process, notes, "Update Nova wouldn't move a brain to v1.0.0: v1.1.0 is the newest release it counts, "
                            "and a release's number is higher than every one before it.")


@needs_rule
def test_a_release_which_doesnt_come_after_the_one_before_on_main_is_refused(tmp_path):
    # Both on main through a merge, but the newer number on a commit made beside the older one.
    world = World(tmp_path)
    base = git(world.seed, "rev-parse", "HEAD")
    older = world.commit("1.0.0")
    world.tag("v1.0.0", older)
    git(world.seed, "checkout", "-q", "-b", "beside", base)
    newer = world.commit("1.1.0", branch="beside")
    git(world.seed, "checkout", "-q", "main")
    git(world.seed, "merge", "-q", "--no-ff", "-s", "ours", "-m", "Merge", "beside")
    git(world.seed, "push", "-q", "origin", "main")
    world.tag("v1.1.0", newer)
    process, notes = world.check("v1.1.0", newer)
    refused(process, notes, "the release before it, v1.0.0, isn't in v1.1.0's history on main, so a brain on "
                            "v1.0.0 would never move to it. Tag a commit which comes after v1.0.0.")


@needs_rule
def test_a_tag_moved_on_origin_since_this_run_began_is_refused(tmp_path):
    world = World(tmp_path)
    one = world.commit("1.0.0", changelog("1.0.0"))
    two = world.commit("1.0.0", changelog("1.0.0") + "- And one more thing.\n")
    world.tag("v1.0.0", two)
    process, notes = world.check("v1.0.0", one)
    refused(process, notes, "origin's v1.0.0 is on another commit now than the one this run checked; "
                            "that push started a run of its own.")


@needs_rule
def test_a_tag_deleted_on_origin_since_this_run_began_is_refused(tmp_path):
    world = World(tmp_path)
    one = world.commit("1.0.0")
    process, notes = world.check("v1.0.0", one)
    refused(process, notes, "origin has no tag v1.0.0 now: it was deleted after it was pushed.")
