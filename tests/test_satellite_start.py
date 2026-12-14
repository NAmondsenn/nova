"""
Satellite Start Test
Checks what a satellite which can't start says, and where: the sentence names the files this
install keeps its settings and its password in, whichever machine it is, and is one line of
the log with an exit a Pi's unit doesn't start it again for. Needs numpy installed (as it is
on the Pi), and is skipped anywhere it isn't.
"""

import os

import pytest

pytest.importorskip("numpy")

import satellite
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

def _start(monkeypatch, make_satellite, config=None):
    """Runs satellite.main with the satellite made by make_satellite, and gives what it exits with."""
    monkeypatch.setattr(satellite, "Satellite", make_satellite)
    monkeypatch.setattr(satellite, "Config", config or (lambda: "settings"))
    monkeypatch.setattr(satellite.paths, "make_folders", lambda: None)
    monkeypatch.setattr(satellite.paths, "load_secrets", lambda: None)
    monkeypatch.setattr(satellite, "setup_logging", lambda path: None)
    monkeypatch.setattr(satellite.signal, "signal", lambda kind, handler: None)
    with pytest.raises(SystemExit) as stopped:
        satellite.main()
    return stopped.value.code


def _no_password(config):
    raise ConfigError("A satellite needs its password, as NOVA_BACKEND_TOKEN in /home/pi/.config/nova/.env")


def test_a_pi_which_cant_start_until_something_is_put_right_says_so_in_one_line_and_isnt_started_again(
        monkeypatch, caplog):
    # It was a traceback, and exit 1, which systemd starts again for: every ten seconds, for ever.
    with caplog.at_level("ERROR", logger=satellite.logger.name):
        assert _start(monkeypatch, _no_password) == 78

    [record] = caplog.records
    assert record.getMessage() == (
        "A satellite needs its password, as NOVA_BACKEND_TOKEN in /home/pi/.config/nova/.env. "
        "Nova hasn't started: put that right in the file, then start it again.")
    assert record.exc_info is None
    service = open(os.path.join(os.path.dirname(satellite.__file__), "voice-assistant.service")).read()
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
    [record] = caplog.records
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

    [record] = caplog.records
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
    assert caplog.records == []


def test_on_a_mac_a_satellite_which_cant_start_stops_with_the_same_line_and_number(monkeypatch, caplog):
    # mac_main logged it as "The satellite stopped with an error", with a traceback, and gave 1.
    makes = []
    monkeypatch.setattr(satellite.mac_main, "run", lambda make, **others: makes.append(make) or 0)
    monkeypatch.setattr(satellite, "Config", lambda: "settings")
    monkeypatch.setattr(satellite, "Satellite", _no_password)
    satellite._run_on_mac()
    with caplog.at_level("ERROR", logger=satellite.logger.name), pytest.raises(SystemExit) as stopped:
        makes[0]()
    assert stopped.value.code == 78
    [record] = caplog.records
    assert "Nova hasn't started: put that right in the file" in record.getMessage() and record.exc_info is None
