"""
Deezer Test
Checks how a song's releases are found on Deezer and their previews fetched (decision 0044,
section 1). A fake session stands in for Deezer, so nothing is ever sent to it.
"""

import pytest
import requests

from voice_assistant import deezer
from voice_assistant.deezer import COVER_MOST, DeezerError, Version, cover, marks, preview, versions

PREVIEW = "https://cdnt-preview.dzcdn.net/api/1/1/a/b/c.mp3"


def _result(artist="Gunna", duration=150, link=PREVIEW, explicit=1, title="Endless", album="Album", id=7):
    return {"id": id, "title": title, "duration": duration, "preview": link,
            "explicit_content_lyrics": explicit, "artist": {"name": artist}, "album": {"title": album}}


class FakeResponse:
    def __init__(self, body=None, chunks=(), status=200, error=None, headers=None):
        self.body, self.chunks, self.status_code, self.error = body, chunks, status, error
        self.headers = headers or {}

    def raise_for_status(self):
        if self.error:
            raise self.error

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body

    def iter_content(self, size):
        yield from self.chunks

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


class FakeSession:
    def __init__(self, response):
        self.response, self.calls = response, []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def _search(results, artist="Gunna", length=150):
    session = FakeSession(FakeResponse({"data": results}))
    return versions(artist, "Endless", length, session), session


def test_versions_are_searched_plainly_and_kept_by_artist_length_and_preview():
    found, session = _search([
        _result(explicit=1, id=1),
        _result(explicit=3, id=2, title="Endless (Clean)", duration=152, album="Clean album"),
        _result(artist="Someone Else", id=3),
        _result(duration=160, id=4),
        _result(link="", id=5),
        _result(artist="GUNNA & Lil Baby", id=6, explicit=0),
    ])
    assert [(v.id, v.explicit_content_lyrics) for v in found] == [(1, 1), (2, 3), (6, 0)]
    assert found[1] == Version(3, "Endless (Clean)", "Clean album", PREVIEW, 2)
    url, kwargs = session.calls[0]
    assert url == "https://api.deezer.com/search"
    assert kwargs["params"] == {"q": "Gunna Endless", "limit": 25} and kwargs["timeout"] == 10


@pytest.mark.parametrize("ours", ["Gunna & Lil Baby", "Gunna, Lil Baby", "Gunna feat. Lil Baby"])
def test_a_joined_artist_is_also_looked_for_by_its_first_name(ours):
    found, _ = _search([_result(artist="Gunna")], artist=ours)
    assert len(found) == 1


def test_a_whole_joined_name_still_matches_itself():
    found, _ = _search([_result(artist="Simon & Garfunkel")], artist="Simon & Garfunkel")
    assert len(found) == 1


def test_odd_results_are_skipped():
    found, _ = _search(["x", {}, {"artist": "Gunna"}, _result(duration=None), _result(duration=True)])
    assert found == []


@pytest.mark.parametrize("response", [
    requests.ConnectionError("down"),
    FakeResponse(error=requests.HTTPError("500")),
    FakeResponse(ValueError("not json")),
    FakeResponse({"data": "no"}),
    FakeResponse([1]),
])
def test_a_search_that_fails_is_a_plain_error(response):
    with pytest.raises(DeezerError):
        versions("Gunna", "Endless", 150, FakeSession(response))


def test_a_preview_is_fetched_whole():
    session = FakeSession(FakeResponse(chunks=[b"ab", b"cd"]))
    assert preview(PREVIEW, session) == b"abcd"
    assert session.calls[0][1]["allow_redirects"] is False


@pytest.mark.parametrize("url", [
    "http://cdnt-preview.dzcdn.net/a.mp3", "https://evil.example/a.mp3", "https://dzcdn.net.evil.example/a.mp3",
    "https://notdzcdn.net/a.mp3", "file:///etc/passwd", "", None])
def test_a_preview_off_deezers_https_hosts_is_refused_unasked(url):
    session = FakeSession(FakeResponse(chunks=[b"x"]))
    with pytest.raises(DeezerError):
        preview(url, session)
    assert session.calls == []


def test_a_preview_over_the_size_cap_is_refused():
    big = [b"x" * 1024 * 1024] * 3
    with pytest.raises(DeezerError, match="too big"):
        preview(PREVIEW, FakeSession(FakeResponse(chunks=big)))


def test_a_redirect_or_a_failed_fetch_is_a_plain_error():
    with pytest.raises(DeezerError):
        preview(PREVIEW, FakeSession(FakeResponse(status=302, chunks=[b"x"])))
    with pytest.raises(DeezerError):
        preview(PREVIEW, FakeSession(requests.Timeout("slow")))
    assert deezer.PREVIEW_LIMIT == 2 * 1024 * 1024


@pytest.mark.parametrize("ours, theirs", [
    ("Beyonc\u00e9", "Beyonce"), ("Beyonce", "Beyonc\u00e9"),
    ("Lil Baby & Gunna", "Gunna"),            # Any name of the joined artist, not only the first.
    ("Travis Scott, Drake, Gunna", "Gunna"),
])
def test_names_are_folded_and_every_joined_name_is_tried(ours, theirs):
    found, _ = _search([_result(artist=theirs)], artist=ours)
    assert len(found) == 1


def test_an_artist_name_inside_a_longer_word_is_not_the_artist():
    found, _ = _search([_result(artist="Gunnar Olla"), _result(artist="The Gunna Show", id=2)])
    assert [v.id for v in found] == [2]


def test_a_result_with_a_non_numeric_id_or_label_is_skipped_not_raised():
    found, _ = _search([_result(id="abc"), _result(explicit="yes", id=2), _result(id=3, explicit=None)])
    assert [v.id for v in found] == [3]


def test_a_session_it_made_is_closed(monkeypatch):
    made = []

    class Made(FakeSession):
        closed = False

        def close(self):
            self.closed = True

    def make():
        made.append(Made(FakeResponse({"data": []}) if len(made) == 0 else FakeResponse(chunks=[b"x"])))
        return made[-1]

    monkeypatch.setattr(deezer.requests, "Session", make)
    versions("Gunna", "Endless", 150)
    preview(PREVIEW)
    assert len(made) == 2 and all(session.closed for session in made)


def test_a_preview_which_trickles_in_past_the_deadline_is_given_up(monkeypatch):
    clock = iter([0, 1, 31, 32])
    monkeypatch.setattr(deezer.time, "monotonic", lambda: next(clock))
    with pytest.raises(DeezerError, match="too slow"):
        preview(PREVIEW, FakeSession(FakeResponse(chunks=[b"a", b"b", b"c"])))


COVER = "https://cdn-images.dzcdn.net/images/cover/abc/500x500-000000-80-0-0.jpg"


def _marks(results, **kwargs):
    session = FakeSession(FakeResponse({"data": results}))
    return marks("Artist One - Song One", session, **kwargs), session


def test_marks_maps_ids_to_labels():
    found, session = _marks([_result(id=1, explicit=1), _result(id=2, explicit=3)])
    assert found == {1: 1, 2: 3}
    url, kwargs = session.calls[0]
    assert url == "https://api.deezer.com/search"
    assert kwargs["params"] == {"q": "Artist One - Song One", "limit": 25}


def test_marks_skips_bad_rows():
    found, _ = _marks(["x", {}, {"explicit_content_lyrics": 1}, _result(id="abc"), _result(id=2, explicit="yes"),
                       _result(id=True), _result(id=3, explicit=0)])
    assert found == {3: 0}


@pytest.mark.parametrize("response", [
    requests.ConnectionError("down"),
    FakeResponse(error=requests.HTTPError("500")),
    FakeResponse({"data": "no"}),
])
def test_marks_raises_when_unreachable(response):
    with pytest.raises(DeezerError):
        marks("Artist One - Song One", FakeSession(response))


def test_marks_uses_the_short_timeout():
    _, session = _marks([])
    assert session.calls[0][1]["timeout"] == 5
    _, session = _marks([], timeout=2)
    assert session.calls[0][1]["timeout"] == 2


def _cover_session(chunks=(b"img",), type_="image/jpeg", status=200):
    return FakeSession(FakeResponse(chunks=chunks, headers={"Content-Type": type_}, status=status))


def test_cover_refuses_other_hosts():
    session = _cover_session()
    with pytest.raises(DeezerError):
        cover("https://example.com/x.jpg", session)
    assert session.calls == []


def test_cover_refuses_http():
    session = _cover_session()
    with pytest.raises(DeezerError):
        cover(COVER.replace("https", "http"), session)
    assert session.calls == []


def test_cover_refuses_too_big():
    with pytest.raises(DeezerError, match="too big"):
        cover(COVER, _cover_session(chunks=[b"x" * (COVER_MOST + 1)]))
    assert cover(COVER, _cover_session(chunks=[b"x" * COVER_MOST]))[0] == b"x" * COVER_MOST


def test_cover_refuses_svg():
    with pytest.raises(DeezerError):
        cover(COVER, _cover_session(type_="image/svg+xml"))
    with pytest.raises(DeezerError):
        cover(COVER, FakeSession(FakeResponse(chunks=[b"x"])))  # No type at all.


def test_cover_gives_bytes_and_type():
    session = _cover_session(chunks=[b"ab", b"cd"], type_="Image/PNG; charset=binary")
    assert cover(COVER, session) == (b"abcd", "image/png")
    assert session.calls[0][1]["allow_redirects"] is False


def test_cover_refuses_a_redirect_or_a_failed_fetch():
    with pytest.raises(DeezerError):
        cover(COVER, _cover_session(status=302))
    with pytest.raises(DeezerError):
        cover(COVER, FakeSession(requests.Timeout("slow")))


def test_a_cover_which_trickles_in_past_the_deadline_is_given_up(monkeypatch):
    clock = iter([0, 1, 31, 32])
    monkeypatch.setattr(deezer.time, "monotonic", lambda: next(clock))
    with pytest.raises(DeezerError, match="too slow"):
        cover(COVER, _cover_session(chunks=[b"a", b"b", b"c"]))
