"""
Mac Identity Test
Checks that the id Nova's Mac app goes by is read from the Nova.app installed on the Mac, never
taken from the code, that it is the one new installs get only where there is no Nova.app to
read, and that the LaunchAgents' labels and Nova's own bundle id (which keeps it out of its own
lists of apps) all follow it. The scripts name the same id, once.
"""

import os
import plistlib
import re
import subprocess
import sys

import pytest

from voice_assistant import mac_identity

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAC = os.path.join(ROOT, "scripts", "mac")

# An id which isn't the one new installs get: a Mac installed under another.
OTHER = "org.example.nova"


def make_app(folder, bundle_id) -> str:
    """A Nova.app in the folder whose Info.plist gives this id; returns the bundle's path."""
    bundle = folder / "Applications" / "Nova.app"
    (bundle / "Contents").mkdir(parents=True)
    with open(bundle / "Contents" / "Info.plist", "wb") as file:
        plistlib.dump({"CFBundleIdentifier": bundle_id, "CFBundleName": "Nova"}, file)
    return str(bundle)


def test_a_mac_goes_by_the_id_its_own_nova_app_carries(tmp_path):
    bundle = make_app(tmp_path, OTHER)
    assert mac_identity.installed_id(bundle) == OTHER
    assert mac_identity.id_in_use(system="darwin", bundle=bundle) == OTHER
    assert mac_identity.agents(OTHER) == (OTHER, OTHER + ".start", OTHER + ".update")


def test_with_no_nova_app_to_read_the_id_is_the_one_new_installs_get(tmp_path):
    missing = str(tmp_path / "Applications" / "Nova.app")
    assert mac_identity.installed_id(missing) is None
    assert mac_identity.id_in_use(system="darwin", bundle=missing) == mac_identity.NOVA_ID
    # Off a Mac nothing is read at all.
    assert mac_identity.id_in_use(system="linux", bundle=make_app(tmp_path, OTHER)) == mac_identity.NOVA_ID


@pytest.mark.parametrize("written", [mac_identity.PLACEHOLDER, "", "two words", "a/b", 7, None])
def test_what_isnt_an_id_is_no_answer(tmp_path, written):
    # It is written into file names and commands, so nothing but letters, digits, dots and
    # hyphens is ever taken for one: the tree's own placeholder least of all.
    bundle = make_app(tmp_path, written if written is not None else "x")
    if written is None:
        with open(os.path.join(bundle, "Contents", "Info.plist"), "w") as file:
            file.write("not a plist")
    assert mac_identity.installed_id(bundle) is None
    assert mac_identity.id_in_use(system="darwin", bundle=bundle) == mac_identity.NOVA_ID


def test_the_agents_and_novas_own_bundle_follow_the_nova_app_installed(tmp_path):
    # The labels the running code starts and asks macOS about, and the bundle Nova leaves out
    # of the apps it opens and closes, are made as the modules load: run as a Mac would, in a
    # home whose Nova.app carries another id, they are that id's and not the tree's.
    make_app(tmp_path, OTHER)
    code = ("import sys; sys.platform = 'darwin'\n"
            "from voice_assistant import mac_apps, mac_windows, update_install\n"
            "print(*update_install.NOVA_AGENTS, update_install.UPDATE_AGENT, mac_apps.OWN_BUNDLE, mac_windows.OWN_BUNDLE)")
    ran = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120,
                         env={"PATH": os.environ["PATH"], "HOME": str(tmp_path)})
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.split() == [OTHER, OTHER + ".start", OTHER + ".update", OTHER + ".update", OTHER, OTHER]


def test_off_a_mac_they_are_the_id_new_installs_get():
    from voice_assistant import mac_apps, mac_windows, update_install

    new = mac_identity.NOVA_ID
    assert update_install.NOVA_AGENTS == (new, new + ".start", new + ".update")
    assert update_install.UPDATE_AGENT == new + ".update"
    assert mac_apps.OWN_BUNDLE == mac_windows.OWN_BUNDLE == new


def test_the_id_is_named_once_in_python_and_once_in_the_scripts():
    with open(os.path.join(MAC, "stop_nova.sh"), encoding="ascii") as file:
        stop = file.read()
    assert re.findall(r'^nova_id="([^"]*)"$', stop, re.MULTILINE) == [mac_identity.NOVA_ID]
    named = []
    for folder, ending in ((MAC, (".sh", ".py", ".plist", ".swift")), (os.path.join(ROOT, "voice_assistant"), (".py",)),
                           (os.path.join(ROOT, "scripts"), (".sh",)), (ROOT, (".py",))):
        for name in sorted(os.listdir(folder)):
            if name.endswith(ending):
                with open(os.path.join(folder, name), encoding="utf-8") as file:
                    named += [name] * file.read().count(mac_identity.NOVA_ID)
    assert named == ["stop_nova.sh", "mac_identity.py"]
    # Nova.app's Info.plist in the tree names none: install.sh fills in the Mac's own.
    with open(os.path.join(MAC, "Info.plist"), "rb") as file:
        assert plistlib.load(file)["CFBundleIdentifier"] == mac_identity.PLACEHOLDER
