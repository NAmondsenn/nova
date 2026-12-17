#!/bin/bash
# Which code an update moves a clone to. Sourced, never run: by scripts/update_brain.sh, which
# the settings page's Update Nova starts, and by update.sh, for an update by hand - so the
# rule is in this one place, and neither has a copy of it.
#
# An install follows releases or every change (updates.follow in its settings). Following
# releases, an update moves to the newest release origin holds: a tag there named v and three
# numbers, 1.0.0 or later, on a commit of origin's main whose VERSION file says the same
# number. Following every change, it moves to the head of origin's main, which is the callers'
# own lines, as they were before releases - nothing here is asked.
#
# The caller sets two lists of words before calling anything here, as update.sh runs both as
# the clone's owner when it is root's run:
#   TARGET_GIT     what runs git in the clone, e.g. (git -C "$project")
#   TARGET_PYTHON  what runs Nova's Python, e.g. ("$python")

# What an install whose settings file has no updates.follow line does: the same as config.yaml's
# own value, so the settings page shows what happens. An install from before releases has no such
# line and goes on as it did; setup.sh writes "releases" for every new one.
FOLLOW_DEFAULT="every_change"

# Where the fetch keeps what origin holds now: its main, and every tag whose name starts with v.
# Not refs/tags, the clone's own, which may hold a tag made here by hand, one from another
# remote, or git's old copy of one since moved or deleted on origin - none of which is a release.
TARGET_REFS="refs/nova/update"

# Said, by whichever caller, when the settings can't be read: nothing is guessed, nothing moves.
CANT_READ_FOLLOW="Nova couldn't read its settings to see which updates to follow."

# Why a shallow clone isn't updated to a release. Arguments: whose code, e.g. "The brain's".
said_shallow() {
    echo "$1 code is a shallow clone, so Nova can't tell which release is newest."
}

# Prints what this install follows, "releases" or "every_change", from its own settings file.
# No file at all is an install with nothing of its own set, which follows the default, with no
# Python asked. Fails, printing nothing, if the file can't be read as settings or says anything
# else - for the caller to refuse the update, never to guess. Arguments: the settings file.
update_follow() {
    if [ ! -e "$1" ]; then
        echo "$FOLLOW_DEFAULT"
        return 0
    fi
    # The file and the default are arguments, never put in the code, so nothing in a path can
    # change what runs. Read as Nova reads it at start: a choice in any case.
    "${TARGET_PYTHON[@]}" -I -c '
import sys
try:
    import yaml
    with open(sys.argv[1]) as file:
        settings = yaml.safe_load(file)
except Exception:
    sys.exit(1)
if settings is None:
    settings = {}
section = settings.get("updates") if isinstance(settings, dict) else False
if section is None:
    section = {}
if not isinstance(section, dict):
    sys.exit(1)
follow = str(section.get("follow", sys.argv[2])).lower()
if follow not in ("releases", "every_change"):
    sys.exit(1)
print(follow)
' "$1" "$FOLLOW_DEFAULT"
}

# Whether the clone has its whole history. A shallow one can't say what is on main or what
# came before what, so it finds no release where the truth is that it is past the newest.
clone_is_whole() {
    [ "$("${TARGET_GIT[@]}" rev-parse --is-shallow-repository 2> /dev/null)" = "false" ]
}

# Fetches origin's main and its v tags into TARGET_REFS, forced and pruned, so what is there
# afterwards is exactly what origin holds now. --no-tags leaves the clone's own tags alone.
fetch_releases() {
    "${TARGET_GIT[@]}" fetch -q --no-tags --prune origin \
        "+refs/heads/main:${TARGET_REFS}/main" "+refs/tags/v*:${TARGET_REFS}/tags/v*"
}

# Whether the release numbered by the three arguments is newer than the newest found so far.
# Compared as numbers, each in turn, so 1.10.0 is newer than 1.9.0.
_newer_release() {
    local IFS=.
    local -a best=($TARGET_NUMBER)
    [ "$1" -ne "${best[0]}" ] && { [ "$1" -gt "${best[0]}" ]; return; }
    [ "$2" -ne "${best[1]}" ] && { [ "$2" -gt "${best[1]}" ]; return; }
    [ "$3" -gt "${best[2]}" ]
}

# Finds the newest release among what fetch_releases brought, and where the clone stands to
# it. Arguments: the commit the clone is on. Sets TARGET_NUMBER and TARGET_COMMIT to the
# newest release's number and commit (both empty if no tag counts) and TARGET_STATE to:
#   none     there is no release
#   current  the clone is on the newest release, or past it: there is nothing to move to
#   newer    the newest release isn't in the clone's history - for the caller to move to, if
#            the clone's commit is an ancestor of it, and otherwise to refuse, as the clone
#            has gone its own way
# A tag which fails a rule is passed over, with a line on standard error saying which rule.
# Fails if what was fetched can't be read.
#
# A tag's name is only ever taken from git's own list, used once it has matched v and three
# numbers, and compared as numbers: no command is built from a name which hasn't matched.
release_target() {
    local from="$1" main refs ref name commit number
    # Each number written the one plain way, with no zero in front, so no two names mean one
    # release; and at most six digits, which bash's arithmetic holds.
    local plain='(0|[1-9][0-9]{0,5})'
    local pattern="^v${plain}\\.${plain}\\.${plain}\$"
    TARGET_STATE="" TARGET_COMMIT="" TARGET_NUMBER=""
    main=$("${TARGET_GIT[@]}" rev-parse --verify -q "${TARGET_REFS}/main^{commit}") || return 1
    refs=$("${TARGET_GIT[@]}" for-each-ref --format='%(refname)' "${TARGET_REFS}/tags/") || return 1
    while IFS= read -r ref; do
        name="${ref#"${TARGET_REFS}/tags/"}"
        [[ "$name" =~ $pattern ]] || continue
        local major="${BASH_REMATCH[1]}" minor="${BASH_REMATCH[2]}" patch="${BASH_REMATCH[3]}"
        # Tags from before 1.0.0 were never releases to update to.
        [ "$major" -ge 1 ] || continue
        if [ -n "$TARGET_NUMBER" ] && ! _newer_release "$major" "$minor" "$patch"; then
            continue
        fi
        number="${major}.${minor}.${patch}"
        if ! commit=$("${TARGET_GIT[@]}" rev-parse --verify -q "${ref}^{commit}"); then
            echo "Passing over ${name}: it names no commit." >&2
            continue
        fi
        if ! "${TARGET_GIT[@]}" merge-base --is-ancestor "$commit" "$main" 2> /dev/null; then
            echo "Passing over ${name}: its commit isn't on main." >&2
            continue
        fi
        if [ "$("${TARGET_GIT[@]}" show "${commit}:VERSION" 2> /dev/null)" != "$number" ]; then
            echo "Passing over ${name}: the VERSION file at its commit doesn't say ${number}." >&2
            continue
        fi
        TARGET_COMMIT="$commit"
        TARGET_NUMBER="$number"
    done <<< "$refs"
    if [ -z "$TARGET_COMMIT" ]; then
        TARGET_STATE="none"
    elif "${TARGET_GIT[@]}" merge-base --is-ancestor "$TARGET_COMMIT" "$from" 2> /dev/null; then
        TARGET_STATE="current"
    else
        TARGET_STATE="newer"
    fi
}
