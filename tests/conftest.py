"""
Shared test setup.

The tests only exercise the assistant's own logic, so they're meant to run anywhere -
including machines without the Pi's full set of packages installed. Where one of the
third party packages the modules import at the top isn't available, a minimal stand-in
is registered in its place. Nothing here is used when the real package is installed,
and no test ever reaches the network either way. The packages which have to be really
installed - those with no stand-in, and anthropic, whose stand-in isn't enough for the
plan-writing tests - are listed in requirements-dev.txt.
"""

import atexit
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import types

import pytest


# Nova's data and settings folders: moved into a temporary folder for the whole run, before
# anything imports voice_assistant, since its modules work out their files from them as
# they're imported. Each test redirects the files it knows about, so this is for the one it
# forgets: without it that would be the timers, volumes or memory of a real install on this
# machine. A folder already named in the environment is kept, so a runner can choose its own.
_scratch = None
for _variable, _name in (("NOVA_DATA", "data"), ("NOVA_CONFIG", "config")):
    if not os.environ.get(_variable):
        if _scratch is None:
            _scratch = tempfile.mkdtemp(prefix="nova-tests-")
            atexit.register(shutil.rmtree, _scratch, ignore_errors=True)
        os.environ[_variable] = os.path.join(_scratch, _name)
        os.makedirs(os.environ[_variable])


def _module_missing(name):
    """Whether a package can't be imported on this machine."""
    try:
        __import__(name)
        return False
    except ImportError:
        return True


# python-dotenv: only load_dotenv() is used, and the tests set any variables they need themselves.
if _module_missing("dotenv"):
    dotenv = types.ModuleType("dotenv")
    dotenv.load_dotenv = lambda *args, **kwargs: False
    sys.modules["dotenv"] = dotenv


# anthropic: the client class, the timeout helper and the error types llm.py catches.
# Tests replace the client with their own fake, so none of this ever makes a request.
if _module_missing("anthropic"):
    anthropic = types.ModuleType("anthropic")

    class AnthropicError(Exception):
        pass

    class APIError(AnthropicError):
        pass

    class APIConnectionError(APIError):
        pass

    class APITimeoutError(APIConnectionError):
        pass

    class APIStatusError(APIError):
        status_code = 500

    class AuthenticationError(APIStatusError):
        status_code = 401

    class RateLimitError(APIStatusError):
        status_code = 429

    class Anthropic:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    anthropic.Anthropic = Anthropic
    anthropic.Timeout = lambda *args, **kwargs: ("timeout", args, kwargs)
    for error in (AnthropicError, APIError, APIConnectionError, APITimeoutError,
                  APIStatusError, AuthenticationError, RateLimitError):
        setattr(anthropic, error.__name__, error)
    sys.modules["anthropic"] = anthropic


# spotipy: the client and OAuth classes, and the token file's handler. Tests swap in their own
# fakes for the first two.
if _module_missing("spotipy"):
    spotipy = types.ModuleType("spotipy")
    oauth2 = types.ModuleType("spotipy.oauth2")

    class Spotify:
        def __init__(self, *args, **kwargs):
            self.kwargs = kwargs

    class SpotifyOAuth:
        def __init__(self, *args, **kwargs):
            self.kwargs = kwargs

    class SpotifyOauthError(Exception):
        def __init__(self, message, error=None, error_description=None, *args, **kwargs):
            super().__init__(message)
            self.error = error

    class CacheFileHandler:
        """Keeps the token in its file, as spotipy's own does."""

        def __init__(self, cache_path=None, username=None, encoder_cls=None):
            self.cache_path = cache_path

        def get_cached_token(self):
            try:
                with open(self.cache_path) as file:
                    return json.load(file)
            except FileNotFoundError:
                return None

        def save_token_to_cache(self, token_info):
            with open(self.cache_path, "w") as file:
                json.dump(token_info, file)

    spotipy.Spotify = Spotify
    oauth2.SpotifyOAuth = SpotifyOAuth
    oauth2.SpotifyOauthError = SpotifyOauthError
    oauth2.CacheFileHandler = CacheFileHandler
    spotipy.oauth2 = oauth2
    sys.modules["spotipy"] = spotipy
    sys.modules["spotipy.oauth2"] = oauth2


# soundfile: only used to read sound files, which the tests that need it skip without.
if _module_missing("soundfile"):
    sys.modules["soundfile"] = types.ModuleType("soundfile")


# sounddevice: only its input and output streams, which the tests replace with their own fakes.
if _module_missing("sounddevice"):
    sounddevice = types.ModuleType("sounddevice")
    sounddevice.InputStream = None
    sounddevice.OutputStream = None
    sys.modules["sounddevice"] = sounddevice


# requests: get() and Session, which the tests replace with their own fakes, and the
# errors the modules catch.
if _module_missing("requests"):
    requests = types.ModuleType("requests")

    class RequestException(Exception):
        def __init__(self, *args, response=None):
            super().__init__(*args)
            self.response = response

    class Session:
        def __init__(self):
            self.headers = {}

    requests.RequestException = RequestException
    requests.HTTPError = type("HTTPError", (RequestException,), {})
    requests.ConnectionError = type("ConnectionError", (RequestException,), {})
    requests.Timeout = type("Timeout", (RequestException,), {})
    requests.Session = Session
    requests.Response = type("Response", (), {})
    requests.get = None
    sys.modules["requests"] = requests


# openwakeword: the wake word Model and Silero's VAD. Tests give the detectors their
# own fakes for both, so no model ever has to be downloaded.
if _module_missing("openwakeword"):
    openwakeword = types.ModuleType("openwakeword")
    openwakeword_model = types.ModuleType("openwakeword.model")
    openwakeword_vad = types.ModuleType("openwakeword.vad")
    openwakeword_model.Model = None
    openwakeword_vad.VAD = None
    openwakeword.model = openwakeword_model
    openwakeword.vad = openwakeword_vad
    sys.modules["openwakeword"] = openwakeword
    sys.modules["openwakeword.model"] = openwakeword_model
    sys.modules["openwakeword.vad"] = openwakeword_vad


# websocket-client: the connection function and the two errors ha_registry.py catches.
# Tests replace create_connection with their own fake, so nothing ever connects.
if _module_missing("websocket"):
    websocket = types.ModuleType("websocket")
    websocket.create_connection = None
    websocket.WebSocketException = type("WebSocketException", (Exception,), {})
    websocket.WebSocketTimeoutException = type("WebSocketTimeoutException", (websocket.WebSocketException,), {})
    sys.modules["websocket"] = websocket


class FakeConfig:
    """Stands in for Config, returning sections from a plain dict instead of config.yaml."""

    def __init__(self, data=None):
        self.data = data or {}

    def section(self, name):
        return self.data.get(name, {})

    def apply(self, changes):
        """As Config.apply: the changes, each (section, name) to its value, swapped in whole."""
        data = dict(self.data)
        for (section, name), value in changes.items():
            data[section] = {**data.get(section, {}), name: value}
        self.data = data


@pytest.fixture(autouse=True)
def no_tailscale(monkeypatch):
    """
    Has every test take this machine for one without Tailscale, as a brain listens on its
    Tailscale address too - see network.py - and one made by a test, on a machine which has
    Tailscale, would be listening to that tailnet.
    """
    from voice_assistant import network
    monkeypatch.setattr(network, "TAILSCALE_INTERFACE", "nova-test-none")


@pytest.fixture
def make_config():
    """Builds a FakeConfig from keyword sections, e.g. make_config(timers={...})."""
    return lambda **sections: FakeConfig(sections)


@pytest.fixture
def real_logging(monkeypatch):
    """
    Nova's own setup_logging, for a test to call with the path of a log file, and everything it
    changes put back afterwards: the handlers it adds to the root logger, the root logger's level,
    the hook for an error which ends a thread, and whether transcripts are logged. The level was
    once left at INFO, so every later test's caplog met INFO lines it never meant to read, which
    the root logger's usual WARNING keeps out.
    """
    from voice_assistant import logging_setup

    root = logging.getLogger()
    level = root.level
    transcripts = logging_setup.transcripts_logged()
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    added = []

    def set_up(log_file):
        handlers = logging_setup.setup_logging(log_file)
        added.extend(handlers)
        return handlers

    yield set_up
    for handler in added:
        root.removeHandler(handler)
        handler.close()
    root.setLevel(level)
    logging_setup.log_transcripts(transcripts)
