"""
Satellite Start Test
Checks what a satellite which can't start says, and where: the sentence names the files this
install keeps its settings and its password in, whichever machine it is, and is one line of
the log with an exit a Pi's unit doesn't start it again for; and that a computer shows its
grey icon saying why, with Restart Nova and Quit, for as long as it takes to put right - under
the real Tray, with a fake in place of the icon itself. Needs numpy installed (as it is on
the Pi), and is skipped anywhere it isn't.
"""

import os
import queue
import threading
import time

import pytest

pytest.importorskip("numpy")

import satellite
from voice_assistant import tray as tray_module
from voice_assistant.app_menu import SEPARATOR, Item
from voice_assistant.config import ConfigError

# Where a PC keeps them, as its launcher sets NOVA_CONFIG.
PC_SETTINGS = r"C:\Users\someone\AppData\Local\nova\config\config.yaml"
PC_SECRETS = r"C:\Users\someone\AppData\Local\nova\config\.env"


@pytest.fixture
def pc_files(monkeypatch):
    """The settings and the password kept where a PC keeps them, and no password there yet."""
    monkeypatch.setattr(satellite.paths, "CONFIG_FILE", PC_SETTINGS)
    monkeypatch.setattr(satellite.paths, "SECRETS_FILE", PC_SECRETS)
    monkeypatch.delenv("NOVA_BACKEND_TOKEN", raising=False)


def test_a_satellite_with_no_password_names_the_file_this_install_keeps_it_in(pc_files, make_config):
    # It named ~/.config/nova/.env, the Pi's, on a PC and a Mac too - and config.yaml by no path at all.
    with pytest.raises(ConfigError) as refused:
        satellite.Satellite(make_config(backend={"address": "nova:10400"}))
    assert str(refused.value) == f"A satellite needs its password, as NOVA_BACKEND_TOKEN in {PC_SECRETS}"


def test_a_satellite_with_no_address_names_the_settings_file_and_only_what_is_missing(pc_files, make_config,
                                                                                      monkeypatch):
    monkeypatch.setenv("NOVA_BACKEND_TOKEN", "a-password")
    with pytest.raises(ConfigError) as refused:
        satellite.Satellite(make_config(backend={"address": ""}))
    assert str(refused.value) == f"A satellite needs its brain's address, as backend.address in {PC_SETTINGS}"
    # With neither, both are named, each with its file.
    monkeypatch.delenv("NOVA_BACKEND_TOKEN")
    with pytest.raises(ConfigError) as refused:
        satellite.Satellite(make_config(backend={"address": ""}))
    assert str(refused.value) == (f"A satellite needs its brain's address, as backend.address in {PC_SETTINGS}, "
                                  f"and its password, as NOVA_BACKEND_TOKEN in {PC_SECRETS}")


# Starting, as run as a program

def _start(monkeypatch, make_satellite, config=None, logs=None):
    """
    Runs satellite.main with the satellite made by make_satellite, and gives what it exits with.
    Given a list as logs, the path of each log it opens is put in it.
    """
    monkeypatch.setattr(satellite, "Satellite", make_satellite)
    monkeypatch.setattr(satellite, "Config", config or (lambda: "settings"))
    monkeypatch.setattr(satellite.paths, "make_folders", lambda: None)
    monkeypatch.setattr(satellite.paths, "load_secrets", lambda: None)
    monkeypatch.setattr(satellite, "setup_logging", (logs if logs is not None else []).append)
    monkeypatch.setattr(satellite.signal, "signal", lambda kind, handler: None)
    with pytest.raises(SystemExit) as stopped:
        satellite.main()
    return stopped.value.code


def _logged(caplog):
    """The satellite's start-up's own lines: caplog catches every logger's, another test's thread's included."""
    return [record for record in caplog.records if record.name == satellite.logger.name]


def _no_password(config):
    raise ConfigError("A satellite needs its password, as NOVA_BACKEND_TOKEN in /home/pi/.config/nova/.env")


def test_a_pi_which_cant_start_until_something_is_put_right_says_so_in_one_line_and_isnt_started_again(
        monkeypatch, caplog):
    # It was a traceback, and exit 1, which systemd starts again for: every ten seconds, for ever.
    with caplog.at_level("ERROR", logger=satellite.logger.name):
        assert _start(monkeypatch, _no_password) == 78

    [record] = _logged(caplog)
    assert record.getMessage() == (
        "A satellite needs its password, as NOVA_BACKEND_TOKEN in /home/pi/.config/nova/.env. "
        "Nova hasn't started: put that right in the file, then start it again.")
    assert record.exc_info is None
    service = open(os.path.join(os.path.dirname(satellite.__file__), "nova-satellite.service")).read()
    assert "\nRestartPreventExitStatus=78\n" in service
    assert "\nRestart=on-failure\n" in service


def test_the_satellite_and_the_brain_stop_with_the_same_number_for_it():
    import backend
    assert satellite.NOT_STARTED_EXIT_STATUS == backend.NOT_STARTED_EXIT_STATUS == 78


def test_a_mistake_in_the_settings_is_one_line_too_and_no_satellite_is_made(monkeypatch, caplog):
    made = []

    def bad_settings():
        raise ConfigError("/home/pi/.config/nova/config.yaml: 'audio.sample_rat' isn't a setting. "
                          "Did you mean 'sample_rate'?")

    with caplog.at_level("ERROR", logger=satellite.logger.name):
        assert _start(monkeypatch, made.append, config=bad_settings) == 78

    assert made == []
    [record] = _logged(caplog)
    assert record.getMessage().endswith("Did you mean 'sample_rate'? Nova hasn't started: put that right in "
                                        "the file, then start it again.")
    assert record.exc_info is None


def test_an_error_nobody_expected_is_logged_with_its_traceback_and_started_again_as_before(monkeypatch, caplog):
    # It went to stderr alone - the journal, or on a PC the launcher's copy - as the log's hook
    # only catches other threads' errors.
    def broken(config):
        raise RuntimeError("something unforeseen")

    with caplog.at_level("ERROR", logger=satellite.logger.name):
        assert _start(monkeypatch, broken) == 1

    [record] = _logged(caplog)
    assert record.exc_info is not None and "something unforeseen" in str(record.exc_info[1])


def test_a_satellite_which_stops_itself_keeps_the_code_it_stopped_with(monkeypatch, caplog):
    class Stopped:
        def __init__(self, config):
            pass

        def shutdown(self, *args):
            pass

        def run(self):
            raise SystemExit(11)

    with caplog.at_level("ERROR", logger=satellite.logger.name):
        assert _start(monkeypatch, Stopped) == 11
    assert _logged(caplog) == []


def test_the_satellites_log_is_satellite_log_and_an_installs_old_log_is_moved_to_it_at_its_first_start(
        monkeypatch, tmp_path, caplog):
    # It was smart_assistant.log, on the Pi, the PC and the Mac: a name from two names ago.
    logs = tmp_path / "logs"
    logs.mkdir()
    for suffix, text in (("", "newest"), (".1", "older"), (".3", "oldest")):
        (logs / f"smart_assistant.log{suffix}").write_text(text)
    monkeypatch.setattr(satellite.paths, "LOGS_DIR", str(logs))
    opened = []

    with caplog.at_level("INFO", logger=satellite.logger.name):
        assert _start(monkeypatch, _no_password, logs=opened) == 78

    assert opened == [str(logs / "satellite.log")]
    assert sorted(os.listdir(logs)) == ["satellite.log", "satellite.log.1", "satellite.log.3"]
    assert [(logs / name).read_text() for name in ("satellite.log", "satellite.log.1", "satellite.log.3")] == [
        "newest", "older", "oldest"]
    assert "Moved the log from smart_assistant.log, its name before 1.0.0, to satellite.log" in caplog.text


def test_once_there_is_a_log_of_the_new_name_an_old_one_is_left_as_it_is(monkeypatch, tmp_path):
    # Written by code from before, after an update was taken back: nothing is overwritten or mixed in.
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "satellite.log").write_text("new")
    (logs / "smart_assistant.log").write_text("old")
    monkeypatch.setattr(satellite.paths, "LOGS_DIR", str(logs))

    assert _start(monkeypatch, _no_password) == 78

    assert (logs / "satellite.log").read_text() == "new"
    assert (logs / "smart_assistant.log").read_text() == "old"


# On a computer, the grey icon

class FakeIcon:
    """
    Stands in for the icon itself, under the real Tray: keeps what is shown and each menu
    drawn, and answers a menu with the next of the choices a test left.
    """

    def __init__(self):
        self.shown = []
        self.menus = []
        self.choices = []
        self.destroyed = threading.Event()
        self._events = queue.Queue()

    def click(self):
        self._events.put("click")

    def show(self, icon_path, hover_text):
        self.shown.append((icon_path, hover_text))

    def menu(self, menu_items):
        self.menus.append(menu_items)
        return self.choices.pop(0) if self.choices else None

    def wait(self, seconds):
        try:
            return [self._events.get(timeout=seconds)]
        except queue.Empty:
            return []

    def wake(self):
        self._events.put("woken")

    def destroy(self):
        self.destroyed.set()


@pytest.fixture
def icon(monkeypatch, pc_files):
    """A computer, whose tray is the real one over a fake icon - which is given back."""
    made = FakeIcon()
    monkeypatch.setattr(satellite, "_on_a_computer", lambda: True)
    monkeypatch.setattr(satellite, "Tray",
                        lambda *given, **more: tray_module.Tray(*given, backend=lambda: made, **more))

    class Watched(satellite.CantStart):
        """Stopped with a code of the test's own after ten seconds, so a choice which is lost fails a test, not hangs it."""

        def __init__(self, shown, file):
            super().__init__(shown, file)
            watch = threading.Timer(10, self.stop, args=(99,))
            watch.daemon = True
            watch.start()

    monkeypatch.setattr(satellite, "CantStart", Watched)
    return made


def _errors(caplog):
    return [record.getMessage() for record in caplog.records
            if record.name == satellite.logger.name and record.levelname == "ERROR"]


def test_a_computer_which_cant_start_shows_its_grey_icon_saying_why_until_restart_is_chosen(
        monkeypatch, icon, make_config, caplog):
    # Nothing showed at all, for ever: no icon, and the launcher trying again every five minutes.
    icon.choices = ["restart"]
    icon.click()
    with caplog.at_level("INFO"):
        code = _start(monkeypatch, satellite.Satellite, config=lambda: make_config(backend={"address": "nova:10400"}))

    # Restart's own code, so the launcher starts it again after its shortest wait.
    assert code == satellite.RESTART_CODE == 11
    assert icon.shown == [(os.path.join(satellite.ICONS_FOLDER, "nova-offline.ico"),
                           f"Nova: can't start. No password in {PC_SECRETS}")]
    assert icon.menus == [[Item("reason", f"Can't start. No password in {PC_SECRETS}", enabled=False), SEPARATOR,
                           Item("restart", "Restart Nova on this computer"), Item("quit", "Quit")]]
    # The reason is in the satellite's own log, in one line, with what to do next.
    assert _errors(caplog) == [
        f"A satellite needs its password, as NOVA_BACKEND_TOKEN in {PC_SECRETS}. Nova hasn't started: "
        "put that right in the file, then choose Restart Nova in its icon's menu."]
    assert all(record.exc_info is None for record in caplog.records)
    # And the icon is taken away as it goes.
    assert icon.destroyed.wait(2)


def test_quit_from_the_icon_of_a_nova_which_cant_start_ends_it(monkeypatch, icon, make_config):
    icon.choices = [None, "quit"]
    # A menu closed with nothing chosen leaves it up. (The tray takes a click straight after
    # a menu closes for the one which closed it, which the test's two aren't.)
    monkeypatch.setattr(tray_module, "REOPEN_GAP", 0)
    icon.click()
    icon.click()
    code = _start(monkeypatch, satellite.Satellite, config=lambda: make_config(backend={"address": "nova:10400"}))
    # Quit's own code, which ends the launcher too.
    assert code == satellite.QUIT_CODE == 10
    assert len(icon.menus) == 2


def test_a_mistake_in_the_settings_is_said_on_the_icon_by_its_file(monkeypatch, icon, caplog):
    def bad_settings():
        raise ConfigError(f"{PC_SETTINGS}: 'audio.sample_rat' isn't a setting. Did you mean 'sample_rate'?")

    icon.choices = ["quit"]
    icon.click()
    with caplog.at_level("ERROR"):
        assert _start(monkeypatch, None, config=bad_settings) == satellite.QUIT_CODE
    # The whole sentence is too long for the icon, so it names the file, and the log has the rest.
    assert icon.shown[0][1] == f"Nova: can't start. A mistake in {PC_SETTINGS}"
    assert _errors(caplog) == [
        f"{PC_SETTINGS}: 'audio.sample_rat' isn't a setting. Did you mean 'sample_rate'? Nova hasn't started: "
        "put that right in the file, then choose Restart Nova in its icon's menu."]


def test_no_brain_address_is_said_on_the_icon_with_the_settings_file(monkeypatch, icon, make_config):
    monkeypatch.setenv("NOVA_BACKEND_TOKEN", "a-password")
    icon.choices = ["quit"]
    icon.click()
    _start(monkeypatch, satellite.Satellite, config=lambda: make_config(backend={"address": ""}))
    assert icon.shown[0][1] == f"Nova: can't start. No brain address in {PC_SETTINGS}"


def test_under_a_long_user_folder_the_icon_still_names_the_file_and_the_menu_says_all_of_it(
        monkeypatch, icon, make_config):
    # Windows cuts a hover at 127 characters, which a long user folder took the sentence past:
    # it ended part way through the path, the file's own name gone.
    folder = "C:\\Users\\alexandria.featherstonehaugh.CONTOSO-EUROPE\\AppData\\Local\\nova\\config\\"
    monkeypatch.setattr(satellite.paths, "CONFIG_FILE", folder + "config.yaml")
    monkeypatch.setattr(satellite.paths, "SECRETS_FILE", folder + ".env")
    icon.choices = ["quit"]
    icon.click()
    _start(monkeypatch, satellite.Satellite, config=lambda: make_config(backend={"address": ""}))
    # With neither an address nor a password, the address is the one the icon says: the longest it can.
    assert icon.shown[0][1] == ("Nova: can't start. No brain address in ...\\alexandria.featherstonehaugh."
                                "CONTOSO-EUROPE\\AppData\\Local\\nova\\config\\config.yaml")
    assert len(icon.shown[0][1]) <= 127
    assert icon.menus[0][0].label == f"Can't start. No brain address in {folder}config.yaml"


def test_a_computer_whose_icon_cant_be_made_stops_with_the_number_its_launcher_tells_the_user_for(
        monkeypatch, icon, make_config, caplog):
    def no_icon():
        raise OSError("no taskbar to put an icon in")

    monkeypatch.setattr(satellite, "Tray", lambda *given, **more: tray_module.Tray(*given, backend=no_icon, **more))
    with caplog.at_level("ERROR"):
        code = _start(monkeypatch, satellite.Satellite, config=lambda: make_config(backend={"address": "nova:10400"}))
    assert code == satellite.NOT_STARTED_EXIT_STATUS
    # The last line it writes is the reason, which its launcher shows in a box.
    assert _errors(caplog)[-1] == (
        f"A satellite needs its password, as NOVA_BACKEND_TOKEN in {PC_SECRETS}. Nova hasn't started: "
        "put that right in the file. Its icon couldn't be shown either, so it has stopped.")


class Loop:
    """The main thread's loop on a Mac: calls tick until stopped, or five seconds have gone by."""

    def __init__(self):
        self.stopped = threading.Event()

    def start(self, tick, reopen):
        deadline = time.monotonic() + 5
        while not self.stopped.is_set() and time.monotonic() < deadline:
            tick()
            time.sleep(0.01)

    def stop(self):
        self.stopped.set()


def test_on_a_mac_the_grey_icon_is_in_the_menu_bar_beside_appkits_loop(monkeypatch, icon, make_config):
    run = satellite.mac_main.run
    monkeypatch.setattr(satellite, "_on_mac", lambda: True)
    monkeypatch.setattr(satellite, "Config", lambda: make_config(backend={"address": "nova:10400"}))
    monkeypatch.setattr(satellite.mac_main, "run", lambda make, **others: run(make, loop=Loop(), **others))
    icon.choices = ["restart"]
    icon.click()
    assert satellite._run_on_mac() == satellite.RESTART_CODE
    assert icon.shown == [(os.path.join(satellite.MAC_ICONS_FOLDER, "nova-offline.png"),
                           f"Nova: can't start. No password in {PC_SECRETS}")]
    assert icon.menus[0][0].label == f"Can't start. No password in {PC_SECRETS}"


def test_on_a_mac_whose_icon_cant_be_made_it_stops_with_the_same_line_and_number(monkeypatch, icon, make_config,
                                                                                 caplog):
    # mac_main logged it as "The satellite stopped with an error", with a traceback, and gave 1.
    def no_icon():
        raise TimeoutError("the main thread didn't finish the work within 5 seconds")

    run = satellite.mac_main.run
    monkeypatch.setattr(satellite, "_on_mac", lambda: True)
    monkeypatch.setattr(satellite, "Tray", lambda *given, **more: tray_module.Tray(*given, backend=no_icon, **more))
    monkeypatch.setattr(satellite, "Config", lambda: make_config(backend={"address": "nova:10400"}))
    monkeypatch.setattr(satellite.mac_main, "run", lambda make, **others: run(make, loop=Loop(), **others))
    with caplog.at_level("ERROR"):
        assert satellite._run_on_mac() == satellite.NOT_STARTED_EXIT_STATUS
    assert _errors(caplog)[-1].endswith("Its icon couldn't be shown either, so it has stopped.")
    assert all(record.exc_info is None for record in caplog.records)


def test_a_nova_which_cant_start_is_stopped_as_a_satellite_is(icon, make_config):
    # mac_main stops whatever it made with a code, tells it of macOS ending the app, and hands it a reopen.
    with pytest.raises(ConfigError) as refused:
        satellite.Satellite(make_config(backend={"address": "nova:10400"}))
    shown = satellite.not_started(refused.value)
    shown.quitting()
    shown._open_page()
    shown.stop(satellite.QUIT_CODE)
    # Only the first code counts, as for a satellite: a signal after a Quit leaves the Quit's.
    shown.stop(0)
    with pytest.raises(SystemExit) as stopped:
        shown.run()
    assert stopped.value.code == satellite.QUIT_CODE
    assert icon.destroyed.wait(2)
    # Ctrl+C, where Nova is run by hand, ends it from inside, as it does a satellite.
    with pytest.raises(SystemExit):
        shown.shutdown()


# On a Mac, a satellite with no icon

class Unseen:
    """A push-to-talk satellite whose icon couldn't be made, as Satellite leaves itself then."""

    push_to_talk = True
    tray = None

    def __init__(self, config):
        pass


def test_on_a_mac_a_satellite_whose_icon_couldnt_be_made_stops_for_its_launcher_to_start_it_again(monkeypatch,
                                                                                                    caplog):
    # It ran on unseen for the whole session: on a Mac the icon holds the shortcut, the menu
    # and Quit, so there was no way to make it listen and none to end it.
    run = satellite.mac_main.run
    monkeypatch.setattr(satellite, "_on_mac", lambda: True)
    monkeypatch.setattr(satellite, "Config", lambda: "settings")
    monkeypatch.setattr(satellite, "Satellite", Unseen)
    monkeypatch.setattr(satellite.mac_main, "run", lambda make, **others: run(make, loop=Loop(), **others))
    with caplog.at_level("ERROR"):
        code = satellite._run_on_mac()
    # An error's code, which its launcher starts it again for - not the one for something to be put right.
    assert code == 1 != satellite.NOT_STARTED_EXIT_STATUS
    assert _errors(caplog) == ["Nova's icon couldn't be put in the menu bar, so it has stopped rather than run "
                               "unseen, with no shortcut and no Quit. It is started again by itself."]
    assert all(record.exc_info is None for record in caplog.records)


def test_a_mac_satellite_with_its_icon_and_a_pc_without_one_run_as_before(monkeypatch):
    class Seen(Unseen):
        tray = object()

    monkeypatch.setattr(satellite, "Config", lambda: "settings")
    monkeypatch.setattr(satellite, "_on_mac", lambda: True)
    monkeypatch.setattr(satellite, "Satellite", Seen)
    assert isinstance(satellite._make(), Seen)
    # The PC's satellite carries on without its icon, as it always has: its press still comes by its port.
    monkeypatch.setattr(satellite, "_on_mac", lambda: False)
    monkeypatch.setattr(satellite, "Satellite", Unseen)
    assert isinstance(satellite._make(), Unseen)
