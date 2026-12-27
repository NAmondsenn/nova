"""
Backend Test
Checks backend.py, which runs Nova's brain - see test_brain.py for the brain itself -
and looks after the satellites' passwords, and that a Pi still running Nova by itself
hears with its own speech-to-text when there's no backend to use. Needs numpy
installed (as it is on the Pi), and is skipped anywhere it isn't.
"""

import os
import signal

import pytest

np = pytest.importorskip("numpy")

import backend
from voice_assistant.config import ConfigError

# Running the brain

def test_with_no_command_the_brain_runs_until_stopped(monkeypatch, make_config):
    happened, made = [], []
    config = make_config(logging={"log_transcripts": False})

    class Brain:
        def __init__(self, config):
            happened.append(("made", config))
            made.append(self)

        restarting = False

        def shutdown(self, *args):
            pass

        def run(self):
            happened.append("ran")

    handlers = {}
    monkeypatch.setattr(backend, "Brain", Brain)
    monkeypatch.setattr(backend, "Config", lambda: config)
    monkeypatch.setattr(backend.paths, "load_secrets", lambda: happened.append("secrets"))
    monkeypatch.setattr(backend, "setup_logging", lambda path: happened.append("logging"))
    # Settings an update's new defaults would change are kept before anything reads them - the logs' first.
    monkeypatch.setattr(backend, "keep_old_defaults", lambda given: happened.append(("kept", given)))
    monkeypatch.setattr(backend, "log_transcripts", lambda kept: happened.append(("transcripts", kept)))
    monkeypatch.setattr(backend.signal, "signal", lambda kind, handler: handlers.__setitem__(kind, handler))
    backend.main([])

    assert happened == ["secrets", "logging", ("kept", config), ("transcripts", False), ("made", config), "ran"]
    # Ctrl+C and systemd's stop both end it properly.
    assert handlers == {signal.SIGINT: made[0].shutdown, signal.SIGTERM: made[0].shutdown}


def test_a_restart_from_the_settings_page_exits_with_the_status_systemd_restarts_on(monkeypatch, make_config):
    class Brain:
        restarting = True

        def __init__(self, config):
            pass

        def shutdown(self, *args):
            pass

        def run(self):
            pass

    monkeypatch.setattr(backend, "Brain", Brain)
    monkeypatch.setattr(backend, "Config", lambda: make_config(logging={"log_transcripts": False}))
    monkeypatch.setattr(backend.paths, "load_secrets", lambda: None)
    monkeypatch.setattr(backend, "setup_logging", lambda path: None)
    monkeypatch.setattr(backend, "keep_old_defaults", lambda config: None)
    monkeypatch.setattr(backend, "log_transcripts", lambda kept: None)
    monkeypatch.setattr(backend.signal, "signal", lambda kind, handler: None)
    with pytest.raises(SystemExit) as stopped:
        backend.main([])
    assert stopped.value.code == backend.RESTART_EXIT_STATUS
    assert "RestartForceExitStatus=75" in open(os.path.join(os.path.dirname(backend.__file__), "nova-backend.service")).read()


def _logged(caplog):
    """The brain's start-up's own lines: caplog catches every logger's, another test's thread's included."""
    return [record for record in caplog.records if record.name == backend.logger.name]


def test_a_mistake_in_the_settings_is_logged_as_its_sentence_and_the_brain_isnt_started(monkeypatch, caplog):
    # It was a traceback in the journal alone, with nothing in backend.log.
    made = []

    def bad_settings():
        raise ConfigError("/home/nova/.config/nova/config.yaml: 'thresholds.silence_treshold' "
                                  "isn't a setting. Did you mean 'silence_threshold'?")

    monkeypatch.setattr(backend, "Brain", lambda config: made.append(config))
    monkeypatch.setattr(backend, "Config", bad_settings)
    monkeypatch.setattr(backend.paths, "load_secrets", lambda: None)
    monkeypatch.setattr(backend, "setup_logging", lambda path: None)
    with caplog.at_level("ERROR", logger="backend"), pytest.raises(SystemExit) as stopped:
        backend.main([])

    assert stopped.value.code not in (0, None, backend.RESTART_EXIT_STATUS)
    assert made == []
    [record] = _logged(caplog)
    assert "'thresholds.silence_treshold' isn't a setting" in record.getMessage()
    assert "Did you mean 'silence_threshold'? Nova hasn't started" in record.getMessage()
    assert record.exc_info is None


def _start_with(monkeypatch, make_config, make_brain, config=None):
    """Runs backend.main with the brain made by make_brain, and the settings given or a plain set."""
    monkeypatch.setattr(backend, "Brain", make_brain)
    monkeypatch.setattr(backend, "Config", config or (lambda: make_config(logging={"log_transcripts": False})))
    monkeypatch.setattr(backend.paths, "load_secrets", lambda: None)
    monkeypatch.setattr(backend, "setup_logging", lambda path: None)
    monkeypatch.setattr(backend, "keep_old_defaults", lambda config: None)
    monkeypatch.setattr(backend, "log_transcripts", lambda kept: None)
    monkeypatch.setattr(backend.signal, "signal", lambda kind, handler: None)
    with pytest.raises(SystemExit) as stopped:
        backend.main([])
    return stopped.value.code


def test_a_brain_which_cant_start_until_something_is_put_right_isnt_started_again_and_again(
        monkeypatch, make_config, tmp_path):
    # It exited 1, which systemd restarts for: five failed starts, then the update's take-back.
    def bad_settings():
        raise ConfigError("config.yaml: 'thresholds.silence_treshold' isn't a setting.")

    def no_voice(config):
        from voice_assistant.text_to_speech import TextToSpeech
        return TextToSpeech(config)

    monkeypatch.setattr("voice_assistant.text_to_speech.paths.MODELS_DIR", str(tmp_path / "models"))
    assert _start_with(monkeypatch, make_config, lambda config: None, config=bad_settings) == 78
    assert _start_with(monkeypatch, make_config, no_voice) == 78
    service = open(os.path.join(os.path.dirname(backend.__file__), "nova-backend.service")).read()
    assert "\nRestartPreventExitStatus=78\n" in service


def test_piper_not_installed_is_one_line_in_the_log_saying_how_to_install_it(monkeypatch, make_config,
                                                                              tmp_path, caplog):
    # It was a FileNotFoundError's traceback in the journal alone, saying to run setup.sh without --brain.
    def no_voice(config):
        from voice_assistant.text_to_speech import TextToSpeech
        return TextToSpeech(config)

    monkeypatch.setattr("voice_assistant.text_to_speech.paths.MODELS_DIR", str(tmp_path / "models"))
    with caplog.at_level("ERROR", logger="backend"):
        _start_with(monkeypatch, make_config, no_voice)

    [record] = _logged(caplog)
    assert record.getMessage() == (
        f"Piper, which Nova speaks with, isn't at {tmp_path}/models/piper/piper. Nova hasn't started: "
        "run 'bash setup.sh --brain' as root to install it, then start it again.")
    assert record.exc_info is None


def test_nemotron_not_installed_is_one_line_in_the_log_too(monkeypatch, make_config, tmp_path, caplog):
    # Nothing looked before sherpa-onnx was given the files, which can stop the process outright.
    import sys
    from types import SimpleNamespace

    given = []
    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace(
        OnlineRecognizer=SimpleNamespace(from_transducer=lambda **kwargs: given.append(kwargs))))

    def no_model(config):
        from voice_assistant.nemotron import Nemotron
        return Nemotron(str(tmp_path / "nemotron"))

    with caplog.at_level("ERROR", logger="backend"):
        assert _start_with(monkeypatch, make_config, no_model) == 78

    assert given == []
    [record] = _logged(caplog)
    assert record.getMessage() == (
        f"Nemotron, the speech model Nova hears with, isn't complete: {tmp_path}/nemotron/tokens.txt "
        "isn't there. Nova hasn't started: run 'bash setup.sh --brain' as root to install it, then start "
        "it again.")


def test_a_port_another_program_holds_is_one_line_saying_what_to_do(monkeypatch, make_config, caplog):
    # It was a traceback in the journal alone, after a "ready" and a "Shut down cleanly".
    from voice_assistant.brain import PortTaken

    class Brain:
        def __init__(self, config):
            pass

        def shutdown(self, *args):
            pass

        def run(self):
            raise PortTaken("Port 10400 is already in use by another program, so satellites can't connect.")

    monkeypatch.setattr(backend.paths, "CONFIG_FILE", "/home/nova/.config/nova/config.yaml")
    with caplog.at_level("ERROR", logger="backend"):
        assert _start_with(monkeypatch, make_config, Brain) == 78

    [record] = _logged(caplog)
    assert record.getMessage() == (
        "Port 10400 is already in use by another program, so satellites can't connect. Nova hasn't started: "
        "stop that program, or change backend.port in /home/nova/.config/nova/config.yaml, the port in "
        "each satellite's backend.address and, where it's still used, the one 'tailscale serve' passes on, then start it again.")
    assert record.exc_info is None


def test_an_error_nobody_expected_is_logged_with_its_traceback_and_systemd_tries_again(
        monkeypatch, make_config, caplog):
    # It went to the journal alone, as the log's hook only caught other threads' errors.
    def broken(config):
        raise RuntimeError("something unforeseen")

    with caplog.at_level("ERROR", logger="backend"):
        assert _start_with(monkeypatch, make_config, broken) == 1

    [record] = _logged(caplog)
    assert record.exc_info is not None and "something unforeseen" in str(record.exc_info[1])


def test_the_service_may_write_only_where_the_settings_page_saves_and_the_music_folder():
    """ProtectHome would otherwise stop it saving settings, keys and data, or setting clean songs aside."""
    service = open(os.path.join(os.path.dirname(backend.__file__), "nova-backend.service")).read()
    writable = [path for line in service.splitlines() if line.startswith("ReadWritePaths=")
                for path in line.split("=", 1)[1].split()]
    # The music folder too, for clean songs set aside; "-" lets the brain start without it.
    assert sorted(writable) == ["-/mnt/music", "__HOME__/.config/nova", "__HOME__/.local/share/nova"]
    assert "Type=notify" in service and "WatchdogSec=60" in service


def test_the_service_caps_glibcs_malloc_arenas():
    """Without it, memory freed by a song's decode threads piles up in their arenas."""
    service = open(os.path.join(os.path.dirname(backend.__file__), "nova-backend.service")).read()
    assert "Environment=MALLOC_ARENA_MAX=2" in service.splitlines()


# The satellites' passwords

@pytest.fixture
def passwords(tmp_path, monkeypatch):
    """The satellites' passwords, kept in the test's own folder."""
    from voice_assistant.satellite_passwords import SatellitePasswords

    kept = SatellitePasswords(str(tmp_path / "satellites.json"))
    monkeypatch.setattr(backend, "SatellitePasswords", lambda: kept)
    return kept


def test_add_satellite_prints_the_password_once(passwords, capsys):
    backend.main(["add-satellite", "bedroom"])

    assert passwords.get("bedroom") in capsys.readouterr().out
    with pytest.raises(SystemExit):
        backend.main(["add-satellite", "bedroom"])
    assert passwords.get("bedroom") not in capsys.readouterr().out


def test_add_satellite_can_take_an_existing_password_from_stdin(passwords, capsys, monkeypatch):
    import io

    monkeypatch.setattr("sys.stdin", io.StringIO("an-existing-password-here\n"))
    backend.main(["add-satellite", "bedroom", "--password-stdin"])

    assert passwords.get("bedroom") == "an-existing-password-here"
    assert "an-existing-password-here" not in capsys.readouterr().out


def test_remove_satellite_stops_admitting_it(passwords):
    passwords.add("bedroom")
    backend.main(["remove-satellite", "bedroom"])

    assert passwords.names() == []


def corrupt(path):
    with open(path, "w") as file:
        file.write("{not json")


def a_folder_instead(path):
    os.mkdir(path)


@pytest.mark.parametrize("spoil", [corrupt, a_folder_instead], ids=["not json", "a folder"])
def test_remove_satellite_says_when_the_passwords_cant_be_read(passwords, spoil):
    # In a sentence, as add-satellite does for a file it can't read, rather than a traceback.
    spoil(passwords.path)

    with pytest.raises(SystemExit) as refused:
        backend.main(["remove-satellite", "bedroom"])

    assert isinstance(refused.value.code, str)
    assert refused.value.code.startswith(f"Couldn't change {passwords.path}: ")


def test_add_satellite_on_the_command_line_uses_the_same_rule(passwords, capsys):
    from voice_assistant.satellite_passwords import name_problem

    with pytest.raises(SystemExit) as refused:
        backend.main(["add-satellite", "Bedroom"])
    assert refused.value.code == name_problem("Bedroom")
    assert passwords.names() == []

    backend.main(["add-satellite", "pi-2"])
    assert passwords.names() == ["pi-2"]
