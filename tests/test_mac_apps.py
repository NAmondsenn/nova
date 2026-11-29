"""
Mac Apps Test
Checks the list of things the Mac can open, built from folders of fake apps made here,
each with a real binary Info.plist - the Mac itself is never asked.
"""

import logging
import os
import plistlib

from voice_assistant import mac_apps


def make_app(folder, name, bundle=None, **extra):
    """Makes `name`.app in a folder, with an Info.plist holding its bundle id and anything else given."""
    contents = os.path.join(str(folder), name + ".app", "Contents")
    os.makedirs(contents, exist_ok=True)
    info = dict(extra)
    if bundle is not None:
        info["CFBundleIdentifier"] = bundle
    with open(os.path.join(contents, "Info.plist"), "wb") as file:
        plistlib.dump(info, file, fmt=plistlib.FMT_BINARY)
    return os.path.join(str(folder), name + ".app")


def names(items):
    return [item["name"] for item in items]


def test_apps_are_found_by_their_folder_name(tmp_path):
    make_app(tmp_path, "Safari", "com.apple.Safari", CFBundleName="Safari Browser")
    make_app(tmp_path, "Visual Studio Code", "com.microsoft.VSCode")
    # Not an app at all.
    (tmp_path / "notes.txt").write_text("not an app")
    items = mac_apps.build([str(tmp_path)])
    assert sorted(names(items)) == ["Safari", "Visual Studio Code"]
    safari = next(item for item in items if item["name"] == "Safari")
    assert safari["kind"] == "app" and safari["target"] == "com.apple.Safari"


def test_one_folder_down_is_looked_in_but_not_inside_an_app(tmp_path):
    make_app(tmp_path / "Utilities", "Terminal", "com.apple.Terminal")
    helper = make_app(tmp_path, "Steam", "com.valvesoftware.steam")
    # An app inside an app (a helper) and one two folders down are never listed.
    make_app(os.path.join(helper, "Contents", "Helpers"), "Steam Helper", "com.valvesoftware.steam.helper")
    make_app(tmp_path / "Games" / "Deeper", "Hidden Game", "com.example.hidden")
    assert sorted(names(mac_apps.build([str(tmp_path)]))) == ["Steam", "Terminal"]


def test_background_and_nova_itself_are_left_out(tmp_path):
    make_app(tmp_path, "Notes", "com.apple.Notes")
    make_app(tmp_path, "Nova", mac_apps.OWN_BUNDLE)
    make_app(tmp_path, "Agent", "com.example.agent", LSUIElement=True)
    make_app(tmp_path, "Daemon", "com.example.daemon", LSBackgroundOnly=True)
    # Flags written as a string or a number count too.
    make_app(tmp_path, "Agent Text", "com.example.agent2", LSUIElement="yes")
    make_app(tmp_path, "Agent True", "com.example.agent3", LSUIElement="True")
    make_app(tmp_path, "Agent Number", "com.example.agent4", LSUIElement=1)
    make_app(tmp_path, "Daemon Text", "com.example.daemon2", LSBackgroundOnly="1")
    make_app(tmp_path, "Uninstall Thing", "com.example.uninstall")
    make_app(tmp_path, "No Id")
    # LSUIElement false is an ordinary app.
    make_app(tmp_path, "Shown", "com.example.shown", LSUIElement=False)
    assert sorted(names(mac_apps.build([str(tmp_path)]))) == ["Notes", "Shown"]


def test_the_first_of_a_name_wins(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    make_app(first, "Chess", "com.apple.Chess")
    make_app(second, "chess", "com.example.chess")
    items = mac_apps.build([str(first), str(second)])
    assert [(item["name"], item["target"]) for item in items] == [("Chess", "com.apple.Chess")]


def test_the_first_of_a_bundle_id_wins(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    make_app(first, "Safari", "com.apple.Safari")
    make_app(second, "Safari Copy", "com.apple.Safari")
    assert names(mac_apps.build([str(first), str(second)])) == ["Safari"]


def test_an_unreadable_plist_is_skipped(tmp_path, caplog):
    make_app(tmp_path, "Good", "com.example.good")
    broken = tmp_path / "Broken.app" / "Contents"
    broken.mkdir(parents=True)
    (broken / "Info.plist").write_bytes(b"not a plist at all")
    # An app without an Info.plist, and a folder which isn't there.
    (tmp_path / "Empty.app").mkdir()
    with caplog.at_level(logging.WARNING):
        items = mac_apps.build([str(tmp_path), str(tmp_path / "missing-someone")])
    assert names(items) == ["Good"]
    # Logged by type only: a path can hold his name.
    assert "someone" not in caplog.text and str(tmp_path) not in caplog.text


def test_the_id_is_stable(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    make_app(first, "Safari", "com.apple.Safari")
    make_app(second, "Safari Renamed", "com.apple.Safari")
    one = mac_apps.build([str(first)])[0]
    again = mac_apps.build([str(first)])[0]
    moved = mac_apps.build([str(second)])[0]
    assert one["id"] == again["id"] == moved["id"]
    assert len(one["id"]) == 12
    make_app(tmp_path / "third", "Other", "com.example.other")
    assert one["id"] != mac_apps.build([str(tmp_path / "third")])[0]["id"]


def test_the_catalogue_looks_in_the_mac_folders_with_home_expanded(monkeypatch):
    seen = []
    monkeypatch.setattr(mac_apps, "build", lambda folders: seen.extend(folders) or [])
    assert mac_apps.catalogue() == []
    assert seen[:4] == ["/Applications", "/Applications/Utilities", "/System/Applications",
                        "/System/Applications/Utilities"]
    assert seen[4] == os.path.expanduser("~/Applications") and "~" not in seen[4]
