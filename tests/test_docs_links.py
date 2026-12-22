"""
The docs' links, and the docs Nova's own files name, all lead somewhere.

The README and the pages under docs/ link one another, often to a heading, and the code,
the scripts, the tests and the settings name pages by their path ("see docs/decisions/0040").
A page moved, renamed or cut in two leaves those pointing at nothing, which nobody sees
until a reader follows one. Everything is read as text, from the files as they are here.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
# A page of Nova's own by its address on GitHub, as CHANGELOG.md links them: a release's notes are
# its section word for word, and there a link relative to the file would lead nowhere.
ON_GITHUB = re.compile(r"https://github\.com/NAmondsenn/nova/(?:blob|tree)/main/")
# Folders of the checkout which aren't Nova's own files: git's, the packages, the models,
# what Python and the tests leave behind. Every other folder whose name starts with a dot is
# left out too, as a tool's own, apart from .github.
NOT_OURS = {"venv", "env", "models", "piper", "node_modules", "__pycache__", "data", "logs", "bin"}

# A Markdown link or image, [words](target) or [words](target "title"), and a reference's
# definition, [name]: target. Code spans and fenced blocks are taken out first.
INLINE = re.compile(r"!?\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
DEFINED = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*<?(\S+?)>?(?:\s+\"[^\"]*\")?\s*$", re.MULTILINE)
FENCE = re.compile(r"^ {0,3}(```|~~~).*?^ {0,3}\1[^\n]*$", re.MULTILINE | re.DOTALL)
CODE = re.compile(r"(`+).+?\1", re.DOTALL)
HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)[ \t#]*$", re.MULTILINE)
# An anchor of a page's own, as HTML: <a id="..."> or <a name="...">.
OWN_ANCHOR = re.compile(r"<a\s+(?:id|name)=\"([^\"]+)\"", re.IGNORECASE)
# A page named by its path from the top of the checkout, as any file names one: not part of
# a longer path or an address ("main/docs/..."), though a path climbing to it ("../docs/...") is.
NAMED = re.compile(r"(?<![\w./-])(?:\.\./)*(docs/[\w./-]+?\.(?:md|html))(?![\w-])")


def _ours(path):
    """Whether a file under the checkout is one of Nova's own, not a tool's or a package's."""
    parts = path.relative_to(ROOT).parts[:-1]
    return not any(part in NOT_OURS or (part.startswith(".") and part != ".github") for part in parts)


def _files():
    """Every file of Nova's own, as paths."""
    return sorted(path for path in ROOT.rglob("*") if path.is_file() and _ours(path))


def _pages():
    """The pages at the top, every page under docs/ and the steps beside Home Assistant's own files."""
    return [ROOT / "README.md", ROOT / "CHANGELOG.md", ROOT / "SECURITY.md",
            *sorted((ROOT / "docs").rglob("*.md")), *sorted((ROOT / "home-assistant").rglob("*.md"))]


def _text(path):
    """A file's text, or None for one which isn't text (a sound, a picture)."""
    raw = path.read_bytes()
    if b"\0" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _prose(text):
    """A page with its code taken out: a link written inside code is an example, not a link."""
    return CODE.sub("", FENCE.sub("", text))


def _anchor(heading):
    """The anchor GitHub gives a heading: its words as shown, in lower case, with everything
    but letters, digits, underscores, hyphens and spaces taken out, and each space a hyphen."""
    words = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)
    words = re.sub(r"<[^>]+>", "", words).replace("`", "")
    words = re.sub(r"(\*\*|\*)(\S(?:.*?\S)?)\1", r"\2", words)
    return re.sub(r"[^\w\- ]", "", words.strip().lower()).replace(" ", "-")


def _anchors(page):
    """Every anchor a page has: its headings', the second of a name getting -1 and so on, as
    GitHub numbers them, and any it sets itself."""
    text = FENCE.sub("", page.read_text())
    anchors, seen = set(), {}
    for heading in HEADING.findall(text):
        anchor = _anchor(heading)
        count = seen.get(anchor, 0)
        seen[anchor] = count + 1
        anchors.add(anchor if count == 0 else f"{anchor}-{count}")
    return anchors | set(OWN_ANCHOR.findall(text))


def _links(page):
    """Every link of a page's which leads within the checkout, as written, by a path or by its address on GitHub."""
    text = _prose(page.read_text())
    targets = INLINE.findall(text) + DEFINED.findall(text)
    return [target for target in targets
            if ON_GITHUB.match(target) or not re.match(r"[a-z][a-z0-9+.-]*:", target, re.IGNORECASE)]


def _dead(page, target):
    """What is wrong with one of a page's links, or None if it leads to something there."""
    from_the_top = ON_GITHUB.match(target)
    path, _, anchor = (target[from_the_top.end():] if from_the_top else target).partition("#")
    found = ((ROOT if from_the_top else page.parent) / path).resolve() if path else page
    if found != ROOT and ROOT not in found.parents:
        return "outside the checkout"
    if not found.exists():
        return "no such file"
    if anchor and found.suffix == ".md" and anchor.lower() not in _anchors(found):
        return "no such heading"
    return None


def test_every_link_in_the_readme_and_the_docs_leads_to_a_file_and_heading_there():
    dead = []
    for page in _pages():
        for target in _links(page):
            why = _dead(page, target)
            if why:
                dead.append(f"{page.relative_to(ROOT)}: {target} ({why})")
    if dead:
        pytest.fail("\n".join(dead), pytrace=False)


def test_every_page_a_file_names_by_its_path_is_there():
    dead = set()
    for path in _files():
        text = _text(path)
        for named in NAMED.findall(text or ""):
            if not (ROOT / named).is_file():
                dead.add(f"{path.relative_to(ROOT)}: {named}")
    if dead:
        pytest.fail("\n".join(sorted(dead)), pytrace=False)


def test_a_heading_is_anchored_as_github_anchors_it():
    # The anchors pages link to today, worked out from their headings.
    assert _anchor("The wake word model") == "the-wake-word-model"
    assert _anchor("Home Assistant, for the lights") == "home-assistant-for-the-lights"
    assert _anchor("At an address of your own, through Nginx Proxy Manager") \
        == "at-an-address-of-your-own-through-nginx-proxy-manager"
    assert _anchor("`settings_page.allow` and the **page's** [address](x.md)") == "settings_pageallow-and-the-pages-address"
    assert _anchor("ntfy, for alerts and your phone") == "ntfy-for-alerts-and-your-phone"
