"""Tests for where Nova keeps an install's own files while the tests run."""

import os
import stat

import pytest

from voice_assistant import paths


def _inside(path, folder):
    """Whether path is folder itself or anywhere under it."""
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return os.path.commonpath([path, folder]) == folder


def test_a_test_run_never_reaches_the_real_data_and_settings_folders():
    # Twenty-odd modules work out their files from these two folders as they're imported,
    # and each test redirects only the ones it knows about. conftest.py moves both folders
    # before anything imports Nova, so a file a test forgets is still never the install's own.
    assert not _inside(paths.DATA_DIR, os.path.expanduser("~/.local/share/nova"))
    assert not _inside(paths.CONFIG_DIR, os.path.expanduser("~/.config/nova"))


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


@pytest.fixture
def install(tmp_path, monkeypatch):
    """An install's folders and password file under a folder of the test's own, not yet made."""
    config, data = tmp_path / "config", tmp_path / "data"
    monkeypatch.setattr(paths, "CONFIG_DIR", str(config))
    monkeypatch.setattr(paths, "DATA_DIR", str(data))
    monkeypatch.setattr(paths, "LOGS_DIR", str(data / "logs"))
    monkeypatch.setattr(paths, "SECRETS_FILE", str(config / ".env"))
    return config, data


def test_folders_and_a_password_file_already_there_are_closed_to_every_other_account(install):
    # The folders' 0700 only held for one Nova made itself: on a Mac the install script makes
    # them first, open, and the password written into one by hand was readable by every account.
    config, data = install
    config.mkdir(mode=0o755)
    (data / "logs").mkdir(parents=True, mode=0o755)
    for made in (config, data, data / "logs"):
        made.chmod(0o755)
    secrets = config / ".env"
    secrets.write_text("NOVA_BACKEND_TOKEN=not-a-real-password\n")
    secrets.chmod(0o644)
    settings = config / "config.yaml"
    settings.write_text("backend: {}\n")
    settings.chmod(0o644)

    paths.make_folders()
    assert [_mode(made) for made in (config, data, data / "logs")] == [0o700, 0o700, 0o700]
    assert _mode(secrets) == 0o600
    # What it holds is as it was, and nothing else in the folder is touched: the folder keeps it.
    assert secrets.read_text() == "NOVA_BACKEND_TOKEN=not-a-real-password\n"
    assert _mode(settings) == 0o644


def test_a_new_install_is_made_closed_and_no_password_file_is_made(install):
    config, data = install
    paths.make_folders()
    assert [_mode(made) for made in (config, data, data / "logs")] == [0o700, 0o700, 0o700]
    assert not (config / ".env").exists()


def test_what_is_already_closed_is_left_exactly_as_it_is(install):
    # One he has closed further, or made read-only, is not opened up to 0700 or 0600.
    config, data = install
    config.mkdir(mode=0o700)
    secrets = config / ".env"
    secrets.write_text("")
    secrets.chmod(0o400)
    paths.make_folders()
    assert _mode(secrets) == 0o400 and _mode(config) == 0o700


def test_a_folder_which_cant_be_closed_is_warned_of_and_the_rest_still_are(install, monkeypatch, caplog):
    config, data = install
    config.mkdir()
    config.chmod(0o755)
    data.mkdir()
    data.chmod(0o755)
    chmod = os.chmod

    def refuses_config(path, mode):
        if str(path) == str(config):
            raise PermissionError(1, "Operation not permitted")
        chmod(path, mode)

    monkeypatch.setattr(paths.os, "chmod", refuses_config)
    paths.make_folders()
    assert _mode(data) == 0o700 and _mode(config) == 0o755
    assert f"Couldn't close {config} to other accounts (PermissionError)" in caplog.text


def test_on_windows_nothing_is_closed_by_mode(install, monkeypatch):
    # Its modes say nothing of who may read, and its folders are the user's by where they are.
    config, data = install
    config.mkdir()
    config.chmod(0o755)
    monkeypatch.setattr(paths.os, "name", "nt")
    monkeypatch.setattr(paths.os, "chmod", lambda path, mode: pytest.fail("a mode was set on Windows"))
    paths.make_folders()
    assert (data / "logs").is_dir()
