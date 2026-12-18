"""
requirements-dev.txt, the one list of packages the tests need, covers what they import
as they load.

GitHub's checks install only that file, while the Pi and the brain have every package,
so one missing from it shows nowhere but on GitHub: from 21 November 2026 the checks
there failed at every push for want of cryptography and httpx.
"""

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Where a package isn't imported by the name it's installed by.
IMPORTED_AS = {"PyYAML": "yaml", "python-dotenv": "dotenv"}
# Installed along with another package, so never listed itself.
COMES_WITH = {"urllib3": "requests"}
# Stood in for by conftest.py, but not well enough: test_plan_writing.py builds anthropic's
# own connection error, which the stand-in can't.
REAL_ONE_NEEDED = {"anthropic"}


def _listed():
    """The names the packages in requirements-dev.txt are imported by."""
    names = set()
    for line in (ROOT / "requirements-dev.txt").read_text().splitlines():
        name = re.split(r"[=<>~!\[; ]", line.strip(), maxsplit=1)[0]
        if name and not name.startswith("#"):
            names.add(IMPORTED_AS.get(name, name))
    return names


def _stood_in():
    """The packages conftest.py registers a stand-in for when they aren't installed."""
    return set(re.findall(r'_module_missing\("(\w+)"\)', (ROOT / "tests" / "conftest.py").read_text()))


def _files():
    """Nova's code, its tests, and the scripts, some of which the tests load as they're collected."""
    return [*ROOT.glob("*.py"), *(path for folder in ("voice_assistant", "tests", "scripts")
                                  for path in (ROOT / folder).rglob("*.py"))]


def _imported_at_the_top(path):
    """The modules a file imports as it's loaded, which is when a missing one stops pytest."""
    names = set()
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    return names


def test_every_package_the_tests_import_is_listed_or_stood_in_for():
    listed, stood_in, files = _listed(), _stood_in(), _files()
    # The tests' and scripts' own modules, which they import by a bare name. Not those inside
    # voice_assistant, which are only ever imported through it: one could share a package's name.
    ours = {path.stem for path in files if ROOT / "voice_assistant" not in path.parents}
    missing = {}
    for path in files:
        for name in _imported_at_the_top(path):
            if (name in sys.stdlib_module_names or name in ours or (ROOT / name).is_dir() or name in listed
                    or name in stood_in or COMES_WITH.get(name) in listed):
                continue
            missing.setdefault(name, []).append(str(path.relative_to(ROOT)))
    assert not missing, f"Not in requirements-dev.txt and with no stand-in in conftest.py: {missing}"
    assert REAL_ONE_NEEDED <= listed, f"Not in requirements-dev.txt: {REAL_ONE_NEEDED - listed}"


def test_the_checks_on_github_and_the_development_guide_install_from_the_one_list():
    command = "pip install -r requirements-dev.txt"
    assert command in (ROOT / ".github" / "workflows" / "checks.yml").read_text()
    assert command in (ROOT / "docs" / "development.md").read_text()
