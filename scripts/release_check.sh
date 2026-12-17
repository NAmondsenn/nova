#!/bin/bash
# Says whether a tag just pushed to GitHub may be published as a release of Nova, and if it may,
# writes the release's notes. Run by .github/workflows/release.yml, with a token which can only
# read, in a whole clone of the repository at the tag's commit:
#
#   bash scripts/release_check.sh <tag> <commit> <notes file>
#
# A release is made only of a tag Update Nova would move a brain to. Which tags those are is
# scripts/update_target.sh's to say - the rule the updater itself sources - so the release and
# the updater can never disagree, and the rule isn't written here a second time. A tag also has
# to be the newest release, and on a commit which comes after the release before it, so that a
# brain on any earlier release moves to it.
#
# The notes are the version's section of CHANGELOG.md at the tag's commit, under a heading
# "## " and the number (1.0.0, v1.0.0 or [1.0.0], with anything after it, a date say), up to
# the next "## ", and a last line saying where Nova is installed from: nothing is attached to a
# release, as Nova is installed from its source.
#
# When the tag is not one to publish, it says why in one line, exits 1 and writes nothing.

set -euo pipefail

FOOTER="Nova is installed only from this repository's own address on GitHub, by the steps in its README."

refuse() {
    echo "No release was made: $1" >&2
    exit 1
}

tag="${1:-}"
commit="${2:-}"
notes="${3:-}"
# A tag's name is anyone's who can push one, so nothing is done with it until it has the shape
# of a release's. Which names of that shape count is the updater's rule's to say, below.
if ! [[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    refuse "the tag isn't v and three numbers."
fi
if ! [[ "$commit" =~ ^[0-9a-f]{40}$ ]] || [ -z "$notes" ]; then
    echo "Usage: bash scripts/release_check.sh <tag> <commit> <notes file>" >&2
    exit 2
fi
number="${tag#v}"
project="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# The version's section, from its first line which isn't blank. awk reads to the end, rather
# than stopping at the next heading, so git is never cut off part way and taken for a failure.
section=$(git -C "$project" show "${commit}:CHANGELOG.md" 2> /dev/null | awk -v number="$number" '
    /^## / {
        if (found) {
            done = 1
        } else {
            heading = substr($0, 4)
            sub(/^\[/, "", heading)
            sub(/^v/, "", heading)
            after = substr(heading, length(number) + 1, 1)
            if (substr(heading, 1, length(number)) == number && after !~ /[0-9.]/) found = 1
        }
        next
    }
    found && !done && (started || NF) { started = 1; print }
') || section=""
if [ -z "${section//[[:space:]]/}" ]; then
    refuse "CHANGELOG.md at its commit has no section for ${number}, which the release's notes are taken from. Add one, headed \"## ${number}\", in a commit on main, and tag that commit instead."
fi

if [ ! -f "$project/scripts/update_target.sh" ]; then
    refuse "this commit has no scripts/update_target.sh, which says which tags Update Nova moves a brain to, so whether ${tag} is one can't be told."
fi
# shellcheck source=update_target.sh
. "$project/scripts/update_target.sh"
TARGET_GIT=(git -C "$project")
# Only update_follow asks Nova's Python, and nothing here calls it.
TARGET_PYTHON=(false)

# What origin holds now, as the updater fetches it at a press.
fetch_releases || refuse "origin's main and tags couldn't be fetched."
fetched=$("${TARGET_GIT[@]}" rev-parse --verify -q "${TARGET_REFS}/tags/${tag}^{commit}") \
    || refuse "origin has no tag ${tag} now: it was deleted after it was pushed."
if [ "$fetched" != "$commit" ]; then
    refuse "origin's ${tag} is on another commit now than the one this run checked; that push started a run of its own."
fi

# The newest release the updater would count. It must be this tag. A tag the rule passes over
# is said, by the updater, on standard error, with the rule it failed.
passed_over=$(mktemp)
trap 'rm -f "$passed_over"' EXIT
release_target "$commit" 2> "$passed_over" || refuse "what was fetched from origin couldn't be read."
if [ "$TARGET_COMMIT" != "$commit" ] || [ "$TARGET_NUMBER" != "$number" ]; then
    why=$(grep -F "Passing over ${tag}: " "$passed_over" | head -n 1) || why=""
    if [ -n "$why" ]; then
        refuse "Update Nova wouldn't count ${tag}: ${why#"Passing over ${tag}: "}"
    elif [ -n "$TARGET_NUMBER" ]; then
        refuse "Update Nova wouldn't move a brain to ${tag}: v${TARGET_NUMBER} is the newest release it counts, and a release's number is higher than every one before it."
    fi
    refuse "Update Nova wouldn't count ${tag} as a release: a release is v and three numbers written plainly, 1.0.0 or later."
fi

# The release before it, found the same way with this tag left out, must be in its history: a
# brain on it moves only forward along main.
"${TARGET_GIT[@]}" update-ref -d "${TARGET_REFS}/tags/${tag}"
release_target "$commit" 2> /dev/null || refuse "what was fetched from origin couldn't be read."
if [ "$TARGET_STATE" = "newer" ]; then
    refuse "the release before it, v${TARGET_NUMBER}, isn't in ${tag}'s history on main, so a brain on v${TARGET_NUMBER} would never move to it. Tag a commit which comes after v${TARGET_NUMBER}."
fi

printf '%s\n\n---\n\n%s\n' "$section" "$FOOTER" > "$notes"
echo "${tag} is the newest release Update Nova would move a brain to, after the one before it on main; its notes are CHANGELOG.md's section for ${number}."
