"""
requirements-dev.txt, the one list of packages the tests need, covers what they import.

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


def _is_ours(name):
    """Whether a module is part of Nova or its tests rather than a package to install."""
    return any((folder / name).is_dir() or (folder / f"{name}.py").is_file() for folder in (ROOT, ROOT / "tests"))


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
    listed, stood_in = _listed(), _stood_in()
    missing = {}
    files = [*ROOT.glob("*.py"), *(ROOT / "voice_assistant").rglob("*.py"), *(ROOT / "tests").rglob("*.py")]
    for path in files:
        for name in _imported_at_the_top(path):
            if (name in sys.stdlib_module_names or _is_ours(name) or name in listed or name in stood_in
                    or COMES_WITH.get(name) in listed):
                continue
            missing.setdefault(name, []).append(str(path.relative_to(ROOT)))
    assert not missing, f"Not in requirements-dev.txt and with no stand-in in conftest.py: {missing}"


def test_the_checks_on_github_and_the_readme_install_from_the_one_list():
    command = "pip install -r requirements-dev.txt"
    assert command in (ROOT / ".github" / "workflows" / "checks.yml").read_text()
    assert command in (ROOT / "README.md").read_text()
