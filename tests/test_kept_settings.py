"""
Kept Settings Test
Checks that an update which changes a shipped default leaves an install which ran before it
behaving as it did - the old value written into its own settings file, once - while a new
install gets the new default, and a setting an install named itself is left as it said.
"""

import json
import logging

import pytest
import yaml

from voice_assistant import kept_settings

# A default which has changed: transcripts in the logs shipped on, and ship off now.
TABLE = {("logging", "log_transcripts"): True}


@pytest.fixture
def install(tmp_path):
    """An install's own settings file, naming one setting, and its data folder - empty, as a new install's is."""
    settings = tmp_path / "config" / "config.yaml"
    settings.parent.mkdir()
    settings.write_text("# This install's own settings\nmusic:\n  player: navidrome\n")
    data = tmp_path / "data"
    # What setup and this start make before the step runs: neither is saved state.
    (data / "logs").mkdir(parents=True)
    (data / "logs" / "backend.log").write_text("")
    (data / "update").mkdir()
    return settings, data


def _keep(config, install, table=TABLE):
    settings, data = install
    kept_settings.keep_old_defaults(config, str(settings), str(data), table)


def test_an_install_which_ran_before_keeps_the_old_value_after_the_update(install, make_config, caplog):
    settings, data = install
    (data / "memory.json").write_text("[]")
    config = make_config(logging={"log_transcripts": False})

    with caplog.at_level(logging.INFO, logger="voice_assistant.kept_settings"):
        _keep(config, install)

    assert yaml.safe_load(settings.read_text()) == {"music": {"player": "navidrome"},
                                                     "logging": {"log_transcripts": True}}
    # Written as the settings page writes it, the file before kept beside it.
    assert settings.read_text().startswith("# This install's own settings, on top of the defaults")
    assert (settings.parent / "config.yaml.bak").read_text().startswith("# This install's own settings\n")
    assert config.section("logging")["log_transcripts"] is True
    assert "logging.log_transcripts is kept as it was before the update: true" in caplog.text


def test_a_new_install_gets_the_new_default(install, make_config):
    settings, data = install
    before = settings.read_text()
    config = make_config(logging={"log_transcripts": False})

    _keep(config, install)

    assert settings.read_text() == before and config.section("logging")["log_transcripts"] is False
    # Marked, so once it has state of its own a later start doesn't take it for an old install.
    (data / "memory.json").write_text("[]")
    _keep(config, install)
    assert settings.read_text() == before


def test_a_setting_the_install_named_itself_is_left_as_it_said(install, make_config):
    settings, data = install
    (data / "memory.json").write_text("[]")
    settings.write_text("logging:\n  log_transcripts: false\n")

    _keep(make_config(logging={"log_transcripts": False}), install)

    assert settings.read_text() == "logging:\n  log_transcripts: false\n"


def test_it_runs_once(install, make_config):
    settings, data = install
    (data / "memory.json").write_text("[]")
    _keep(make_config(logging={"log_transcripts": False}), install)
    # Switched off on the page afterwards - the line taken out, as off is the default now - it stays off.
    settings.write_text("music:\n  player: navidrome\n")

    config = make_config(logging={"log_transcripts": False})
    _keep(config, install)

    assert settings.read_text() == "music:\n  player: navidrome\n"
    assert config.section("logging")["log_transcripts"] is False


def test_a_default_changed_by_a_later_update_is_kept_too(install, make_config):
    settings, data = install
    (data / "memory.json").write_text("[]")
    _keep(make_config(), install)
    settings.write_text("music:\n  player: navidrome\n")

    _keep(make_config(), install, {**TABLE, ("new_music", "follow_top_artists"): 25})

    assert yaml.safe_load(settings.read_text()) == {"music": {"player": "navidrome"},
                                                     "new_music": {"follow_top_artists": 25}}


def test_an_install_with_no_settings_file_of_its_own_gets_one(install, make_config):
    settings, data = install
    settings.unlink()
    (data / "memory.json").write_text("[]")

    _keep(make_config(), install)

    assert yaml.safe_load(settings.read_text()) == {"logging": {"log_transcripts": True}}
    assert not (settings.parent / "config.yaml.bak").exists()


def test_a_mark_which_cant_be_read_changes_nothing_and_is_tried_again(install, make_config, caplog):
    settings, data = install
    (data / "memory.json").write_text("[]")
    (data / kept_settings.MARK).write_text("{not json")
    before = settings.read_text()

    with caplog.at_level(logging.ERROR, logger="voice_assistant.kept_settings"):
        _keep(make_config(), install)

    assert settings.read_text() == before
    assert "Couldn't read" in caplog.text
    (data / kept_settings.MARK).write_text(json.dumps({"kept": []}))
    _keep(make_config(), install)
    assert yaml.safe_load(settings.read_text())["logging"] == {"log_transcripts": True}


def test_what_is_said_is_kept_out_of_the_logs_on_a_new_install_and_in_them_on_one_from_before(tmp_path):
    from voice_assistant.config import Config

    assert Config(path=str(tmp_path / "none.yaml")).section("logging")["log_transcripts"] is False
    assert kept_settings.OLD_DEFAULTS[("logging", "log_transcripts")] is True


def test_a_new_install_has_no_music_player_and_one_from_before_keeps_spotify(tmp_path):
    from voice_assistant.config import Config

    assert Config(path=str(tmp_path / "none.yaml")).section("music")["player"] == ""
    assert kept_settings.OLD_DEFAULTS[("music", "player")] == "spotify"


def test_a_new_install_follows_no_artists_until_asked_and_one_from_before_keeps_its_number(tmp_path):
    from voice_assistant.config import Config

    assert Config(path=str(tmp_path / "none.yaml")).section("new_music")["follow_top_artists"] == 0
    assert kept_settings.OLD_DEFAULTS[("new_music", "follow_top_artists")] == 25
