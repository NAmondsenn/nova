"""Tests for where Nova keeps an install's own files while the tests run."""

import os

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
