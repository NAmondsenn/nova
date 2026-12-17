"""Tests for the app's menu: what the tray icon offers, and how it looks, from the app's state."""

from voice_assistant.app_menu import REASONS, SEPARATOR, AppState, Item, first_reason, hover, icon, items

ready = AppState(True, False, None, "Ctrl+Alt+N", True, True)


def by_id(state):
    return {item.id: item for item in items(state)}


def test_the_menu_as_he_approved_it():
    menu = items(ready)
    assert [item.label for item in menu] == ["Listen", "Play or pause", "Next song", "Mute the microphone", "",
                                             "Open the settings page", "Start with Windows",
                                             "Restart Nova on this computer", "Quit"]
    assert [item.id for item in menu] == ["listen", "play_pause", "next", "mute", "", "settings", "at_logon",
                                          "restart", "quit"]
    assert menu[4] == SEPARATOR
    assert by_id(ready)["listen"].keys == "Ctrl+Alt+N"
    assert by_id(ready)["at_logon"].ticked is True
    assert all(item.enabled for item in menu)


def test_play_pause_reads_what_it_will_do():
    assert by_id(ready._replace(playing=True))["play_pause"].label == "Pause"
    assert by_id(ready._replace(playing=False))["play_pause"].label == "Play"
    assert by_id(ready._replace(playing=None))["play_pause"].label == "Play or pause"


def test_not_connected_greys_only_the_music():
    greyed = [item.id for item in items(ready._replace(connected=False)) if item.enabled is False]
    assert greyed == ["play_pause", "next"]


def test_without_media_controls_the_music_is_greyed():
    # The brain drops a media press from a satellite which has said it has no media controls.
    assert ready.music is True
    greyed = [item.id for item in items(ready._replace(music=False)) if item.enabled is False]
    assert greyed == ["play_pause", "next"]
    greyed = [item.id for item in items(ready._replace(music=False, connected=False)) if item.enabled is False]
    assert greyed == ["play_pause", "next"]


def test_mute_is_ticked_when_muted_and_greyed_when_unreachable():
    assert by_id(ready._replace(mic_muted=True))["mute"].ticked is True
    assert by_id(ready)["mute"].ticked is False
    unreachable = by_id(ready._replace(mic_muted=None))["mute"]
    assert unreachable.enabled is False
    assert unreachable.ticked is False


def test_settings_is_greyed_with_no_address():
    assert by_id(ready._replace(page=False))["settings"].enabled is False


def test_no_shortcut_shows_none():
    assert by_id(ready._replace(shortcut=None))["listen"].keys == ""


def test_the_icon_and_hover():
    assert (icon(ready), hover(ready)) == ("ready", "Nova")
    muted = ready._replace(mic_muted=True)
    assert (icon(muted), hover(muted)) == ("muted", "Nova: microphone muted")
    for state in (ready._replace(connected=False), muted._replace(connected=False)):
        assert (icon(state), hover(state)) == ("offline", "Nova: not connected")


def test_what_is_wrong_is_the_hover_and_a_greyed_first_line_of_the_menu():
    # "Not connected" was all either said, whatever the reason: a wrong password looked the
    # same as Tailscale being off.
    wrong = ready._replace(connected=False, reason="no_name")
    assert hover(wrong) == "Nova: can't find the brain. Is Tailscale on?"
    menu = items(wrong)
    assert menu[0] == Item("reason", "Can't find the brain. Is Tailscale on?", enabled=False)
    assert menu[1] == SEPARATOR
    # Under it, the menu as it always is.
    assert menu[2:] == items(wrong._replace(reason=None))
    # The icon is not the reason's to choose.
    assert icon(wrong) == "offline"


def test_with_nothing_wrong_the_hover_and_the_menu_are_as_they_were():
    assert ready.reason is None
    assert [item.id for item in items(ready)][0] == "listen"
    assert hover(ready._replace(connected=False)) == "Nova: not connected"


def test_each_reason_the_link_gives_has_its_sentence():
    wrong = ready._replace(connected=False)
    assert [hover(wrong._replace(reason=kind)) for kind in ("password", "unknown", "no_answer", "not_connected")] == [
        "Nova: wrong password. Press New password for this computer on the settings page",
        "Nova: the brain doesn't know this computer. Add it on the settings page",
        "Nova: the brain isn't answering",
        "Nova: not connected"]
    # A Mac is called one.
    mac = wrong._replace(mac=True)
    assert hover(mac._replace(reason="password")) == ("Nova: wrong password. Press New password for this Mac on "
                                                      "the settings page")
    assert items(mac._replace(reason="unknown"))[0].label == "The brain doesn't know this Mac. Add it on the settings page"


def test_only_the_first_reason_in_the_order_is_shown():
    # One sentence, however much is wrong: what never mends itself before what may.
    order = list(REASONS)
    assert order.index("password") < order.index("unknown") < order.index("no_name") < order.index("no_answer")
    assert order.index("no_answer") < order.index("not_connected")
    assert first_reason(["not_connected", None, "password"]) == "password"
    assert first_reason(["no_answer", "no_name"]) == "no_name"
    assert first_reason([None]) is None and first_reason([]) is None


def test_a_live_microphone_he_asked_to_have_muted_is_said_before_anything_else():
    # A headset which arrived during Nova's mute and has no mute of its own: he is being heard
    # though he asked not to be, which nothing else that can be wrong outranks.
    live = ready._replace(mic_muted=None, reason="mic_live")
    assert hover(live) == "Nova: can't mute the microphone that's just been connected, so it's live"
    assert items(live)[:2] == [
        Item("reason", "Can't mute the microphone that's just been connected, so it's live", enabled=False), SEPARATOR]
    # The icon has no slash, as the microphone isn't muted.
    assert icon(live) == "ready"
    assert list(REASONS)[0] == "mic_live"
    assert first_reason(["password", "mic_live", "away"]) == "mic_live"


def test_a_nova_which_cant_start_says_why_and_offers_only_restart_and_quit():
    # Nothing showed at all, so nothing said why: there was no icon until Nova had started.
    file = r"C:\Users\someone\AppData\Local\nova\config\.env"
    stopped = AppState(False, None, None, None, False, True, music=False, reason="cant_start",
                       detail="No password", file=file)
    assert (icon(stopped), hover(stopped)) == ("offline", f"Nova: can't start. No password in {file}")
    # Nothing else in the menu could work, so only what starts it again or ends it is there.
    assert items(stopped) == [Item("reason", f"Can't start. No password in {file}", enabled=False), SEPARATOR,
                              Item("restart", "Restart Nova on this computer"), Item("quit", "Quit")]
    # It never mends itself, so it comes before everything the link can say.
    order = list(REASONS)
    assert order.index("mic_live") < order.index("cant_start") < order.index("password")
    assert first_reason(["not_connected", "cant_start"]) == "cant_start"
    # A file whose name holds braces is said as it is.
    assert hover(stopped._replace(file="C:\\{odd}\\.env")) == "Nova: can't start. No password in C:\\{odd}\\.env"


def test_a_mac_away_from_home_says_so_and_anything_wrong_is_said_instead():
    # Where Nova took the Mac to be showed nowhere, though it decides where its timers ring.
    away = ready._replace(mac=True, reason="away")
    assert (icon(away), hover(away)) == ("ready", "Nova: away from home")
    assert items(away)[:2] == [Item("reason", "Away from home", enabled=False), SEPARATOR]
    # It is no fault, so it comes last.
    assert list(REASONS)[-1] == "away"
    assert first_reason(["away", "not_connected"]) == "not_connected"


def test_a_brain_which_doesnt_answer_a_mac_away_from_home_points_at_tailscale():
    # From away the brain is only reached through Tailscale, whatever its address is written as.
    order = list(REASONS)
    assert order.index("no_name") < order.index("no_answer_away") < order.index("no_answer")
    wrong = ready._replace(connected=False, mac=True, reason="no_answer_away")
    assert hover(wrong) == "Nova: can't reach the brain from here. Is Tailscale on?"


def test_no_address_for_the_page_says_why_settings_is_greyed():
    # Greyed with no word why, Settings looked broken, and a second open of the app did nothing.
    nowhere = ready._replace(page=False, reason="no_page")
    assert hover(nowhere) == "Nova: no address for the settings page yet. Open it once at the brain's Tailscale address"
    assert items(nowhere)[0] == Item("reason", "No address for the settings page yet. Open it once at the brain's "
                                               "Tailscale address", enabled=False)
    assert by_id(nowhere)["settings"].enabled is False
    # It stops one line of the menu, not Nova, so the link's reasons come first, and being away
    # from home, which is no fault, after.
    order = list(REASONS)
    assert order.index("not_connected") < order.index("no_page") < order.index("away")


def test_a_mac_refused_the_microphone_says_so_on_a_line_which_opens_where_to_allow_it():
    # macOS hands a refused app silence: the icon said "Nova", ready, and a press heard nothing.
    refused = ready._replace(mac=True, reason="mic_refused")
    said = "ot allowed to use the microphone. Allow Nova in System Settings, Privacy and Security, Microphone"
    assert hover(refused) == "Nova: n" + said
    # Not greyed, and with an id of its own: choosing it opens the Microphone pane.
    assert items(refused)[:2] == [Item("microphone_pane", "N" + said), SEPARATOR]
    assert items(refused)[2:] == items(refused._replace(reason=None))
    # The brain is connected and nothing is muted, so the icon is the ready one.
    assert icon(refused) == "ready"
    # Below everything the link can say - with no brain a press says that anyway - and above
    # what only stops a line of the menu.
    order = list(REASONS)
    assert order.index("not_connected") < order.index("mic_refused") < order.index("no_page")
    assert first_reason(["mic_refused", "no_answer"]) == "no_answer"
    assert first_reason(["away", "no_page", "mic_refused"]) == "mic_refused"


def test_a_microphone_which_gave_nothing_says_so_with_what_to_check():
    # A press with no microphone to hear it played its sound and then nothing, with no word why.
    silent = ready._replace(reason="mic_silent")
    assert hover(silent) == "Nova: no sound from the microphone. Check it's connected and switched on"
    # Greyed: there is nowhere on the computer which one line could open to put it right.
    assert items(silent)[:2] == [Item("reason", "No sound from the microphone. Check it's connected and switched on",
                                      enabled=False), SEPARATOR]
    # After a refusal, which nothing mends until he allows it, and before what stops a menu line.
    order = list(REASONS)
    assert order.index("mic_refused") < order.index("mic_silent") < order.index("no_page")
    assert first_reason(["mic_silent", "not_connected"]) == "not_connected"


def test_a_mac_which_wont_run_nova_in_the_background_says_so_on_a_line_which_opens_login_items():
    # Switched off under Login Items, nothing started at login and no update reached the Mac,
    # with "Start at login" still ticked.
    off = ready._replace(mac=True, at_logon=False, reason="background_off")
    said = "ot allowed to run in the background. Allow Nova in System Settings, General, Login Items"
    assert hover(off) == "Nova: n" + said
    assert items(off)[:2] == [Item("login_items_pane", "N" + said), SEPARATOR]
    assert by_id(off)["at_logon"].ticked is False
    # It stops Nova starting and updating, not answering: after everything which does, and
    # before the page's address, which only greys a line.
    order = list(REASONS)
    assert order.index("mic_silent") < order.index("background_off") < order.index("no_page")


def test_every_reason_fits_the_hover_windows_shows():
    # Windows cuts a hover at 127 characters, which would end a sentence part way.
    for kind in REASONS:
        for mac in (False, True):
            assert len(hover(ready._replace(reason=kind, mac=mac))) <= 127


def test_a_file_too_long_for_the_hover_loses_its_first_folders_and_the_menu_has_it_whole():
    # The one reason which names a file was only tried with none: under a long Windows user
    # folder the hover passed 127 characters, and the tray cut it part way through the path.
    stopped = AppState(False, None, None, None, False, True, music=False, reason="cant_start")
    # Each thing a Nova which can't start says, the longest first, in the folders the PC and
    # the Mac keep the file in, under the longest name Windows lets a domain's account have.
    user = "a" * 104
    for detail, name in (("No brain address", "config.yaml"), ("No password", ".env"), ("A mistake", "config.yaml")):
        for file, end in ((f"C:\\Users\\{user}\\AppData\\Local\\nova\\config\\{name}",
                           f"...\\AppData\\Local\\nova\\config\\{name}"),
                          (f"/Users/{user}/Library/Application Support/Nova/config/{name}",
                           f".../Library/Application Support/Nova/config/{name}")):
            wrong = stopped._replace(detail=detail, file=file)
            # The start of the path goes, by whole folders, so what is left still names the file.
            assert hover(wrong) == f"Nova: can't start. {detail} in {end}"
            assert len(hover(wrong)) <= 127
            # And the menu's first line, which has the room, says all of it.
            assert items(wrong)[0].label == f"Can't start. {detail} in {file}"
    # No more goes than has to: two characters over, and only the first two folders do.
    rest = "\\alexandria.featherstonehaugh.CONTOSO-EUROPE\\AppData\\Local\\nova\\config\\config.yaml"
    over = stopped._replace(detail="No brain address", file="C:\\Users" + rest)
    assert len(f"Nova: can't start. No brain address in {over.file}") == 129
    assert hover(over) == f"Nova: can't start. No brain address in ...{rest}"
    # One which fits is said whole, to the last character of room.
    file = "C:\\Users\\" + "a" * 42 + "\\AppData\\Local\\nova\\config\\config.yaml"
    fits = stopped._replace(detail="No brain address", file=file[:-1])
    assert len(hover(fits)) == 127 and hover(fits).endswith(file[9:-1]) and "..." not in hover(fits)
    assert len(hover(fits._replace(file=file))) <= 127 and "..." in hover(fits._replace(file=file))
    # With no folder short enough to keep, the end of the name is.
    name = "C:\\" + "b" * 200
    assert hover(stopped._replace(detail="A mistake", file=name)) == "Nova: can't start. A mistake in ..." + "b" * 92


def test_the_mac_menu_says_start_at_login():
    mac = items(ready._replace(mac=True))
    assert any(item.id == "at_logon" and item.label == "Start at login" for item in mac)
    plain = items(ready)
    assert any(item.id == "at_logon" and item.label == "Start with Windows" for item in plain)
