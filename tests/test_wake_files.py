"""Tests for the files a phone listens for its wake word with, as the brain gives them."""

import hashlib
import os
import types

import pytest

from voice_assistant import protocol, wake_files
from voice_assistant.wake_files import WakeFiles

MELSPECTROGRAM, EMBEDDING, WAKE_WORD = "melspectrogram.onnx", "embedding_model.onnx", "hey_nova.onnx"
WHOLE = {MELSPECTROGRAM: b"m" * 300_000, EMBEDDING: b"e" * 50, WAKE_WORD: b"n" * 40}


@pytest.fixture
def folders(tmp_path):
    """The phone-wake folder and openWakeWord's own, with all three files in them."""
    folder, package = tmp_path / "data" / "phone-wake", tmp_path / "package"
    folder.mkdir(parents=True)
    package.mkdir()
    (folder / WAKE_WORD).write_bytes(WHOLE[WAKE_WORD])
    for name in (MELSPECTROGRAM, EMBEDDING):
        (package / name).write_bytes(WHOLE[name])
    return folder, package


def _change(path, content):
    """Writes a file afresh, a second later than it was."""
    before = os.stat(path).st_mtime_ns
    path.write_bytes(content)
    os.utime(path, ns=(before + 10**9, before + 10**9))


def test_all_three_are_listed_with_their_sizes_and_checksums(folders):
    listed = WakeFiles(*map(str, folders)).listed()
    assert listed == {"word": "Hey Nova", "files": [
        {"name": name, "size": len(whole), "sha256": hashlib.sha256(whole).hexdigest()}
        for name, whole in WHOLE.items()]}


@pytest.mark.parametrize("missing", list(WHOLE))
def test_with_any_of_them_missing_there_are_none_and_nothing_is_logged(folders, caplog, missing):
    folder, package = folders
    os.remove((folder if missing == WAKE_WORD else package) / missing)
    # Most installs have no model for the phone at all, which is nothing wrong.
    with caplog.at_level("DEBUG"):
        assert WakeFiles(str(folder), str(package)).listed() is None
        assert WakeFiles(str(folder / "not there"), None).listed() is None
    assert caplog.records == []


def test_one_with_nothing_in_it_yet_is_not_there(folders):
    folder, package = folders
    (folder / WAKE_WORD).write_bytes(b"")
    assert WakeFiles(str(folder), str(package)).listed() is None


def test_one_which_cant_be_read_is_said_once(folders, caplog):
    folder, package = folders
    os.remove(folder / WAKE_WORD)
    # A folder of its name can't be read whoever runs this, which a file of no permissions can be by root.
    (folder / WAKE_WORD).mkdir()
    files = WakeFiles(str(folder), str(package))
    assert files.listed() is None and files.listed() is None
    assert len([record for record in caplog.records if "hey_nova.onnx" in record.message]) == 1


def test_a_checksum_is_worked_out_again_only_when_its_file_changes(folders, monkeypatch):
    folder, package = folders
    read = []
    worked_out = wake_files._checksum
    monkeypatch.setattr(wake_files, "_checksum", lambda file: read.append(os.path.basename(file.name)) or worked_out(file))
    files = WakeFiles(str(folder), str(package))
    first = files.listed()
    assert files.listed() == first and read == [MELSPECTROGRAM, EMBEDDING, WAKE_WORD]

    _change(folder / WAKE_WORD, b"x" * 40)
    again = files.listed()
    assert read[3:] == [WAKE_WORD]
    assert again["files"][:2] == first["files"][:2]
    assert again["files"][2]["sha256"] == hashlib.sha256(b"x" * 40).hexdigest()


def test_a_file_comes_in_pieces_which_make_the_whole_of_it(folders):
    files = WakeFiles(*map(str, folders))
    files.listed()
    first = files.piece(MELSPECTROGRAM, 0)
    assert len(first) == protocol.WAKE_PIECE
    assert first + files.piece(MELSPECTROGRAM, len(first)) == WHOLE[MELSPECTROGRAM]
    # There is nothing at its end or before its start.
    assert files.piece(MELSPECTROGRAM, 300_000) is None and files.piece(MELSPECTROGRAM, -1) is None


@pytest.mark.parametrize("name", ["secret.txt", "../secret.txt", "../phone-wake/hey_nova.onnx", "./hey_nova.onnx", "",
                                  ".", "hey_nova.onnx\0", "HEY_NOVA.onnx"])
def test_only_the_listed_files_are_given_and_no_path_gets_out_of_the_folder(folders, name):
    folder, package = folders
    (folder / "secret.txt").write_text("secret")
    (folder.parent / "secret.txt").write_text("secret")
    files = WakeFiles(str(folder), str(package))
    files.listed()
    assert files.piece(name, 0) is None
    assert files.piece(str(folder / WAKE_WORD), 0) is None
    assert files.piece(WAKE_WORD, 0) == WHOLE[WAKE_WORD]


@pytest.mark.parametrize("content", [b"x" * 300_000, b"x" * 299_999])
def test_a_model_which_changed_part_way_is_gone_rather_than_mixed(folders, content):
    folder, package = folders
    files = WakeFiles(str(folder), str(package))
    files.listed()
    half = files.piece(MELSPECTROGRAM, 0)
    _change(package / MELSPECTROGRAM, content)
    assert files.piece(MELSPECTROGRAM, len(half)) is None
    # Given again, whole, once it's listed as it is now.
    files.listed()
    assert files.piece(MELSPECTROGRAM, 0) + files.piece(MELSPECTROGRAM, len(half)) == content


def test_one_taken_away_part_way_is_gone(folders):
    folder, package = folders
    files = WakeFiles(str(folder), str(package))
    files.listed()
    os.remove(folder / WAKE_WORD)
    assert files.piece(WAKE_WORD, 0) is None


def test_openwakewords_folder_is_found_without_loading_it(monkeypatch, tmp_path):
    found = types.SimpleNamespace(submodule_search_locations=[str(tmp_path / "openwakeword")])
    monkeypatch.setattr(wake_files.importlib.util, "find_spec", lambda name: found)
    assert wake_files.package_folder() == str(tmp_path / "openwakeword" / "resources" / "models")

    # An install without it, and one of a test's stand-ins, which Python can't say the place of.
    monkeypatch.setattr(wake_files.importlib.util, "find_spec", lambda name: None)
    assert wake_files.package_folder() is None

    def unknown(name):
        raise ValueError(f"{name}.__spec__ is None")

    monkeypatch.setattr(wake_files.importlib.util, "find_spec", unknown)
    assert wake_files.package_folder() is None
