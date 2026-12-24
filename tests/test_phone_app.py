"""
Phone App Test
Checks what the brain says of the phone's own app: the number its code holds, and where the app of
that number is fetched from.
"""

import pytest

from voice_assistant import paths, phone_app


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
