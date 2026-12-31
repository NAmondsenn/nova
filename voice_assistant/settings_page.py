"""
Settings Page Module.

A page for looking after Nova from a phone or a laptop: how it's doing, each
satellite's microphone mute, what's playing on it, the lights and Home Assistant's
scripts and scenes, its volumes, the timers and alarms, what Nova remembers, its keys
and its main settings. The brain serves it, for every satellite - see brain.py - and
what's a satellite's own is looked up in its session at each request, so the page
never holds one which has gone.

Only the user gets in. It listens on this machine alone, and Tailscale passes the
tailnet's requests on to it over HTTPS, with its own certificate -

    tailscale serve --bg --https=443 http://127.0.0.1:8765

- saying whose they are: only the logins in settings_page.allow are let in. A change
also has to come from the page itself, with a header only it sends, so that another
website the user happens to visit can't make one in their name.

It can be served through Nginx Proxy Manager too, at an address of the user's own, on a
second port - settings_page.proxy_port - which answers only NPM's address, in
settings_page.proxy_from. There, Tailscale's header is never trusted, whatever it says:
before anything but the page's own files, the page's password has to be given, for a
login kept in a cookie - see page_password.py. Replacing the password there also needs
the current one, and what a password alone isn't proof enough for - approvals (see
approvals.py), satellites' passwords, the addresses Nova sends keys to and what updates
follow - is at the Tailscale address only, whatever the login. An install whose password
address is as private as its tailnet can let it do all of that too, with
settings_page.proxy_everything: only how the page is let in then differs.

Keys are only ever written, never shown back - the page just says whether each is
set, and a new one is used once Nova restarts, which the page can do. Settings are
saved to this install's own ~/.config/nova/config.yaml, the one before kept beside it
as config.yaml.bak, and most are used straight away, from the next moment they're
needed, on every satellite - see Brain.apply_settings. Those which make a connection or
a player, such as a server's address, wait for a restart, as one swapped half way is
where things go wrong, and the page says which each setting is.
"""

import base64
import hashlib
import hmac
import html
import json
import logging
import math
import os
import re
import secrets
import shutil
import socket
import threading
import time
import unicodedata
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union
from urllib.parse import parse_qs, urlsplit

import requests
import yaml

from voice_assistant import (code_version, helper_changes, page_address, paths, plan_notes, satellite_names, shortcut,
                             sounds, storage, timeline)
from voice_assistant.approvals import CANT_ASK, DIDNT_CHECK, NO_SUCH
from voice_assistant.batteries import HOME_FAILURES
from voice_assistant.clean_store import switched_on
from voice_assistant.clock import format_duration
from voice_assistant.computers import COMPUTER_MACHINES, match_app, plain as plain_app
from voice_assistant.config import CHOICES, LIMITS, Config, ConfigError, check, clashes, limit_problem
from voice_assistant.devices import AppDevice
from voice_assistant.football import FootballUnavailable
from voice_assistant.google_calendar import READ_FAILURES, ClientRefused, GoogleSignInError, SignInNeeded
from voice_assistant.lists import joined
from voice_assistant.logging_setup import TRANSCRIPT
from voice_assistant.memory import MOST_FACTS
from voice_assistant.music import PHONE_MUSIC, _chosen, why_no_music, why_no_player
from voice_assistant.navidrome import CLIP_BITRATE, NavidromeError
from voice_assistant.ntfy import RETOPIC
from voice_assistant.page_password import LOGIN_DAYS, Logins, PagePassword, WrongTries
from voice_assistant.passkeys import LONGEST_NAME, MOST_PASSKEYS, Passkey
from voice_assistant.satellite_rooms import MUSIC_IN
from voice_assistant.spotify_controller import SpotifySignIn, SpotifySignInError, brains_speaker, spotify_oauth
from voice_assistant.undo import UndoShelf
from voice_assistant.usage import PLANNING_PRICES, PLANNING_PRICES_TAKEN
from voice_assistant.webauthn import NotVerified, b64url, check_registration, from_b64url, rp_id

# Logger setup
logger = logging.getLogger(__name__)

# The page itself, by the path it's asked for at.
WEB_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
FILES = {"/": ("settings.html", "text/html; charset=utf-8"),
         "/settings.js": ("settings.js", "text/javascript; charset=utf-8"),
         # The list's rules, which never touch the page - loaded before settings.js.
         "/settings_list.js": ("settings_list.js", "text/javascript; charset=utf-8"),
         # What the page offers in the window of Nova's own app for phones, which never touches the page either -
         # loaded before settings.js too.
         "/phone_app.js": ("phone_app.js", "text/javascript; charset=utf-8"),
         # Find music's rules, which never touch the page either - loaded before settings.js too.
         "/music_search.js": ("music_search.js", "text/javascript; charset=utf-8"),
         "/settings.css": ("settings.css", "text/css; charset=utf-8"),
         # The night sky behind the settings page and the phone's approval page.
         "/sky.js": ("sky.js", "text/javascript; charset=utf-8"),
         # Base64url for passkeys, used by the settings page and the phone's approval page.
         "/base64url.js": ("base64url.js", "text/javascript; charset=utf-8"),
         # What money is called, for the settings page and the Jobs page, loaded before the scripts which say it.
         "/pounds.js": ("pounds.js", "text/javascript; charset=utf-8"),
         "/icon.svg": ("icon.svg", "image/svg+xml"),
         # The Wrapped's story page - see wrapped.py - which asks /api/wrapped for what it shows.
         "/wrapped": ("wrapped.html", "text/html; charset=utf-8"),
         "/wrapped.js": ("wrapped.js", "text/javascript; charset=utf-8"),
         # The story's cards and words, which never touch the page - loaded before the scripts which draw them.
         "/wrapped_story.js": ("wrapped_story.js", "text/javascript; charset=utf-8"),
         # Each card drawn from them, then the story's sound and the summary as a picture to save, which the
         # page plays and offers where it has them - all loaded before wrapped.js, which runs them.
         "/wrapped_cards.js": ("wrapped_cards.js", "text/javascript; charset=utf-8"),
         "/wrapped_sound.js": ("wrapped_sound.js", "text/javascript; charset=utf-8"),
         "/wrapped_image.js": ("wrapped_image.js", "text/javascript; charset=utf-8"),
         "/wrapped.css": ("wrapped.css", "text/css; charset=utf-8"),
         # Each kind of card's own look - loaded after wrapped.css, the stage's.
         "/wrapped_cards.css": ("wrapped_cards.css", "text/css; charset=utf-8"),
         # The plans page - see plan_notes.py - which asks /api/plans for what it shows.
         "/plans": ("plans.html", "text/html; charset=utf-8"),
         "/plans.js": ("plans.js", "text/javascript; charset=utf-8"),
         # Drawing what somebody wrote as safe HTML, which the plans page and the Jobs page both load first.
         "/note.js": ("note.js", "text/javascript; charset=utf-8"),
         "/plans.css": ("plans.css", "text/css; charset=utf-8"),
         # What drawNote draws, looked after in one place for both pages which draw it.
         "/note.css": ("note.css", "text/css; charset=utf-8"),
         # The Jobs page - see helper.py - which asks /api/jobs for what the helper has done.
         "/jobs": ("jobs.html", "text/html; charset=utf-8"),
         "/jobs.js": ("jobs.js", "text/javascript; charset=utf-8"),
         "/jobs.css": ("jobs.css", "text/css; charset=utf-8"),
         # The article page - see article.py - which asks /api/article for the kept articles.
         "/article": ("article.html", "text/html; charset=utf-8"),
         "/article.js": ("article.js", "text/javascript; charset=utf-8"),
         "/article.css": ("article.css", "text/css; charset=utf-8"),
         # The phone's approval page's script - the page itself is at /approve/<request id>.
         "/approve.js": ("approve.js", "text/javascript; charset=utf-8"),
         # Outfit, by The Outfit Project Authors, under the SIL Open Font License -
         # see web/Outfit-OFL.txt.
         "/Outfit.woff2": ("Outfit.woff2", "font/woff2"),
         # Bricolage Grotesque, by The Bricolage Grotesque Project Authors, under the SIL Open Font License -
         # see web/BricolageGrotesque-OFL.txt. The latin part of the variable font (weight and optical size
         # axes) as Google Fonts serves it for the Wrapped's page and its saved picture: the "latin" block of
         # css2?family=Bricolage+Grotesque:opsz,wght@12..96,300..800, fonts.gstatic.com/s/bricolagegrotesque/v10/
         # 3y9K6as8bTXq_nANBjzKo3IeZx8z6up5BeSl9D4dj_x9PpZBMlGIInE.woff2
         "/BricolageGrotesque.woff2": ("BricolageGrotesque.woff2", "font/woff2")}

# The files the page itself is made of, whose hash tells a page left open across an
# update that it's out of date - see page_version. Not the Wrapped's or the plans': they are
# read once, as they're opened, and ask for nothing after, so a change to one would only reload
# a settings page for nothing. The approval page's are, as it asks the brain for the request it shows.
PAGE_FILES = ("settings.html", "settings_list.js", "phone_app.js", "music_search.js", "settings.js", "settings.css",
              "sky.js", "base64url.js", "pounds.js", "approve.html", "approve.js")

# Sent with every answer: nothing but the page's own files may run in it, no other
# site may show it in a frame, and nothing is kept in a cache.
SAFETY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

# What writing an answer raises when the browser, or a clock, has gone before it's written - a
# phone locked, a tab closed, a clock's Wi-Fi dropped mid-poll. Nothing went wrong at Nova's end.
HUNG_UP = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)

# The answer to a request which went wrong inside Nova, from either page's server - its
# traceback goes to the log, which the page's Recent problems reads.
WENT_WRONG = "Nova hit a problem doing that. Its log says what."
# The Jobs page's: what the helper's own words cut to, and what is said where it can't be had. Its words are
# somebody else's text - the page draws them as text only - so they're cut to the sizes its contract allows.
JOB_ID = re.compile(r"[0-9a-f]{32}")
JOB_STATUSES = ("queued", "running", "done", "failed", "stopped", "limit")
MOST_JOB_TEXT = 20_000
MOST_STEPS = 200
# What a change has as well - see helper_changes.py. Its code change is the longest thing the page is sent.
MOST_DIFF = 100_000
MOST_OPTIONS = 4
MOST_ALSO = 50
MOST_PICTURES = 10
JOB_STAGES = ("looking", "planning", "building", "checking", helper_changes.GOING_LIVE)
CARD_FLAGS = ("rules", "approvals")
# The page where a card is put live, as the one kind of address the Jobs page makes a link of: https, a host by its
# name or its number, perhaps a port, and a path in plain characters. There is no user part, which would stand where
# the host is read; and no host a browser reads as another than is written, such as "0x7f.1".
_HOST_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_BYTE = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
CARD_LINK = re.compile(rf"https://(?:(?:{_HOST_LABEL}\.)*(?=[A-Za-z]){_HOST_LABEL}|{_BYTE}(?:\.{_BYTE}){{3}})"
                       r"(?::[1-9]\d{0,4})?(?:[/?#][A-Za-z0-9/?#._~%&=+:,;-]*)?", re.ASCII)
MOST_LINK = 500
# One of a job's pictures, as the page asks for it, and what one is sent with: kept by the browser alone, and one
# opened by itself can run, load or ask for nothing.
JOB_PICTURE = re.compile(rf"/api/jobs/({JOB_ID.pattern})/pictures/({helper_changes.PICTURE_NAME})")
PICTURE_HEADERS = {"Cache-Control": "private",
                   "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; "
                                              "sandbox"}
NO_SUCH_JOB = "There's no such job."
HELPER_UNREACHABLE = "Can't reach your helper right now."
STOPPED_SAID = "Stopped."
# What the log says he did about a change, by which of the helper's five it was: none of the job's words.
SAID_OF_A_CHANGE = {
    helper_changes.ANSWER: "answered one of the helper's questions",
    helper_changes.AGAIN: "had one of the helper's changes built again",
    helper_changes.DROP: "dropped one of the helper's changes",
    helper_changes.TAKE_OVER: "had the line to carry on one of the helper's jobs with Claude",
    helper_changes.PUT_BACK: "asked for one of the helper's changes to be put back",
}

# The settings on the page - the ones most likely to change - what each is for, and
# whether it's used "now", straight away, or once Nova restarts - those which make a
# connection or a player.
EDITABLE = [
    ("music", "player", "What plays the music", "restart"),
    ("navidrome", "url", "Navidrome's address", "restart"),
    ("navidrome", "username", "Navidrome's user for Nova", "restart"),
    ("music", "offer_downloads", "Offer to download what Navidrome doesn't have", "now"),
    ("music", "song_download_minutes", "Minutes to wait for a song to download", "now"),
    ("music", "album_download_minutes", "Minutes to wait for an album to download", "now"),
    ("soulsync", "url", "SoulSync's address", "now"),
    # Read when an update starts - see brain_update.py - so straight away.
    ("updates", "idle_wait_minutes", "Minutes to wait for Nova to be free before updating", "now"),
    # Read from the settings file by the update scripts as an update starts - see
    # scripts/update_target.sh - so straight away, whatever the running settings hold.
    ("updates", "follow", "Updates follow", "now"),
    # Read at each snooze - see clock_snooze.py.
    ("timers", "snooze_minutes", "Minutes a snooze lasts", "now"),
    # The whole clean songs feature's switch, read at each use - see clean_store.switched_on.
    ("clean_check", "enabled", "Keep clean songs out of the library", "now"),
    # Read at each song, so straight away - see docs/decisions/0022. The thresholds were set
    # from a test on real songs, so they stay in config.yaml.
    ("clean_check", "swap_tries", "Tries to swap a clean song", "now"),
    ("clean_check", "music_folder", "Music folder", "now"),
    ("clean_check", "soulsync_admin", "SoulSync admin profile", "now"),
    # Read at each minute's look - see clean_schedule.py and docs/decisions/0022, section 8.
    ("clean_check", "nightly", "Check the library every night", "now"),
    ("clean_check", "nightly_time", "Nightly library check at", "now"),
    ("clean_check", "weekly_note", "Send a weekly note", "now"),
    ("clean_check", "weekly_day", "Weekly note on", "now"),
    ("clean_check", "weekly_time", "Weekly note at", "now"),
    ("football", "kickoff_minutes", "Minutes before kick-off that Nova says a match is starting", "now"),
    # Read each time the news is asked for, so a save is used at once - see news.py.
    ("news", "bbc", "Headlines from the BBC", "now"),
    ("news", "sky", "Headlines from Sky News", "now"),
    ("news", "guardian", "Headlines from the Guardian", "now"),
    ("news", "stories", "Most stories when you ask for the news", "now"),
    ("news", "sites", "Sites searched for a topic's news, separated by commas", "now"),
    # Read by the article's writer each day - see article.py.
    ("article", "enabled", "Write a daily article", "now"),
    ("article", "weekday_time", "Weekdays from", "now"),
    ("article", "weekend_time", "Weekends from", "now"),
    ("article", "spoken", "Nova asks if you want to hear it when you first talk to her", "now"),
    ("article", "lab", "Lab problems", "now"),
    ("article", "nova", "Nova herself", "now"),
    ("article", "coming_up", "Coming up", "now"),
    ("article", "leaving", "Leaving time", "now"),
    ("article", "weather", "Weather", "now"),
    ("article", "football", "Football", "now"),
    ("article", "news", "The news", "now"),
    # Read at each journey asked, and each look at a watched one - see journeys.py.
    ("journeys", "buffer_minutes", "Minutes to spare when working out when to leave", "now"),
    ("journeys", "reminder_minutes", "Minutes before the time to leave that the reminder rings", "now"),
    ("journeys", "check_every_minutes", "Minutes between looks at the traffic for a reminder", "now"),
    ("journeys", "watch_minutes", "Minutes before the time to leave that Nova starts looking at the traffic", "now"),
    ("journeys", "change_minutes", "Minutes the time to leave must move by to be worth saying", "now"),
    ("journeys", "heavy_minutes", "Minutes over a clear road that make traffic heavy", "now"),
    ("journeys", "heavy_percent", "Percent over a clear road that make traffic heavy", "now"),
    ("journeys", "monthly_requests", "Most journeys Nova asks Google for in a month", "now"),
    ("journeys", "distance_unit", "Distances said in", "now"),
    ("journeys", "town", "Your town", "now"),
    # Read at each "search for" on a computer.
    ("computer", "search_site", "Search site for 'search for' on a computer", "now"),
    # Sent with each "mute the mic" at a computer.
    ("computer", "mic_mute_minutes", "Minutes a computer's microphone stays muted", "now"),
    # Sent to a computer with its state, which tells the brain whenever it's away - see whereabouts.py.
    ("computer", "home_network", "Home network, for telling when a computer is away", "now"),
    # Sent to a push-to-talk satellite with its state, so a save reaches it at once - see Session.send_state.
    ("computer", "screen_orb", "Show Nova on the computer's screen while it listens and speaks", "now"),
    ("computer", "screen_orb_place", "Where on the screen", "now"),
    ("computer", "screen_orb_size", "Size on the screen", "now"),
    ("home_assistant", "url", "Home Assistant's address", "restart"),
    ("ntfy", "url", "Your ntfy server", "restart"),
    ("ntfy", "alerts", "Topics read out as they arrive, separated by commas", "restart"),
    ("ntfy", "phone", "Topic for sending things to your phone", "now"),
    ("ntfy", "reminders", "Topic for reminders nobody answered", "now"),
    ("ntfy", "restarts", "Topic for Nova restarting after a problem", "now"),
    ("ntfy", "quiet_from", "Quiet hours start at", "now"),
    ("ntfy", "quiet_until", "Quiet hours end at", "now"),
    ("thresholds", "silence_duration", "Seconds of quiet which end what you're saying", "now"),
    ("thresholds", "press_voice_drop_db", "Quieter than your voice that counts as stopped, at a computer (dB)", "now"),
    ("thresholds", "press_no_words_seconds", "Seconds without a new word that end it, at a computer", "now"),
    ("thresholds", "recording_timeout", "Longest request, in seconds", "now"),
    ("thresholds", "wake_word_confidence", "How sure Nova must be it heard its wake word", "now"),
    ("thresholds", "media_wake_word_confidence",
     "How sure Nova must be it heard its wake word while something's playing in the room", "now"),
    ("thresholds", "voice_check", "How sure Nova must be it's your voice", "now"),
    ("logging", "log_transcripts", "Keep what's said in the logs", "now"),
    ("sounds", "listening_enabled", "The blip when Nova's listening", "now"),
    ("sounds", "chime_enabled", "The chime for done", "now"),
    ("sounds", "reminder_enabled", "The sound before alerts and warnings", "now"),
    # Each with a "Hear it" - see hear_sound.
    ("sounds", "alarm_sound", "Alarm", "now"),
    ("sounds", "timer_sound", "Timer", "now"),
    ("sounds", "announcement_sound", "Before reminders, alerts and messages", "now"),
    ("sounds", "chime_sound", "Chime for done", "now"),
    ("sounds", "chime_loudness", "Loudness of the chime for done, in percent of Nova's volume", "now"),
    ("sounds", "volume_sound", "Volume beep", "now"),
    ("web_search", "enabled", "Search the web when it needs to", "now"),
    ("conversation", "history_max_age", "Seconds Nova remembers what was just said", "now"),
    # Read as each turn and reply of a conversation is made, so a save is used at once.
    ("conversation", "enabled", "Conversations can be started", "now"),
    ("conversation", "pause_seconds", "Seconds of quiet which end your turn", "now"),
    ("conversation", "longest_turn", "Longest turn, in seconds", "now"),
    ("conversation", "idle_minutes", "Minutes of quiet which end a conversation", "now"),
    ("conversation", "ignore_lone_words", "Ignore a lone word between turns", "now"),
    ("conversation", "talk_over", "What cuts in on a reply", "now"),
    ("conversation", "dip_level", "How far a reply turns down when you talk", "now"),
    ("conversation", "bigger_model", "Model for planning", "now"),
    ("conversation", "switch_itself", "Nova may move up by itself", "now"),
    ("conversation", "history_exchanges", "Most turns a conversation remembers", "now"),
    # Read as a plan is written or saved, so a save is used at once.
    ("plans", "enabled", "Write up plans from conversations when you ask", "now"),
    ("plans", "repository", "The vault's git address", "now"),
    ("plans", "key_file", "The brain's key for the vault", "now"),
    ("plans", "folder", "The vault's folder for plans", "now"),
    ("plans", "read_out", "How many plans \"what plans do I have\" reads out", "now"),
    ("voice", "speed", "Speaking speed", "now"),
    ("mqtt", "host", "Home Assistant's MQTT host", "restart"),
    ("mqtt", "port", "Its port", "restart"),
    ("mqtt", "username", "Nova's MQTT user", "restart"),
    ("display", "port", "Port the clock displays connect on", "restart"),
    # Read as each computer is sent its state, and as each notification is sent - see page_address.py.
    ("settings_page", "address", "This page's address", "now"),
    # Read at each request through the proxy. Switching it on needs an approval - see _approve_raises.
    ("settings_page", "proxy_everything", "Let the password address do everything", "now"),
    ("usage", "daily_limit", "Daily spending alert, in pounds", "now"),
    ("usage", "pounds_per_dollar", "Pounds per dollar, for what Claude costs", "now"),
    ("usage", "input_price", "Claude's price per million input tokens, in dollars", "now"),
    ("usage", "output_price", "Claude's price per million output tokens, in dollars", "now"),
    ("usage", "bigger_input_price", "The planning model's price per million input tokens, in dollars", "now"),
    ("usage", "bigger_output_price", "The planning model's price per million output tokens, in dollars", "now"),
    ("usage", "search_price", "Claude's price per 1,000 web searches, in dollars", "now"),
    # Read at each request to the helper and each job handed over - see helper.py. Raising a limit, or having the
    # key pay, needs an approval, as an approvals setting does - see _approve_raises.
    ("helper", "url", "The helper's address", "now"),
    ("helper", "job_limit", "Most one job may cost, in pounds", "now"),
    ("helper", "day_limit", "Most your helper may spend in a day, in pounds", "now"),
    # Sent with each change, as they are then. The page shows the two limits only while the key pays.
    ("helper", "code_pays", "Who pays for code work", "now"),
    ("helper", "code_job_limit", "Most one piece of code work may cost, in pounds", "now"),
    ("helper", "code_day_limit", "Most all code work may cost in a day, in pounds", "now"),
    # Read as each job is handed over, with "Your town" under Journeys - see ActionExecutor._where_he_is.
    ("helper", "websites", "Use websites", "now"),
    ("helper", "outcode", "First half of your postcode", "now"),
    ("wrapped", "enabled", "Make a Wrapped of your listening", "now"),
    ("wrapped", "monthly", "A smaller one each month", "now"),
    ("wrapped", "yearly_month", "Month the yearly one is ready, on the 1st", "now"),
    ("new_music", "follow_top_artists", "How many of your top artists to follow for new releases, once a month",
     "now"),
    ("new_music", "playlist", "Playlist for 'find me something new', which Nova makes each morning", "now"),
    ("new_music", "days", "Days of new music it holds", "now"),
    # After the new music's three, so the tall one of those sits beside a label and box like itself on a wide
    # screen, rather than beside this switch with a hole above it.
    ("spotify", "pause_while_speaking", "Pause Spotify while Nova talks", "now"),
    # Sent to a phone with its state, so a save reaches it straight away - see brain.SENT_IN_STATE. Raising either
    # time needs an approval - see _approve_raises.
    ("phone", "stop_minutes", "Minutes a stop may last before hands-free ends", "now"),
    ("phone", "walk_minutes", "Minutes a walk lasts before Nova asks", "now"),
    ("phone", "wake_word_confidence", "How sure the phone must be it heard Hey Nova", "now"),
    # Read at each approval asked for - see approvals.py. Raising one needs an approval - see save_settings.
    ("approvals", "trust_minutes", "Minutes one approval lasts", "now"),
    ("approvals", "wait_minutes", "Minutes to wait for an answer", "now"),
    ("approvals", "album_count", "Albums that make a download need approval", "now"),
]
# What a label alone doesn't say - what leaves the house, what a blank or a 0 means - which the page
# draws as a small line under the label, so the label only names the setting. Keyed as CHOICES is.
HELP = {
    ("clean_check", "enabled"): "Sends each song's artist and title to Deezer and LRCLIB",
    ("computer", "home_network"): "Blank for the brain's own",
    ("journeys", "town"): ("Told to Claude, to tell which place you mean. While Use websites is on, your helper may "
                           "tell websites which ask. Your phone gives the town it's in itself."),
    ("news", "sites"): "Blank for any site; some, such as the BBC, don't allow it",
    ("helper", "url"): "Blank for no helper",
    ("helper", "code_pays"): ("Your Claude plan costs nothing extra but can run out for a few hours. Your key is paid "
                              "by use, within the two limits below."),
    ("helper", "code_job_limit"): "Work which gets there stops, and Nova tells you",
    ("helper", "code_day_limit"): "For every piece of code work that day together",
    ("helper", "outcode"): "Told to websites which ask where you are, such as AB1. Never the whole postcode",
    ("web_search", "enabled"): "About a penny a search",
    ("thresholds", "voice_check"): "0 for no check",
    ("sounds", "chime_loudness"): "100 for the same; save a change before you press Hear it",
    ("updates", "follow"): "Every change brings work in progress too",
    ("settings_page", "address"): "For links in notifications and the computer apps' menu",
    ("settings_page", "proxy_everything"): "Approvals and satellites too; only for one the internet can't reach",
    ("usage", "daily_limit"): "0 for none",
    ("wrapped", "yearly_month"): "12 for December",
    # Followed once a month, so a change after this month's is used at next month's.
    ("new_music", "follow_top_artists"): "0 for none; a change is used at the next following",
}
# Said of a setting which isn't saved while an update can still be taken back to code which doesn't
# have it - see SettingsPage._unknown_to_the_code_before. Takes its label, or several, and "it" or "them".
NOT_YET = ("{} can't be saved yet. Nova has just updated and could still go back to the version before, "
           "which doesn't have {}. Try again in a minute.")
# How the page says which each is.
NOW = "Used straight away"
LATER = "Used once Nova restarts"

# How sure the voice check must be, and what's said under it while it does nothing: a new
# install has no check, and the setting alone read as if one were running.
VOICE_CHECK = ("thresholds", "voice_check")
# Said under the planning model's two price boxes while the model chosen is one Nova has a price for, which
# it uses in their place - see usage.PLANNING_PRICES.
PLANNING_PRICE_BOXES = {("usage", "bigger_input_price"): 0, ("usage", "bigger_output_price"): 1}
PLANNING_PRICE_IN_USE = ("Nova uses ${price:.2f}, Anthropic's list price for the chosen planning model on {taken}. "
                         "This box is used only for a model Nova has no price for.")
NO_VOICE_CHECK = ("No connected satellite has a trained voice check, so this does nothing yet and any voice can "
                  "wake Nova. One is trained on the satellite, from recordings of you saying its wake "
                  "word: the wake-word guide says how.")

# The keys, and what each is for. Claude's can be under an older name too.
KEYS = [("ANTHROPIC_API_KEY", "Claude"), ("HA_TOKEN", "Home Assistant (an administrator's token)"),
        ("MQTT_PASSWORD", "Home Assistant's MQTT"), ("NAVIDROME_PASSWORD", "Navidrome"),
        ("SOULSYNC_API_KEY", "SoulSync"), ("SOULSYNC_ADMIN_PASSWORD", "SoulSync admin"),
        ("NTFY_TOKEN", "ntfy"), ("SPOTIFY_CLIENT_ID", "Spotify client ID"),
        ("SPOTIFY_CLIENT_SECRET", "Spotify client secret"),
        # No secret, but read from the keys file as they are, where set-up writes it: without a tile a brain
        # set up by hand could only be given it by editing that file.
        ("SPOTIFY_REDIRECT_URI", "Spotify redirect address"),
        ("GOOGLE_CLIENT_ID", "Google client ID"), ("GOOGLE_CLIENT_SECRET", "Google client secret"),
        ("GOOGLE_PLACES_KEY", "Google Places key"),
        ("HELPER_KEY", "Your helper's key")]
OLDER_NAMES = {"ANTHROPIC_API_KEY": ["Claude_API_Key"]}
# The keys which are addresses: where Spotify sends a sign-in back to. Through NPM, where the page's
# password is the only proof, one is no more changed than a server's address is - see SERVER_ADDRESSES.
ADDRESS_KEYS = ("SPOTIFY_REDIRECT_URI",)

# Said in Calendars and lists, and to a sign-in, until Nova has Google's keys - read as it
# starts, as the calendar is made then.
NO_GOOGLE = "The calendar needs Google, which isn't set up. Add its client ID and secret under Keys."
# Said of the music when no player is chosen, as on a new install, or Nova's config isn't known, so
# neither player can be blamed - the page's own words for it, in settings.js. Shown in Music, where
# the choice is just below, so the reader isn't sent where they are.
NO_PLAYER = "Music needs a music player, which isn't set up. Choose Navidrome or Spotify below."
# What the page says of the parts which need Home Assistant, before it is set up, and to their buttons -
# the page's own words for it too, in settings.js. "This" is the section, or what was pressed in it.
NO_HOME = "This needs Home Assistant, which isn't set up. Add its address under Everything else, and its token under Keys."
CANT_REACH_HOME = "Nova can't reach Home Assistant right now."
# What a sign-in to Spotify is answered with when Spotify isn't the player, or hasn't its keys - only
# a race meets it, as the page offers no sign-in then.
NO_SPOTIFY = "Signing in needs Spotify, which isn't set up. Choose it under Music, and add its client ID and secret under Keys."
# Music and Devices with no satellite at all - a first visit, which isn't something broken.
NO_SATELLITES = "This needs a satellite, and none has been added. Add one under Satellites."
# What the page says when Google no longer takes Nova's sign-in, or its client.
SIGN_IN_AGAIN = "Google needs signing in again."
CHECK_GOOGLES_KEYS = "Google didn't accept the client ID or secret - check both under Keys."
GOOGLE_OUT_OF_REACH = "Nova can't reach Google right now."
# What a change is answered with when it couldn't be written - a file, most often - with where the page shows
# why: each is logged as an error, which Recent problems lists.
SAYS_WHY = "Recent problems, under Status, says why."
COULDNT_SAVE = f"Couldn't save that. {SAYS_WHY}"

# The most a request may send, in bytes.
MOST_BODY = 64 * 1024

# Find music: the most characters of a search that's used, and of ids whose states are answered at once
# (a page of rows is 8, so this is three pages' worth).
MOST_SEARCH_WORDS = 100
MOST_STATES = 24
NOT_IN_SEARCH = "That song isn't in a recent search."
MUSIC_SEARCH_UNAVAILABLE = "Music search isn't available."

# The cookie an NPM login is kept in, and the longest password or cookie looked at -
# anything longer is refused unchecked, so a megabyte sent as a guess costs nothing.
LOGIN_COOKIE = "nova_login"
LONGEST_PASSWORD = 1024
LONGEST_COOKIE = 256
MOST_DEVICE_KEY = 64
# What's open through NPM before a login: the page's own files, all public in the
# repository, so the login form can be the page's own, and asking whether it's logged in.
# Logging out is open too, so a cookie whose login has ended can still be cleared.
OPEN_THROUGH_NPM = {"GET": set(FILES) | {"/api/login-state"}, "POST": {"/api/login", "/api/logout"}}
TOO_MANY_TRIES = "Too many wrong passwords - try again in a minute."
# How long a device that isn't NPM may keep its thread while what it sent is thrown
# away, in seconds all told, and how many may at once - beyond that, the 403 is sent
# and the connection closed straight away. Otherwise one device sending a byte a
# second on many connections could hold a thread for each, until the brain couldn't
# start any more.
TURN_AWAY_WAIT = 1
# The seconds a connection may go without sending anything before it's closed - so one
# from NPM's own machine, which is let past the turn-away, or a program on the brain,
# can't hold a thread for good by opening one and saying nothing. A save waiting for an
# approval isn't one: the browser has sent all it will then, and is waiting for Nova.
REQUEST_TIMEOUT = 30
TURN_AWAYS_AT_ONCE = 16

# What setup.sh starts this install's own settings file with, written back at every
# save, as yaml leaves comments out.
SETTINGS_HEADER = ("# This install's own settings, on top of the defaults in the repository's\n"
                   "# config.yaml - see there for every setting and what it's for.\n")

# How many of the latest problems in the log are shown, and how much of the end of
# it is read to find them.
PROBLEMS_SHOWN = 8
LOG_TAIL = 256 * 1024

# How many of the latest replies the typical time is worked out from.
REPLIES_COUNTED = 200

# How often the server checks whether it's been asked to stop, in seconds.
STOP_CHECK = 0.5

# How long the user's playlists are kept before being asked for again, in seconds -
# they seldom change, and the page asks what's playing every few seconds.
PLAYLISTS_KEPT = 300

# What the page's music buttons do, as the actions asking out loud would.
PLAYBACK = ("pause", "skip", "previous")

# A Wrapped's clip is asked for at CLIP_BITRATE. Navidrome sends an MP3 at that rate or less as stored, from its
# start, whatever the clip says to start at - unless it's asked for under the file's own rate, so one is asked for
# this many kbit/s under that, which has Navidrome convert it, but never under the lowest. One at the lowest or
# under is asked for at its own rate, as any less would be under the lowest: Navidrome sends it as stored, from its
# start, and the clip's size, which follows the rate asked for, keeps it to 30 seconds of the song, where at any
# more it would hold more. So an MP3 whose rate isn't known can't be asked for at it, nor under it, and has no clip.
CLIP_RATE_UNDER = 32
CLIP_RATE_LOWEST = 64
# The rates an MP3 is made at, from the lowest to CLIP_BITRATE. One asked for between two, as 32 under the average
# of a file whose rate varies can be, isn't made at exactly that, while the clip is cut at the size of 30 seconds at
# the rate asked, so it could run on past 30: so the clip is asked for at the one below.
CLIP_RATES = (64, 80, 96, 112, 128, 160, 192)
# How many clips are kept as Navidrome made them. Safari asks for one in several ranges, over several connections,
# and at about 720,000 bytes a clip a few take no room - so Navidrome converts a clip once, not for each range.
CLIPS_KEPT = 4

# What's said when the satellites' passwords file can't be read - rather than that
# there's no such satellite, which would send the user looking for one.
SATELLITES_UNREADABLE = "The satellites' file can't be read, so nothing was changed."

# A satellite's machine name which is only the kind of machine, as it's written - for one with no other word
# for it yet, as the page's MACHINE_NAMES has it. See SettingsPage._said.
_MACHINE_NAMES = {"pc": "PC", "pi": "Pi", "mac": "Mac", "phone": "Phone"}

# How many other names a satellite can be given on the page, and how long each can be - so
# the box stays something to read, and what's said in a reply stays short.
MOST_CALLED = 5
LONGEST_CALLED = 30
# The most short names for apps one computer can be given, and the longest one.
MOST_APP_NAMES = 30
LONGEST_APP_NAME = 40

# Approvals - see approvals.py. Everything to do with them is at the page's Tailscale
# address only: through NPM, a password may be all there is between the internet and the
# page, but approving a big action, or changing how one is approved, needs more than a
# password. So does the rest refused there below, unless the install lets its password
# address do everything - see PROXY_EVERYTHING.
APPROVAL_PATHS = ("/approve/", "/api/approvals", "/api/passkeys")
# The phone's page's own script, matched exactly, as "/approve" alone would catch any path beginning so.
APPROVE_SCRIPT = "/approve.js"
# Nor is a satellite made, given a new password or removed there: a satellite's password
# lets a PC in, and a PC can be one which approves.
SATELLITE_KEYS = ("/api/satellites/add", "/api/satellites/password", "/api/satellites/remove")
ONLY_TAILNET = "Approvals are only at the page's Tailscale address."
SATELLITES_ONLY_TAILNET = "Satellites are added, removed and given passwords only at the page's Tailscale address."
# Nor is anything said of a change the helper makes: it is part of what lets one go live, as an approval is. Stopping
# a change is refused where the job is known, as a look is stopped there - see _needs_more_than_a_password.
CHANGE_PATHS = ("/api/jobs/answer", "/api/jobs/again", "/api/jobs/drop", "/api/jobs/take-over", "/api/jobs/put-back")
CHANGES_ONLY_TAILNET = ("What your helper changes is answered, stopped and put back only at the page's "
                        "Tailscale address.")
# A refusal, for a browser opening a page it can't have here - the approval page through NPM, or any
# page for a login not let in: the sentence alone, on a black page in Nova's colours, which loads
# nothing at all. Its style is let in by its hash, and nothing else is.
SENTENCE_STYLE = ("body{margin:0;min-height:100vh;display:grid;place-items:center;background:#000;color:#ececec;"
                  "font:16px/1.5 system-ui,sans-serif}"
                  "main{max-width:440px;margin:20px;padding:18px 20px 20px;border-radius:18px;"
                  "background:rgba(20,20,22,.6);box-shadow:inset 0 0 0 1px rgba(255,255,255,.07)}"
                  "h1{margin:0 0 8px;font-weight:300;font-size:22px}p{margin:0;overflow-wrap:anywhere}")
SENTENCE_PAGE = ('<!doctype html>\n<html lang="en-GB">\n<head>\n<meta charset="utf-8">\n'
                 '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
                 '<meta name="theme-color" content="#000000">\n<title>Nova</title>\n'
                 f"<style>{SENTENCE_STYLE}</style>\n</head>\n"
                 "<body><main><h1>Nova</h1><p>{said}</p></main></body>\n</html>\n")
SENTENCE_POLICY = ("default-src 'none'; style-src 'sha256-"
                   + base64.b64encode(hashlib.sha256(SENTENCE_STYLE.encode()).digest()).decode()
                   + "'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")

# The addresses Nova sends a saved key to, each with whose it is and the keys it's sent - so a
# server's address is part of its key. Through NPM, where the page's password is the only
# proof, none is changed; on the tailnet one changed to another forgets its keys, to be typed
# again, rather than send them on to an address of whoever saved it.
SERVER_ADDRESSES = {
    ("home_assistant", "url"): ("Home Assistant's", ("HA_TOKEN",)),
    ("navidrome", "url"): ("Navidrome's", ("NAVIDROME_PASSWORD",)),
    ("soulsync", "url"): ("SoulSync's", ("SOULSYNC_API_KEY", "SOULSYNC_ADMIN_PASSWORD")),
    ("mqtt", "host"): ("MQTT's", ("MQTT_PASSWORD",)),
    ("mqtt", "port"): ("MQTT's", ("MQTT_PASSWORD",)),
    # Also the phone's route, refused through NPM as that.
    ("ntfy", "url"): ("ntfy's", ("NTFY_TOKEN",)),
    ("helper", "url"): ("The helper's", ("HELPER_KEY",)),
}
# Where the keys of a server whose address changed are typed again, where it isn't under Keys: the helper's tile is
# in its own section.
KEYS_ARE_UNDER = {"The helper's": "Helper"}

# The helper's limits on what it may spend, on looking and on code work: raising one needs an approval, as raising
# an approvals setting does, as each loosens what the helper is held to. Lowering one is free.
HELPER_LIMITS = (("helper", "job_limit"), ("helper", "day_limit"), ("helper", "code_job_limit"),
                 ("helper", "code_day_limit"))
# How long a drive on a phone may stand still, or go on: raising either needs an approval too, as big things stay
# within a yes for as long.
DRIVE_LIMITS = (("phone", "stop_minutes"), ("phone", "walk_minutes"))
# The rate those are turned into the helper's dollars at: fewer pounds to the dollar makes the same limit more
# dollars, so with a helper set up lowering it is a raise of them all.
HELPER_RATE = ("usage", "pounds_per_dollar")
# Who pays for code work: having his key pay, where his plan costs nothing extra, needs an approval too. How that
# choice is worded there, as the page words it.
HELPER_PAYS = ("helper", "code_pays")
KEY_PAYS_WORDS = "Your Claude key"
# The plans vault's git address: no key goes there, but the vault's copy does, history and all,
# so through NPM it's refused with the server addresses.
VAULT_ADDRESS = ("plans", "repository")
# The page's own address, which every computer's menu opens: refused through NPM with them too. Where
# it was kept before (OLD_PAGE_ADDRESS) is still read while it's empty - see page_address.py - and
# goes from the settings file once it's saved, so it can never come back from under it.
PAGE_ADDRESS = ("settings_page", "address")
OLD_PAGE_ADDRESS = ("wrapped", "link")
# Said under its row while it's blank, which an empty box alone didn't say it may be.
NO_PAGE_ADDRESS = ("Left blank, Nova works it out itself once this page is opened at the brain's Tailscale address "
                   "or a passkey is added. Until then, Settings in the computers' menus stays greyed.")
# Said instead once Nova has worked one out: which, at the Tailscale address; through NPM only that it has,
# as nothing goes that way which the saved value wouldn't send.
WORKED_OUT_PAGE_ADDRESS = "Left blank, Nova uses {address}, which it worked out itself."
WORKED_OUT_PAGE_ADDRESS_UNNAMED = "Left blank, Nova uses the address it worked out itself."
SERVER_ADDRESSES_ONLY_TAILNET = "Server addresses are changed at the page's Tailscale address."
# What an update brings, changed at the page's Tailscale address only: through NPM, whoever had the
# page's password could otherwise have Nova bring in unfinished code. Update Nova itself works there.
UPDATES_FOLLOW = "updates.follow"
UPDATES_FOLLOW_ONLY_TAILNET = "What updates follow is changed at the page's Tailscale address."
# Lets the password address do everything the Tailscale address can, for an install whose proxy lets in
# only the home network and the tailnet, where the password is a second lock and not the only one. Off,
# it's switched on at the Tailscale address only, or whoever had the password could open the rest to it.
PROXY_EVERYTHING = ("settings_page", "proxy_everything")
PROXY_EVERYTHING_ONLY_TAILNET = "What the password address can do is changed at the page's Tailscale address."
# The phone's page, at the address its notification opens: /approve/ and the request's id. Any other
# address under it gets the page as well, whose script says there's no such request, so a link which
# lost a character is told so on Nova's page rather than in a line of JSON.
APPROVE_PAGE = "/approve/"
REQUEST_ID = re.compile(r"[0-9a-f]{32}")
NO_APPROVALS = "Approvals aren't set up."
NEEDS_OK = "That needs your OK first, so nothing was changed."
# Said instead when the phone was the only way asked and its notification never went.
PHONE_UNREACHED = "Nova couldn't reach your phone to ask, so nothing was changed."
TOO_LONG = "Start again: that took too long."
NOT_HTTPS = ("Passkeys can only be added at the page's https address: https:// and the brain's name on your tailnet, "
             "once HTTPS certificates are on in Tailscale's admin page.")
DIDNT_CHECK_OUT = "That passkey didn't check out."
ADDED_MEANWHILE = "Start again: another passkey was added meanwhile."
# Said of a passkey begun free when a PC has since been let approve.
GUARDED_MEANWHILE = "Start again: a way to approve was set up meanwhile."
# The settings which say where the phone's approvals go: changing them could send his
# requests somewhere he never sees, so they're guarded as the approval settings are.
PHONE_ROUTE = (("ntfy", "phone"), ("ntfy", "url"))
# How long a passkey's registration may take, from Add a passkey to the phone's answer.
REGISTRATION_SECONDS = 120
# The longest credential id WebAuthn allows.
LONGEST_CREDENTIAL_ID = 1023
# The authenticator data's flag for a new credential following its counter, and where
# that credential's id length is: after the RP id hash, flags, counter and AAGUID.
_ATTESTED = 0x40
_CREDENTIAL_ID_AT = 32 + 1 + 4 + 16


def _kind(default: Any) -> str:
    """The kind of value a setting holds, as the page shows it."""
    if isinstance(default, bool):
        return "yes/no"
    if isinstance(default, (int, float)):
        return "number"
    if isinstance(default, list):
        return "list"
    return "text"


def _from_page(given: Any, default: Any) -> Any:
    """
    A setting as the page sent it, as the kind config.yaml holds.

    Raises:
        ValueError if it can't be.
    """
    if isinstance(default, bool):
        if not isinstance(given, bool):
            raise ValueError("not yes or no")
        return given
    if isinstance(default, (int, float)):
        try:
            number = float(given)
        except OverflowError:
            # A whole number too big for a float, which the page's JSON can send - out of
            # any range, as limit_problem says of it.
            return given
        return int(number) if isinstance(default, int) and number.is_integer() else number
    if isinstance(default, list):
        items = given if isinstance(given, list) else str(given).split(",")
        return [str(item).strip() for item in items if str(item).strip()]
    return str(given).strip()


def _secrets_set(path: str) -> Dict[str, bool]:
    """Which keys the secrets file has a value for - the names only, never the values."""
    found = {}
    try:
        with open(path) as file:
            for line in file:
                matched = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", line)
                if matched:
                    found[matched[1]] = bool(matched[2].strip().strip("'\""))
    except FileNotFoundError:
        pass
    return found


def volume_levels(volume, music) -> Dict[str, Optional[int]]:
    """
    Each of Nova's volumes, as a percentage - for the page, and for Home Assistant
    every second. The music's is Navidrome's own, but Spotify's would mean asking
    Spotify's servers every time, so Nova's own note of it is used instead. The
    music's is None while its player can't say (Feishin, until it says one).

    Args:
        volume: The VolumeControl.
        music: The music player, or None.

    Returns:
        Each level by its category - "general", "alarm" and "music".
    """
    levels = {category: volume.percent(category) for category in volume.CATEGORIES}
    if music is not None and not getattr(music, "needs_internet", True):
        levels["music"] = music.get_volume()
    return levels


def change_volume(volume, music, category: str, percent: int) -> Dict:
    """
    Changes one of Nova's volumes, from the page or Home Assistant. The music's belongs
    to the music player, which also changes the song playing - the same way asking
    Nova out loud does.

    Args:
        volume: The VolumeControl.
        music: The music player, or None.
        category: "general", "alarm" or "music".
        percent: The new level, from 0 to 100.

    Returns:
        Dict with 'success' and a 'message'.
    """
    if category != "music" or music is None:
        return volume.set(category, percent)
    result = music.set_volume(percent)
    # Spotify's level is shown from Nova's own note of it (see volume_levels), so the
    # note follows - or Home Assistant's slider would spring back to the old level.
    if result.get("success") and getattr(music, "needs_internet", True):
        volume.set("music", percent)
    return result


def _job_count(value: Any) -> bool:
    """Whether the helper sent a number which is something to count: not text, not a yes or no, not NaN, not below 0."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def _job_time(value: Any) -> Optional[float]:
    """A time from the helper, in seconds since 1970, or None if it sent none that makes sense."""
    return float(value) if _job_count(value) and value < 1e11 else None


def _job_text(value: Any, most: int) -> str:
    """Text from the helper, as text, cut to its size: never anything else, whatever it sent."""
    return value[:most] if isinstance(value, str) else ""


def _job_long(name: str, value: Any, most: int) -> Dict:
    """A long text of a job's under its name, cut to its size, and whether it was, which the page says."""
    return {name: _job_text(value, most), f"{name}_cut": isinstance(value, str) and len(value) > most}


def _job_words(value: Any, most: int) -> str:
    """A text from the helper which he decides by, cut to its size, ending in dots if it was."""
    text = _job_text(value, most)
    return text if not isinstance(value, str) or len(value) <= most else text[:-3] + "..."


def _job_lines(value: Any) -> List[str]:
    """A list of short texts from the helper, without whatever in it isn't one."""
    return [_job_words(line, 200) for line in (value if isinstance(value, list) else [])
            if isinstance(line, str) and line.strip()]


def _job_pictures(value: Any) -> List[str]:
    """A list of pictures' names from the helper, without whatever in it isn't one."""
    named = value if isinstance(value, list) else []
    return [name for name in named if helper_changes.is_picture_name(name)][:MOST_PICTURES]


def _job_needs(job: Dict) -> Optional[Dict]:
    """
    What a change waits for, for the Jobs page: only the fields it draws, each cut to what the helper's contract
    allows. None for one which waits for nothing, or for nothing known.
    """
    need = helper_changes.need_of(job)
    if need is None:
        return None
    needs, found = job["needs"], {"kind": need.kind, "n": need.n}
    if need.kind == helper_changes.LIMIT:
        return {**found, "until": _job_time(needs.get("until"))}
    if need.kind == helper_changes.QUESTION:
        return {**found, "text": _job_words(needs.get("text"), 2000),
                "options": _job_lines(needs.get("options"))[:MOST_OPTIONS]}
    also, link = _job_lines(needs.get("also")), needs.get("link")
    flags = [flag if flag in CARD_FLAGS else "other" for flag in _job_lines(needs.get("flags"))]
    return {**found, "project": _job_words(needs.get("project"), 200),
            **{part: _job_words(needs.get(part), 2000) for part in ("was", "now", "tests")},
            # What else goes live is never left out without a word.
            "also": also[:MOST_ALSO], "also_more": max(0, len(also) - MOST_ALSO),
            # One this page has no words for still says to take care.
            "flags": list(dict.fromkeys(flags)),
            "link": link if isinstance(link, str) and len(link) <= MOST_LINK and CARD_LINK.fullmatch(link) else "",
            "pictures": _job_pictures(needs.get("pictures"))}


def _number(value: Any) -> Optional[float]:
    """
    What the page sent as a number, or None if it isn't one - a yes or no, text which
    isn't a number, or one which isn't finite, such as the NaN and Infinity which JSON
    lets through. A number as text, e.g. "40", counts.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


class LogLimit:
    """
    At most one log line a minute about each thing, e.g. each device turned away - so
    one device asking over and over can't turn the log over, losing what explains a
    real problem, or fill the page's list of problems. Each is forgotten a minute after
    its last line, so it holds no more than were logged about in the last minute; what
    was held back from one that then went quiet goes unsaid.
    """

    def __init__(self, now: Callable[[], float] = time.monotonic):
        """
        Args:
            now: The time, in seconds.
        """
        self.now = now
        self._lock = threading.Lock()
        # When each thing's last line was, and how many have been held back since.
        self._last: Dict[str, Tuple[float, int]] = {}

    def note(self, key: str) -> Optional[int]:
        """
        Args:
            key: What it's about, e.g. the device's address.

        Returns:
            None if it shouldn't be logged, or how many about it have been held back
            since its last line - 0 for a first.
        """
        with self._lock:
            now = self.now()
            self._last = {seen: (when, held) for seen, (when, held) in self._last.items()
                          if seen == key or now - when < 60}
            when, held = self._last.get(key, (None, 0))
            if when is not None and now - when < 60:
                self._last[key] = (when, held + 1)
                return None
            self._last[key] = (now, 0)
            return held


def _held_back(held: int) -> str:
    """What a line let through by a LogLimit adds about those held back, e.g. " (and 3 more since the last time)"."""
    return f" (and {held} more since the last time)" if held else ""


def _attested_credential_id(authenticator_data: bytes) -> bytes:
    """
    The new credential's id, from the attested credential data a registration's
    authenticator data carries after its counter - the authenticator's own word for it,
    not what the page says it is.

    Raises:
        NotVerified: If there's none there, or it's cut short.
    """
    if len(authenticator_data) < _CREDENTIAL_ID_AT + 2 or not authenticator_data[32] & _ATTESTED:
        raise NotVerified("no credential")
    length = int.from_bytes(authenticator_data[_CREDENTIAL_ID_AT:_CREDENTIAL_ID_AT + 2], "big")
    start = _CREDENTIAL_ID_AT + 2
    if not 0 < length <= LONGEST_CREDENTIAL_ID or len(authenticator_data) < start + length:
        raise NotVerified("bad credential id")
    return authenticator_data[start:start + length]


def _guarded_setting(key: Any) -> bool:
    """Whether a setting's "section.name" is one of the approval settings, or where the phone's approvals go."""
    key = str(key).strip().lower()
    return key.startswith("approvals") or key in {f"{section}.{name}" for section, name in PHONE_ROUTE}


def _names_approvals(body: Any) -> bool:
    """Whether a save of settings sent by the page names any of the approval settings, or the phone's ntfy route."""
    changes = body.get("changes") if isinstance(body, dict) else None
    if not isinstance(changes, (dict, list)):
        return False
    return any(_guarded_setting(key) for key in changes)


def _names_setting(body: Any, name: str) -> bool:
    """Whether a save of settings sent by the page names this one, e.g. "updates.follow"."""
    changes = body.get("changes") if isinstance(body, dict) else None
    if not isinstance(changes, (dict, list)):
        return False
    return any(str(key).strip().lower() == name for key in changes)


def _names_address_key(body: Any) -> bool:
    """Whether a key sent by the page to be saved is one which is an address - see ADDRESS_KEYS."""
    name = body.get("name") if isinstance(body, dict) else None
    return isinstance(name, str) and name.strip().upper() in ADDRESS_KEYS


def _names_server_address(body: Any) -> bool:
    """
    Whether a save of settings sent by the page names any server's address - see SERVER_ADDRESSES -
    the plans vault's, or the page's own.
    """
    changes = body.get("changes") if isinstance(body, dict) else None
    if not isinstance(changes, (dict, list)):
        return False
    addresses = {f"{section}.{name}" for section, name in (*SERVER_ADDRESSES, VAULT_ADDRESS, PAGE_ADDRESS)}
    return any(str(key).strip().lower() in addresses for key in changes)


def _whole(value: Any) -> bool:
    """Whether something is a whole number - which a yes or no isn't, though Python counts it as an int."""
    return isinstance(value, int) and not isinstance(value, bool)


def _clip_start_and_rate(song: Dict) -> Optional[Tuple[int, int]]:
    """
    Where a Wrapped's clip of a song starts, and the rate it's asked for at.

    Args:
        song: The song as Navidrome describes it.

    Returns:
        A third of the way in, in whole seconds - a float would be sent as 80.0 - or 0 if the song doesn't say
        how long it is; and the kbit/s: CLIP_BITRATE, unless the song is an MP3 at that or less. That's asked
        for CLIP_RATE_UNDER under its own rate, but never under CLIP_RATE_LOWEST, taken down to the highest of
        CLIP_RATES which isn't more - and if its own is CLIP_RATE_LOWEST or less, at its own, which Navidrome sends
        from its start.
        None if no clip can be made: an MP3 whose rate isn't known - none, 0 or less, or not a whole number -
        which Navidrome sends as stored, from its start, at a rate which can't be asked for, so a clip of it could
        hold far more than 30 seconds. A song which isn't an MP3 is converted, so its rate isn't needed.
    """
    duration, rate, suffix = song.get("duration"), song.get("bitRate"), song.get("suffix")
    start = duration // 3 if _whole(duration) and duration > 0 else 0
    if isinstance(suffix, str) and suffix.lower() == "mp3":
        if not _whole(rate) or rate <= 0:
            return None
        if rate <= CLIP_RATE_LOWEST:
            return start, rate
        if rate <= CLIP_BITRATE:
            under = max(CLIP_RATE_LOWEST, rate - CLIP_RATE_UNDER)
            return start, max(step for step in CLIP_RATES if step <= under)
    return start, CLIP_BITRATE


def _clip_range(header: Optional[str], total: int) -> Optional[Tuple[int, int]]:
    """
    The bytes of a clip which a request's Range header asks for. Safari plays media only from a server which
    answers ranges, asking for two bytes first and the rest after.

    Args:
        header: The request's Range header, or None if it has none.
        total: How many bytes the clip has.

    Returns:
        (first, last), the last one counted, if it asks for one range of bytes the clip has some of - a span
        which runs past the end gives as far as it goes, and "-500" is the last 500 bytes. None if it isn't
        asking in bytes, which is ignored, as it should be: all of the clip is sent.

    Raises:
        ValueError: If it asks in bytes for what can't be given: more than one range, one which isn't well
            formed, or one which starts at or past the end.
    """
    unit, _, ranges = (header or "").partition("=")
    if unit.strip().lower() != "bytes":
        return None
    # Plain digits only: int() would take a sign, spaces, underscores and other scripts' digits.
    matched = re.fullmatch(r"([0-9]*)-([0-9]*)", ranges.strip())
    if matched is None or not any(matched.groups()):
        raise ValueError("Not one range of bytes")
    first, last = matched.groups()
    if not first:
        if int(last) == 0 or total == 0:
            raise ValueError("No bytes at the end")
        return max(0, total - int(last)), total - 1
    start = int(first)
    end = int(last) if last else total - 1
    if start >= total or end < start:
        raise ValueError("No such bytes")
    return start, min(end, total - 1)


def page_version() -> str:
    """
    A short hash of the page's own files, for a page left open to tell it's been
    updated since it was loaded. It's asked for before a login through NPM, so it's of
    nothing but files served then anyway.

    Returns:
        Twelve hex digits, the same for the same files.

    Raises:
        OSError: One of the files couldn't be read.
    """
    digest = hashlib.sha256()
    for name in PAGE_FILES:
        with open(os.path.join(WEB_FOLDER, name), "rb") as file:
            # Each file's own hash, so a byte moved from the end of one to the start of
            # the next still makes a different version.
            digest.update(hashlib.sha256(file.read()).digest())
    return digest.hexdigest()[:12]


class SettingsPage:
    """What the page shows and changes, and the server it's served from."""

    def __init__(self, allow: List[str], port: int = 8765, running=None, brain=None,
                 restart: Optional[Callable[[], str]] = None,
                 started: Optional[float] = None, proxy_port: int = 0, proxy_from: Optional[List[str]] = None,
                 password: Optional[PagePassword] = None, logins: Optional[Logins] = None):
        """
        Args:
            allow: The Tailscale logins let in.
            port: Where to listen, on this machine alone - 0 for any free one.
            running: The Config Nova started with, to tell when a restart is needed.
            brain: The Brain, which has what every satellite shares - the clock, memory,
                ntfy, speech-to-text and routines - and the session of each satellite
                connected, for its volumes, music, lights, mute and what it's doing.
            restart: Restarts the brain, returning what to tell the user - or None for Brain.restart.
            started: When the brain started, in seconds.
            proxy_port: Where to listen for Nginx Proxy Manager, on every address - 0
                for not at all.
            proxy_from: The addresses answered there - NPM's.
            password: The page's password, for NPM - or None for the one in Nova's config folder.
            logins: The logins it gives - or None for those in Nova's data folder.
        """
        self.allow = [login.strip().lower() for login in allow if login.strip()]
        self.port = port
        self.proxy_port = proxy_port
        self.proxy_from = [str(address).strip() for address in proxy_from or [] if str(address).strip()]
        self.password = password or PagePassword()
        self.logins = logins or Logins()
        self.wrong_tries = WrongTries()
        # The two warnings a device can cause through NPM without the password.
        self.turn_aways = LogLimit()
        self.refusals = LogLimit()
        # A keys file which can't be read, said a line a minute at most.
        self.unread_keys = LogLimit()
        # Held from a password's check to the login it gives, and through a change of
        # password - so a login made with the old one can't land after the change has
        # ended every login, and outlive it.
        self._password_lock = threading.Lock()
        self.running = running
        self.brain = brain
        # Each satellite's playlists, with when they were asked for.
        self._playlists: Dict[str, Tuple[List[str], float]] = {}
        # Goes up at each Spotify sign-in, so playlists asked for before one - with the
        # account before's sign-in - aren't kept once it's done.
        self._playlists_generation = 0
        self._playlists_lock = threading.Lock()
        # The last few Wrapped clips, oldest first, by Wrapped, place and song - held by the lock through a
        # fetch, so one asked for twice at once is only made once. See wrapped_clip.
        self._clips: OrderedDict[Tuple[str, str, str], bytes] = OrderedDict()
        self._clips_lock = threading.Lock()
        self._restart = restart
        self.started = started or time.time()
        # Worked out once, as the brain starts, rather than each time it's asked for -
        # an update is used from the restart after it, so that's when the page is told.
        self.page_version = page_version()
        with open(paths.DEFAULTS_FILE) as file:
            self.defaults = yaml.safe_load(file)
        self._keys_changed = False
        # The settings used straight away which the brain couldn't use when they were
        # saved, as (section, name) - so they wait for a restart, and the page says so.
        self._unused: Set[Tuple[str, str]] = set()
        # Held while the settings file or the keys are read, changed and written back,
        # as each request has a thread of its own - two saves at once, from two tabs or
        # two keys pasted quickly, could otherwise each write over the other.
        self._saving = threading.Lock()
        # Whether the satellites' file couldn't be read when last asked - see
        # _satellite_names, which says so once until it can be.
        self._satellites_unreadable = False
        # What was just removed, for a while, so the toast's Undo can put it back.
        self._undo = UndoShelf()
        # Held while a satellite is removed, and while an Undo checks its satellite is
        # still let in and puts its alarm back. Removed in between, its alarms would
        # already have moved to the default and the one put back would ring nowhere.
        self._removing = threading.Lock()
        self._spotify = self._spotify_sign_in(running)
        # The challenge of the passkey being added, the time it runs out, the origin it
        # was asked for at, whether it was approved and the passkeys there then - one at
        # a time, each used once.
        self._registration: Optional[Tuple[bytes, float, str, bool, frozenset]] = None
        self._registration_lock = threading.Lock()
        self._adding_lock = threading.Lock()
        self._now = time.monotonic
        self._server: Optional[ThreadingHTTPServer] = None
        self._proxy_server: Optional[ThreadingHTTPServer] = None

    @staticmethod
    def _spotify_sign_in(running) -> Optional[SpotifySignIn]:
        """
        The sign-in to Spotify the page offers - when it's the player, and its keys
        were set as Nova started, as the satellites' Spotify is made from those too.
        Spotify always shows its page, so "Sign in again" can choose another account.

        Args:
            running: The Config Nova started with, or None.
        """
        if running is None or _chosen(running) != "spotify":
            return None
        try:
            return SpotifySignIn(spotify_oauth(show_dialog=True))
        except ValueError:
            return None

    @classmethod
    def from_config(cls, config, brain, **parts) -> Optional["SettingsPage"]:
        """
        The page settings_page in config.yaml describes, or None if it's switched off.

        Args:
            config: Configs loaded from config.yaml.
            brain: The Brain the page looks after the satellites of.
            parts: Everything else the page needs - see __init__.
        """
        settings = config.section("settings_page")
        port = int(settings.get("port") or 0)
        if not port:
            return None
        allow = settings.get("allow") or []
        if not allow:
            logger.warning("The settings page lets nobody in until settings_page.allow names your Tailscale login")
        return cls(allow, port, running=config, brain=brain, proxy_port=int(settings.get("proxy_port") or 0),
                   proxy_from=settings.get("proxy_from") or [], **parts)

    # Serving it

    def start(self):
        """Starts serving the page, on a thread of its own - and for NPM on another, if it's set up."""
        self._server = self._serve("127.0.0.1", self.port, "tailnet")
        if self._server is not None:
            self.port = self._server.server_address[1]
            logger.info(f"The settings page is on port {self.port}")
        if not self.proxy_port:
            return
        if not self.proxy_from:
            logger.warning("The settings page isn't served to Nginx Proxy Manager until settings_page.proxy_from "
                           "names its address")
            return
        self._proxy_server = self._serve("0.0.0.0", self.proxy_port, "npm")
        if self._proxy_server is not None:
            self.proxy_port = self._proxy_server.server_address[1]
            logger.info(f"The settings page is on port {self.proxy_port} for Nginx Proxy Manager")

    def _serve(self, address: str, port: int, route: str) -> Optional[ThreadingHTTPServer]:
        """
        Args:
            address: Where to listen.
            port: The port.
            route: "tailnet" or "npm", which says how a request on it is let in.

        Returns:
            The server, serving on a thread of its own - or None if it couldn't start.
        """
        try:
            server = ThreadingHTTPServer((address, port), _Handler)
        except OSError as e:
            logger.error(f"Couldn't start the settings page on port {port}: {e}")
            return None
        server.daemon_threads = True
        server.page = self
        server.route = route
        server.turning_away = threading.BoundedSemaphore(TURN_AWAYS_AT_ONCE)
        name = "settings-page" if route == "tailnet" else f"settings-page-{route}"
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": STOP_CHECK},
                         name=name, daemon=True).start()
        return server

    def stop(self):
        """Stops serving it."""
        for server in (self._server, self._proxy_server):
            if server is not None:
                server.shutdown()
                server.server_close()

    # What it shows

    def _session(self, satellite: Optional[str]):
        """
        Args:
            satellite: A satellite's name, or None for the default.

        Returns:
            Its session if it's connected - else None - and the name the request is
            for, which is None if there are no satellites at all. With the
            satellites' file unreadable, there's no telling which is the default,
            so a request for it has no session - and the page still loads.
        """
        try:
            return self.brain.session_for(satellite), satellite or self.brain.default_satellite()
        except (OSError, ValueError):
            return self.brain.session_for(satellite) if satellite else None, satellite

    def _said(self, name: str) -> str:
        """
        Args:
            name: A satellite's name.

        Returns:
            It as an answer to the page names it in the middle of a sentence: as it's said (see
            Brain.spoken_name) - "the PC", "Desk" - which is how the page names it everywhere. One
            with no word but a machine name which is only the kind of machine is written as that
            is, "PC", as the page's MACHINE_NAMES has it.
        """
        spoken = self.brain.spoken_name(name)
        return _MACHINE_NAMES.get(name, spoken) if spoken == name else spoken

    def _named(self, name: str) -> str:
        """The same to start a sentence with, as the page heads its row: "The PC", "Desk"."""
        said = self._said(name)
        return said[:1].upper() + said[1:]

    def _not_connected(self, name: Optional[str]) -> Dict:
        """What to say when a change is for a satellite which isn't connected."""
        if name is None:
            return {"success": False, "message": "There's no satellite to do that on."}
        return {"success": False, "message": f"{self._named(name)} isn't connected."}

    def _satellites(self, names: List[str]) -> List[Dict]:
        """
        Each satellite the brain lets in, whether it's the default, and whether it's
        connected - with whether it has said its computer is away from home, what it's
        doing, its mute, whether it records on a press of a
        key, the wake word it said it listens for and whether that's a stand-in, whether it
        travels with the user, what machine it is (None if it hasn't said),
        whether it saves notes, the other names he has given it, what the brain calls it in a reply and, if Spotify is the
        player, the speaker it plays on. Never its password. Its shortcut, as written, and whether another
        program has it, which only a connected computer can say. Of a phone alone, the devices it's paired with,
        which of them is the car, and whether its fingerprint is kept.

        A satellite which has said it opens things since the brain started, or is a PC,
        also has whether he lets it, how many apps it found and his short names for them. With more than one PC in Home
        Assistant, it has the one chosen, if it was. Nothing here asks Home Assistant.

        Args:
            names: The satellites, as the brain has them - the first is the default.
        """
        found = []
        default = names[0] if names else None
        journeys = self.brain.journeys
        rooms = self.brain.rooms
        # Home Assistant's address set, as Nova runs: whatever else it lacks, the page's line says.
        home_assistant = self.running is not None and bool(
            str(self.running.section("home_assistant").get("url") or "").strip())
        # With Navidrome as the player, or none, Spotify plays nowhere, so none is said. With no
        # settings at all to tell, each is.
        spotify = self.brain.config is None or _chosen(self.brain.config) == "spotify"
        # Feishin is a Navidrome client, so it is offered only with Navidrome as the player.
        navidrome = self.brain.config is not None and _chosen(self.brain.config) == "navidrome"
        computers = self.brain.computers
        opening = set(computers.known())
        spoken = {name: satellite_names.spoken(name, rooms.machine(name), rooms.called(name)) for name in names}
        # Two called the same would be one word for both, so each is then its own name.
        spoken = {name: name if list(spoken.values()).count(said) > 1 else said for name, said in spoken.items()}
        for name in names:
            session = self.brain.session_for(name)
            phone = satellite_names.is_phone(name, rooms.machine(name))
            # One which doesn't say plays on the brain's own - see SpotifyController.
            speaker = (session.satellite.speaker_name or brains_speaker(self.brain.config)
                       if session is not None and spotify else None)
            # "spoken" is what the brain calls it (as Brain.spoken_name, from the names already read), so the Updates section names it as the Satellites do.
            # A computer, with Navidrome playing, whose app says it can drive Feishin. One which isn't connected
            # can't say, so it is offered as the machine it was last known as, and checked when it connects: the
            # setting is only kept until then. One set to Feishin is always offered, as it has Feishin's player
            # whatever its app says, and this is the way back to Nova's. "Missing" is a connected one whose app
            # can't, for the page to say what's needed.
            # Only the app on a computer which records on a press drives Feishin (see music.in_feishin).
            computer = navidrome and rooms.machine(name) in COMPUTER_MACHINES and rooms.push_to_talk(name)
            can_feishin = session is not None and bool(session.satellite.feishin)
            set_to_feishin = rooms.music_in(name) == "feishin"
            found.append({"name": name, "spoken": spoken[name], "connected": session is not None,
                          # A computer which said it is away from home - never one not connected.
                          "away": self.brain.away(name),
                          "activity": session.activity if session is not None else "idle",
                          "muted": session is not None and session.muted, "default": name == default,
                          "spotify_speaker": speaker,
                          # Kept of a phone always, but in the car it's listening for its wake word.
                          "push_to_talk": rooms.push_to_talk(name)
                          and not (session is not None and session.satellite.drive == "car"),
                          # What it said it listens for, and whether that's openWakeWord's stand-in for a
                          # wake word it has no model of - None and False for one which doesn't say, or
                          # isn't connected.
                          "wake_word": session.satellite.wake_word if session is not None else None,
                          "wake_stand_in": session is not None and session.satellite.wake_stand_in,
                          # What it said is wrong with its microphone, one of protocol.MIC_PROBLEMS - None
                          # for nothing, for one which doesn't say, and for one not connected.
                          "microphone": session.satellite.mic_problem if session is not None else None,
                          # Never true without journeys, which is what keeps it.
                          "travels": journeys is not None and journeys.travels(name),
                          "machine": rooms.machine(name), "called": rooms.called(name),
                          # Told rather than left to the page, as one yet to connect has no machine.
                          "phone": phone,
                          # What it's paired with, as it last said, which of those is the car, and whether its
                          # fingerprint may unlock big things on a drive.
                          **({"bluetooth": rooms.bluetooth(name), "car": rooms.car(name),
                              "fingerprint": self.brain.driving.is_kept(name)} if phone else {}),
                          # The room Home Assistant has it in, or None - when the page says what it needs. Not sent
                          # where Home Assistant was never set up, where no satellite has a room to want.
                          **({"area": rooms.area(name)} if home_assistant else {}),
                          "saves_notes": rooms.saves_notes(name),
                          # A PC or a Mac keeps its switch and names after the brain restarts, before it's heard from.
                          "opens": name in opening or rooms.machine(name) in COMPUTER_MACHINES,
                          "opens_on": rooms.opens_things(name),
                          "ready_sound": rooms.ready_sound(name),
                          "music_in": rooms.music_in(name),
                          "music_in_offered": computer and (session is None or can_feishin or set_to_feishin),
                          "music_in_missing": computer and session is not None and not can_feishin,
                          "apps_found": len(computers.apps(name)), "app_names": rooms.app_names(name),
                          # As saved: the PCs it is one of come from home_choices_state, as Home Assistant is slow to ask.
                          "pc_device": rooms.pc_device(name),
                          # As written, in a Mac's own key names at a Mac, "" for none; whether the
                          # computer said another program has it.
                          "shortcut": shortcut.written(shortcut.read(rooms.shortcut(name)),
                                                       mac=rooms.machine(name) == "mac"),
                          "shortcut_taken": session is not None and session.shortcut_taken})
        return found

    def proxy_everything(self) -> bool:
        """Whether the password address may do everything the Tailscale address can - see PROXY_EVERYTHING."""
        section, name = PROXY_EVERYTHING
        return self.running is not None and self.running.section(section).get(name) is True

    def state(self, satellite: Optional[str] = None, everything: bool = False, host: Optional[str] = None,
              proto: Optional[str] = None) -> Dict:
        """
        Everything on the page - never a key's value, only whether it's set.

        Args:
            satellite: The satellite whose volumes, mute and timers are shown, or None
                for the default. Those are empty while it isn't connected. One nobody
                has is taken for the default, as the page may be looking after one
                removed on another device - and says which it is showing.
            everything: Whether it's asked for at the Tailscale address, or a password address
                which may do everything: only there is the page's address Nova worked out named
                under its row when none is set, and the set-up section told anything - see _set_up.
            host: The brain's name on the tailnet: the request's Host header, at the Tailscale address.
            proto: Its X-Forwarded-Proto header.
        """
        names = self._satellite_names()
        if satellite and names is not None and satellite not in names:
            satellite = None
        session, chosen = self._session(satellite)
        saved, problem = self._saved()
        settings = []
        for section, name, label, used in EDITABLE:
            default = self.defaults[section][name]
            value = saved.section(section).get(name) if saved else default
            if (section, name) == PAGE_ADDRESS and saved and not value:
                # Shown where it's used from, until it's saved in its own place.
                value = saved.section(OLD_PAGE_ADDRESS[0]).get(OLD_PAGE_ADDRESS[1]) or value
            setting = {"key": f"{section}.{name}", "label": label, "kind": _kind(default), "value": value,
                       "used": NOW if used == "now" else LATER}
            # What its label leaves unsaid, whatever its value.
            if (section, name) in HELP:
                setting["help"] = HELP[(section, name)]
            # What the page says under it, if there's something to know of it as things are now.
            if (section, name) == VOICE_CHECK and self._no_voice_check():
                setting["note"] = NO_VOICE_CHECK
            if (section, name) in PLANNING_PRICE_BOXES:
                planning = (saved.section("conversation") if saved else {}).get(
                    "bigger_model", self.defaults["conversation"]["bigger_model"])
                if planning in PLANNING_PRICES:
                    setting["note"] = PLANNING_PRICE_IN_USE.format(
                        price=PLANNING_PRICES[planning][PLANNING_PRICE_BOXES[(section, name)]], taken=PLANNING_PRICES_TAKEN)
            if (section, name) == PAGE_ADDRESS and not value:
                worked_out = self.brain.page_address()
                if not worked_out:
                    setting["note"] = NO_PAGE_ADDRESS
                elif everything:
                    setting["note"] = WORKED_OUT_PAGE_ADDRESS.format(address=worked_out)
                else:
                    setting["note"] = WORKED_OUT_PAGE_ADDRESS_UNNAMED
            # One of a few words, which the page offers as a list to pick from.
            if (section, name) in CHOICES:
                setting["choices"] = list(CHOICES[(section, name)])
            # What it may be, for the page to check as it's typed - the same as saving does.
            limit = LIMITS.get((section, name))
            if limit is not None:
                setting["form"] = limit.form
                if limit.form == "number":
                    setting.update({"min": limit.low, "max": limit.high, "whole": limit.whole})
            settings.append(setting)
        try:
            secrets = _secrets_set(paths.SECRETS_FILE)
        except (OSError, ValueError) as e:
            # E.g. a keys file with the wrong owner, or not UTF-8: the rest of the page is
            # still shown, and the log says why, once a minute at most as the page asks again.
            secrets = {}
            held = self.unread_keys.note("keys")
            if held is not None:
                logger.warning(f"Couldn't read the keys file, so no key is shown as set: {type(e).__name__}"
                               f"{_held_back(held)}")
        keys = [{"name": name, "label": label,
                 "set": any(secrets.get(spelling) for spelling in [name] + OLDER_NAMES.get(name, []))}
                for name, label in KEYS]
        routines = self.brain.routines
        server = self.brain.display_server
        # Not through a proxy which may not do everything: the answer there has no such part at all.
        set_up = {"set_up": self._set_up(saved, host, proto)} if everything else {}
        return {**set_up,
                "status": self._status(),
                "satellites": self._satellites(names) if names is not None else [],
                # Said as that, rather than as there being no satellites.
                "satellites_unreadable": names is None,
                "satellite": chosen,
                "wake_word": self._wake_word(session),
                "muted": session is not None and session.muted,
                "volumes": volume_levels(session.volume, session.music_player) if session is not None else {},
                "clock": self.brain.clock.overview(satellite=chosen),
                "memories": self.brain.memory.facts(),
                # The most it keeps, for the page to count them against: at it, nothing new is remembered.
                "memory_limit": MOST_FACTS,
                "routines": routines.all() if routines is not None else [],
                # Never a clock's key, which only adding one or a new key answers with.
                # The port is the one the brain is serving them on, 0 while it isn't -
                # switched off, or its port taken - so no key is given a dead address.
                "displays": {"list": self.brain.displays.listed(),
                             "port": server.port if server is not None and server.serving else 0},
                "keys": keys,
                # How many journeys Nova has asked Google for this month, or None without journeys.
                "journeys": self.brain.journeys.used() if self.brain.journeys is not None else None,
                # Whether plans reach the vault: set_up, last_ok, last_error and the names waiting.
                "plans": self.brain.plans.status(),
                "settings": settings,
                "settings_problem": problem,
                # Each machine's version, how the last update went, and whether one is going on.
                "updates": self.updates_state(names, everything),
                "restart_needed": self._restart_needed(saved),
                "page": self.page_version}

    def _set_up(self, saved, host: Optional[str], proto: Optional[str]) -> Dict:
        """
        What the set-up section's lines are made from, and no more. Told only at the Tailscale
        address, or a password address which may do everything, to a login let in: state() never
        calls this otherwise.

        Args:
            saved: The settings as saved now, or None if they can't be read.
            host: The brain's name on the tailnet - see state().
            proto: The X-Forwarded-Proto header which came with it.

        Returns:
            {"release", "tag", "repository", "brain_address", "app"}, each None where it isn't known:
            the release the brain's code is, e.g. "1.0.1"; its tag, e.g. "v1.0.1", only where the
            brain is on exactly that release; where Nova's code is published, only as a plain
            https address (see code_version.published); where a satellite reaches the brain,
            which is the name given - believed only as page_address.tailnet_address believes
            one - with the port Nova listens for satellites on, worked out afresh for each
            request and kept nowhere; and where the newest app for
            Android phones is fetched from (see Updates.phone_app).
        """
        def setting(section: str, name: str):
            # As Nova is running, which is what a new satellite will meet; before that is known, as saved.
            for settings in (self.running, saved):
                if settings is not None:
                    return settings.section(section).get(name)
            return self.defaults[section][name]

        updates = self.brain.updates
        release, tag = updates.brain_release() if updates is not None else (None, None)
        app = updates.phone_app().get("get") if updates is not None else None
        repository = code_version.published(setting("settings_page", "repository"))
        seen_at = page_address.tailnet_address(host, proto)
        port = setting("backend", "port")
        address = None
        if seen_at is not None and isinstance(port, int) and not isinstance(port, bool) and 0 < port < 65536:
            address = f"{seen_at.removeprefix('https://')}:{port}"
        return {"release": release, "tag": tag, "repository": repository, "brain_address": address, "app": app}

    def live(self, satellite: Optional[str] = None) -> Dict:
        """
        What a satellite's Nova is doing right now, and whether Stop has anything to
        stop on any satellite - asked for every second or two while the page is open.
        """
        session, _ = self._session(satellite)
        try:
            stoppable = self.brain.stoppable()
        except (OSError, ValueError):
            # The satellites' file can't be read - which state() says.
            stoppable = False
        return {"activity": session.activity if session is not None else "idle", "stoppable": stoppable}

    def _no_voice_check(self) -> bool:
        """
        Whether the voice check's setting does nothing as things are, for the page to say so
        under it: a new install has no check until one is trained, and any voice wakes it.

        Returns:
            True while no connected satellite has a trained voice check. False once one has -
            or while one which listens for a wake word doesn't say either way, an older one,
            which may well have one. A phone on a drive never says, and has none.
        """
        satellites = [session.satellite for session in self.brain.connected_sessions()]
        if any(satellite.checks_voice for satellite in satellites):
            return False
        return not any(satellite.checks_voice is None and not satellite.push_to_talk and satellite.drive is None
                       for satellite in satellites)

    def _wake_word(self, session) -> str:
        """
        What wakes the satellite looked after, for the page to say it's waiting for it.

        Args:
            session: Its session, or None if it isn't connected.

        Returns:
            What it said it listens for, which is its own - a stock wake word, or
            openWakeWord's stand-in - or the brain's own wake word for one which doesn't
            say, or isn't connected.
        """
        if session is not None:
            return session.wake_word
        config = self.brain.config
        own = config.section("assistant").get("wake_word") if config is not None else None
        return own or self.defaults["assistant"]["wake_word"]

    def music_state(self, satellite: Optional[str] = None) -> Dict:
        """
        What's playing on a satellite, and the playlists to pick from - asked for every
        few seconds while the page is open, apart from everything else, so a slow
        music player doesn't hold the rest up.
        """
        session, name = self._session(satellite)
        music = session.music_player if session is not None else None
        if session is None:
            # Said before anything about the player, which a satellite can't be blamed
            # for not having while it's away.
            shown = {"available": False, "why": self._no_session(satellite)}
        elif music is None:
            shown = {"available": False, "why": self._why_no_player(name)}
        else:
            shown = {"available": True, "player": getattr(music, "name", "Music"), "now": music.now_playing(),
                     "playlists": self._user_playlists(name, music)}
        # Offered whatever the satellites are doing, as it's the brain's, for them all.
        if self._spotify is not None:
            shown["spotify"] = {"signed_in": self._spotify.signed_in()}
        return shown

    def _no_session(self, satellite: Optional[str]) -> str:
        """Why there's no session for a part of the page: no satellite added yet, a name nobody has, or it's away."""
        names = self._satellite_names()
        if names == []:
            return NO_SATELLITES
        if satellite and names is not None and satellite not in names:
            return f"There's no satellite called {satellite}."
        return "No satellite is connected right now."

    def _why_no_player(self, name: Optional[str]) -> str:
        """
        Args:
            name: The satellite which has no player, or None for none in particular.

        Returns:
            Why it has none, or - with none chosen, or Nova's config not known - that it hasn't. For a phone whose
            app is too old for music, that, as setting up Navidrome would never give it one.
        """
        if name is not None and self.brain.rooms.machine(name) == "phone":
            satellite = getattr(self.brain.session_for(name), "satellite", None)
            if getattr(satellite, "knows_player", False) is not True:
                return PHONE_MUSIC
            if self.running is not None and _chosen(self.running):
                return why_no_music(self.running, "phone", app_plays=True, spoken=False)
        return why_no_player(self.running) if self.running is not None and _chosen(self.running) else NO_PLAYER

    def _user_playlists(self, name: str, music) -> List[str]:
        with self._playlists_lock:
            kept = self._playlists.get(name)
            generation = self._playlists_generation
        if kept is not None and time.monotonic() - kept[1] <= PLAYLISTS_KEPT:
            return kept[0]
        playlists = music.playlists()
        with self._playlists_lock:
            if generation == self._playlists_generation:
                self._playlists[name] = (playlists, time.monotonic())
        return playlists

    def cover(self, satellite: Optional[str] = None) -> Optional[Tuple[bytes, str]]:
        """The cover of what's playing on a satellite, as an image and its type, or None."""
        session, _ = self._session(satellite)
        music = session.music_player if session is not None else None
        return music.cover() if music is not None else None

    # Find music

    def search_music(self, query: Optional[str]) -> Dict:
        """
        Searches for songs by the words typed, for the page's Find music. Nothing is downloaded.

        Args:
            query: The words typed. Cut to MOST_SEARCH_WORDS characters; blank searches nothing.

        Returns:
            {"rows": the songs as they stand now, the best match first, "problem": why there are
            none, or None}. The search's states are looked up before it answers, as the page has
            no way to be told of them later.
        """
        words = query.strip()[:MOST_SEARCH_WORDS] if isinstance(query, str) else ""
        if not words:
            return {"rows": [], "problem": None}
        search = getattr(self.brain, "music_search", None)
        if search is None:
            return {"rows": [], "problem": MUSIC_SEARCH_UNAVAILABLE}
        logger.info(f"Settings page: searched for '{words}'", extra=TRANSCRIPT)
        found = search.find(words)
        if not found.rows:
            return {"rows": [], "problem": found.problem}
        search.look_up(found.rows)
        return {"rows": [row.as_dict() for row in search.shown(found.rows)], "problem": found.problem}

    def get_music(self, track_id: Any, who: str) -> Dict:
        """
        Gets a song the page's search showed, by its id: the track is the brain's own, never the page's.

        Args:
            track_id: The row's id.
            who: The login that pressed it.

        Returns:
            {"success": True, "row": the song as it stands now}, or success False and why.
        """
        search = getattr(self.brain, "music_search", None)
        if search is None or not isinstance(track_id, str):
            return {"success": False, "message": NOT_IN_SEARCH}
        # Who pressed it is logged here; the song's title and artist are logged by MusicSearch.get, as
        # a voice request's are.
        logger.info(f"Settings page: Get pressed from the page by {who}")
        try:
            row = search.get(track_id)
        except KeyError:
            return {"success": False, "message": NOT_IN_SEARCH}
        except Exception:
            logger.exception("Settings page: a Get from the page couldn't start")
            return {"success": False, "message": f"Couldn't start that. {SAYS_WHY}"}
        return {"success": True, "row": row.as_dict()}

    def music_search_states(self, ids: List[str]) -> Dict:
        """
        Where songs the page's search showed stand now, for its rows to refresh by while one is Getting.

        Args:
            ids: Rows' ids; only the first MOST_STATES are answered.

        Returns:
            {"states": {id: {"state", "reason"}}}, with no entry for an id the search no longer knows.
        """
        search = getattr(self.brain, "music_search", None)
        states = {}
        for track_id in ids[:MOST_STATES] if search is not None else ():
            try:
                state, reason = search.state_of(track_id)
            except KeyError:
                continue
            states[track_id] = {"state": state, "reason": reason}
        return {"states": states}

    def music_cover(self, track_id: Optional[str]) -> Optional[Tuple[bytes, str]]:
        """A song's cover from the page's search, as an image and its type, or None if there's none."""
        search = getattr(self.brain, "music_search", None)
        if search is None or not isinstance(track_id, str):
            return None
        return search.cover_of(track_id)

    def _pounds_per_dollar(self) -> float:
        """The pounds one dollar is, as Nova is running - for what the helper cost, which it says in dollars."""
        rate = self.running.section("usage").get("pounds_per_dollar") if self.running is not None else None
        if _number(rate) is None or rate <= 0:
            rate = self.defaults["usage"]["pounds_per_dollar"]
        return float(rate)

    def _job_summary(self, job: Any, rate: float) -> Optional[Dict]:
        """
        One of the helper's jobs as the Jobs page is given it: only the fields the page draws, each cut
        to what the helper's own limits allow, and the cost in pounds. A change has where it is as well, and what
        it waits for, but none of the words of that. None for what isn't a job.
        """
        if not isinstance(job, dict) or not isinstance(job.get("id"), str) or not JOB_ID.fullmatch(job["id"]):
            return None
        status = job.get("status")
        cost = job.get("cost_usd")
        cost = cost if _job_count(cost) else 0
        found = {"id": job["id"], "job": _job_text(job.get("job"), 2000), "about": _job_text(job.get("about"), 80),
                 "status": status if status in JOB_STATUSES else "unknown",
                 "asked_at": _job_time(job.get("asked_at")), "started_at": _job_time(job.get("started_at")),
                 "finished_at": _job_time(job.get("finished_at")),
                 "cost_pounds": round(float(cost) * rate, 4),
                 "say": _job_text(job.get("say"), 2000)}
        if helper_changes.is_change(job):
            stage, needs = job.get("stage"), _job_needs(job)
            found.update(change=True, stage=stage if stage in JOB_STAGES else "",
                         needs=needs and {part: needs[part] for part in ("kind", "n", "until") if part in needs},
                         ready_at=_job_time(job.get("ready_at")))
            if status == helper_changes.WAITING:
                found["status"] = status
        return found

    def jobs_list(self, spent: bool = False) -> Dict:
        """
        The helper's jobs of the last week for the Jobs page and the Helper section, newest first.

        Returns:
            {"set_up": whether there is an address and a key, "reachable": whether the helper answered,
            "jobs": [each as _job_summary has it]}, and if `spent` is asked for, "spent_today" and "spent_month":
            the helper's own figures in pounds, or None. Never the address or key, nor why it couldn't be
            reached: an error from requests has the address in its text.
        """
        none = {"set_up": False, "reachable": False, "jobs": []}
        if spent:
            none.update(spent_today=None, spent_month=None)
        helper = getattr(self.brain, "helper", None)
        if helper is None or not helper.set_up:
            return none
        try:
            answer = helper.jobs()
        except Exception as e:
            logger.warning(f"Settings page: the helper's jobs couldn't be read: {type(e).__name__}")
            return {**none, "set_up": True}
        listed = answer.get("jobs") if isinstance(answer, dict) and answer.get("success") is not False else None
        if not isinstance(listed, list):
            return {**none, "set_up": True}
        rate = self._pounds_per_dollar()
        jobs = [each for each in (self._job_summary(job, rate) for job in listed) if each is not None]
        found = {"set_up": True, "reachable": True, "jobs": jobs}
        if spent:
            found.update(self._spent_pounds(helper, rate))
        return found

    @staticmethod
    def _spent_pounds(helper: Any, rate: float) -> Dict:
        """What the helper says it has spent today and this month, in pounds - None for each if it can't say."""
        try:
            said = helper.spent()
        except Exception as e:
            logger.warning(f"Settings page: what the helper spent couldn't be read: {type(e).__name__}")
            said = None
        if not isinstance(said, dict) or _number(said.get("today")) is None or _number(said.get("month")) is None:
            return {"spent_today": None, "spent_month": None}
        return {"spent_today": round(said["today"] * rate, 4), "spent_month": round(said["month"] * rate, 4)}

    def job_detail(self, id: Optional[str], everything: bool = True) -> Tuple[int, Dict]:
        """
        One job in full for the Jobs page: its answer and each step it took, for a look on websites the pictures of the
        page its answer came from, and for a change its plan, its code change, what it waits for, whether it's being
        stopped and whether it can be put back.

        Args:
            id: The job's.
            everything: Whether a change may be answered where the page is open, which it's told as "acts".

        Returns:
            The status to send and what to say: 404 for a job the helper hasn't, and 200 with
            "success": False for a helper which can't be reached.
        """
        helper = getattr(self.brain, "helper", None)
        if helper is None or not isinstance(id, str) or not JOB_ID.fullmatch(id):
            return 404, {"success": False, "message": NO_SUCH_JOB}
        try:
            # Asked before the job is read: after it, the stop could have got there, and the job read before that would
            # seem to go on.
            stopping = helper.being_stopped(id)
            found = helper.job(id)
        except Exception as e:
            logger.warning(f"Settings page: a job couldn't be read from the helper: {type(e).__name__}")
            return 200, {"success": False, "message": HELPER_UNREACHABLE}
        if found is None:
            return 404, {"success": False, "message": NO_SUCH_JOB}
        summary = None if found.get("success") is False else self._job_summary(found, self._pounds_per_dollar())
        if summary is None:
            return 200, {"success": False, "message": HELPER_UNREACHABLE}
        steps = [step for step in (found.get("steps") if isinstance(found.get("steps"), list) else [])
                 if isinstance(step, dict)]
        if "change" in summary:
            more = {"needs": _job_needs(found), "acts": everything, "stopping": stopping,
                    "can_put_back": found.get("can_put_back") is True,
                    **_job_long("plan", found.get("plan"), MOST_JOB_TEXT),
                    **_job_long("diff", found.get("diff"), MOST_DIFF)}
        else:
            pictures = _job_pictures(found.get("pictures"))
            more = {"pictures": pictures} if pictures else {}
        return 200, {**summary, **more, **_job_long("full", found.get("full"), MOST_JOB_TEXT),
                     "steps_total": len(steps),
                     "steps": [{"at": _job_time(step.get("at")), "what": _job_text(step.get("what"), 200),
                                "source": _job_text(step.get("source"), 80), "ok": step.get("ok") is not False,
                                **({"going": step["going"]} if isinstance(step.get("going"), bool) else {}),
                                "output": _job_text(step.get("output"), MOST_JOB_TEXT),
                                "cut": isinstance(step.get("output"), str) and len(step["output"]) > MOST_JOB_TEXT}
                               for step in steps[:MOST_STEPS]]}

    def stop_job(self, id: Any, who: str) -> Dict:
        """Stops one of the helper's jobs, as the Jobs page's Stop asks. Nothing is asked first: it loses nothing."""
        helper = getattr(self.brain, "helper", None)
        if helper is None:
            return {"success": False, "message": HELPER_UNREACHABLE}
        try:
            stopped = helper.stop_job(id)
        except Exception as e:
            logger.warning(f"Settings page: a job couldn't be stopped: {type(e).__name__}")
            return {"success": False, "message": HELPER_UNREACHABLE}
        if not stopped["success"]:
            return {"success": False, "message": _job_text(stopped["message"], 200)}
        # It may not have stopped yet: Nova goes on telling it to until the helper has answered.
        logger.info(f"Settings page: {who} told one of the helper's jobs to stop")
        return {"success": True, "message": STOPPED_SAID}

    def why_not_stopped_there(self, id: Any) -> Optional[str]:
        """Why a job isn't stopped where the page is limited - it's a change, or may be one - or None if it can be."""
        helper = getattr(self.brain, "helper", None)
        change = False if helper is None else helper.is_change(id)
        return HELPER_UNREACHABLE if change is None else CHANGES_ONLY_TAILNET if change else None

    def say_of_change(self, what: str, id: Any, who: str, *said: Any) -> Dict:
        """
        Passes on what he does on the Jobs page about a change, or about a job he carries on himself.

        Args:
            what: Which of the helper's five it is, e.g. helper_changes.DROP.
            id: The job's.
            who: The login doing it, for the log.
            said: What goes with it: the number of the question or card, and his words.

        Returns:
            {"success", "came"}: whether it got there, and a word for what became of it, which the page has a
            sentence for - see helper_changes.py. With "line", what to say to Claude, for one taken over, and
            "new", the id of the job which does it, for one put back.
        """
        helper = getattr(self.brain, "helper", None)
        if helper is None:
            return {"success": False, "came": helper_changes.UNREACHABLE}
        try:
            told = getattr(helper, what)(id, *said)
        except Exception as e:
            logger.warning(f"Settings page: what was said of a change couldn't be passed on: {type(e).__name__}")
            return {"success": False, "came": helper_changes.NO_ANSWER}
        found = {"success": told["success"], "came": told["came"]}
        if told["success"]:
            logger.info(f"Settings page: {who} {SAID_OF_A_CHANGE[what]}")
            if what == helper_changes.TAKE_OVER:
                found["line"] = told["line"]
            elif what == helper_changes.PUT_BACK:
                found["new"] = told["job"]["id"]
        return found

    def job_picture(self, id: str, name: str) -> Optional[bytes]:
        """One of a job's pictures, a card's or of a page, as a PNG, or None if there is none to be had."""
        helper = getattr(self.brain, "helper", None)
        return None if helper is None else helper.picture(id, name)

    def wrapped_state(self, key: Optional[str] = None) -> Optional[Dict]:
        """
        A saved Wrapped, for its story page, with the keys of all of them for its menu.

        Args:
            key: The Wrapped's, e.g. "2026" or "2026-11", or None for the newest.

        Returns:
            {"keys": newest first, "wrapped": the Wrapped as made, or None while there's none},
            or None if a key was given and there's no Wrapped by it - or it isn't a key.
        """
        store = self.brain.wrapped_store
        keys = store.keys() if store is not None else []
        if key is None:
            wrapped = store.load(keys[0]) if keys else None
        else:
            wrapped = store.load(key) if store is not None else None
            if wrapped is None:
                return None
        # Whether the phone was told of it is the watcher's own.
        if wrapped is not None:
            wrapped = {name: value for name, value in wrapped.items() if name != "told"}
        return {"keys": keys, "wrapped": wrapped}

    def article_list(self) -> Dict:
        """
        The kept articles for the article page, newest first.

        Returns:
            {"articles": each with "day", "written_at", "spoken", "plain" and its "sections" (each "key",
            "title", "text" and "jobs"), or an empty list while there is no article store. Never the raw
            lab part, when it was had, or what each section said aloud.
        """
        article = getattr(self.brain, "article", None)
        if article is None:
            return {"articles": []}
        return {"articles": [{"day": each.get("day"), "written_at": each.get("written_at"),
                              "spoken": each.get("spoken"), "plain": each.get("plain"),
                              "sections": [{"key": part.get("key"), "title": part.get("title"),
                                            "text": part.get("text"), "jobs": part.get("jobs") or []}
                                           for part in each.get("sections") or []]}
                             for each in article.store.all()]}

    def plans_list(self) -> Dict:
        """
        The plans, for the plans page, and what it needs to say why there are none.

        Returns:
            "plans": each plan's "name" (its file), "title" and "day" (YYYY-MM-DD), newest first.
            "set_up": whether the vault is, and "enabled": whether writing plans up is switched on -
            without either none will be written, whatever is said in a conversation.
            "fetch_failed": whether Nova couldn't fetch the vault at its last try, so the list may be
            old. Never why: its text is the vault's own, and this is also served through the proxy.
        """
        plans = getattr(self.brain, "plans", None)
        if plans is None:
            return {"plans": [], "set_up": False, "enabled": False, "fetch_failed": False}
        status = plans.status()
        return {"plans": [{"name": each.name, "title": each.title, "day": each.day.isoformat()}
                          for each in plan_notes.list_plans(plans.folders())],
                "set_up": bool(status["set_up"]), "enabled": bool(status["enabled"]),
                "fetch_failed": bool(status["fetch_failed"])}

    def plan_text(self, name: Optional[str]) -> Optional[str]:
        """
        One plan's text, for the plans page.

        Args:
            name: A plan's file name as plans_list gave it.

        Returns:
            Its text, or None if there's no plan by that name - which anything else is, a path included.
        """
        plans = getattr(self.brain, "plans", None)
        if plans is None or not name:
            return None
        return plan_notes.read_plan(plans.folders(), name)

    def wrapped_picture(self, key: Optional[str], number: Optional[str]) -> Optional[Tuple[bytes, str]]:
        """
        One of a saved Wrapped's pictures, as an image and its type.

        Args:
            key: The Wrapped's.
            number: The picture's number in it, as the page asked for it - a few digits.

        Returns:
            The picture, or None if there's none - or either isn't one.
        """
        store = self.brain.wrapped_store
        if store is None or not isinstance(number, str) or not re.fullmatch(r"[0-9]{1,4}", number):
            return None
        return store.picture(key, int(number))

    def wrapped_clip(self, key: Optional[str], place: Optional[str]) -> Tuple[int, Optional[bytes]]:
        """
        A clip of one of a saved Wrapped's top songs, from Navidrome. It's the song whose id the Wrapped kept, and
        the page names none, so nothing else in Navidrome can be played through it.

        Args:
            key: The Wrapped's.
            place: The song's place in its top songs, from 0, as the page asked for it - one digit.

        Returns:
            (200, the clip): an MP3 of 30 seconds at most, from a third of the way in (from its start for an MP3
            of CLIP_RATE_LOWEST kbit/s or less: see _clip_start_and_rate) - the last CLIPS_KEPT are kept, as the
            page asks for one in parts. (404, None) if there's no such song: no such Wrapped or place; no id
            kept for the song, as in every Wrapped made before ids were; Navidrome not set up;
            Navidrome not having the song; or the song an MP3 whose rate isn't known, as then 30 seconds of it
            can't be told from the bytes - see _clip_start_and_rate. (502, None) if Navidrome couldn't give it.
        """
        store = self.brain.wrapped_store
        if store is None or not isinstance(place, str) or not re.fullmatch(r"[0-9]", place):
            return 404, None
        wrapped = store.load(key)
        tracks = wrapped.get("top_tracks") if wrapped is not None else None
        track = tracks[int(place)] if isinstance(tracks, list) and int(place) < len(tracks) else None
        song_id = track.get("song") if isinstance(track, dict) else None
        if not isinstance(song_id, str) or not song_id:
            return 404, None
        # Held through the fetch, so a request which comes while the same clip is being made - Safari asks for
        # a clip's ranges at once - waits for it and finds it kept, rather than have Navidrome convert it again.
        # By the song as well as its place, so a Wrapped made again with another song there plays the new one.
        with self._clips_lock:
            kept = self._clips.get((key, place, song_id))
            if kept is not None:
                return 200, kept
            status, clip = self._clip_from_navidrome(song_id)
            if clip is not None:
                self._clips[(key, place, song_id)] = clip
                while len(self._clips) > CLIPS_KEPT:
                    self._clips.popitem(last=False)
            return status, clip

    def _clip_from_navidrome(self, song_id: str) -> Tuple[int, Optional[bytes]]:
        """A Wrapped song's clip as Navidrome makes it, and what wrapped_clip says of it: (200, clip), 404 or 502."""
        downloads = self.brain.downloads
        library = downloads.library() if downloads is not None else None
        if library is None:
            return 404, None
        try:
            song = library.song(song_id)
            if song is None:
                return 404, None
            asked = _clip_start_and_rate(song)
            if asked is None:
                return 404, None
            start, rate = asked
            return 200, library.clip(song_id, start, bitrate=rate)
        except (requests.RequestException, NavidromeError, ValueError) as e:
            # Only the kind of error: its words can hold Navidrome's address, and with it the signed-in token.
            logger.warning(f"Settings page: a Wrapped's clip couldn't be had from Navidrome ({type(e).__name__})")
            return 502, None

    def home_state(self, satellite: Optional[str] = None) -> Dict:
        """
        The lights, and the scripts and scenes, from Home Assistant, as a satellite
        sees them - asked for apart from everything else, like the music.
        """
        session, _ = self._session(satellite)
        home = session.home if session is not None else None
        if home is None:
            # Home Assistant first, as Batteries and Football say it; a satellite only matters once it's there.
            if self.brain.home is None:
                return {"available": False, "message": NO_HOME}
            return {"available": False, "message": self._no_session(satellite) if session is None else NO_HOME}
        return {"available": True, "area": home.area, **home.overview()}

    def batteries_state(self) -> Dict:
        """
        Every battery Home Assistant has, with what the user chose for it - read fresh
        each time, as the choices are for the devices it shows now.

        Returns:
            {"available": True, "also_send_when_said": ..., "devices": [...]} in name
            order, each device with its id, name, level, charging state, "stale" (how
            old its reading is, in words, if it's gone stale), kind, enabled, marks,
            default_marks, send_to_phone and "changed" (whether any of those differ
            from the defaults, which is when the page offers to put them back). With
            more than one person in Home Assistant, each also has "person": the name
            of the one whose presence decides whether its warning is said aloud. Else
            {"available": False, "message": ...}.
        """
        watcher = self.brain.batteries
        if watcher is None:
            return {"available": False, "message": NO_HOME}
        try:
            found = watcher.read()
        except HOME_FAILURES as e:
            logger.warning(f"Settings page: couldn't read the batteries: {e}")
            return {"available": False, "message": CANT_REACH_HOME}
        choices = watcher.choices
        now = time.time()
        deciding = watcher.deciding_people(found)
        devices = []
        for battery in sorted(found, key=lambda b: (b.name.lower(), b.id)):
            age = now - battery.changed
            marks, default_marks = choices.marks_for(battery), choices.default_marks(battery)
            enabled, send_to_phone = choices.enabled(battery.id), choices.send_to_phone(battery)
            devices.append({
                "id": battery.id, "name": battery.name, "level": round(battery.level),
                "charging": battery.charging,
                "stale": format_duration(age) if age > watcher.stale_after else None,
                "kind": battery.kind, "enabled": enabled, "marks": marks, "default_marks": default_marks,
                "send_to_phone": send_to_phone,
                "changed": choices.changed(battery),
            })
            if battery.id in deciding:
                devices[-1]["person"] = deciding[battery.id]
        return {"available": True, "also_send_when_said": choices.also_send_when_said, "devices": devices}

    def football_state(self) -> Dict:
        """
        The teams followed in Home Assistant, read fresh each time, with which of their
        announcements are on - what the Football section shows.

        Returns:
            {"available": True, "teams": [...], "unknown": [...], "trimmed": ...} with the
            teams in the order of Home Assistant's box, each with its id, name, "stale"
            (whether what Home Assistant shows of it is an old copy) and "switches" (every
            kind of announcement, on or off); "unknown" the entries in the box which no team
            was found by, so that they can be removed; and "trimmed" whether Home Assistant
            left some teams out to keep its sensor small. Else {"available": False,
            "message": ...}, the message being what to say.
        """
        football, watcher = self.brain.football, self.brain.football_watcher
        if football is None or watcher is None:
            return {"available": False, "message": NO_HOME}
        try:
            reading = football.read()
        except FootballUnavailable as e:
            # Not logged here: the watcher says so once itself, and the page asks again each
            # time it is opened.
            return {"available": False, "message": str(e)}
        choices = watcher.choices
        teams = [{"id": team.id, "name": team.name, "stale": team.stale, "switches": choices.switches(team.id)}
                 for team in reading.teams]
        return {"available": True, "teams": teams, "unknown": list(reading.unknown), "trimmed": reading.trimmed}

    def clean_state(self) -> Dict:
        """
        The Clean songs block, under Music: how the library check is going, or when it last
        finished, the songs it found and how many wait in the holding folder - see
        CleanCheck.state and docs/decisions/0022. With keeping clean songs out switched off, as a new
        install has it, switched_off says so and names the switch by its label, so the block offers no
        check that would only be refused; else None, as it is with no settings to read.
        """
        state = self.brain.clean_check.state()
        off = self.running is not None and not switched_on(self.running.section("clean_check"))
        label = next(label for section, name, label, _ in EDITABLE if (section, name) == ("clean_check", "enabled"))
        state["switched_off"] = f'Switched off. To check the library, switch on "{label}" below.' if off else None
        return state

    def calendars_state(self) -> Dict:
        """
        The Calendars and lists section's calendars: whether Nova is signed in to Google,
        and once it is, each calendar with what's chosen for it - from Google's list, read
        afresh once it's five minutes old. Each is shown by Google's own name, one named by
        an email address too, as it's the user's own page and they need to tell them apart -
        but never logged.

        Returns:
            {"available": True, "signed_in": True, "calendars": [{"id", "name", "primary",
            "writable", "whats_on", "activity"}], "new_events": the id of the calendar new
            events go to} - "activity" None for one that can't be one, see
            GoogleCalendar.is_activity - or {"available": True, "signed_in": True, "message": ...}
            with Google out of reach; {"available": True, "signed_in": False} before the
            sign-in, with a "message" once Google no longer takes it; or {"available": False,
            "message": ...} until Google's keys are set and Nova restarted.
        """
        calendar = self.brain.calendar
        if calendar is None:
            return {"available": False, "message": NO_GOOGLE}
        if not calendar.sign_in.signed_in():
            return {"available": True, "signed_in": False}
        listed = self._read_calendars(calendar)
        if isinstance(listed, str):
            # Never "Signed in" beside a sign-in Google no longer takes - the sign-in's button is the way back.
            return {"available": True, "signed_in": listed == GOOGLE_OUT_OF_REACH, "message": listed}
        left_out = calendar.left_out()
        new_events = calendar.new_events_calendar(listed)
        return {"available": True, "signed_in": True, "new_events": new_events["id"] if new_events else None,
                # The zone is for the calendar's own writes, not something the page shows.
                "calendars": [{**{key: value for key, value in each.items() if key != "timeZone"},
                               "whats_on": each["id"] not in left_out, "activity": calendar.is_activity(each)}
                              for each in listed]}

    def home_choices_state(self) -> Dict:
        """
        The Calendars and lists section's other parts, read afresh from Home Assistant:
        the lists, how each device is sent to, and the weather and the PCs when there is a
        choice to make.

        Returns:
            {"available": True, "lists": [{"id", "name", "count", "aliases", "main"}],
            "sending": [{"name", "how"}], "weather": [{"id", "name", "chosen"}] or None,
            "pcs": {"pcs": [{"device", "name", "wake"}], "buttons": [{"id", "name"}]} or
            None} - the weather only with more than one entity, the PCs only with a PC and
            more than one PC or more than one button - and "satellite_pcs", the PCs a satellite can be
            chosen from, as {"device", "name"}, only with more than one PC. Else {"available": False, "message": ...}.
        """
        brain = self.brain
        if brain.home is None:
            return {"available": False, "message": NO_HOME}
        try:
            # Each read only if it's there - the brain makes all three with Home Assistant,
            # but one missing shouldn't take the others with it.
            lists = brain.lists.overview() if brain.lists is not None else []
            devices = [AppDevice.from_home(found) for found in brain.home.app_devices()]
            weather = brain.weather.entities() if brain.weather is not None else []
            pcs = brain.pc.overview() if brain.pc is not None else {"pcs": [], "buttons": []}
        except HOME_FAILURES as e:
            logger.warning(f"Settings page: couldn't read the lists, devices, weather and PCs: {e}")
            return {"available": False, "message": CANT_REACH_HOME}
        ntfy = brain.ntfy
        sending = []
        for device in sorted(devices, key=lambda each: (each.name.lower(), each.id)):
            if device.phone:
                how = ("Through ntfy, to the topic under Notifications" if ntfy and ntfy.phone
                       else "Through ntfy, once a topic for your phone is set under Notifications")
            elif device.notify:
                how = "Through Home Assistant"
            else:
                # Home Assistant has no service to send to it with.
                continue
            sending.append({"name": device.name, "how": how})
        choose_pc = bool(pcs["pcs"]) and (len(pcs["pcs"]) > 1 or len(pcs["buttons"]) > 1)
        return {"available": True, "lists": lists, "sending": sending,
                "weather": weather if len(weather) > 1 else None, "pcs": pcs if choose_pc else None,
                "satellite_pcs": [{"device": each["device"], "name": each["name"]} for each in pcs["pcs"]]
                if len(pcs["pcs"]) > 1 else []}

    def _restart_needed(self, saved: Optional[Config]) -> bool:
        """
        Whether anything saved waits for a restart: a key, a setting which differs from
        the one running, or one the brain couldn't use straight away.

        Args:
            saved: The settings as saved now, or None if they can't be read.
        """
        # One used straight away is in the running settings once it's saved, so only one
        # which waits differs - or one the brain couldn't use, which is in them but unused.
        changed = saved is not None and self.running is not None and any(
            saved.section(section).get(name) != self.running.section(section).get(name)
            for section, name, _, _ in EDITABLE)
        return changed or self._keys_changed or bool(self._unused)

    def saved_settings(self) -> Optional[Config]:
        """The settings as saved now, or None if they can't be read - for changing them by voice."""
        return self._saved()[0]

    def waits_for_restart(self, section: str, name: str) -> bool:
        """Whether what's saved for one of the page's settings is only used once Nova restarts."""
        saved = self.saved_settings()
        return (section, name) in self._unused or (
            saved is not None and self.running is not None
            and saved.section(section).get(name) != self.running.section(section).get(name))

    def _saved(self):
        """The settings as saved now, and any problem reading them."""
        try:
            return Config(quiet=True), None
        except (ConfigError, OSError, ValueError) as e:
            return None, str(e)

    def _status(self) -> Dict:
        """How Nova's doing."""
        stt, ntfy = self.brain.stt, self.brain.ntfy
        reply = None
        try:
            latest = timeline.load(os.path.join(paths.LOGS_DIR, "latency.jsonl"), most=REPLIES_COUNTED)
            rows = timeline.summarise(latest)
            reply = next((row for row in rows if row["stage"] == "End of speech to reply ready"), None)
        except OSError:
            pass
        # Nemotron, on the brain, as Home Assistant's Backend sensor has it.
        speech_to_text = "ready" if getattr(stt, "loaded", False) else "missing"
        # With no alert topics nothing is listened to, and ntfy only sends - to the phone, say -
        # which works without a connection of its own, so isn't one that failed.
        ntfy = (None if ntfy is None else "sending" if not ntfy.alerts
                else "listening" if ntfy.listening else "not connected")
        return {"started": self.started, "reply_ms": reply["p50"] if reply else None,
                "replies": reply["count"] if reply else 0, "speech_to_text": speech_to_text, "ntfy": ntfy,
                "problems": self._problems()}

    @staticmethod
    def _problems() -> List[Dict]:
        """The latest warnings and errors in the brain's log, newest first."""
        try:
            with open(os.path.join(paths.LOGS_DIR, "backend.log"), "rb") as file:
                file.seek(max(0, os.fstat(file.fileno()).st_size - LOG_TAIL))
                lines = file.read().decode(errors="replace").splitlines()
        except OSError:
            return []
        problems = []
        for line in lines:
            found = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d):\d\d,\d+ - [\w.]+ - (WARNING|ERROR|CRITICAL) - (.*)", line)
            if found:
                problems.append({"time": found[1], "level": found[2].lower(), "message": found[3][:300]})
        return problems[-PROBLEMS_SHOWN:][::-1]

    # What it changes

    def set_volume(self, category: str, percent, who: str, satellite: Optional[str] = None) -> Dict:
        """
        Changes a satellite's volume, and plays the beep at its new level on its speaker
        - as the slider is dragged, so the user hears how loud it now is.
        """
        percent = int(percent)
        session, name = self._session(satellite)
        if session is None:
            return self._not_connected(name)
        music = session.music_player
        result = change_volume(session.volume, music, category, percent)
        if result.get("success"):
            session.boop(percent / 100 if category == "music" and music is not None else session.volume.get(category))
        logger.info(f"Settings page: {who} set the {name} satellite's {category} volume to {percent}%")
        return result

    def hear_voice(self, speed, who: str, satellite: Optional[str] = None) -> Dict:
        """
        Says a sample on a satellite at the speaking speed on the slider - before it's
        saved, so the user hears it first. Only the speed comes from the page, never
        what's said - see Session.hear_voice.

        Args:
            speed: How fast, as the page sent it.
            who: The Tailscale login asking, for the log.
            satellite: Which satellite, or None for the default.

        Returns:
            Dict with 'success' and a 'message' saying where it's said, or why not.
        """
        problem = limit_problem("voice", "speed", speed)
        if problem:
            return {"success": False, "message": f"Speaking speed {problem}."}
        session, name = self._session(satellite)
        if session is None:
            return self._not_connected(name)
        if not session.hear_voice(float(speed)):
            return {"success": False, "message": "Nova's busy there. Try again in a moment."}
        logger.info(f"Settings page: {who} heard the speaking speed {speed:g} on the {name} satellite")
        return {"success": True, "message": f"That's being said on {self._said(name)}."}

    def hear_sound(self, setting, option, who: str, satellite: Optional[str] = None) -> Dict:
        """
        Plays one choice of a sound on a satellite - before it's saved, so the user hears it
        first. Only ever one of Nova's own - see Session.hear_sound.

        Args:
            setting: The setting which chooses it, e.g. "alarm_sound".
            option: Which choice, e.g. "calm bell".
            who: The Tailscale login asking, for the log.
            satellite: Which satellite, or None for the default.

        Returns:
            Dict with 'success' and a 'message' saying where it's played, or why not.
        """
        name = sounds.of_setting(setting)
        if name is None or option not in sounds.CHOICES[name].options:
            return {"success": False, "message": "That didn't make sense."}
        session, satellite_name = self._session(satellite)
        if session is None:
            return self._not_connected(satellite_name)
        if not session.hear_sound(name, option):
            return {"success": False, "message": "Nova's busy there. Try again in a moment."}
        logger.info(f"Settings page: {who} heard the sound '{option}' on the {satellite_name} satellite")
        return {"success": True, "message": f"That's playing on {self._said(satellite_name)}."}

    def set_muted(self, muted: bool, who: str, satellite: Optional[str] = None) -> Dict:
        """Mutes or unmutes a satellite's microphone - see Session.set_muted."""
        if not isinstance(muted, bool):
            return {"success": False, "message": "That didn't make sense."}
        session, name = self._session(satellite)
        if session is None:
            return self._not_connected(name)
        session.set_muted(muted)
        logger.info(f"Settings page: {who} {'muted' if muted else 'unmuted'} the {name} satellite's microphone")
        # A push-to-talk computer has no wake word to stop hearing, and a press is heard whatever the mute.
        if muted and session.satellite.push_to_talk:
            how = "you tap it" if self.brain.rooms.machine(name) == "phone" else "its shortcut is pressed"
            return {"success": True, "message": "Muted, but it still listens when " + how + "."}
        if muted:
            return {"success": True,
                    "message": f"Muted. Nova won't hear \"{self._wake_word(session)}\" until it's unmuted."}
        return {"success": True, "message": "Unmuted."}

    def add_alarm(self, at: str, repeat: Optional[str], who: str, satellite: Optional[str] = None) -> Dict:
        """Sets an alarm on a satellite - connected or not, as it rings from its copy while away."""
        found = re.fullmatch(r"(\d{1,2}):(\d\d)", at.strip()) if isinstance(at, str) else None
        if not found:
            return {"success": False, "message": "That isn't a time."}
        _, name = self._session(satellite)
        # Never one for a name nobody has: it would be saved, but never heard. A satellite
        # which is merely away does count, as the brain keeps its alarms.
        if name is not None and name not in self.brain.satellites():
            return {"success": False, "message": f"There's no satellite called {name}."}
        logger.info(f"Settings page: {who} set an alarm for {at}")
        return self.brain.clock.set_alarm(int(found[1]), int(found[2]), repeat or None, satellite=name)

    def remove(self, kind: str, item_id: int, who: str) -> Dict:
        """
        Removes a timer, reminder or alarm, keeping it a minute so it can be put back -
        see undo.

        Args:
            kind: "alarm", or "timer" for a timer or reminder.
            item_id: Its id, from the clock's overview.
            who: The Tailscale login removing it, for the log.

        Returns:
            Dict with 'success' and a 'message' - and once removed, 'undo', the token
            which puts it back. Never what was removed, which stays on the brain.
        """
        kind = "alarm" if kind == "alarm" else "timer"
        logger.info(f"Settings page: {who} removed {kind} {item_id}")
        result = self.brain.clock.remove(kind, item_id)
        answer = {"success": result["success"], "message": result["message"]}
        if result.get("removed") is not None:
            answer["undo"] = self._undo.put(kind, result["removed"])
        return answer

    def undo(self, token, who: str) -> Dict:
        """
        Puts back what was just removed - a timer, an alarm, a fact, a followed team - as
        the toast's Undo asks: once, and only for UNDO_KEPT seconds after. One refused -
        for a clash, or a satellite gone - can be tried again meanwhile.

        Args:
            token: The token remove answered with, as the page sent it.
            who: The Tailscale login asking, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        def put_back(kind: str, item: Union[Dict, Tuple[str, int]]) -> Dict:
            if kind == "fact":
                logger.info(f"Settings page: {who} undid forgetting something")
                return self.brain.memory.put_back(*item)
            if kind == "team":
                logger.info(f"Settings page: {who} undid unfollowing {item['called']!r}")
                return self.brain.football.put_back(item)
            logger.info(f"Settings page: {who} undid removing {kind} {item['id']}")
            # Put back for a satellite the brain no longer lets in, it would ring
            # nowhere - a missed wake-up.
            with self._removing:
                if item.get("satellite") and item["satellite"] not in self.brain.satellites():
                    return {"success": False, "message": "That satellite's gone, so it can't ring there."}
                return self.brain.clock.put_back(kind, item)

        answer = self._undo.use(token, put_back)
        return answer if answer is not None else {"success": False, "message": "That can't be undone now."}

    def forget(self, fact: str, who: str) -> Dict:
        """
        Forgets a fact, keeping it a minute so it can be put back - see undo.

        Args:
            fact: The fact, as the page lists it.
            who: The Tailscale login forgetting it, for the log.

        Returns:
            Dict with 'success' and a 'message' - and once forgotten, 'undo', the token
            which puts it back. Never the fact, which stays on the brain.
        """
        logger.info(f"Settings page: {who} had something forgotten")
        result = self.brain.memory.forget(fact)
        answer = {"success": result["success"], "message": result["message"]}
        if result.get("forgotten") is not None:
            answer["undo"] = self._undo.put("fact", (result["forgotten"], result["at"]))
        return answer

    def set_key(self, name: str, value: str, who: str) -> Dict:
        """
        Saves a key to the secrets file, in place of any it had - never showing it,
        or logging it.
        """
        if name not in dict(KEYS):
            return {"success": False, "message": "That isn't one of Nova's keys."}
        value = str(value).strip()
        if not value or re.search(r"[\x00-\x1f]", value):
            return {"success": False, "message": "That doesn't look like a key."}
        # Quoted the way python-dotenv reads it back exactly, checked with the same
        # version Nova uses - except for this, which it reads as a variable whatever
        # the quotes, so it would quietly be something else by the time Nova used it.
        if "${" in value:
            return {"success": False, "message": "A key can't have ${ in it - Nova would read it as something else."}
        path = paths.SECRETS_FILE
        quoted = value.replace("\\", "\\\\").replace('"', '\\"')
        with self._saving:
            try:
                with open(path) as file:
                    lines = file.read().splitlines()
            except FileNotFoundError:
                lines = []
            kept = [line for line in lines if not re.match(rf"\s*(?:export\s+)?{re.escape(name)}\s*=", line)]
            storage.save_text(path, "\n".join(kept + [f'{name}="{quoted}"']) + "\n")
        logger.info(f"Settings page: {who} set {name}")
        if name == "GOOGLE_PLACES_KEY":
            # No more than a string for the next search, so nothing waits for a restart.
            self.brain.use_places_key(value)
            return {"success": True, "message": "Saved. It's used straight away."}
        self._keys_changed = True
        return {"success": True, "message": "Saved. It's used once Nova restarts."}

    def _unknown_to_the_code_before(self, names: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
        """
        Which of some settings the code an update came from doesn't have, while that update can
        still be taken back. The take-back moves only the code back, and code refuses a settings
        file which names a setting it doesn't know, so a line for one saved now would leave a
        brain taken back unable to start. Asked only of settings a save would newly name.

        Args:
            names: Each setting, as (section, name).

        Returns:
            Those the code before doesn't have: none when no update can be taken back, and all of
            them when its config.yaml can't be read, as a minute's wait costs less than a brain
            which won't start.
        """
        update = self.brain.update
        previous = update.may_go_back_to() if update is not None and names else None
        if previous is None:
            return []
        text = code_version.file_at(update.project, previous, "config.yaml")
        try:
            known = yaml.safe_load(text) if text else None
        except yaml.YAMLError:
            known = None
        if not isinstance(known, dict):
            return list(names)
        return [(section, name) for section, name in names
                if not isinstance(known.get(section), dict) or name not in known[section]]

    def save_settings(self, changes: Dict[str, Any], who: str, approved: bool = False) -> Dict:
        """
        Saves settings to this install's own settings file, keeping it to what's
        different from config.yaml's defaults - checked the same way as when Nova
        starts, and for the settings which need each other, so a change it would refuse
        is never saved. Those used straight away then go into the running settings.

        Args:
            changes: Each setting, as "section.name", to what the page sent.
            who: The Tailscale login saving them, for the log.
            approved: Whether what they loosen has been approved already, so isn't asked about here - see
                voice_settings.py, which asks for itself.

        Returns:
            Dict with 'success' and a 'message' saying when each is used - and once
            saved, 'restart_needed', for whether any of it waits for a restart.
        """
        if not isinstance(changes, dict):
            return {"success": False, "message": "That didn't make sense."}
        editable = {f"{section}.{name}": (section, name, label, used) for section, name, label, used in EDITABLE}
        unknown = [key for key in changes if key not in editable]
        if unknown:
            return {"success": False, "message": f"The page can't change {', '.join(unknown)}."}
        # Asked before the save lock is taken, as the wait can be minutes.
        refused = None if approved else self._approve_raises(changes, editable, who)
        if refused:
            return {"success": False, "message": refused}
        path = paths.CONFIG_FILE
        # The file read, written and the running settings changed under the one lock, so
        # two saves at once can't each leave the other out of either.
        with self._saving:
            try:
                with open(path) as file:
                    settings = yaml.safe_load(file) or {}
            except FileNotFoundError:
                settings = {}
            except (OSError, yaml.YAMLError) as e:
                return {"success": False, "message": f"Couldn't read {path}: {e}"}
            # Said as Nova says it at start - a hand edit can leave a file which parses, but isn't sections.
            if not isinstance(settings, dict):
                return {"success": False,
                        "message": f"{path} should be sections of settings, like the config.yaml it's on top of"}

            # What the file names already, which the code before an update started on too.
            named = {(section, name) for section, values in settings.items() if isinstance(values, dict)
                     for name in values}
            chosen, moved = {}, []
            for key, given in changes.items():
                section, name, label, _ = editable[key]
                default = self.defaults[section][name]
                try:
                    value = _from_page(given, default)
                except (TypeError, ValueError):
                    # Only a switch or a number can be sent as the wrong kind.
                    kind = "yes or no" if isinstance(default, bool) else "a number"
                    return {"success": False, "message": f"{label} should be {kind}."}
                problem = limit_problem(section, name, value)
                if problem:
                    return {"success": False, "message": f"{label} {problem}."}
                if (section, name) in LIMITS and LIMITS[(section, name)].form == "outcode":
                    value = value.upper()
                chosen[key] = value
                # A section left empty ("thresholds:" and nothing under it) is read as None.
                if settings.get(section) is None:
                    settings[section] = {}
                if not isinstance(settings[section], dict):
                    return {"success": False,
                            "message": f"{path}: '{section}' should be settings under it, indented, like config.yaml's"}
                # Emptied, a server is switched off, and its key goes nowhere.
                if (section, name) in SERVER_ADDRESSES and value not in ("", 0) and \
                        value != settings[section].get(name, default):
                    moved.append((section, name))
                if value == default:
                    settings[section].pop(name, None)
                else:
                    settings[section][name] = value
            # The page's address saved in its own place, the old one goes - see PAGE_ADDRESS.
            moving = PAGE_ADDRESS in [editable[key][:2] for key in chosen]
            if moving and isinstance(settings.get(OLD_PAGE_ADDRESS[0]), dict):
                settings[OLD_PAGE_ADDRESS[0]].pop(OLD_PAGE_ADDRESS[1], None)
            settings = {section: values for section, values in settings.items() if values}
            try:
                check(settings, self.defaults, path)
            except ConfigError as e:
                return {"success": False, "message": str(e)}
            added = [editable[key] for key in chosen
                     if editable[key][:2] not in named and editable[key][1] in (settings.get(editable[key][0]) or {})]
            unknown = self._unknown_to_the_code_before([(section, name) for section, name, _, _ in added])
            if unknown:
                labels = [label for section, name, label, _ in added if (section, name) in unknown]
                return {"success": False,
                        "message": NOT_YET.format(joined(labels), "it" if len(labels) == 1 else "them")}
            # As Nova will run with them: config.yaml's, with the install's on top.
            whole = {section: {**defaults, **(settings.get(section) or {})}
                     for section, defaults in self.defaults.items() if isinstance(defaults, dict)}
            missing = clashes(whole)
            if missing:
                return {"success": False, "message": " ".join(sentence for _, sentence in missing)}

            # Before the address is saved, so a key is never left for a new address, even
            # if what follows fails.
            try:
                forgotten = self._forget_keys(moved, editable) if moved else []
            except ValueError as e:
                # E.g. a keys file which isn't text: refused, as its keys can't be taken out.
                logger.error(f"Settings page: couldn't read the keys file to forget a server's keys: "
                             f"{type(e).__name__}")
                return {"success": False, "message": COULDNT_SAVE}

            if os.path.exists(path):
                shutil.copyfile(path, path + ".bak")
                os.chmod(path + ".bak", 0o600)
            storage.save_text(path, SETTINGS_HEADER + yaml.safe_dump(settings, sort_keys=False, allow_unicode=True))

            now, waiting = {}, []
            for key, value in chosen.items():
                section, name, label, used = editable[key]
                if self.running is not None and value == self.running.section(section).get(name):
                    continue
                if used == "now" and self.running is not None:
                    now[(section, name)] = value
                else:
                    waiting.append(label)
            # And from the running settings, which would otherwise read it while the new one is empty.
            if moving and self.running is not None and self.running.section(OLD_PAGE_ADDRESS[0]).get(OLD_PAGE_ADDRESS[1]):
                now[OLD_PAGE_ADDRESS] = ""
            unused = self._apply(now) if now else []
            # What the brain couldn't use waits too, so "straight away" is only ever said of what was.
            waiting += [label for section, name, label, _ in EDITABLE if (section, name) in unused]
            used = len(now) - len(unused)
            restart_needed = self._restart_needed(self._saved()[0])
        logger.info(f"Settings page: {who} changed {', '.join(changes)}")

        if not waiting:
            # A restart still owed - for a hand edit, or an earlier save - is said too, as
            # the page offers it beside this message.
            message = "Saved. It's used straight away." + (
                " An earlier change is used once Nova restarts." if restart_needed else "")
        elif not used:
            message = "Saved. It's used once Nova restarts" + (
                ", as it couldn't be used straight away." if unused else ".")
        else:
            labels = waiting[0] if len(waiting) == 1 else f"{', '.join(waiting[:-1])} and {waiting[-1]}"
            message = (f"Saved. {labels} {'is' if len(waiting) == 1 else 'are'} used once Nova restarts, "
                       f"and the rest straight away.")
            if unused:
                message += " Some of it couldn't be used straight away."
        for whose, count in forgotten:
            where = KEYS_ARE_UNDER.get(whose, "Keys")
            message += (f" {whose} address changed, so its key was forgotten - type it again under {where}." if count == 1
                        else f" {whose} address changed, so its keys were forgotten - type them again under {where}.")
        return {"success": True, "message": message, "restart_needed": restart_needed}

    def _forget_keys(self, moved: List[Tuple[str, str]], editable: Dict[str, Tuple[str, str, str, str]]
                     ) -> List[Tuple[str, int]]:
        """
        Takes the keys of each server whose address is changing out of the keys file - and,
        for an address used straight away, out of the keys Nova is running with - so none
        is sent to the new address. Called with the save lock held.

        Args:
            moved: Each address setting changing to another, as (section, name).
            editable: The page's settings, by "section.name", for whether each is used now.

        Returns:
            Each server which had a key to forget, as (whose, e.g. "SoulSync's", how many keys).

        Raises:
            OSError, ValueError: The keys file couldn't be read or written - so the address
                isn't saved either.
        """
        path = paths.SECRETS_FILE
        saved = _secrets_set(path)
        forgotten, names, now = [], set(), set()
        for section, name in moved:
            whose, keys = SERVER_ADDRESSES[(section, name)]
            had = [key for key in keys if saved.get(key) and key not in names]
            names.update(had)
            if had:
                forgotten.append((whose, len(had)))
            if editable[f"{section}.{name}"][3] == "now":
                now.update(keys)
        if names:
            with open(path) as file:
                lines = file.read().splitlines()
            kept = [line for line in lines
                    if not any(re.match(rf"\s*(?:export\s+)?{re.escape(key)}\s*=", line) for key in names)]
            storage.save_text(path, "\n".join(kept) + "\n" if kept else "")
            logger.info(f"Settings page: forgot {', '.join(sorted(names))}, as its server's address changed")
        # Nova reads these at each use, so the running ones go too; the rest keep the address
        # Nova trusted until it restarts, when the file has no key for the new one.
        for key in now:
            os.environ.pop(key, None)
        return forgotten

    def _approve_raises(self, changes: Dict[str, Any], editable: Dict[str, Tuple[str, str, str, str]],
                        who: str) -> Optional[str]:
        """
        Asks for approval of each approval setting raised above the one running - a
        longer trust window or wait, or more albums before a download is big - as each
        loosens what approval guards, and of each of the helper's spending limits
        (HELPER_LIMITS), which loosen what the helper is held to, or the rate they're turned into dollars at
        lowered, which does the same, of a drive's two times (DRIVE_LIMITS), of his key
        being picked to pay for code work, of the
        password address being let do everything, which opens all of this to a password, and
        of a change to the phone's ntfy topic or server, which could send his requests
        where he'd never see them. Lowering a limit
        tightens it, so is free; and so is any change while no way to approve is set up,
        or approvals could never be set up. With one set up but none reachable now, a
        raise is refused; the phone's topic and server are still free then, as setting
        them is how he gets a way back. One the save would refuse anyway is left for it
        to refuse, without asking.

        Returns:
            None if the save may go ahead, else why not.
        """
        approvals = getattr(self.brain, "approvals", None)
        if approvals is None:
            return None
        loosened, rerouted = self._loosened(changes, editable)
        descriptions = loosened + rerouted
        if not descriptions or not approvals.guarded():
            return None
        if not approvals.ways():
            if loosened:
                logger.info(f"Settings page: {who} wasn't let {loosened[0]}, as no way to approve could be asked")
                return CANT_ASK
            return None
        for description in descriptions:
            refused = self._not_approved(approvals, description, who, fresh=True)
            if refused:
                return refused
        return None

    def loosened(self, changes: Dict[str, Any]) -> List[str]:
        """
        What of these changes loosens what approval guards - see _approve_raises - each described as it's shown to
        be approved: "Change 'Minutes one approval lasts' to 10".

        Args:
            changes: Each of the page's settings, as "section.name", to its new value.
        """
        return self._loosened(changes, {f"{section}.{name}": (section, name, label, used)
                                        for section, name, label, used in EDITABLE})[0]

    def _loosened(self, changes: Dict[str, Any], editable: Dict[str, Tuple[str, str, str, str]]
                  ) -> Tuple[List[str], List[str]]:
        """
        The changes _approve_raises asks about, each described: those which loosen what's guarded, so are refused
        when nothing can be asked, and those which move where the phone's approvals go.
        """
        helper = getattr(self.brain, "helper", None)
        raised, opened, rerouted = [], [], []
        for key, given in changes.items():
            section, name, label, _ = editable[key]
            if (section, name) in PHONE_ROUTE:
                running = self.running.section(section).get(name) if self.running is not None else None
                if str(given if given is not None else "").strip() != str(running if running is not None else "").strip():
                    rerouted.append(f"Change '{label}'")
                continue
            if (section, name) == PROXY_EVERYTHING:
                if given is True and not self.proxy_everything():
                    opened.append(f"Change '{label}'")
                continue
            if (section, name) == HELPER_PAYS:
                running = self.running.section(section).get(name) if self.running is not None else None
                if helper_changes.key_pays(given) and not helper_changes.key_pays(running):
                    raised.append(f"Change '{label}' to '{KEY_PAYS_WORDS}'")
                continue
            rate = (section, name) == HELPER_RATE and helper is not None and helper.set_up
            if section != "approvals" and (section, name) not in HELPER_LIMITS + DRIVE_LIMITS and not rate:
                continue
            default = self.defaults[section][name]
            try:
                value = _from_page(given, default)
            except (TypeError, ValueError):
                continue
            if limit_problem(section, name, value):
                continue
            running = self.running.section(section).get(name, default) if self.running is not None else default
            if _number(value) is None or _number(running) is None:
                continue
            if _number(value) < _number(running) if rate else _number(value) > _number(running):
                raised.append(f"Change '{label}' to {value:g}")
        return raised + opened, rerouted

    def _apply(self, changes: Dict[Tuple[str, str], Any]) -> List[Tuple[str, str]]:
        """
        Has the brain use settings just saved, noting any it couldn't - they're in the
        file, so they're used once Nova restarts. Called with _saving held.

        Args:
            changes: Each setting used straight away, as (section, name), to its value.

        Returns:
            Those the brain couldn't use.
        """
        try:
            unused = list(self.brain.apply_settings(changes))
        except Exception:
            logger.exception("Settings saved on the page couldn't be used straight away, so wait for a restart")
            unused = list(changes)
        told = set(changes)
        # ntfy is told all of its settings together, so one which failed before and is
        # passed on again with another is used now too.
        if any(section == "ntfy" for section, _ in told) and not any(section == "ntfy" for section, _ in unused):
            told |= {("ntfy", name) for name in RETOPIC}
        self._unused = (self._unused - told) | set(unused)
        return unused

    def restart(self, who: str) -> Dict:
        logger.info(f"Settings page: {who} restarted Nova")
        return {"success": True, "message": (self._restart or self.brain.restart)()}

    def press_stop(self, who: str) -> Dict:
        """
        Stop, as Home Assistant's: silences whatever rings, and stops Nova talking, on
        every satellite - see Brain.stop_everywhere. Not stop(), which stops serving
        the page.

        Args:
            who: The Tailscale login pressing it, for the log.

        Returns:
            Dict with 'success' and 'message'.
        """
        logger.info(f"Settings page: {who} pressed Stop")
        # It may have stopped by itself since the page last looked.
        if not self.brain.stop_everywhere():
            return {"success": True, "message": "Nothing's ringing or speaking."}
        return {"success": True, "message": "Stopped."}

    def play(self, action: str, who: str, query: str = "", playlist: str = "", satellite: Optional[str] = None) -> Dict:
        """
        Plays, pauses, skips or goes back, or plays something or a playlist - through
        the same actions as asking out loud, so that a pause from the page isn't undone
        once the assistant finishes talking. What's asked for isn't logged, as what's
        said isn't unless the user wants it.

        Args:
            action: "play" - with a query, or none to carry on - "playlist", or one of
                PLAYBACK.
            who: Whose login asked.
            query: What to play, as it would be said.
            playlist: The playlist's name.
            satellite: Where it plays, or None for the default.
        """
        session, name = self._session(satellite)
        if session is None:
            return self._not_connected(name)
        if session.music_player is None or session.actions is None:
            return {"success": False, "message": self._why_no_player(name)}
        if action == "play":
            # Without the offer to download what Navidrome hasn't got: the page can't hear a yes.
            result = session.actions.play_without_offer(str(query).strip() or None)
        elif action == "playlist":
            result = session.actions.play_playlist(str(playlist))
        elif action in PLAYBACK:
            result = session.actions.control_playback(action)
        else:
            return {"success": False, "message": "That isn't something the music does."}
        logger.info(f"Settings page: {who} asked the music to {action}")
        return {"success": bool(result.get("success")), "message": result.get("message") or ""}

    def start_spotify_sign_in(self, who: str) -> Dict:
        """
        Starts signing in to Spotify, for every satellite.

        Returns:
            Dict with 'success', and the 'url' of Spotify's page to sign in on.
        """
        if self._spotify is None:
            return {"success": False, "message": NO_SPOTIFY}
        url = self._spotify.start()
        logger.info(f"Settings page: {who} started signing in to Spotify")
        return {"success": True, "url": url}

    def finish_spotify_sign_in(self, address: str, who: str) -> Dict:
        """
        Finishes signing in to Spotify, from the address Spotify sent the browser to -
        which isn't logged, as it has the code in it. Each satellite's Spotify uses the
        sign-in from its next command.

        Args:
            address: The address, as pasted.
            who: Whose login it is, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        if self._spotify is None:
            return {"success": False, "message": NO_SPOTIFY}
        try:
            self._spotify.finish(address)
        except SpotifySignInError as e:
            logger.info(f"Settings page: {who} couldn't sign in to Spotify")
            return {"success": False, "message": str(e)}
        # Anything else's own words aren't for the page - a pasted "http://[x" gives
        # urllib's "Invalid IPv6 URL", and an answer from Spotify that isn't JSON one of
        # requests'. Neither is logged with its words, which could be the address's.
        except ValueError as e:
            logger.warning(f"Settings page: {who} couldn't sign in to Spotify: {type(e).__name__}")
            return {"success": False, "message": "Spotify didn't accept that sign-in - start again."}
        except requests.RequestException as e:
            logger.warning(f"Settings page: couldn't reach Spotify to sign in: {type(e).__name__}")
            return {"success": False, "message": "Couldn't reach Spotify - try again."}
        # The old account's playlists are no use if this is another's.
        with self._playlists_lock:
            self._playlists_generation += 1
            self._playlists.clear()
        logger.info(f"Settings page: {who} signed in to Spotify")
        return {"success": True, "message": "Signed in to Spotify."}

    def start_google_sign_in(self, who: str) -> Dict:
        """
        Starts signing in to Google, for the calendar.

        Returns:
            Dict with 'success', and the 'url' of Google's page to sign in on.
        """
        calendar = self.brain.calendar
        if calendar is None:
            return {"success": False, "message": NO_GOOGLE}
        url = calendar.sign_in.start()
        logger.info(f"Settings page: {who} started signing in to Google")
        return {"success": True, "url": url}

    def finish_google_sign_in(self, address: str, who: str) -> Dict:
        """
        Finishes signing in to Google, from the address Google sent the browser to -
        which isn't logged, as it has the code in it. The calendar uses the sign-in from
        its next request.

        Args:
            address: The address, as pasted.
            who: Whose login it is, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        calendar = self.brain.calendar
        if calendar is None:
            return {"success": False, "message": NO_GOOGLE}
        try:
            calendar.sign_in.finish(address)
        except GoogleSignInError as e:
            logger.info(f"Settings page: {who} couldn't sign in to Google")
            return {"success": False, "message": str(e)}
        # As for Spotify, anything else's own words aren't for the page, or the log.
        except ValueError as e:
            logger.warning(f"Settings page: {who} couldn't sign in to Google: {type(e).__name__}")
            return {"success": False, "message": "Google didn't accept that sign-in - start again."}
        except ClientRefused:
            # Mistyped at first setup, or the client deleted or its secret made anew - trying again won't help.
            logger.warning(f"Settings page: Google didn't accept the client ID or secret for {who}'s sign-in")
            return {"success": False, "message": CHECK_GOOGLES_KEYS}
        except SignInNeeded:
            logger.info(f"Settings page: Google didn't accept {who}'s sign-in")
            return {"success": False, "message": "Google didn't accept that sign-in - start again."}
        except requests.RequestException as e:
            # Not the error itself, which could quote what Google answered.
            logger.warning(f"Settings page: couldn't reach Google to sign in: {type(e).__name__}")
            return {"success": False, "message": "Couldn't reach Google - try again."}
        # The calendars of the account before are no use if this is another's.
        calendar.read_list_again()
        logger.info(f"Settings page: {who} signed in to Google")
        return {"success": True, "message": "Signed in to Google."}

    def choose_calendar(self, calendar_id, who: str, whats_on=None, activity=None) -> Dict:
        """
        Chooses whether a calendar is in what's on, and whether it's an activity - see
        GoogleCalendar.choose. It takes effect straight away: an activity's words are
        heard, and Claude's told of it, from the next request. The types are checked here,
        as bool("false") would be True.

        Args:
            calendar_id: The calendar's id, which Google has to be listing.
            who: The login making the change.
            whats_on: Whether it's read for what's on, or None to leave it.
            activity: Whether it's an activity, or None to leave it.

        Returns:
            {"success": ..., "message": ...}
        """
        if not isinstance(calendar_id, str) or (whats_on is None and activity is None) or any(
                value is not None and not isinstance(value, bool) for value in (whats_on, activity)):
            return {"success": False, "message": "That didn't make sense."}
        return self._calendar_change(lambda calendar: calendar.choose(calendar_id, whats_on=whats_on,
                                                                      activity=activity),
                                     f"Settings page: {who} changed a calendar's choices")

    def set_new_events(self, calendar_id, who: str) -> Dict:
        """
        Chooses the calendar new events go to, from the next one added - see
        GoogleCalendar.set_new_events.

        Args:
            calendar_id: The calendar's id - one of the user's own, which Google has to be listing.
            who: The login making the change.

        Returns:
            {"success": ..., "message": ...}
        """
        if not isinstance(calendar_id, str):
            return {"success": False, "message": "That didn't make sense."}
        return self._calendar_change(lambda calendar: calendar.set_new_events(calendar_id),
                                     f"Settings page: {who} changed where new events go")

    def _calendar_change(self, change: Callable[[Any], None], logged: str) -> Dict:
        """
        Makes a change to the calendars' choices, saying how it went. Google's list is read
        first - after a restart nothing's known of it - and before _saving is held, so a
        slow Google never holds up every other save. What's logged never names the
        calendar, as its id or its name can be an email address.
        """
        calendar = self.brain.calendar
        if calendar is None:
            return {"success": False, "message": NO_GOOGLE}
        listed = self._read_calendars(calendar)
        if isinstance(listed, str):
            return {"success": False, "message": listed}
        with self._saving:
            try:
                change(calendar)
            except ValueError as e:
                return {"success": False, "message": str(e)}
            except OSError as e:
                logger.error(f"Settings page: couldn't save a calendar change: {e}")
                return {"success": False, "message": COULDNT_SAVE}
        logger.info(logged)
        return {"success": True, "message": "Saved. It's used straight away."}

    @staticmethod
    def _read_calendars(calendar) -> Union[List[Dict], str]:
        """
        Google's list of the calendars - see GoogleCalendar.calendars - or what to say
        when it can't be had.
        """
        try:
            return calendar.calendars()
        except ClientRefused:
            logger.warning("Settings page: Google didn't accept the client ID or secret for the calendars")
            return CHECK_GOOGLES_KEYS
        except SignInNeeded:
            logger.info("Settings page: Google no longer accepts Nova's sign-in for the calendars")
            return SIGN_IN_AGAIN
        except READ_FAILURES as e:
            # Only the kind of failure - a requests error names the address, with a calendar's id in it.
            logger.warning(f"Settings page: couldn't read the calendars from Google: {type(e).__name__}")
            return GOOGLE_OUT_OF_REACH

    def choose_main_list(self, list_id, who: str) -> Dict:
        """
        Chooses the to-do list meant when none is named, from the next request.

        Args:
            list_id: The list's entity id, which Home Assistant has to be showing.
            who: The login making the change.

        Returns:
            {"success": ..., "message": ...}
        """
        return self._home_choice(
            "lists", lambda lists: lists.overview(), lambda lists, seen: lists.choose_main(list_id, seen),
            (list_id,), f"Settings page: {who} chose the main list")

    def choose_weather(self, entity_id, who: str) -> Dict:
        """Chooses the weather entity the forecast uses, from the next request - see choose_main_list."""
        return self._home_choice(
            "weather", lambda weather: weather.entities(), lambda weather, seen: weather.choose(entity_id, seen),
            (entity_id,), f"Settings page: {who} chose the weather")

    def choose_wake(self, device, button, who: str) -> Dict:
        """
        Chooses the Wake-on-LAN button which wakes a PC, from the next "turn on the PC".

        Args:
            device: The PC's Home Assistant device id.
            button: The button's entity id - never logged, as it holds the PC's hardware address.
            who: The login making the change.

        Returns:
            {"success": ..., "message": ...} - naming any PC the button was taken off, as
            one button wakes one PC.
        """
        def choose(pc, seen):
            taken_from = pc.choose_wake(device, button, seen)
            if taken_from:
                has = "has" if len(taken_from) == 1 else "have"
                return f"Saved. {' and '.join(taken_from)} no longer {has} a Wake-on-LAN button."
            return None

        return self._home_choice("pc", lambda pc: pc.overview(), choose, (device, button),
                                 f"Settings page: {who} chose which button wakes a PC")

    def _home_choice(self, part: str, read: Callable[[Any], Any], apply: Callable[[Any, Any], Optional[str]],
                     given: Tuple, logged: str) -> Dict:
        """
        Makes a choice among what Home Assistant has, saying how it went. Home Assistant is
        read first, and before _saving is held, so a slow one never holds up every other
        save - and a choice is checked against what it shows now, never trusted. The types
        are checked here, as a list or a number isn't an id.

        Args:
            part: The brain's part the choice is of - "lists", "weather" or "pc".
            read: Reads what there is to choose from, given the part.
            apply: Makes the choice, given the part and what read gave - returning what
                to say in place of "Saved.", or None.
            given: What the page sent, each of which has to be text.
            logged: The line logged once it's saved.
        """
        brain = self.brain
        if not all(isinstance(each, str) for each in given):
            return {"success": False, "message": "That didn't make sense."}
        chosen_from = getattr(brain, part)
        if brain.home is None or chosen_from is None:
            return {"success": False, "message": NO_HOME}
        try:
            seen = read(chosen_from)
        except HOME_FAILURES as e:
            logger.warning(f"Settings page: couldn't read what Home Assistant has to choose from: {e}")
            return {"success": False, "message": CANT_REACH_HOME}
        with self._saving:
            try:
                said = apply(chosen_from, seen)
            except ValueError as e:
                return {"success": False, "message": str(e)}
            except OSError as e:
                logger.error(f"Settings page: couldn't save a choice: {e}")
                return {"success": False, "message": COULDNT_SAVE}
        logger.info(logged)
        return {"success": True, "message": said or "Saved. It's used straight away."}

    def set_light(self, entity_id: str, who: str, on: Optional[bool] = None, brightness=None,
                  hue=None, saturation=None, kelvin=None, satellite: Optional[str] = None) -> Dict:
        """
        Switches a light, or dims it, or sets its colour or its white - see
        HomeAssistant.set_light. Anything which isn't a number is turned away here, as
        a number which can't be one (JSON allows NaN and Infinity) would otherwise
        raise further in.
        """
        session, name = self._session(satellite)
        if session is None:
            return self._not_connected(name)
        if session.home is None:
            return {"success": False, "message": NO_HOME}
        given = (brightness, hue, saturation, kelvin)
        numbers = [None if value is None else _number(value) for value in given]
        if (on is not None and not isinstance(on, bool)) or any(
                number is None and value is not None for number, value in zip(numbers, given)):
            return {"success": False, "message": "That didn't make sense."}
        brightness, hue, saturation, kelvin = numbers
        logger.info(f"Settings page: {who} changed {entity_id}")
        return session.home.set_light(str(entity_id), on=on, brightness=None if brightness is None else int(brightness),
                                   hue=hue, saturation=saturation, kelvin=kelvin)

    def set_battery(self, battery_id: str, who: str, enabled=None, marks=None, send_to_phone=None,
                    reset: bool = False) -> Dict:
        """
        Changes what's chosen for a battery - see BatteryChoices - or, with reset, puts
        its defaults back. It takes effect at the next check, with no restart. The
        types are checked here, as bool("false") would be True.

        Args:
            battery_id: The battery's sensor id. Home Assistant has to show it just now,
                as its kind says how many marks it may have.
            who: The login making the change.
            enabled: Whether its warnings are on, or None to leave it.
            marks: Its marks, a list of whole numbers, or None to leave them.
            send_to_phone: Whether its warnings go to the phone, or None to leave it.
            reset: Whether to forget the device's own choices instead.

        Returns:
            {"success": ..., "message": ...}
        """
        if (any(value is not None and not isinstance(value, bool) for value in (enabled, send_to_phone))
                or not isinstance(reset, bool)
                or (marks is not None and not isinstance(marks, list))):
            return {"success": False, "message": "That didn't make sense."}
        watcher = self.brain.batteries
        if watcher is None:
            return {"success": False, "message": NO_HOME}
        try:
            battery = next((b for b in watcher.read() if b.id == str(battery_id)), None)
        except HOME_FAILURES as e:
            logger.warning(f"Settings page: couldn't read the batteries: {e}")
            return {"success": False, "message": CANT_REACH_HOME}
        if battery is None:
            return {"success": False, "message": "Home Assistant isn't showing that battery right now."}
        with self._saving:
            try:
                if reset:
                    watcher.choices.reset(battery.id)
                else:
                    watcher.choices.set(battery, enabled=enabled, marks=marks, send_to_phone=send_to_phone)
            except ValueError as e:
                return {"success": False, "message": str(e)}
            except OSError as e:
                logger.error(f"Settings page: couldn't save a battery change: {e}")
                return {"success": False, "message": COULDNT_SAVE}
        logger.info(f"Settings page: {who} changed the warnings for {battery.id}")
        return {"success": True, "message": f"Saved. It's used straight away for {battery.name}."}

    def set_battery_also_send(self, on, who: str) -> Dict:
        """Sets whether a battery level Nova says aloud is also sent to the phone."""
        if not isinstance(on, bool):
            return {"success": False, "message": "That didn't make sense."}
        watcher = self.brain.batteries
        if watcher is None:
            return {"success": False, "message": NO_HOME}
        with self._saving:
            try:
                watcher.choices.set_also_send_when_said(on)
            except OSError as e:
                logger.error(f"Settings page: couldn't save a battery change: {e}")
                return {"success": False, "message": COULDNT_SAVE}
        logger.info(f"Settings page: {who} {'switched on' if on else 'switched off'} sending what Nova says about batteries")
        return {"success": True, "message": "Saved. It's used straight away."}

    def set_football(self, team_id, kind, on, who: str) -> Dict:
        """
        Switches one kind of announcement on or off for a followed team - see
        FootballChoices. It takes effect at the watcher's next look, with no restart. The
        types are checked here, as bool("false") would be True.

        Args:
            team_id: The team's ESPN id, which the switches are kept by. Home Assistant has
                to be showing it just now, so that nothing is kept for a team it never had.
            kind: One of the watcher's KINDS, e.g. "goals".
            on: Whether it is to be said.
            who: The login making the change.

        Returns:
            {"success": ..., "message": ...}
        """
        if not (isinstance(team_id, str) and isinstance(kind, str) and isinstance(on, bool)):
            return {"success": False, "message": "That didn't make sense."}
        football, watcher = self.brain.football, self.brain.football_watcher
        if football is None or watcher is None:
            return {"success": False, "message": NO_HOME}
        try:
            reading = football.read()
        except FootballUnavailable as e:
            return {"success": False, "message": str(e)}
        team = next((each for each in reading.teams if each.id == team_id), None)
        if team is None:
            return {"success": False, "message": "Home Assistant isn't showing that team right now."}
        with self._saving:
            try:
                watcher.choices.set(team.id, team.name, kind, on)
            except ValueError as e:
                return {"success": False, "message": str(e)}
            except OSError as e:
                logger.error(f"Settings page: couldn't save a football change: {e}")
                return {"success": False, "message": COULDNT_SAVE}
        logger.info(f"Settings page: {who} switched the {kind} announcements {'on' if on else 'off'} "
                    f"for {team.name} ({team.id})")
        return {"success": True, "message": f"Saved. It's used straight away for {team.name}."}

    def follow_football(self, name, who: str) -> Dict:
        """
        Follows a team, as saying so would - see Football.follow, which asks Home Assistant
        what it makes of the name and waits for it to show the team, up to about a minute.
        _saving isn't held for that: nothing of Nova's own is saved, and Football keeps
        two follows from writing over each other itself, so every other change on the page
        would otherwise wait for Home Assistant.

        Args:
            name: The team, as it would be said - text with something in it.
            who: The login making the change.

        Returns:
            {"success": ..., "message": ...}, what Football says of it.
        """
        refused = self._football_name_refused(name)
        if refused:
            return refused
        logger.info(f"Settings page: {who} asked to follow {name!r}")
        return self.brain.football.follow(name)

    def unfollow_football(self, name, who: str) -> Dict:
        """
        Unfollows a team, or takes an entry which no team was found by out of Home
        Assistant's box - see Football.unfollow - keeping what was taken out a minute
        so it can be put back - see undo.

        Args:
            name: The team's name, or the entry, as the page shows it.
            who: The login making the change.

        Returns:
            {"success": ..., "message": ...}, what Football says of it - and once one is
            taken out, 'undo', the token which puts it back.
        """
        refused = self._football_name_refused(name)
        if refused:
            return refused
        logger.info(f"Settings page: {who} asked to unfollow {name!r}")
        result = self.brain.football.unfollow(name, keep=True)
        answer = {"success": result["success"], "message": result["message"]}
        if result.get("removed") is not None:
            answer["undo"] = self._undo.put("team", result["removed"])
        return answer

    def _football_name_refused(self, name) -> Optional[Dict]:
        """
        What to answer a follow or an unfollow with when it can't be tried: the name isn't
        text with something in it - Football strips what it is given, so has to be given
        text - or there is no football to ask. None when it can.
        """
        if not isinstance(name, str) or not name.strip():
            return {"success": False, "message": "That didn't make sense."}
        if self.brain.football is None:
            return {"success": False, "message": NO_HOME}
        return None

    def start_clean_check(self, who: str) -> Dict:
        """
        The Clean songs block's Check library: every song in Navidrome heard in the
        background, the clean ones swapped - or a paused check carried on. See
        CleanCheck.start.

        Args:
            who: The login pressing it, for the log.

        Returns:
            {"success": ..., "message": ...}, what the check says of it.
        """
        logger.info(f"Settings page: {who} asked to check the library for clean songs")
        return self.brain.clean_check.start()

    def stop_clean_check(self, who: str) -> Dict:
        """
        The Clean songs block's Stop: the check ends after the song it's on, or a paused
        one is dropped. See CleanCheck.stop.

        Args:
            who: The login pressing it, for the log.

        Returns:
            {"success": ..., "message": ...}, what the check says of it.
        """
        logger.info(f"Settings page: {who} asked to stop the library check")
        return self.brain.clean_check.stop()

    def put_back_clean(self, song_id, who: str) -> Dict:
        """
        A Left out song's Put back: its original returns to the music folder, on his word that it is
        explicit. See CleanCheck.put_back.

        Args:
            song_id: Navidrome's id for the song, as the Left out list gives it.
            who: The login pressing it, for the log.

        Returns:
            {"success": ..., "message": ...}, what the check says of it.
        """
        if not isinstance(song_id, str) or not song_id:
            return {"success": False, "message": "That didn't make sense."}
        logger.info(f"Settings page: {who} asked to put a Left out song back")
        return self.brain.clean_check.put_back(song_id)

    def updates_state(self, names: Optional[List[str]], everything: bool) -> Optional[Dict]:
        """
        The Updates section: each machine's version and state, how the brain's last update
        went, and whether one is going on now.

        Args:
            names: The satellites, as state() read them, or None if their file can't be read.
            everything: Whether it's asked for where the page may do everything - see state(). Only
                there does a phone's row say where its new app is fetched from: that names where
                Nova's code is published, which nothing else through the proxy is told - see _set_up.

        Returns:
            {"versions": ..., "last": ..., "running": ..., "waiting": ...} as
            Updates.versions, BrainUpdate.outcome, BrainUpdate.running and
            BrainUpdate.waiting give them, or None while the brain has neither.
        """
        updates, update = self.brain.updates, self.brain.update
        if updates is None or update is None:
            return None
        # An unreadable satellites file is said elsewhere on the page, and here as none to list.
        versions = updates.versions(names or [])
        if not everything:
            for satellite in versions["satellites"]:
                if "get" in satellite:
                    satellite["get"] = None
        return {"versions": versions, "last": update.outcome(),
                "running": update.running, "waiting": update.waiting}

    def start_update(self, who: str) -> Dict:
        """
        The Updates section's Update Nova: the brain, then every satellite behind, brought
        to the newest code. See BrainUpdate.start.

        Args:
            who: The login pressing it, for the log.

        Returns:
            {"success": True, "message": ...}, what Nova would say of it - including that
            one is already going.
        """
        logger.info(f"Settings page: {who} started an update")
        return {"success": True, "message": self.brain.update.start(None)}

    def run(self, entity_id: str, who: str, satellite: Optional[str] = None, confirmed: bool = False) -> Dict:
        """
        Runs a script or sets a scene - see HomeAssistant.run, whose guard still decides.
        A script only with the page's yes, as one can do a lot at once; a scene is one tap.

        Args:
            entity_id: e.g. "script.movie_night" or "scene.relax".
            who: The Tailscale login, for the log.
            satellite: The satellite whose Home Assistant it is, or None for the default.
            confirmed: Whether the user said yes to running it - only True itself counts.

        Returns:
            Dict with 'success' and a 'message'.
        """
        # Only the page's own confirm() sends True, so a stray POST or an old tab's - or a
        # "true" that's merely truthy - is turned down before Home Assistant is asked.
        # The id is logged with !r, as it's whatever the POST said and a newline in it
        # would start a line of the log's own.
        if str(entity_id).startswith("script.") and confirmed is not True:
            logger.warning(f"Settings page: refused running {entity_id!r} for {who} without a yes")
            return {"success": False, "message": "A script only runs once you've said yes. Reload the page to be asked."}
        session, name = self._session(satellite)
        if session is None:
            return self._not_connected(name)
        if session.home is None:
            return {"success": False, "message": NO_HOME}
        logger.info(f"Settings page: {who} ran {entity_id!r}")
        return session.home.run(str(entity_id))

    def save_routine(self, routine: Dict, who: str) -> Dict:
        """Adds or changes one of the user's routines - see Routines.save."""
        if self.brain.routines is None or not isinstance(routine, dict):
            return {"success": False, "message": "That didn't make sense."}
        # Never one for a name nobody has: it would be saved, but never run. An empty
        # one is the default's, as Routines keeps it. One removed after this looks is
        # Routines' own to refuse - see its let_in.
        name = str(routine.get("satellite") or "").strip()
        names = self._satellite_names() if name else []
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        if name and name not in names:
            return {"success": False, "message": f"There's no satellite called {name}."}
        result = self.brain.routines.save(routine)
        if result["success"]:
            logger.info(f"Settings page: {who} saved a routine")
        return {"success": result["success"], "message": result["message"]}

    def remove_routine(self, routine_id: str, who: str) -> Dict:
        if self.brain.routines is None:
            return {"success": False, "message": "That didn't make sense."}
        logger.info(f"Settings page: {who} deleted a routine")
        return self.brain.routines.remove(str(routine_id))

    def start_routine(self, routine_id: str, who: str) -> Dict:
        """
        Runs one of the user's routines now, on a thread of its own, as it waits for
        any conversation to finish first - see Brain.run_routine, which runs it on
        the satellite it names.
        """
        routines = self.brain.routines
        routine = routines.get(str(routine_id)) if routines is not None else None
        if routine is None:
            return {"success": False, "message": "That routine's gone."}
        threading.Thread(target=self.brain.run_routine, args=(routine,), daemon=True, name="routine").start()
        logger.info(f"Settings page: {who} ran a routine")
        return {"success": True, "message": f"Running {routine['name']}."}

    # The satellites. Their passwords' file keeps its own lock, which backend.py's
    # add-satellite and remove-satellite keep too (see SatellitePasswords), so none
    # of these holds _saving - which a satellite being let go would hold up.

    def _satellite_names(self) -> Optional[List[str]]:
        """
        Returns:
            The satellites, or None if their file can't be read - which is logged,
            so it's said as that, rather than as there being no such satellite.
        """
        try:
            names = self.brain.satellites()
        except (OSError, ValueError) as e:
            # The page asks for its state every twenty seconds, so it's said once,
            # until the file can be read again - and once more if it breaks again.
            if not self._satellites_unreadable:
                logger.error(f"Settings page: couldn't read the satellites' file: {e}")
            self._satellites_unreadable = True
            return None
        self._satellites_unreadable = False
        return names

    def add_satellite(self, name, who: str) -> Dict:
        """
        Lets a new satellite in, with a password made up for it.

        Args:
            name: Its Pi's machine name, as the page sent it.
            who: The Tailscale login adding it, for the log.

        Returns:
            Dict with 'success' and a 'message' - and once added, 'password', for the
            page to show once. Only this and new_password ever answer with one.
        """
        if not isinstance(name, str):
            return {"success": False, "message": "That didn't make sense."}
        name = name.strip()
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        if name in names:
            return {"success": False, "message": f"There's already a satellite called {name}."}
        try:
            password = self.brain.add_satellite(name)
        except ValueError as e:
            return {"success": False, "message": str(e)}
        logger.info(f"Settings page: {who} added the {name} satellite")
        return {"success": True, "message": f"Added {name}. Its password is shown only this once.",
                "password": password}

    def new_password(self, name, who: str) -> Dict:
        """
        Gives a satellite a new password, letting it go until its setup has it.

        Args:
            name: The satellite, as the page sent it.
            who: The Tailscale login asking, for the log.

        Returns:
            Dict with 'success' and a 'message' - and once changed, 'password', for
            the page to show once.
        """
        if not isinstance(name, str):
            return {"success": False, "message": "That didn't make sense."}
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        missing = {"success": False, "message": f"There's no satellite called {name}."}
        if name not in names:
            return missing
        try:
            password = self.brain.renew_password(name)
        except ValueError:
            # Removed since.
            return missing
        logger.info(f"Settings page: {who} gave the {name} satellite a new password")
        return {"success": True, "message": f"{self._named(name)} has a new password. It's shown only this once.",
                "password": password}

    def opened_at(self, host: Optional[str], proto: Optional[str]):
        """
        Notes where the page was opened at over Tailscale, by a login let in - one way its address is
        worked out for the computers' menus, see page_address.SeenAt. Never raises, so the page is
        always answered.

        Args:
            host: The request's Host header.
            proto: Its X-Forwarded-Proto header.
        """
        seen = self.brain.page_seen if self.brain is not None else None
        if seen is None:
            return
        try:
            seen.note(host, proto)
        except Exception:
            logger.exception("Couldn't note where the settings page was opened")

    def seen_at(self) -> Tuple[Optional[str], Optional[str]]:
        """
        The brain's name on the tailnet, as the page was last opened there, for a request through the
        proxy: its own Host is the proxy's name, which no satellite reaches the brain at, and anyone's to say.

        Returns:
            The name and "https", as a request there would have given them, or None for each if it isn't known.
        """
        seen = self.brain.page_seen if self.brain is not None else None
        address = seen.address() if seen is not None else ""
        return (address.removeprefix("https://"), "https") if address else (None, None)

    def remove_satellite(self, name, who: str) -> Dict:
        """
        Stops letting a satellite in, letting it go if it's connected - its timers,
        alarms and routines going to the default, and its clocks hearing through the
        default. See Brain.remove_satellite.

        Args:
            name: The satellite, as the page sent it.
            who: The Tailscale login removing it, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        if not isinstance(name, str):
            return {"success": False, "message": "That didn't make sense."}
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        # Said as it was until now: once removed, nothing is known of it but its name.
        said_as = self._said(name) if name in names else None
        with self._removing:
            emptied = self.brain.remove_satellite(name) if name in names else None
        if emptied is None:
            return {"success": False, "message": f"There's no satellite called {name}."}
        # Added again with the same name, it shouldn't be offered its old playlists.
        with self._playlists_lock:
            self._playlists.pop(name, None)
        self.brain.rooms.forget_bluetooth(name)
        logger.info(f"Settings page: {who} removed the {name} satellite")
        clocks = self._clocks_to_the_default(name)
        # Added again with the same name, it shouldn't come back travelling with the user, nor kept from it.
        # Failing to save that doesn't undo the removal, which has been made.
        if self.brain.journeys is not None:
            try:
                self.brain.journeys.forget_travels(name)
            except OSError as e:
                logger.error(f"Settings page: couldn't save that the removed {name} satellite no longer "
                             f"travels with the user: {e}")
        said = f"Removed {said_as}."
        if not emptied:
            # Said whatever the question said, which was asked from what the page
            # last heard - connected then, it may have gone since.
            said += (" It wasn't connected, so it still has a copy of its alarms for the next week - wipe it or "
                     "connect it before switching it on.")
        if clocks:
            said += (" Its clock now hears through the default." if clocks == 1
                     else f" Its {clocks} clocks now hear through the default.")
        return {"success": True, "message": said}

    def _clocks_to_the_default(self, name: str) -> int:
        """
        Gives each clock of a satellite just removed the default's, as one naming it would be
        dead for good. One which can't be changed is logged and left: the display server takes
        a clock whose satellite isn't let in for the default's anyway.

        Returns:
            How many were changed.
        """
        changed = 0
        try:
            clocks = [each for each in self.brain.displays.listed() if each["satellite"] == name]
        except (OSError, ValueError) as e:
            logger.error(f"Settings page: couldn't read the clocks to move the removed {name} satellite's: {e}")
            return 0
        for clock in clocks:
            try:
                self.brain.displays.change(clock["id"], {"satellite": None})
            except (OSError, ValueError) as e:
                logger.error(f"Settings page: couldn't give the {clock['name']} clock the default satellite: {e}")
                continue
            changed += 1
            logger.info(f"Settings page: the {clock['name']} clock hears through the default now, as {name} "
                        f"was removed")
        return changed

    def make_default(self, name, who: str) -> Dict:
        """
        Makes a satellite the default - for ntfy's alerts, the spoken warnings and
        routines without a satellite. See Brain.make_default.

        Args:
            name: The satellite, as the page sent it.
            who: The Tailscale login asking, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        if not isinstance(name, str):
            return {"success": False, "message": "That didn't make sense."}
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        missing = {"success": False, "message": f"There's no satellite called {name}."}
        if name not in names:
            return missing
        try:
            self.brain.make_default(name)
        except ValueError:
            # Removed since.
            return missing
        logger.info(f"Settings page: {who} made the {name} satellite the default")
        return {"success": True, "message": f"Saved. {self._named(name)} is the default now."}

    def set_travels(self, name, on, who: str) -> Dict:
        """
        Marks a satellite as one which travels with the user, so its journeys start from
        where the user is, or as one which stays at home. A phone and a Mac travel until
        they're marked as staying. See Journeys.set_travels.
        The types are checked here, as bool("false") would be True. Journeys keeps its own
        file under its own lock, so _saving isn't held.

        Args:
            name: The satellite, as the page sent it.
            on: Whether it travels.
            who: The Tailscale login asking, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        if not (isinstance(name, str) and isinstance(on, bool)):
            return {"success": False, "message": "That didn't make sense."}
        journeys = self.brain.journeys
        if journeys is None:
            return {"success": False, "message": "Journeys need Home Assistant, which isn't set up. "
                                                 "Add its address under Everything else, and its token under Keys."}
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        if name not in names:
            return {"success": False, "message": f"There's no satellite called {name}."}
        try:
            journeys.set_travels(name, on)
        except OSError as e:
            logger.error(f"Settings page: couldn't save that {name} travels with the user: {e}")
            return {"success": False, "message": COULDNT_SAVE}
        logger.info(f"Settings page: {who} {'made' if on else 'stopped making'} the {name} satellite "
                    f"travel with the user")
        named = self._named(name)
        return {"success": True,
                "message": f"Saved. {named} travels with you now." if on else f"Saved. {named} stays at home now."}

    def set_called(self, name, called, who: str) -> Dict:
        """
        Gives a satellite the other names he says for it, in place of any it had - so
        "put it on the desk" finds it. See SatelliteRooms.set_called. Nothing is saved if
        any of them is refused. Rooms keeps its own file under its own lock, so _saving
        isn't held.

        A name is refused if another satellite has it - as its own name or a name set for
        it - or if it's one of the words for another satellite's machine ("pc" for the
        Mac while there's a PC), unless it's one of this satellite's own as well ("computer"
        for the PC, though the Mac is one too). All are compared as they're said: see
        satellite_names.plain.

        Args:
            name: The satellite, as the page sent it.
            called: The names as typed in the page's box, apart by commas - empty for none.
            who: The Tailscale login asking, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        if not (isinstance(name, str) and isinstance(called, str)):
            return {"success": False, "message": "That didn't make sense."}
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        if name not in names:
            return {"success": False, "message": f"There's no satellite called {name}."}
        given = [each.strip() for each in called.split(",") if each.strip()]
        if len(given) > MOST_CALLED:
            return {"success": False, "message": f"That's more than {MOST_CALLED} names."}
        if any(len(each) > LONGEST_CALLED for each in given):
            return {"success": False, "message": f"A name can't be more than {LONGEST_CALLED} characters."}
        # One of marks alone, such as "?!", is nothing anyone could say, so it would be kept and never found.
        for each in given:
            if not satellite_names.plain(each):
                return {"success": False, "message": f"{each} has no words in it."}
        rooms = self.brain.rooms
        # What each of the others is known by, which a name here would be taken for, and which of
        # them it is. It's told by the name the page shows, as that's the row he'd look for.
        taken: Dict[str, str] = {}
        own = satellite_names.MACHINE_WORDS.get(rooms.machine(name), ())
        for other in names:
            if other == name:
                continue
            for word in [other] + rooms.called(other):
                taken.setdefault(satellite_names.plain(word), other)
            # Shared with this one's own, they aren't taken: "computer" is the PC's and the Mac's.
            for word in satellite_names.MACHINE_WORDS.get(rooms.machine(other), ()):
                if word not in own:
                    taken.setdefault(word, other)
        for each in given:
            other = taken.get(satellite_names.plain(each))
            if other is not None:
                return {"success": False, "message": f"{each} is already what you call {other}."}
        # Said by the name it had until now, as one just given would be "Desk is also called Desk.".
        named = self._named(name)
        try:
            rooms.set_called(name, given)
        except OSError as e:
            logger.error(f"Settings page: couldn't save the other names of the {name} satellite: {e}")
            return {"success": False, "message": COULDNT_SAVE}
        if not given:
            logger.info(f"Settings page: {who} cleared the other names of the {name} satellite")
            return {"success": True, "message": f"Saved. {named} has no other names now."}
        logger.info(f"Settings page: {who} gave the {name} satellite the other names {given!r}")
        return {"success": True, "message": f"Saved. {named} is also called {satellite_names.listed(given, 'and')}."}

    def set_opens(self, name, on, who: str) -> Dict:
        """
        Lets a satellite open apps and pages, or stops it. See SatelliteRooms.set_opens_things.
        The types are checked here, as bool("false") would be True.

        Args:
            name: The satellite, as the page sent it.
            on: Whether it may.
            who: The Tailscale login asking, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        if not (isinstance(name, str) and isinstance(on, bool)):
            return {"success": False, "message": "That didn't make sense."}
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        if name not in names:
            return {"success": False, "message": f"There's no satellite called {name}."}
        try:
            self.brain.rooms.set_opens_things(name, on)
        except OSError as e:
            logger.error(f"Settings page: couldn't save whether the {name} satellite opens things: {e}")
            return {"success": False, "message": COULDNT_SAVE}
        logger.info(f"Settings page: {who} {'let' if on else 'stopped'} the {name} satellite "
                    f"{'open' if on else 'opening'} things")
        named = self._named(name)
        return {"success": True,
                "message": f"Saved. {named} opens things now." if on else f"Saved. {named} won't open things now."}

    def set_ready_sound(self, name, on, who: str) -> Dict:
        """
        Has a satellite play a sound when it has started and is ready to listen, or stops it. See
        SatelliteRooms.set_ready_sound. The types are checked here, as bool("false") would be True.

        Args:
            name: The satellite, as the page sent it.
            on: Whether it plays it.
            who: The Tailscale login asking, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        if not (isinstance(name, str) and isinstance(on, bool)):
            return {"success": False, "message": "That didn't make sense."}
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        if name not in names:
            return {"success": False, "message": f"There's no satellite called {name}."}
        try:
            self.brain.rooms.set_ready_sound(name, on)
        except OSError as e:
            logger.error(f"Settings page: couldn't save whether the {name} satellite plays a sound when it's ready: {e}")
            return {"success": False, "message": COULDNT_SAVE}
        logger.info(f"Settings page: {who} switched {'on' if on else 'off'} the sound when the {name} satellite is ready")
        named = self._named(name)
        return {"success": True,
                "message": (f"Saved. {named} plays a sound when it's ready." if on
                            else f"Saved. {named} won't play a sound when it's ready.")}

    def set_music_in(self, name, value, who: str) -> Dict:
        """
        Has a satellite play Nova's music in Feishin or in Nova's own player, and tells it at once if it's
        connected, with no restart: its state says which, and the session swaps its player when it hears
        of the change. See SatelliteRooms.set_music_in. Feishin is only for a PC or a Mac with Navidrome as the
        player; Nova is always allowed.

        Args:
            name: The satellite, as the page sent it.
            value: "nova" or "feishin".
            who: The Tailscale login asking, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        if not (isinstance(name, str) and isinstance(value, str) and value in MUSIC_IN):
            return {"success": False, "message": "That didn't make sense."}
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        if name not in names:
            return {"success": False, "message": f"There's no satellite called {name}."}
        rooms = self.brain.rooms
        if value == "feishin":
            if rooms.machine(name) not in COMPUTER_MACHINES:
                return {"success": False, "message": "Feishin is only for a PC or a Mac."}
            if not rooms.push_to_talk(name):
                return {"success": False, "message": "Feishin is only for the Nova app on a PC or a Mac."}
            if self.brain.config is None or _chosen(self.brain.config) != "navidrome":
                return {"success": False, "message": "Feishin plays Navidrome's music, and Spotify is the player."}
        try:
            rooms.set_music_in(name, value)
        except OSError as e:
            logger.error(f"Settings page: couldn't save where the {name} satellite plays music: {e}")
            return {"success": False, "message": COULDNT_SAVE}
        # Only the one it's for, and only if it's connected: one which isn't is sent it as it connects.
        session = self.brain.session_for(name)
        if session is not None:
            session.send_state()
        logger.info(f"Settings page: {who} set the {name} satellite to play its music in {value}")
        return {"success": True,
                "message": f"Saved. {self._named(name)} plays its music in {'Feishin' if value == 'feishin' else 'Nova'} now."}

    def set_car(self, name, device, who: str) -> Dict:
        """
        Says which of the devices a phone is paired with is the user's car, which hands-free listens in,
        and tells the phone at once if it's connected. What a device is called is his own business, so it is
        said on the page and never logged. See SatelliteRooms.set_car.

        Args:
            name: The phone, as the page sent it.
            device: The device's id, as the phone gave it, or "" for none.
            who: The Tailscale login asking, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        if not (isinstance(name, str) and isinstance(device, str)):
            return {"success": False, "message": "That didn't make sense."}
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        if name not in names:
            return {"success": False, "message": f"There's no satellite called {name}."}
        rooms = self.brain.rooms
        if not satellite_names.is_phone(name, rooms.machine(name)):
            return {"success": False, "message": "Only a phone has a car."}
        called = {each["id"]: each["name"] for each in rooms.bluetooth(name)}
        if device and device not in called:
            return {"success": False, "message": "That isn't one of the devices the phone is paired with."}
        try:
            rooms.set_car(name, device)
        except OSError as e:
            logger.error(f"Settings page: couldn't save which car is the {name} satellite's: {e}")
            return {"success": False, "message": COULDNT_SAVE}
        session = self.brain.session_for(name)
        if session is not None:
            session.send_state()
        logger.info(f"Settings page: {who} {'chose' if device else 'cleared'} the {name} satellite's car")
        return {"success": True,
                "message": f"Saved. Your car is {called[device]}." if device else "Saved. No car is chosen."}

    def forget_fingerprint(self, name, who: str) -> Dict:
        """
        Forgets a phone's driving key, so its fingerprint unlocks nothing until another is let in by an
        approval. Needs none itself, as it only locks. See Brain.forget_driving_key.

        Args:
            name: The phone, as the page sent it.
            who: The Tailscale login asking, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        if not isinstance(name, str):
            return {"success": False, "message": "That didn't make sense."}
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        if name not in names:
            return {"success": False, "message": f"There's no satellite called {name}."}
        if not self.brain.driving.is_kept(name):
            return {"success": False, "message": f"There's no fingerprint kept for {self.brain.spoken_name(name)}."}
        try:
            self.brain.forget_driving_key(name)
        except OSError as e:
            logger.error(f"Settings page: couldn't save that the {name} satellite's fingerprint is forgotten: {e}")
            return {"success": False, "message": COULDNT_SAVE}
        logger.info(f"Settings page: {who} had the {name} satellite's fingerprint forgotten")
        return {"success": True, "message": f"Forgotten. Your fingerprint on {self.brain.spoken_name(name)} can't "
                                            "turn on full access now."}

    def set_shortcut(self, name, text, who: str) -> Dict:
        """
        Sets the keys a computer listens on to start Nova listening, and sends it them at once.
        See SatelliteRooms.set_shortcut. It's kept as shortcut.written gives it, whatever case and
        order it was typed in. Nothing is saved if it isn't a shortcut.

        Args:
            name: The satellite, as the page sent it.
            text: The shortcut as typed, e.g. "Ctrl + Alt + N" - empty for none.
            who: The Tailscale login asking, for the log.

        Returns:
            Dict with 'success' and a 'message' - which says why, if it isn't a shortcut.
        """
        if not (isinstance(name, str) and isinstance(text, str)):
            return {"success": False, "message": "That didn't make sense."}
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        if name not in names:
            return {"success": False, "message": f"There's no satellite called {name}."}
        try:
            chosen = shortcut.read(text)
        except shortcut.ShortcutError as e:
            return {"success": False, "message": str(e)}
        written = shortcut.written(chosen)
        try:
            self.brain.rooms.set_shortcut(name, written)
        except OSError as e:
            logger.error(f"Settings page: couldn't save the shortcut of the {name} satellite: {e}")
            return {"success": False, "message": COULDNT_SAVE}
        # Only the one it's for, and only if it's connected: one which isn't is sent it as it connects.
        session = self.brain.session_for(name)
        if session is not None:
            session.send_state()
        if chosen is None:
            logger.info(f"Settings page: {who} took away the shortcut of the {name} satellite")
            return {"success": True, "message": f"Saved. {self._named(name)} has no shortcut now."}
        logger.info(f"Settings page: {who} set the shortcut of the {name} satellite to {written}")
        return {"success": True, "message": f"Saved. {self._named(name)} listens on {shortcut.shown(chosen)} now."}

    def set_app_names(self, name, text, who: str) -> Dict:
        """
        Gives a satellite's apps the short names he says for them, in place of any they
        had, so "open GTA" finds Grand Theft Auto. See SatelliteRooms.set_app_names.
        Nothing is saved if any is refused.

        Args:
            name: The satellite, as the page sent it.
            text: Pairs as typed in the page's box, apart by commas: "GTA = Grand Theft
                Auto V Enhanced, FC = EA SPORTS FC 25". Each right side must fit exactly
                one app in the satellite's list, as match_app would say. Empty for none.
            who: The Tailscale login asking, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        if not (isinstance(name, str) and isinstance(text, str)):
            return {"success": False, "message": "That didn't make sense."}
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        if name not in names:
            return {"success": False, "message": f"There's no satellite called {name}."}
        pairs = [each.strip() for each in text.split(",") if each.strip()]
        if len(pairs) > MOST_APP_NAMES:
            return {"success": False, "message": f"That's more than {MOST_APP_NAMES} names."}
        apps = self.brain.computers.apps(name)
        # As it's said mid-sentence, "the PC" or the name he gave it.
        spoken = self._said(name)
        given: Dict[str, str] = {}
        for pair in pairs:
            alias, _, app = (part.strip() for part in pair.partition("="))
            if not alias or not app:
                return {"success": False, "message": f"{pair} isn't a name and an app with = between."}
            if len(alias) > LONGEST_APP_NAME:
                return {"success": False, "message": f"A name can't be more than {LONGEST_APP_NAME} characters."}
            if not plain_app(alias):
                return {"success": False, "message": f"{alias} has no words in it."}
            # Matched with no names of his own, so a name can't be pointed at another name.
            found = match_app(app, apps, {})
            if found.item is None:
                return {"success": False, "message": f"I can't find {app} on {spoken}."}
            given[plain_app(alias)] = found.item["name"]
        try:
            self.brain.rooms.set_app_names(name, given)
        except OSError as e:
            logger.error(f"Settings page: couldn't save the app names of the {name} satellite: {e}")
            return {"success": False, "message": COULDNT_SAVE}
        if not given:
            logger.info(f"Settings page: {who} cleared the app names of the {name} satellite")
            return {"success": True, "message": f"Saved. {self._named(name)} has no other names for apps now."}
        logger.info(f"Settings page: {who} gave the {name} satellite {len(given)} other names for apps")
        return {"success": True, "message": f"Saved. {self._named(name)} has {len(given)} other names for apps."}

    def set_pc(self, name, device, who: str) -> Dict:
        """
        Says which HASS.Agent PC a satellite is, from those Home Assistant has, as the
        power words need to know. It's checked against what Home Assistant lists now.

        Args:
            name: The satellite, as the page sent it.
            device: The PC's Home Assistant device id.
            who: The Tailscale login asking, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        if not (isinstance(name, str) and isinstance(device, str)):
            return {"success": False, "message": "That didn't make sense."}
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        if name not in names:
            return {"success": False, "message": f"There's no satellite called {name}."}
        if self.brain.pc is None:
            return {"success": False, "message": NO_HOME}
        try:
            listed = self.brain.pc.overview()["pcs"]
        except HOME_FAILURES as e:
            logger.warning(f"Settings page: couldn't read the PCs to choose one for the {name} satellite: {e}")
            return {"success": False, "message": CANT_REACH_HOME}
        chosen = next((each for each in listed if each["device"] == device), None)
        if chosen is None:
            return {"success": False, "message": "Home Assistant doesn't have that PC."}
        try:
            self.brain.rooms.set_pc_device(name, device)
        except OSError as e:
            logger.error(f"Settings page: couldn't save which PC the {name} satellite is: {e}")
            return {"success": False, "message": COULDNT_SAVE}
        logger.info(f"Settings page: {who} chose which PC the {name} satellite is")
        return {"success": True, "message": f"Saved. {self._named(name)} is the {chosen['name']} PC now."}

    # The clock displays. Their file keeps its own lock, as the satellites' passwords
    # do, so none of these holds _saving either. See docs/decisions/0013.

    def _display_satellite_problem(self, satellite) -> Optional[str]:
        """
        Args:
            satellite: The satellite a clock is to hear for, as the page sent it - or
                None, for the default's.

        Returns:
            Why it can't be, as a sentence for the page, or None if it can.
        """
        if satellite is None:
            return None
        if not isinstance(satellite, str):
            return "That didn't make sense."
        names = self._satellite_names()
        if names is None:
            return SATELLITES_UNREADABLE
        if satellite not in names:
            return f"There's no satellite called {satellite}."
        return None

    def _display_named(self, display_id) -> Optional[Dict]:
        """The clock with this id, as Displays lists it, or None if there's none."""
        return next((one for one in self.brain.displays.listed() if one["id"] == display_id), None)

    @staticmethod
    def _displays_unsaved(e: OSError) -> Dict:
        """Logs why the clocks couldn't be saved - the file, say - and says so to the page."""
        logger.error(f"Settings page: couldn't save the clocks: {e}")
        return {"success": False, "message": f"Couldn't save the clocks. {SAYS_WHY}"}

    @staticmethod
    def _with_key(message: str, display: Optional[Dict], key: str) -> Dict:
        """
        An answer with a clock's key - its password, as the page and these answers call it, as a
        satellite's is - for the page to show once with where the clock's
        kiosk app opens it - only the path, as the brain's address on the Wi-Fi isn't
        one the page can know.
        """
        return {"success": True, "message": message, "display": display, "key": key,
                "path": f"/display#key={key}"}

    def add_display(self, name, satellite, who: str) -> Dict:
        """
        Adds a clock display, with a key made up for it.

        Args:
            name: What the page calls it, e.g. "Desk".
            satellite: The satellite whose microphone a hold on it listens through,
                or None for the default's.
            who: The Tailscale login adding it, for the log.

        Returns:
            Dict with 'success' and a 'message' - and once added, 'display', 'key' and
            'path', for the page to show once. Only this and new_display_key ever
            answer with a key.
        """
        problem = self._display_satellite_problem(satellite)
        if problem:
            return {"success": False, "message": problem}
        try:
            display, key = self.brain.displays.add(name, satellite)
        except ValueError as e:
            return {"success": False, "message": str(e)}
        except OSError as e:
            return self._displays_unsaved(e)
        logger.info(f"Settings page: {who} added the {display['name']} clock")
        return self._with_key(f"Added the {display['name']} clock. Its password is shown only this once.", display, key)

    def new_display_key(self, display_id, who: str) -> Dict:
        """
        Gives a clock display a new key, refusing the old one from now on.

        Args:
            display_id: The clock's id, as the page sent it.
            who: The Tailscale login asking, for the log.

        Returns:
            As add_display.
        """
        try:
            key = self.brain.displays.renew(display_id)
        except ValueError as e:
            return {"success": False, "message": str(e)}
        except OSError as e:
            return self._displays_unsaved(e)
        display = self._display_named(display_id)
        # Removed on another device since, its name's no longer known - and the key is no use.
        name = display["name"] if display else display_id
        logger.info(f"Settings page: {who} gave the {name} clock a new password")
        return self._with_key(f"The {name} clock has a new password. It's shown only this once.", display, key)

    def change_display(self, display_id, changes, who: str) -> Dict:
        """
        Changes a clock display's satellite, brightness or time before it goes home -
        the clock has them at once, as its long poll checks it every second.

        Args:
            display_id: The clock's id, as the page sent it.
            changes: What to change, as Displays.change takes it.
            who: The Tailscale login changing it, for the log.

        Returns:
            Dict with 'success' and a 'message' - and once changed, 'display', as it is now.
        """
        if isinstance(changes, dict) and "satellite" in changes:
            problem = self._display_satellite_problem(changes["satellite"])
            if problem:
                return {"success": False, "message": problem}
        try:
            display = self.brain.displays.change(display_id, changes)
        except ValueError as e:
            return {"success": False, "message": str(e)}
        except OSError as e:
            return self._displays_unsaved(e)
        logger.info(f"Settings page: {who} changed the {display['name']} clock's {', '.join(sorted(changes))}")
        return {"success": True, "message": f"Saved. The {display['name']} clock has it straight away.",
                "display": display}

    def remove_display(self, display_id, who: str) -> Dict:
        """
        Removes a clock display, which is refused from that moment - a long poll it's
        waiting on included.

        Args:
            display_id: The clock's id, as the page sent it.
            who: The Tailscale login removing it, for the log.

        Returns:
            Dict with 'success' and a 'message'.
        """
        display = self._display_named(display_id)
        try:
            self.brain.displays.remove(display_id)
        except ValueError as e:
            return {"success": False, "message": str(e)}
        except OSError as e:
            return self._displays_unsaved(e)
        name = display["name"] if display else display_id
        logger.info(f"Settings page: {who} removed the {name} clock")
        return {"success": True, "message": f"Removed the {name} clock."}

    # Approvals - at the Tailscale address only, unless the password address may do everything, which the handler sees to

    def _approval_parts(self):
        """The brain's approval service and passkeys - None for either on a brain without them."""
        return getattr(self.brain, "approvals", None), getattr(self.brain, "passkeys", None)

    def _approve_change(self, approvals, description: str, who: str, without: Optional[str] = None) -> Optional[str]:
        """
        Asks a fresh approval of a change to how approval works, whenever a way to
        approve is set up - a passkey, or a satellite let approve, reachable now or not.
        With none set up the change is free, or approvals could never be set up; with
        one set up but none reachable now it's refused, never let through.

        Args:
            approvals: The approval service.
            description: What it will do, as he'll be shown it.
            who: The Tailscale login asking, for the log.
            without: A passkey id which mustn't count or answer, e.g. the one being removed.

        Returns:
            None if it may go ahead, else why not.
        """
        if not approvals.guarded(without):
            return None
        if not approvals.ways(without):
            logger.info(f"Settings page: {who} wasn't let {description[0].lower()}{description[1:]}, "
                        f"as no way to approve could be asked")
            return CANT_ASK
        return self._not_approved(approvals, description, who, without=without, fresh=without is None)

    @staticmethod
    def _not_approved(approvals, description: str, who: str, without: Optional[str] = None,
                      fresh: bool = False) -> Optional[str]:
        """
        Asks for an approval and waits for it. Returns None once approved, else why nothing was
        changed: NEEDS_OK, or PHONE_UNREACHED when the phone was the only way asked and couldn't be
        told - which, like any outcome but an approval, changes nothing.
        """
        outcome = approvals.wait(approvals.request(description, without=without, fresh=fresh))
        if outcome == "approved":
            return None
        logger.info(f"Settings page: {who} wasn't let {description[0].lower()}{description[1:]}, "
                    f"without an approval ({outcome})")
        return PHONE_UNREACHED if outcome == "unreached" else NEEDS_OK

    def approvals_state(self) -> Dict:
        """
        The Approvals section: his passkeys (never their keys), each satellite which said
        it can approve with its "Can approve" switch, when the trust window closes, the
        recent approvals, and whether the phone can be told of a request - without its topic
        a passkey approves nothing, which the page says.
        """
        approvals, passkeys = self._approval_parts()
        if approvals is None or passkeys is None:
            return {"passkeys": [], "satellites": [], "trusted_until": None, "recent": [], "phone_topic": False}
        rooms = self.brain.rooms
        # Each with what it's called when said - "the PC" - as the page names who can approve.
        satellites = [{"name": name, "spoken": self.brain.spoken_name(name),
                       "connected": self.brain.session_for(name) is not None, "can_approve": rooms.can_approve(name)}
                      for name in self._satellite_names() or [] if rooms.approves(name)]
        return {"passkeys": [{"id": each.id, "name": each.name, "added": each.added} for each in passkeys.all()],
                "satellites": satellites, "trusted_until": approvals.trusted_until(), "recent": approvals.recent(),
                "phone_topic": approvals.phone_topic_set()}

    def approval_request(self, id) -> Dict:
        """
        A request, for the phone's approval page: what it's for, and while it's open, its
        challenge, the passkeys which may answer it, their relying party id and the seconds it
        has left; once it has ended, how it ended.

        Args:
            id: The request's id, from the page's address.
        """
        unknown = {"state": "unknown", "description": "", "credentials": [], "rp_id": None}
        approvals, passkeys = self._approval_parts()
        if approvals is None or passkeys is None or not isinstance(id, str) or not REQUEST_ID.fullmatch(id):
            return unknown
        request = approvals.lookup(id)
        if request is None:
            return unknown
        # Settled: what it was for and how it ended, as approvals.py names it, so the page can say which
        # request this was and what came of it - never its challenge or the passkeys which could answer it.
        if request.outcome in ("approved", "refused"):
            return {**unknown, "state": "answered", "outcome": request.outcome, "description": request.description}
        if request.outcome is not None:
            return {**unknown, "state": "expired", "outcome": request.outcome, "description": request.description}
        left = approvals.seconds_left(request)
        if left <= 0:
            # Past its wait, though no waiter has settled it yet: run out, as an answer to it would be
            # told, and never sent with what could answer it.
            return {**unknown, "state": "expired", "outcome": "timeout", "description": request.description}
        keys = [each for each in (passkeys.get(credential) for credential in request.credentials) if each]
        try:
            # The newest's, as the notification opens the page at its origin.
            rp = rp_id(max(keys, key=lambda each: each.added).origin) if keys else None
        except NotVerified:
            rp = None
        return {"state": "open", "description": request.description, "challenge": b64url(request.challenge),
                "credentials": list(request.credentials), "rp_id": rp,
                # Whole seconds, rounded up, so an open request never says it has none left.
                "seconds_left": math.ceil(left)}

    def answer_approval(self, id, credential_id, client_data, authenticator_data, signature, who: str) -> Dict:
        """
        Approves a request with the passkey's answer from the phone's page. Every part is
        base64url text, decoded here within its bounds, so nothing else reaches the check.

        Args:
            id: The request's id.
            credential_id: The id of the credential the authenticator answered with.
            client_data, authenticator_data, signature: The assertion, as the browser gave it.
            who: The Tailscale login answering, for the log.
        """
        approvals, passkeys = self._approval_parts()
        if approvals is None or passkeys is None:
            return {"success": False, "message": NO_APPROVALS}
        if not isinstance(id, str) or not REQUEST_ID.fullmatch(id):
            return {"success": False, "message": NO_SUCH}
        try:
            from_b64url(credential_id)
            decoded = [from_b64url(part) for part in (client_data, authenticator_data, signature)]
        except NotVerified:
            return {"success": False, "message": DIDNT_CHECK}
        result = approvals.answer_by_passkey(id, credential_id, *decoded)
        if result.get("success"):
            logger.info(f"Settings page: {who} approved a request with a passkey")
        return result

    def refuse_approval(self, id, who: str) -> Dict:
        """Refuses a request from the phone's page, which needs no passkey."""
        approvals, _ = self._approval_parts()
        if approvals is None:
            return {"success": False, "message": NO_APPROVALS}
        if not isinstance(id, str) or not REQUEST_ID.fullmatch(id):
            return {"success": False, "message": NO_SUCH}
        result = approvals.refuse_by_phone(id)
        if result.get("success"):
            logger.info(f"Settings page: {who} refused a request")
        return result

    def begin_passkey(self, origin, who: str) -> Dict:
        """
        Starts adding a passkey: a challenge for the browser's navigator.credentials.create,
        kept for REGISTRATION_SECONDS and used once. Once he has a passkey, another needs an
        approval first, if there's a way to give one - else the first could be outvoted by
        anyone who reached the page.

        Args:
            origin: The page's origin, from the request's Origin header - https only.
            who: The Tailscale login adding it, for the log.

        Returns:
            Dict with 'success' and, if it did, 'challenge', 'rp_id', 'user_id' and
            'exclude' (the passkeys he has, so the same one isn't added twice) - else 'message'.
        """
        approvals, passkeys = self._approval_parts()
        if approvals is None or passkeys is None:
            return {"success": False, "message": NO_APPROVALS}
        try:
            rp = rp_id(origin)
        except NotVerified:
            return {"success": False, "message": NOT_HTTPS}
        keys = passkeys.all()
        if len(keys) >= MOST_PASSKEYS:
            return {"success": False, "message": f"Nova keeps at most {MOST_PASSKEYS} passkeys."}
        # Free only while no way to approve is set up at all - no passkey, and no satellite
        # let approve, asleep or not - so the first is never free once the PC approves.
        approved = approvals.guarded()
        refused = self._approve_change(approvals, "Add a passkey", who)
        if refused:
            return {"success": False, "message": refused}
        challenge = secrets.token_bytes(32)
        with self._registration_lock:
            self._registration = (challenge, self._now() + REGISTRATION_SECONDS, origin, approved,
                                  frozenset(each.id for each in keys))
        # A fresh user id each time, so a new passkey never takes another's place on a phone.
        return {"success": True, "challenge": b64url(challenge), "rp_id": rp,
                "user_id": b64url(secrets.token_bytes(16)), "exclude": [each.id for each in keys]}

    def finish_passkey(self, name, credential_id, client_data, authenticator_data, public_key, algorithm,
                       origin, who: str) -> Dict:
        """
        Adds the passkey the browser made, once it checks out against the challenge
        begin_passkey gave, at the same origin. Its credential id is the one the
        authenticator data carries, which the page's must match.

        Args:
            name: What he calls it, e.g. "Phone".
            credential_id, client_data, authenticator_data, public_key: base64url, as the browser gave them.
            algorithm: ES256 or RS256, from getPublicKeyAlgorithm.
            origin: The page's origin, from the request's Origin header.
            who: The Tailscale login adding it, for the log.
        """
        approvals, passkeys = self._approval_parts()
        if approvals is None or passkeys is None:
            return {"success": False, "message": NO_APPROVALS}
        name = name.strip() if isinstance(name, str) else ""
        # No control, format or other hidden characters, which could make one name look like another.
        if not 0 < len(name) <= LONGEST_NAME or any(unicodedata.category(each).startswith("C") for each in name):
            return {"success": False, "message": f"Give it a name of up to {LONGEST_NAME} letters."}
        try:
            rp_id(origin)
        except NotVerified:
            return {"success": False, "message": NOT_HTTPS}
        with self._registration_lock:
            begun, self._registration = self._registration, None
        if begun is None or self._now() >= begun[1]:
            return {"success": False, "message": TOO_LONG}
        challenge, _, begun_at, approved, there = begun
        try:
            if origin != begun_at:
                raise NotVerified("another origin")
            if type(algorithm) is not int:
                raise NotVerified("bad algorithm")
            posted_id = from_b64url(credential_id)
            client_data, authenticator_data, public_key = (
                from_b64url(part) for part in (client_data, authenticator_data, public_key))
            counter = check_registration(challenge, origin, client_data, authenticator_data, public_key, algorithm)
            made_id = _attested_credential_id(authenticator_data)
            if not hmac.compare_digest(made_id, posted_id):
                raise NotVerified("another credential id")
        except NotVerified as e:
            # A few words, with nothing secret in them.
            logger.warning(f"Settings page: a passkey {who} was adding didn't check out ({e})")
            return {"success": False, "message": DIDNT_CHECK_OUT}
        # Checked and added as one, so two registrations begun free can't both add.
        with self._adding_lock:
            # Begun free as he had no passkey, it's only free while that's still so: one
            # added since needs to approve this one.
            if not approved and any(each.id not in there for each in passkeys.all()):
                logger.info(f"Settings page: a passkey {who} was adding wasn't added, as another was added first")
                return {"success": False, "message": ADDED_MEANWHILE}
            if not approved and approvals.guarded():
                logger.info(f"Settings page: a passkey {who} was adding wasn't added, as a way to approve "
                            f"was set up first")
                return {"success": False, "message": GUARDED_MEANWHILE}
            problem = passkeys.add(Passkey(id=b64url(made_id), name=name, public_key=b64url(public_key),
                                           algorithm=algorithm, counter=counter, origin=origin, added=time.time()))
        if problem:
            return {"success": False, "message": problem}
        logger.info(f"Settings page: {who} added the passkey {name}")
        return {"success": True, "message": f"Added {name}."}

    def remove_passkey(self, id, who: str) -> Dict:
        """
        Removes a passkey. While another way to approve is left, that way has to approve it
        - the passkey itself can't - so a lost phone can't be removed by whoever has it; the
        last way can be removed alone, or he could never start again.

        Args:
            id: Its credential id.
            who: The Tailscale login removing it, for the log.
        """
        approvals, passkeys = self._approval_parts()
        if approvals is None or passkeys is None:
            return {"success": False, "message": NO_APPROVALS}
        try:
            id = b64url(from_b64url(id))
        except NotVerified:
            return {"success": False, "message": "There's no such passkey."}
        passkey = passkeys.get(id)
        if passkey is None:
            return {"success": False, "message": "There's no such passkey."}
        refused = self._approve_change(approvals, f"Remove the passkey '{passkey.name}'", who, without=id)
        if refused:
            return {"success": False, "message": refused}
        if not passkeys.remove(id):
            return {"success": False, "message": "There's no such passkey."}
        logger.info(f"Settings page: {who} removed the passkey {passkey.name}")
        return {"success": True, "message": f"Removed {passkey.name}."}

    def set_can_approve(self, name, on, who: str) -> Dict:
        """
        Lets a satellite which said it can approve be asked to, or stops it. Letting one
        needs an approval first, if there's a way to give one; stopping one is free.

        Args:
            name: The satellite, as the page sent it.
            on: Whether it may.
            who: The Tailscale login asking, for the log.
        """
        approvals, _ = self._approval_parts()
        if approvals is None:
            return {"success": False, "message": NO_APPROVALS}
        if not (isinstance(name, str) and isinstance(on, bool)):
            return {"success": False, "message": "That didn't make sense."}
        names = self._satellite_names()
        if names is None:
            return {"success": False, "message": SATELLITES_UNREADABLE}
        if name not in names:
            return {"success": False, "message": f"There's no satellite called {name}."}
        rooms = self.brain.rooms
        if not rooms.approves(name):
            return {"success": False, "message": f"{self._named(name)} can't approve."}
        if on and not rooms.can_approve(name):
            refused = self._approve_change(approvals, f"Let {self.brain.spoken_name(name)} approve", who)
            if refused:
                return {"success": False, "message": refused}
        try:
            rooms.set_can_approve(name, on)
        except OSError as e:
            logger.error(f"Settings page: couldn't save whether the {name} satellite approves: {e}")
            return {"success": False, "message": COULDNT_SAVE}
        logger.info(f"Settings page: {who} {'let' if on else 'stopped'} the {name} satellite approve")
        named = self._named(name)
        return {"success": True,
                "message": f"Saved. {named} can approve now." if on else f"Saved. {named} won't be asked to approve now."}

    # The page's password, for NPM

    def _try_password(self, typed: str, device: str) -> Optional[str]:
        """
        Args:
            typed: What the user typed, no longer than LONGEST_PASSWORD.
            device: The device it came from, e.g. from X-Real-IP.

        Returns:
            None if it's the password, or what to tell the user if it isn't or wasn't checked.
        """
        outcome = self.wrong_tries.attempt(device, lambda: self.password.check(typed))
        if outcome == "waiting":
            return TOO_MANY_TRIES
        if outcome == "wrong":
            # Never what was typed - it may be the password with a typo.
            logger.warning(f"Settings page: a wrong page password from {device} through NPM")
            return "That's not the password."
        return None

    def log_in(self, typed, device: str) -> Tuple[Dict, Optional[str]]:
        """
        Logs a device in through NPM, if it gives the password.

        Args:
            typed: What the user typed.
            device: The device it came from, e.g. from X-Real-IP.

        Returns:
            What to tell the user, and the new login's token if it's logged in.

        Raises:
            TypeError: If what was typed isn't text.
            OSError: If the login couldn't be saved.
        """
        if not isinstance(typed, str):
            raise TypeError("not a password")
        if not self.password.is_set():
            return {"success": False, "message": "Set a page password at the page's Tailscale address first."}, None
        if len(typed) > LONGEST_PASSWORD:
            return {"success": False, "message": "That's not the password."}, None
        with self._password_lock:
            problem = self._try_password(typed, device)
            if problem:
                return {"success": False, "message": problem}, None
            token = self.logins.make()
        logger.info("Settings page: password logged in")
        return {"success": True, "message": "Logged in."}, token

    def log_out_everywhere(self, who: str) -> Dict:
        """
        Ends every login through NPM, whichever device - for a lost phone, say.

        Raises:
            OSError: If the logins couldn't be saved.
        """
        self.logins.end_all()
        logger.info(f"Settings page: {who} logged out every device")
        return {"success": True, "message": "Every device is logged out."}

    def set_page_password(self, new, who: str, current=None, device: Optional[str] = None) -> Tuple[Dict, Optional[str]]:
        """
        Sets or replaces the page's password, which logs out every device. Through NPM
        it also needs the current one, so a login left open on a device can't lock the
        user out - and that device is logged in again, so they aren't thrown out of the
        page they changed it on.

        Args:
            new: The new password.
            who: Who's setting it, for the log.
            current: The current password, through NPM.
            device: The device through NPM, e.g. from X-Real-IP - or None from the tailnet.

        Returns:
            What to tell the user, and a new login's token for the device through NPM.

        Raises:
            TypeError: If either password isn't text.
        """
        if not isinstance(new, str) or (device is not None and not isinstance(current, str)):
            raise TypeError("not a password")
        if len(new) > LONGEST_PASSWORD:
            return {"success": False, "message": f"The page password can be at most {LONGEST_PASSWORD} characters."}, None
        with self._password_lock:
            return self._change_page_password(new, who, current, device)

    def _change_page_password(self, new: str, who: str, current, device: Optional[str]) -> Tuple[Dict, Optional[str]]:
        """set_page_password's work, with _password_lock held - see there."""
        if device is not None:
            if len(current) > LONGEST_PASSWORD:
                return {"success": False, "message": "That's not the current password."}, None
            problem = self._try_password(current, device)
            if problem:
                if problem != TOO_MANY_TRIES:
                    problem = "That's not the current password."
                return {"success": False, "message": problem}, None
        problem = self.password.set(new, self.logins)
        if problem:
            return {"success": False, "message": problem}, None
        logger.info(f"Settings page: {who} set the page password")
        if device is None:
            return {"success": True, "message": "The page password is set, and every device using it is logged out."}, None
        try:
            token = self.logins.make()
        except OSError as e:
            logger.error(f"Settings page: couldn't keep this device logged in after the new page password: {e}")
            return {"success": True, "message": "The page password is set, but this device couldn't stay logged "
                                                "in - log in again with the new one."}, None
        return {"success": True, "message": "The page password is set, and every other device is logged out."}, token


# What each kind of change is sent to, and what it's given.
ACTIONS: Dict[str, Callable[[SettingsPage, Dict, str], Dict]] = {
    "/api/jobs/stop": lambda page, body, who: page.stop_job(body["id"], who),
    "/api/jobs/answer": lambda page, body, who: page.say_of_change(
        helper_changes.ANSWER, body["id"], who, body["n"], body["answer"]),
    "/api/jobs/again": lambda page, body, who: page.say_of_change(
        helper_changes.AGAIN, body["id"], who, body["n"], body["why"]),
    "/api/jobs/drop": lambda page, body, who: page.say_of_change(helper_changes.DROP, body["id"], who, body["n"]),
    "/api/jobs/take-over": lambda page, body, who: page.say_of_change(helper_changes.TAKE_OVER, body["id"], who),
    "/api/jobs/put-back": lambda page, body, who: page.say_of_change(helper_changes.PUT_BACK, body["id"], who),
    "/api/volume": lambda page, body, who: page.set_volume(body["category"], body["percent"], who, body.get("satellite")),
    "/api/alarms": lambda page, body, who: page.add_alarm(body["time"], body.get("repeat"), who, body.get("satellite")),
    "/api/remove": lambda page, body, who: page.remove(body["kind"], int(body["id"]), who),
    "/api/undo": lambda page, body, who: page.undo(body["token"], who),
    "/api/forget": lambda page, body, who: page.forget(body["fact"], who),
    "/api/keys": lambda page, body, who: page.set_key(body["name"], body["value"], who),
    "/api/settings": lambda page, body, who: page.save_settings(body["changes"], who),
    "/api/music/get": lambda page, body, who: page.get_music(body["id"], who),
    "/api/restart": lambda page, body, who: page.restart(who),
    "/api/stop": lambda page, body, who: page.press_stop(who),
    "/api/mute": lambda page, body, who: page.set_muted(body["muted"], who, body.get("satellite")),
    "/api/voice/hear": lambda page, body, who: page.hear_voice(body["speed"], who, body.get("satellite")),
    "/api/sounds/hear": lambda page, body, who: page.hear_sound(body["sound"], body["choice"], who,
                                                                body.get("satellite")),
    "/api/music": lambda page, body, who: page.play(
        body["action"], who, body.get("query", ""), body.get("playlist", ""), body.get("satellite")),
    "/api/spotify/start": lambda page, body, who: page.start_spotify_sign_in(who),
    "/api/spotify/finish": lambda page, body, who: page.finish_spotify_sign_in(body["address"], who),
    "/api/google/start": lambda page, body, who: page.start_google_sign_in(who),
    "/api/google/finish": lambda page, body, who: page.finish_google_sign_in(body["address"], who),
    "/api/calendars": lambda page, body, who: page.choose_calendar(
        body["id"], who, body.get("whats_on"), body.get("activity")),
    "/api/calendars/new-events": lambda page, body, who: page.set_new_events(body["id"], who),
    "/api/lists/main": lambda page, body, who: page.choose_main_list(body["id"], who),
    "/api/weather": lambda page, body, who: page.choose_weather(body["id"], who),
    "/api/pcs/wake": lambda page, body, who: page.choose_wake(body["device"], body["button"], who),
    "/api/light": lambda page, body, who: page.set_light(
        body["id"], who, body.get("on"), body.get("brightness"), body.get("hue"), body.get("saturation"),
        body.get("kelvin"), body.get("satellite")),
    "/api/batteries": lambda page, body, who: page.set_battery(
        body["id"], who, body.get("enabled"), body.get("marks"), body.get("send_to_phone"), body.get("reset", False)),
    "/api/batteries/also": lambda page, body, who: page.set_battery_also_send(body["on"], who),
    "/api/football": lambda page, body, who: page.set_football(body["id"], body["kind"], body["on"], who),
    "/api/football/follow": lambda page, body, who: page.follow_football(body["name"], who),
    "/api/football/unfollow": lambda page, body, who: page.unfollow_football(body["name"], who),
    "/api/clean/check": lambda page, body, who: page.start_clean_check(who),
    "/api/clean/stop": lambda page, body, who: page.stop_clean_check(who),
    "/api/clean/put-back": lambda page, body, who: page.put_back_clean(body["song_id"], who),
    "/api/update": lambda page, body, who: page.start_update(who),
    "/api/run": lambda page, body, who: page.run(
        body["id"], who, body.get("satellite"), body.get("confirmed", False)),
    "/api/routines": lambda page, body, who: page.save_routine(body["routine"], who),
    "/api/routines/remove": lambda page, body, who: page.remove_routine(body["id"], who),
    "/api/routines/run": lambda page, body, who: page.start_routine(body["id"], who),
    "/api/satellites/add": lambda page, body, who: page.add_satellite(body["name"], who),
    "/api/satellites/password": lambda page, body, who: page.new_password(body["name"], who),
    "/api/satellites/remove": lambda page, body, who: page.remove_satellite(body["name"], who),
    "/api/satellites/default": lambda page, body, who: page.make_default(body["name"], who),
    "/api/satellites/travels": lambda page, body, who: page.set_travels(body["name"], body["on"], who),
    "/api/satellites/called": lambda page, body, who: page.set_called(body["name"], body["called"], who),
    "/api/satellites/opens": lambda page, body, who: page.set_opens(body["name"], body["on"], who),
    "/api/satellites/ready-sound": lambda page, body, who: page.set_ready_sound(body["name"], body["on"], who),
    "/api/satellites/music-in": lambda page, body, who: page.set_music_in(body["name"], body["value"], who),
    "/api/satellites/car": lambda page, body, who: page.set_car(body["name"], body["device"], who),
    "/api/satellites/forget-fingerprint": lambda page, body, who: page.forget_fingerprint(body["name"], who),
    "/api/satellites/shortcut": lambda page, body, who: page.set_shortcut(body["name"], body["text"], who),
    "/api/satellites/app-names": lambda page, body, who: page.set_app_names(body["name"], body["text"], who),
    "/api/satellites/pc": lambda page, body, who: page.set_pc(body["name"], body["device"], who),
    # A new clock's fields are sent as one, as the page adds the satellite it's looking
    # after to every change it sends, which would otherwise be taken for the clock's.
    # Its satellite is always sent - null for the default's.
    "/api/displays/add": lambda page, body, who: page.add_display(
        body["display"]["name"], body["display"]["satellite"], who),
    "/api/displays/change": lambda page, body, who: page.change_display(body["id"], body["changes"], who),
    "/api/displays/key": lambda page, body, who: page.new_display_key(body["id"], who),
    "/api/displays/remove": lambda page, body, who: page.remove_display(body["id"], who),
    "/api/logout-everywhere": lambda page, body, who: page.log_out_everywhere(who),
    # Approvals - a missing part is left to be refused as one which doesn't check out.
    "/api/approvals/answer": lambda page, body, who: page.answer_approval(
        body["id"], body.get("credential_id"), body.get("client_data"), body.get("authenticator_data"),
        body.get("signature"), who),
    "/api/approvals/refuse": lambda page, body, who: page.refuse_approval(body["id"], who),
    "/api/approvals/can-approve": lambda page, body, who: page.set_can_approve(body["name"], body["on"], who),
    "/api/passkeys/remove": lambda page, body, who: page.remove_passkey(body["id"], who),
}


class _Handler(BaseHTTPRequestHandler):
    """One request to the page."""

    server_version = "Nova"
    sys_version = ""
    timeout = REQUEST_TIMEOUT

    def log_message(self, format, *args):
        # Every request would otherwise go to the journal; the changes are logged anyway.
        pass

    def handle(self):
        # Through NPM, the connection's own address comes first, before any of the
        # request is read, so even nonsense gets nothing but a 403 - X-Real-IP, which
        # says which device NPM is passing on, is only to be believed from NPM itself.
        address = self.client_address[0]
        if self.server.route == "npm" and address not in self.server.page.proxy_from:
            held = self.server.page.turn_aways.note(address)
            if held is not None:
                logger.warning(f"Settings page: turned away {address}, which isn't NPM's{_held_back(held)}")
            self._turn_away()
            return
        super().handle()

    def _turn_away(self):
        """Answers a bare 403 without reading the request, and closes the connection."""
        headers = {"Server": self.server_version, "Content-Type": "text/plain; charset=utf-8",
                   "Content-Length": "0", "Connection": "close", **SAFETY_HEADERS}
        answer = "HTTP/1.1 403 Forbidden\r\n" + "".join(f"{name}: {value}\r\n" for name, value in headers.items())
        # Taken before the 403 is written, so a device that has it knows its slot is held.
        draining = self.server.turning_away.acquire(blocking=False)
        try:
            self.wfile.write((answer + "\r\n").encode())
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            # What was sent is thrown away unread, for a moment at most - closing with
            # it unread would reset the connection, which can lose the 403 before it's
            # read. With every slot taken, that's risked rather than wait.
            deadline = time.monotonic() + TURN_AWAY_WAIT
            while draining and (left := deadline - time.monotonic()) > 0:
                self.connection.settimeout(left)
                if not self.connection.recv(65536):
                    break
        except OSError:
            pass
        finally:
            if draining:
                self.server.turning_away.release()

    def do_GET(self):
        self._answering(self._get)

    def do_POST(self):
        self._answering(self._post)

    def _answering(self, handle: Callable[[], None]):
        """
        Handles a request so anything that goes wrong is logged, with its traceback, and
        answered - rather than printed to the journal alone by the standard library, with
        no answer at all.
        """
        self.answered = False
        try:
            handle()
        except Exception:
            logger.exception(f"Settings page: {self.command} {self.path.split('?')[0]} failed")
            if self.answered:
                # Part of an answer may be out already, so another can't follow it.
                self.close_connection = True
            else:
                self._send_json({"success": False, "message": WENT_WRONG}, 500)

    def _get(self):
        page = self.server.page
        try:
            url = urlsplit(self.path)
        except ValueError:
            # E.g. "http://[x", which can't be split - nothing anyone is let in to.
            url = None
        path = url.path if url else None
        if self._approvals_through_npm(path) or not self._let_in(page, path):
            return
        if url is None:
            self._send_json({"success": False, "message": "That didn't make sense."}, 400)
            return
        # Which satellite the page is looking at, if it has a choice of them.
        satellite = (parse_qs(url.query).get("satellite") or [None])[0]
        if path in FILES:
            if path == "/" and self.server.route != "npm":
                # The page itself, by a login let in at the Tailscale address: where it is, for the
                # computers' menus. Never through NPM, where anyone can send any Host.
                page.opened_at(self.headers.get("Host"), self.headers.get("X-Forwarded-Proto"))
            self._send_file(*FILES[path])
        elif path == "/api/login-state":
            self._send_json({"route": self.server.route, "password_set": page.password.is_set(),
                             "logged_in": self.logged_in, "everything": not self._limited(),
                             "page": page.page_version})
        elif path == "/api/state":
            limited = self._limited()
            # What the request says of where it came in is read only at the Tailscale address.
            host, proto = (page.seen_at() if self.server.route == "npm"
                           else (self.headers.get("Host"), self.headers.get("X-Forwarded-Proto")))
            state = page.state(satellite, everything=not limited, host=host, proto=proto)
            if limited:
                state["settings"] = [each for each in state["settings"] if not _guarded_setting(each["key"])]
            self._send_json(state)
        elif path == "/api/live":
            self._send_json(page.live(satellite))
        elif path == "/api/music":
            self._send_json(page.music_state(satellite))
        elif path == "/api/home":
            self._send_json(page.home_state(satellite))
        elif path == "/api/batteries":
            self._send_json(page.batteries_state())
        elif path == "/api/football":
            self._send_json(page.football_state())
        elif path == "/api/clean":
            self._send_json(page.clean_state())
        elif path == "/api/calendars":
            self._send_json(page.calendars_state())
        elif path == "/api/home-choices":
            self._send_json(page.home_choices_state())
        elif path.startswith(APPROVE_PAGE):
            self._send_file("approve.html", "text/html; charset=utf-8")
        elif path == "/api/approvals":
            self._send_json(page.approvals_state())
        elif path == "/api/approvals/request":
            self._send_json(page.approval_request((parse_qs(url.query).get("id") or [None])[0]))
        elif path == "/api/music/search":
            self._send_json(page.search_music((parse_qs(url.query).get("q") or [""])[0]))
        elif path == "/api/music/search/state":
            ids = [each for each in (parse_qs(url.query).get("ids") or [""])[0].split(",") if each]
            self._send_json(page.music_search_states(ids))
        elif path == "/api/music/search/cover":
            cover = page.music_cover((parse_qs(url.query).get("id") or [None])[0])
            if cover is None:
                self._send_json({"success": False, "message": "There's no such cover."}, 404)
            else:
                self._send(200, *cover)
        elif path == "/api/wrapped":
            found = page.wrapped_state((parse_qs(url.query).get("key") or [None])[0])
            if found is None:
                self._send_json({"success": False, "message": "There's no Wrapped by that name."}, 404)
            else:
                self._send_json(found)
        elif path == "/api/plans":
            self._send_json(page.plans_list())
        elif path == "/api/plans/note":
            name = (parse_qs(url.query).get("name") or [None])[0]
            text = page.plan_text(name)
            if text is None:
                self._send_json({"success": False, "message": "There's no plan by that name."}, 404)
            else:
                self._send_json({"name": name, "text": text})
        elif path == "/api/article":
            self._send_json(page.article_list())
        elif path == "/api/jobs":
            self._send_json(page.jobs_list(parse_qs(url.query).get("spent") == ["1"]))
        elif path == "/api/jobs/job":
            status, found = page.job_detail((parse_qs(url.query).get("id") or [None])[0],
                                            everything=not self._limited())
            self._send_json(found, status)
        elif asked := JOB_PICTURE.fullmatch(path):
            picture = page.job_picture(*asked.groups())
            if picture is None:
                self._send_json({"success": False, "message": "There's no such picture."}, 404)
            else:
                self._send(200, picture, "image/png", headers=PICTURE_HEADERS)
        elif path == "/api/wrapped/picture":
            asked = parse_qs(url.query)
            picture = page.wrapped_picture((asked.get("key") or [None])[0], (asked.get("n") or [None])[0])
            if picture is None:
                self._send_json({"success": False, "message": "There's no such picture."}, 404)
            else:
                self._send(200, *picture)
        elif path == "/api/wrapped/clip":
            # The clip passes through here, so Navidrome's password never reaches the page.
            asked = parse_qs(url.query)
            status, clip = page.wrapped_clip((asked.get("key") or [None])[0], (asked.get("n") or [None])[0])
            if status == 200:
                self._send_clip(clip)
            elif status == 502:
                self._send_json({"success": False, "message": "Navidrome couldn't play it."}, 502)
            else:
                self._send_json({"success": False, "message": "There's no such song."}, 404)
        elif path == "/api/cover":
            # Whatever's playing now - the page adds its id only so a new one is fetched.
            cover = page.cover(satellite)
            if cover is None:
                self._send_json({"success": False, "message": "Nothing's playing with a cover."}, 404)
            else:
                self._send(200, *cover)
        else:
            self._send_json({"success": False, "message": "There's nothing here."}, 404)

    def _post(self):
        page = self.server.page
        if (self._approvals_through_npm(self.path) or not self._let_in(page, self.path)
                or not self._from_the_page()):
            return
        # The cookie a change sets, if it logs in or out.
        self.cookie: Optional[str] = None
        action = ACTIONS.get(self.path) or self._OWN_ACTIONS.get(self.path)
        if action is None:
            self._send_json({"success": False, "message": "That isn't something the page does."}, 400)
            return
        # A negative length would be read to the end of the connection, which never comes.
        # isdecimal(), not isdigit(): "²" is a digit to isdigit(), but int() raises on it.
        # Nor is one of over nine digits read, as int() raises on over 4300 and no body is
        # near a billion bytes anyway.
        length = self.headers.get("Content-Length") or "0"
        if not length.isdecimal() or len(length) > 9 or int(length) > MOST_BODY:
            self._send_json({"success": False, "message": "That didn't make sense."}, 400)
            return
        try:
            body = json.loads(self.rfile.read(int(length)) or b"{}")
            refused = self._needs_more_than_a_password(body) if self._limited() else None
            if refused:
                self._send_json({"success": False, "message": refused}, 403)
                return
            if self.path in self._OWN_ACTIONS:
                result = action(self, page, body)
            else:
                result = action(page, body, self.login)
        # OverflowError is int() of JSON's Infinity.
        except (KeyError, TypeError, ValueError, OverflowError):
            result = {"success": False, "message": "That didn't make sense."}
        except OSError as e:
            logger.error(f"Settings page: couldn't save a change: {e}")
            result = {"success": False, "message": COULDNT_SAVE}
            self.cookie = None
        self._send_json(result, cookie=self.cookie)

    def _limited(self) -> bool:
        """
        Whether this request came through NPM to an install which keeps what needs more proof than a
        password to the Tailscale address, as it does unless it's told otherwise - see PROXY_EVERYTHING.
        """
        return self.server.route == "npm" and not self.server.page.proxy_everything()

    def _needs_more_than_a_password(self, body: Any) -> Optional[str]:
        """
        Why a change is refused where the page is limited, if it saves what needs more proof than a
        password: what the body names decides, before any of it is saved.

        Returns:
            What to say, or None for a change which may be made there.
        """
        if self.path == "/api/keys":
            return SERVER_ADDRESSES_ONLY_TAILNET if _names_address_key(body) else None
        if self.path == "/api/jobs/stop":
            return self.server.page.why_not_stopped_there(body["id"])
        if self.path != "/api/settings":
            return None
        if _names_approvals(body):
            return ONLY_TAILNET
        if _names_server_address(body):
            return SERVER_ADDRESSES_ONLY_TAILNET
        if _names_setting(body, UPDATES_FOLLOW):
            return UPDATES_FOLLOW_ONLY_TAILNET
        return PROXY_EVERYTHING_ONLY_TAILNET if _names_setting(body, ".".join(PROXY_EVERYTHING)) else None

    def _approvals_through_npm(self, path: Optional[str]) -> bool:
        """
        Refuses anything to do with approvals where the page is limited, or with a satellite's
        password, or said of a change the helper makes, before anything is read or changed, whatever
        its login: they're at the page's Tailscale address only.

        Returns:
            Whether it was refused.
        """
        if path is None or not self._limited():
            return False
        bare = path.split("?")[0]
        if bare in SATELLITE_KEYS:
            said = SATELLITES_ONLY_TAILNET
        elif bare in CHANGE_PATHS:
            said = CHANGES_ONLY_TAILNET
        elif bare.startswith(APPROVAL_PATHS) or bare == APPROVE_SCRIPT:
            said = ONLY_TAILNET
        else:
            return False
        if self._wants_a_page():
            self._send_sentence(said)
        else:
            self._send_json({"success": False, "message": said}, 403)
        return True

    def _wants_a_page(self) -> bool:
        """Whether this is a browser opening a page, rather than the page's script asking for something."""
        return self.command == "GET" and "text/html" in (self.headers.get("Accept") or "")

    def _send_sentence(self, said: str):
        """
        Refuses a browser opening a page with one sentence, on a small page of its own in Nova's
        colours. It loads nothing - no script, stylesheet, font or picture - so whoever is refused is
        sent nothing more than the sentence, and its policy lets in its own style and nothing else.
        """
        body = SENTENCE_PAGE.replace("{said}", html.escape(said)).encode()
        self.answered = True
        self.send_response(403)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for name, value in {**SAFETY_HEADERS, "Content-Security-Policy": SENTENCE_POLICY}.items():
            self.send_header(name, value)
        try:
            self.end_headers()
            self.wfile.write(body)
        except HUNG_UP as e:
            self.close_connection = True
            logger.debug(f"Settings page: the browser left before its refusal ({type(e).__name__})")

    def _let_in(self, page: SettingsPage, path: Optional[str]) -> bool:
        """
        Whether this is someone allowed in - on the tailnet as Tailscale says, having
        passed the request on, and through NPM with a login, or for what's open
        before one.

        Args:
            page: The page.
            path: What's asked for, without its query - None if it can't be told.
        """
        if self.server.route == "npm":
            return self._let_in_through_npm(page, path)
        self.logged_in = True
        self.login = self.headers.get("Tailscale-User-Login", "").strip().lower()
        if self.login and self.login in page.allow:
            return True
        logger.warning(f"Settings page: turned away {self.login or 'someone not on the tailnet'}")
        # What to do next, as this is the first thing a new install's user meets. Their own
        # login gives nothing away: Tailscale has already told them it's theirs.
        if self.login:
            said = (f"Tailscale says you are {self.login}, and that login isn't let in. Add it to "
                    f"settings_page.allow in ~/.config/nova/config.yaml on the brain, then restart Nova.")
        else:
            said = ("This request didn't come through Tailscale. Open the page at the brain's https address "
                    "on your tailnet (tailscale status shows its name).")
        if self._wants_a_page():
            self._send_sentence(said)
        else:
            self._send(403, said.encode(), "text/plain; charset=utf-8")
        return False

    def _let_in_through_npm(self, page: SettingsPage, path: Optional[str]) -> bool:
        """
        Whether this is someone allowed in through NPM. Tailscale's header is never
        read here: anyone on the network could send it straight to this port.

        Args:
            page: The page.
            path: What's asked for, without its query.
        """
        # Only believed as every request here is from NPM itself - see handle.
        # Cut short as it's kept in the wrong-tries count and written to the log, where
        # a 10,000-character header would otherwise be 10,000 characters of both.
        self.device = (self.headers.get("X-Real-IP") or "").strip()[:MOST_DEVICE_KEY] or self.client_address[0]
        self.token = self._login_token()
        self.logged_in = page.logins.check(self.token)
        self.login = "password" if self.logged_in else f"someone at {self.device} not logged in"
        if self.logged_in or path in OPEN_THROUGH_NPM.get(self.command, ()):
            return True
        # The phone's approval page is one of the page's own files too, and says to log in: a limited
        # address has refused it already.
        if self.command == "GET" and path is not None and path.startswith(APPROVE_PAGE):
            return True
        self._send_json({"success": False, "message": "Log in first."}, 401)
        return False

    def _login_token(self) -> Optional[str]:
        """
        Returns:
            The login's token from the request's cookie, or None if it has none, or
            one too long to be one.
        """
        # Split by hand rather than with http.cookies, which gives up on the whole
        # header at the first cookie it can't read - one another service behind NPM
        # set on the whole domain, say, which would log the user out every time.
        for cookie in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = cookie.partition("=")
            if name.strip() == LOGIN_COOKIE:
                value = value.strip()
                return value if 0 < len(value) <= LONGEST_COOKIE else None
        return None

    @staticmethod
    def _login_cookie(token: str) -> str:
        """The cookie for a login - or, for "", the one which ends it in the browser."""
        age = LOGIN_DAYS * 86400 if token else 0
        return f"{LOGIN_COOKIE}={token}; HttpOnly; Secure; SameSite=Strict; Path=/; Max-Age={age}"

    # The changes which need more of the request than ACTIONS are given: logging in or out,
    # and adding a passkey.

    def _log_in(self, page: SettingsPage, body: Dict) -> Dict:
        if self.server.route != "npm":
            return {"success": False, "message": "There's no logging in here - Tailscale says who you are."}
        result, token = page.log_in(body["password"], self.device)
        if token:
            self.cookie = self._login_cookie(token)
        return result

    def _log_out(self, page: SettingsPage, body: Dict) -> Dict:
        if self.server.route != "npm":
            return {"success": True, "message": "There's nothing to log out of here - Tailscale lets you in."}
        if self.logged_in:
            page.logins.end(self.token)
        self.cookie = self._login_cookie("")
        return {"success": True, "message": "Logged out."}

    def _set_page_password(self, page: SettingsPage, body: Dict) -> Dict:
        through_npm = self.server.route == "npm"
        result, token = page.set_page_password(body["password"], self.login, body.get("current"),
                                               self.device if through_npm else None)
        if token:
            self.cookie = self._login_cookie(token)
        return result

    # Adding a passkey, which needs the page's origin, as the browser says it in its Origin header.

    def _begin_passkey(self, page: SettingsPage, body: Dict) -> Dict:
        return page.begin_passkey(self.headers.get("Origin"), self.login)

    def _finish_passkey(self, page: SettingsPage, body: Dict) -> Dict:
        return page.finish_passkey(body["name"], body.get("credential_id"), body.get("client_data"),
                                   body.get("authenticator_data"), body.get("public_key"), body.get("algorithm"),
                                   self.headers.get("Origin"), self.login)

    _OWN_ACTIONS = {"/api/login": _log_in, "/api/logout": _log_out, "/api/page-password": _set_page_password,
                    "/api/passkeys/begin": _begin_passkey, "/api/passkeys/finish": _finish_passkey}

    def _from_the_page(self) -> bool:
        """
        Whether a change comes from the page itself: only it sends X-Nova, which no
        other site can without the page agreeing to it, and a browser says when a
        request comes from another site.
        """
        if self.headers.get("X-Nova") == "page" and self.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin":
            return True
        # Through NPM, any device can cause this without the password, so each is held to
        # a line a minute; on the tailnet only the user can, so every one is logged, as before.
        held = self.server.page.refusals.note(self.login) if self.server.route == "npm" else 0
        if held is not None:
            logger.warning(f"Settings page: refused a change for {self.login} which didn't come from the page"
                           f"{_held_back(held)}")
        self._send(403, b"Changes can only be made from the page itself.", "text/plain; charset=utf-8")
        return False

    def _send_file(self, name: str, content_type: str):
        # A file gone - an update's new files are served against the old brain until it
        # restarts - is answered as the clock's server answers it.
        try:
            with open(os.path.join(WEB_FOLDER, name), "rb") as file:
                self._send(200, file.read(), content_type)
        except FileNotFoundError:
            self._send_json({"success": False, "message": "There's nothing here."}, 404)

    def _send_json(self, data: Dict, status: int = 200, cookie: Optional[str] = None,
                   headers: Optional[Dict[str, str]] = None):
        self._send(status, json.dumps(data).encode(), "application/json", cookie, headers)

    def _send(self, status: int, body: bytes, content_type: str, cookie: Optional[str] = None,
              headers: Optional[Dict[str, str]] = None):
        self.answered = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        # The safety headers go with every answer, and any which belong to this one alone, such as a clip's
        # Content-Range, beside them or in place of the one of that name.
        for name, value in {**SAFETY_HEADERS, **(headers or {})}.items():
            self.send_header(name, value)
        # Only the writing is caught, so a change whose own work breaks a pipe - a satellite
        # gone as it's told - is still answered and logged as a failure.
        try:
            self.end_headers()
            self.wfile.write(body)
        except HUNG_UP as e:
            self.close_connection = True
            logger.debug(f"Settings page: the browser left before the answer to {self.command} "
                         f"{self.path.split('?')[0]} ({type(e).__name__})")

    def _send_clip(self, clip: bytes):
        """Sends a Wrapped's clip - all of it, or the one range of it asked for, as Safari needs - or a 416."""
        total = len(clip)
        try:
            wanted = _clip_range(self.headers.get("Range"), total)
        except ValueError:
            self._send_json({"success": False, "message": "That part of the clip isn't there."}, 416,
                            headers={"Content-Range": f"bytes */{total}"})
            return
        if wanted is None:
            self._send(200, clip, "audio/mpeg", headers={"Accept-Ranges": "bytes"})
        else:
            first, last = wanted
            self._send(206, clip[first:last + 1], "audio/mpeg",
                       headers={"Accept-Ranges": "bytes", "Content-Range": f"bytes {first}-{last}/{total}"})
