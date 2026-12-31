"""
Phone App Test
Checks what the brain says of the phone's own app: the number its code holds, and where the app of
that number is fetched from. And what the app's own tests, run on a computer, don't see of it: the
id Android knows it by, what its web view is kept from, what of it runs before the phone's first
unlock, what its start does for that, and that its font has what it asks for.
"""

import re
from pathlib import Path
from xml.etree import ElementTree

import pytest

from voice_assistant import mac_identity, paths, phone_app

APP = Path(paths.PROJECT_DIRECTORY) / "android" / "app"

# How the names of Android's own attributes begin, as they are read.
ANDROID = "{http://schemas.android.com/apk/res/android}"


def _written(tmp_path, text):
    """A project whose app.properties says this, giving its folder."""
    (tmp_path / "android").mkdir(exist_ok=True)
    (tmp_path / "android" / "app.properties").write_text(text, encoding="utf-8")
    return str(tmp_path)


def test_the_newest_app_is_the_number_the_brains_own_code_holds(tmp_path):
    assert phone_app.newest(_written(tmp_path, "# Why it goes up.\nnumber=12\n")) == 12
    # This code's own file is one it can read, whatever its number is now.
    assert phone_app.newest(paths.PROJECT_DIRECTORY) >= 1


@pytest.mark.parametrize("text", ["", "# number=3\n", "number=\n", "number=0\n", "number=-1\n", "number=1.2\n",
                                  "number=two\n", "number=1234567890\n", "a number=3\n"])
def test_a_file_with_no_number_in_it_gives_none(tmp_path, text):
    assert phone_app.newest(_written(tmp_path, text)) is None


def test_no_file_gives_none_and_says_so(tmp_path, caplog):
    assert phone_app.newest(str(tmp_path)) is None
    assert "app.properties" in caplog.text


def test_the_app_is_fetched_from_the_release_of_its_number():
    apk = "https://github.com/example/nova/releases/download/phone-2/nova-phone.apk"
    # As the settings may have it: git's own ending and a stroke are no part of a page's address.
    for written in ("https://github.com/example/nova", "https://github.com/example/nova/",
                    " https://github.com/example/nova.git "):
        assert phone_app.link(written, 2) == apk


@pytest.mark.parametrize("repository", [None, "", 7, "http://github.com/example/nova", "git@github.com:example/nova.git",
                                        "https://someone:word@github.com/example/nova", "https://github.com/../nova",
                                        "https://github.com/example/nova?a=b", "javascript:alert(1)"])
def test_an_address_which_isnt_a_plain_https_one_gives_no_link(repository):
    assert phone_app.link(repository, 2) is None


def _manifest():
    return ElementTree.parse(APP / "src/main/AndroidManifest.xml").getroot()


def _application():
    """The app as its manifest has it, with all its parts."""
    return _manifest().find("application")


def test_the_app_goes_by_the_macs_id():
    # Never another once there is a release: Android would take that for a different app, beside the old one.
    ids = re.findall(r'applicationId = "([^"]*)"', (APP / "build.gradle.kts").read_text(encoding="utf-8"))
    assert ids == [mac_identity.NOVA_ID]


def test_the_apps_web_view_sends_google_nothing():
    said = {one.get(f"{ANDROID}name"): one.get(f"{ANDROID}value") for one in _application().findall("meta-data")}
    assert said == {"android.webkit.WebView.EnableSafeBrowsing": "false", "android.webkit.WebView.MetricsOptOut": "true"}


def test_only_what_rings_runs_before_the_phones_first_unlock():
    aware = {one.get(f"{ANDROID}name") for one in _application() if one.get(f"{ANDROID}directBootAware") == "true"}
    assert aware == {".alarms.RingService", ".alarms.RingReceiver", ".screen.RingActivity"}


def test_only_what_rings_shows_over_the_lock_and_only_the_app_opens_it():
    over = {one.get(f"{ANDROID}name"): one for one in _application() if one.get(f"{ANDROID}showWhenLocked") == "true"}
    # The second shows nothing: see the next test.
    assert set(over) == {".screen.RingActivity", ".screen.PressActivity"}
    screen = over[".screen.RingActivity"]
    assert screen.get(f"{ANDROID}turnScreenOn") == "true"
    assert screen.get(f"{ANDROID}exported") == "false"
    # Of a task of its own, or the app's own screen would be under it, and there once it closes.
    assert screen.get(f"{ANDROID}taskAffinity") == ""


def test_what_a_press_on_the_headphones_opens_over_the_lock_does_no_more_than_the_press():
    # Android itself starts it, with the phone locked too, so it has to be exported and any app may open it.
    press, = (one for one in _application() if one.get(f"{ANDROID}name") == ".screen.PressActivity")
    assert press.get(f"{ANDROID}exported") == "true" and press.get(f"{ANDROID}turnScreenOn") is None
    only, = press.findall("intent-filter")
    assert {one.get(f"{ANDROID}name") for one in only.findall("action")} == {
        "android.intent.action.VOICE_COMMAND", "android.speech.action.VOICE_SEARCH_HANDS_FREE"}
    assert press.findall("intent-filter/data") == []
    # Of a task of its own, or the app's own screen would be over the lock with it.
    assert press.get(f"{ANDROID}taskAffinity") == "" and press.get(f"{ANDROID}excludeFromRecents") == "true"
    code = re.sub(r"/\*.*?\*/|//[^\n]*", "",
                  (APP / "src/main/kotlin/nova/phone/screen/PressActivity.kt").read_text(encoding="utf-8"), flags=re.DOTALL)
    # Nothing is drawn, and it is over before it could be.
    assert not re.search(r"setContentView|addContentView|\bwindow\b|Toast|Dialog|setTurnScreenOn", code)
    assert re.search(r"finish\(\)\s*\}", code)
    # Of what opened it, only which of the two it was is looked at, so nobody can hand it words or an address.
    assert set(re.findall(r"\bintent\b\??\.?(\w*)", code)) <= {"action"}


def test_the_app_asks_for_all_a_ring_needs():
    # Without the first Android leaves the ring's screen shut and says nothing, and without the second it
    # ends the app as something goes off in a call.
    asked = {one.get(f"{ANDROID}name").rsplit(".", 1)[1] for one in _manifest().findall("uses-permission")}
    assert {"USE_FULL_SCREEN_INTENT", "VIBRATE", "USE_EXACT_ALARM"} <= asked


def test_what_is_given_notification_access_is_never_started_and_reads_no_notification():
    service, = (one for one in _application() if one.get(f"{ANDROID}name") == ".music.PlayerAccess")
    # Only Android may hold on to it.
    assert service.get(f"{ANDROID}permission") == "android.permission.BIND_NOTIFICATION_LISTENER_SERVICE"
    said = {one.get(f"{ANDROID}name").rsplit(".", 1)[1]: one.get(f"{ANDROID}value") for one in service.findall("meta-data")}
    assert said == {"default_autobind_listenerservice": "false",
                    "disabled_filter_types": "conversations|alerting|ongoing|silent"}
    code = "".join(one.read_text(encoding="utf-8") for one in (APP / "src/main/kotlin").rglob("*.kt"))
    # There is nothing in it, and nobody has Android start it after all.
    assert re.search(r"^class PlayerAccess : NotificationListenerService\(\)$", code, re.MULTILINE)
    assert not re.search(r"requestRebind|onNotificationPosted|activeNotifications|StatusBarNotification", code)


def test_the_app_calls_from_one_place_alone_past_its_own_look_at_the_number():
    # What is asked for by the brain goes through Caller.take, which CallsTest.kt holds to refusing what is never called.
    code = {one.name: re.sub(r"/\*.*?\*/|//[^\n]*", "", one.read_text(encoding="utf-8"), flags=re.DOTALL)
            for one in (APP / "src/main/kotlin").rglob("*.kt")}
    assert {name for name, text in code.items() if re.search(r"placeCall|ACTION_CALL|ACTION_DIAL|\"tel\"|tel:", text)} == {"Calls.kt"}
    assert code["Calls.kt"].count("placeCall(") == 1 and "ACTION_CALL" not in code["Calls.kt"]
    assert re.search(r"when \{\s*number == null \|\| !mayCall\(number\) -> answer\(\"refused\"\)", code["Calls.kt"])


def test_the_app_never_touches_how_loud_the_phones_music_is():
    # A crash would leave it so.
    code = "".join(one.read_text(encoding="utf-8") for one in (APP / "src/main/kotlin").rglob("*.kt"))
    assert not re.search(r"setStreamVolume|adjustStreamVolume|adjustVolume|adjustSuggestedStreamVolume|setStreamMute", code)


def test_every_thickness_the_app_asks_of_its_letters_is_in_its_font():
    # Android takes the nearest there is for one which isn't, and says nothing.
    code = "".join(one.read_text(encoding="utf-8") for one in (APP / "src/main/kotlin").rglob("*.kt"))
    asked = set(re.findall(r"R\.font\.outfit\), (\d+)", code))
    fonts = ElementTree.parse(APP / "src/main/res/font/outfit.xml").getroot()
    held = {one.get(f"{ANDROID}fontWeight"): one.get(f"{ANDROID}fontVariationSettings") for one in fonts}
    assert {"300", "500"} <= asked <= set(held)
    assert all(setting == f"'wght' {weight}" for weight, setting in held.items())


def test_the_app_hears_of_whatever_loses_the_phones_alarm():
    # Of a start of the phone twice: at once, and after its first unlock.
    receiver, = (one for one in _application() if one.get(f"{ANDROID}name") == ".alarms.RingReceiver")
    assert {one.get(f"{ANDROID}name").rsplit(".", 1)[1] for one in receiver.iter("action")} == {
        "LOCKED_BOOT_COMPLETED", "BOOT_COMPLETED", "MY_PACKAGE_REPLACED", "TIME_SET"}


def _start():
    """What the app does as Android starts it, which only a phone can run, as it is written."""
    code = (APP / "src/main/kotlin/nova/phone/NovaApp.kt").read_text(encoding="utf-8")
    return code.split("    override fun onCreate() {\n")[1].split("\n    }\n")[0]


def test_the_phones_alarms_are_kept_where_they_can_be_read_before_its_first_unlock():
    # With everything else the app keeps, they wouldn't ring until then.
    assert re.findall(r'File\((.*), "alarms\.json"\)', _start()) == ["createDeviceProtectedStorageContext().filesDir"]


def test_the_app_hears_of_the_phones_first_unlock():
    # From before the account is first read, or an unlock between the two would be missed.
    before, joined, _ = _start().partition("switchboard.join(")
    assert joined
    for part in ("registerReceiver(", "switchboard.unlocked()", "Intent.ACTION_USER_UNLOCKED"):
        assert part in before
