"""
Setup Script Test
Checks setup.sh --new-password gives a set-up satellite the password the settings page
made for it - replacing only that line of its .env, keeping the file private, and
never showing the password - that setup sends the user to the page for one, and that
the brain's second speech model, Parakeet, is downloaded and checked as Nemotron is,
that a satellite's shared audio is written for what its sound cards take and then tried -
and that uninstall.sh takes a satellite or a brain off, asking first and taking only what is
Nova's, and takes raspotify's settings away with it.
"""

import os
import pwd
import stat
import subprocess
import sys
from pathlib import Path

import pytest

SETUP = Path(__file__).parent.parent / "setup.sh"
# Long enough, and only token_urlsafe's letters - as the page makes them.
PASSWORD = "Abc_def-0123456789xyz"


# Programs which would change the machine the tests run on, or ask it what it is. run_setup
# shadows each, so a step which reaches one - as main would, if --new-password stopped being
# caught - runs a stand-in which notes the call and fails, rather than a real install.
INSTALLERS = ["sudo", "apt-get", "pip", "pip3", "curl", "wget", "tailscale", "timedatectl"]
# Programs which would open a sound card - so play or record in the room the tests run in - or
# change what the machine's sound or lingering is. Shadowed the same way, unless a test has put
# a stand-in of its own there first.
SOUND = ["aplay", "arecord", "speaker-test", "amixer", "alsactl", "loginctl"]


def run_setup(tmp_path, command, stdin="", role="satellite", restart_fails=False, as_root=False,
              script=SETUP, path=None):
    """
    Runs one of setup.sh's steps, sourced so its main flow doesn't run, against a
    scratch config folder and home, with a systemctl which only notes what it was
    asked - so neither the real ~/.config/nova nor the real service is touched. Each
    of INSTALLERS is shadowed by a stand-in which notes its call in installers.log and
    fails, so a step which reaches one never installs anything for real.

    Args:
        tmp_path: The test's own folder.
        command: The step to run, e.g. "new_password".
        stdin: What's typed in.
        role: NOVA_SETUP_ROLE, "satellite" or "brain".
        restart_fails: Whether the stand-in systemctl fails, as a restart can.
        as_root: Whether a stand-in id says the user is root.
        script: The setup.sh to source, which a test may swap for a broken copy.
        path: Where the machine's own programs are, after the stand-ins - see without.

    Returns:
        The finished process, with its output as text.
    """
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir(exist_ok=True)
    systemctl = bin_directory / "systemctl"
    # Each call is noted again in units.log with what the satellite's old unit name is at that
    # moment: a file, a link, or none.
    old = tmp_path / ".config" / "systemd" / "user" / "voice-assistant.service"
    systemctl.write_text(f'#!/bin/bash\necho "$*" >> "{tmp_path / "systemctl.log"}"\n'
                         f'if [ -L "{old}" ]; then old=link; elif [ -f "{old}" ]; then old=file; else old=none; fi\n'
                         f'echo "$* (old name: $old)" >> "{tmp_path / "units.log"}"\n'
                         + ("exit 1\n" if restart_fails else ""))
    systemctl.chmod(0o755)
    for name in INSTALLERS:
        stand_in = bin_directory / name
        stand_in.write_text(f'#!/bin/bash\necho "{name} $*" >> "{tmp_path / "installers.log"}"\nexit 1\n')
        stand_in.chmod(0o755)
    for name in SOUND:
        stand_in = bin_directory / name
        if not stand_in.exists():
            stand_in.write_text(f'#!/bin/bash\necho "{name} $*" >> "{tmp_path / "sound.log"}"\nexit 1\n')
            stand_in.chmod(0o755)
    if as_root:
        # id is a program rather than a builtin, so one earlier on PATH is the one used.
        stand_in = bin_directory / "id"
        stand_in.write_text('#!/bin/bash\n[ "$1" = -u ] && echo 0 || exec /usr/bin/id "$@"\n')
        stand_in.chmod(0o755)
    env = dict(os.environ, PATH=f"{bin_directory}:{path or os.environ['PATH']}", HOME=str(tmp_path),
               NOVA_CONFIG=str(tmp_path / "config"), NOVA_SETUP_ROLE=role)
    return subprocess.run(["bash", "-c", f'source "{script}"; {command}'], input=stdin, env=env,
                          capture_output=True, text=True)


def write_env(tmp_path, text):
    """Makes the scratch config folder with a .env holding the text, and returns its path."""
    config = tmp_path / "config"
    config.mkdir(mode=0o700, exist_ok=True)
    env = config / ".env"
    env.write_text(text)
    env.chmod(0o600)
    return env


def restarts(tmp_path):
    """What the stand-in systemctl was asked, one call a line."""
    log = tmp_path / "systemctl.log"
    return log.read_text().splitlines() if log.exists() else []


def test_new_password_replaces_only_the_token(tmp_path):
    env = write_env(tmp_path, "# Its password, from the brain\nNOVA_BACKEND_TOKEN=old\nOTHER=kept as it is \n")

    result = run_setup(tmp_path, "new_password", PASSWORD + "\n")

    assert result.returncode == 0, result.stderr
    assert env.read_text() == f"# Its password, from the brain\nNOVA_BACKEND_TOKEN={PASSWORD}\nOTHER=kept as it is \n"
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    assert restarts(tmp_path) == ["--user restart nova-satellite"]
    assert "Saved, and the satellite restarted" in result.stdout
    # Nothing left beside it.
    assert sorted(path.name for path in env.parent.iterdir()) == [".env"]


def test_new_password_adds_a_token_line_if_there_isnt_one(tmp_path):
    env = write_env(tmp_path, "OTHER=1\n")

    result = run_setup(tmp_path, "new_password", PASSWORD + "\n")

    assert result.returncode == 0, result.stderr
    assert env.read_text() == f"OTHER=1\nNOVA_BACKEND_TOKEN={PASSWORD}\n"
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    assert restarts(tmp_path) == ["--user restart nova-satellite"]


def test_new_password_refuses_a_short_one(tmp_path):
    original = "NOVA_BACKEND_TOKEN=old\nOTHER=1\n"
    env = write_env(tmp_path, original)

    # Too short, empty, with a quote inside, and with a space inside.
    for typed in ["Abc_def-0123456", "", "Abc_def'0123456789xyz", "Abc_def 0123456789xyz"]:
        result = run_setup(tmp_path, "new_password", typed + "\n")

        assert result.returncode == 1, typed
        assert env.read_text() == original
        assert restarts(tmp_path) == []
        assert sorted(path.name for path in env.parent.iterdir()) == [".env"]


def test_new_password_takes_one_of_exactly_16_characters(tmp_path):
    env = write_env(tmp_path, "NOVA_BACKEND_TOKEN=old\n")

    result = run_setup(tmp_path, "new_password", "Abc_def-01234567\n")

    assert result.returncode == 0, result.stderr
    assert env.read_text() == "NOVA_BACKEND_TOKEN=Abc_def-01234567\n"


def test_new_password_says_so_if_the_restart_fails(tmp_path):
    env = write_env(tmp_path, "NOVA_BACKEND_TOKEN=old\n")

    result = run_setup(tmp_path, "new_password", PASSWORD + "\n", restart_fails=True)

    assert result.returncode == 1
    assert "Saved, but the satellite didn't restart" in result.stderr
    # Still saved, so only the restart is left to do.
    assert env.read_text() == f"NOVA_BACKEND_TOKEN={PASSWORD}\n"
    assert restarts(tmp_path) == ["--user restart nova-satellite"]


def test_new_password_is_used_on_its_own(tmp_path):
    env = write_env(tmp_path, "NOVA_BACKEND_TOKEN=old\n")

    result = run_setup(tmp_path, "main --new-password --yes", PASSWORD + "\n")

    assert result.returncode == 1
    assert "used on its own" in result.stderr
    assert env.read_text() == "NOVA_BACKEND_TOKEN=old\n"
    assert restarts(tmp_path) == []
    # And on its own, it's the same as the step itself.
    alone = run_setup(tmp_path, "main --new-password", PASSWORD + "\n")
    assert alone.returncode == 0, alone.stderr
    assert env.read_text() == f"NOVA_BACKEND_TOKEN={PASSWORD}\n"


def test_a_broken_new_password_never_reaches_the_install(tmp_path):
    write_env(tmp_path, "NOVA_BACKEND_TOKEN=old\n")
    # A copy in which main no longer catches --new-password, so it falls through to the
    # install steps as an option nobody handled would.
    source = SETUP.read_text()
    broken = source.replace("--new-password) renewing=true ;;", "--new-password) renewing=false ;;")
    assert broken != source
    script = tmp_path / "broken-setup.sh"
    script.write_text(broken)

    result = run_setup(tmp_path, "main --new-password", PASSWORD + "\n", script=script)

    # It did fall through, and only the stand-ins answered: with none on PATH this would
    # be a real sudo or apt-get on the machine running the tests.
    log = tmp_path / "installers.log"
    assert log.exists(), result.stdout + result.stderr
    # Only the install's first call: its stand-in fails, and the install stops there.
    assert log.read_text().splitlines() == ["sudo apt-get update -qq"]
    assert result.returncode != 0
    assert restarts(tmp_path) == []


def test_new_password_isnt_run_as_root(tmp_path):
    env = write_env(tmp_path, "NOVA_BACKEND_TOKEN=old\n")

    result = run_setup(tmp_path, "new_password", PASSWORD + "\n", as_root=True)

    assert result.returncode == 1
    assert "without sudo" in result.stderr
    assert env.read_text() == "NOVA_BACKEND_TOKEN=old\n"
    assert restarts(tmp_path) == []


def test_new_password_trims_a_pasted_carriage_return(tmp_path):
    env = write_env(tmp_path, "NOVA_BACKEND_TOKEN=old\n")

    # As a phone's copy can bring them.
    result = run_setup(tmp_path, "new_password", f"  {PASSWORD} \r\n")

    assert result.returncode == 0, result.stderr
    assert env.read_text() == f"NOVA_BACKEND_TOKEN={PASSWORD}\n"


def test_setup_sends_the_user_to_the_page_to_add_a_satellite(tmp_path):
    # The satellite's Keys step, left blank.
    keys = run_setup(tmp_path, "write_secrets", "\n")
    # The brain's closing hints, with nothing done.
    closing = run_setup(tmp_path, "say_whats_next", role="brain")

    assert keys.returncode == 0, keys.stderr
    assert "settings page, under Satellites" in keys.stdout
    assert "add-satellite" in keys.stdout
    assert "settings page, under Satellites" in closing.stdout
    assert "add-satellite" in closing.stdout


@pytest.mark.parametrize("flags, role, player", [
    ("WITH_SPOTIFY=false", "brain", "navidrome"),
    ("WITH_SPOTIFY=true", "brain", None),
    # A satellite's music is the brain's to choose.
    ("WITH_SPOTIFY=false", "satellite", None),
])
def test_no_spotify_chooses_navidrome_as_the_brains_music_player(tmp_path, flags, role, player):
    import yaml

    done = run_setup(tmp_path, WITH_PYTHON + f"ASSUME_YES=true; {flags}; write_settings", role=role)

    assert done.returncode == 0, done.stderr
    settings = yaml.safe_load((tmp_path / "config" / "config.yaml").read_text()) or {}
    assert (settings.get("music") or {}).get("player") == player


# The Python which runs these tests, for a step which asks Nova's own code something: the
# clone under test has no venv of its own.
WITH_PYTHON = f'PYTHON="{sys.executable}"; '
STOCK = ["Hey Jarvis", "Alexa", "Hey Mycroft", "Hey Rhasspy"]


def saved_settings(tmp_path):
    import yaml

    return yaml.safe_load((tmp_path / "config" / "config.yaml").read_text()) or {}


def test_a_satellites_setup_offers_each_stock_wake_word_by_name(tmp_path):
    # It asked "Wake word [Hey Nova]" as free text, having said the answer only changes what
    # Nova says. The second stock word, then the speaker and the brain's address.
    done = run_setup(tmp_path, WITH_PYTHON + "write_settings", "2\n\n\n")
    assert done.returncode == 0, done.stderr
    # Shown where the questions are, so only the answer is what the step takes.
    for number, phrase in enumerate(STOCK, 1):
        assert f"{number}) {phrase}" in done.stderr
    assert "5) A model of your own (see the wake-word guide)" in done.stderr
    assert saved_settings(tmp_path)["assistant"]["wake_word"] == "Alexa"


def test_a_model_of_your_own_is_asked_its_wake_word(tmp_path):
    done = run_setup(tmp_path, WITH_PYTHON + "write_settings", "5\nHey Zebra\n\n\n")
    assert done.returncode == 0, done.stderr
    assert saved_settings(tmp_path)["assistant"]["wake_word"] == "Hey Zebra"


def test_an_answer_which_is_no_choice_is_asked_again_and_a_stock_word_may_be_typed_out(tmp_path):
    done = run_setup(tmp_path, WITH_PYTHON + "write_settings", "9\nhey mycroft\n\n\n")
    assert done.returncode == 0, done.stderr
    assert "isn't one of the choices" in done.stderr
    assert saved_settings(tmp_path)["assistant"]["wake_word"] == "Hey Mycroft"


def test_under_yes_a_new_satellite_listens_for_the_first_stock_wake_word(tmp_path):
    # Nothing is asked, and no model comes with Nova: the default "Hey Nova" would only stand in.
    done = run_setup(tmp_path, WITH_PYTHON + "ASSUME_YES=true; write_settings")
    assert done.returncode == 0, done.stderr
    assert saved_settings(tmp_path)["assistant"]["wake_word"] == "Hey Jarvis"


@pytest.mark.parametrize("role", ["brain", "satellite"])
def test_setup_doesnt_ask_what_nova_is_called(tmp_path, role):
    # Nova is Nova everywhere it's written, so the question offered a name nothing else used.
    done = run_setup(tmp_path, WITH_PYTHON + "write_settings", "\n\n\n\n", role=role)
    assert done.returncode == 0, done.stderr
    assert "Assistant name" not in done.stdout + done.stderr
    assert "name" not in saved_settings(tmp_path).get("assistant", {})


def test_the_brains_setup_asks_no_wake_word(tmp_path):
    # The wake word is each satellite's own, which says what it listens for. So the first
    # answer is the speaker's name, here the one it has anyway, and nothing is left to save.
    done = run_setup(tmp_path, WITH_PYTHON + "write_settings", "Voice-Assistant\n", role="brain")
    assert done.returncode == 0, done.stderr
    assert "1) Hey Jarvis" not in done.stdout + done.stderr
    assert "assistant" not in saved_settings(tmp_path) and "spotify" not in saved_settings(tmp_path)


def wake_word_model_step(tmp_path, wake_word, stdin=""):
    """Runs the "Wake word model" step for a satellite set to a wake word, with a models folder of its own."""
    config = tmp_path / "config"
    config.mkdir(mode=0o700, exist_ok=True)
    (config / "config.yaml").write_text(f'assistant:\n  wake_word: "{wake_word}"\n')
    return run_setup(tmp_path, WITH_PYTHON + f'MODELS_DIRECTORY="{tmp_path / "models"}"; find_wake_word_model', stdin)


@pytest.mark.parametrize("phrase", STOCK)
def test_a_stock_wake_word_is_a_tick_at_the_wake_word_model_step(tmp_path, phrase):
    # It was a cross: "No hey_jarvis.onnx found. Copy it to ..." for a choice which needs no file.
    done = wake_word_model_step(tmp_path, phrase)
    assert done.returncode == 0, done.stderr
    assert f"✓ Listening for openWakeWord's own \"{phrase}\"" in done.stdout
    assert "✗" not in done.stderr and ".onnx" not in done.stdout + done.stderr


def test_a_wake_word_of_your_own_with_no_model_found_is_still_a_cross(tmp_path):
    done = wake_word_model_step(tmp_path, "Hey Zebra Kone")
    assert done.returncode == 0, done.stderr
    assert "✗ No hey_zebra_kone.onnx found" in done.stderr and "'Hey Jarvis'" in done.stderr


def test_a_model_of_your_own_found_nearby_is_still_copied_in(tmp_path):
    (tmp_path / "hey_zebra_kone.onnx").write_bytes(b"a model")
    done = wake_word_model_step(tmp_path, "Hey Zebra Kone", "y\n")
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "models" / "hey_zebra_kone.onnx").read_bytes() == b"a model"
    assert "✗" not in done.stderr


def test_a_model_of_your_own_already_in_place_is_left_even_under_a_stock_words_name(tmp_path):
    # As the satellite itself loads it: a file in models/ wins.
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "hey_jarvis.onnx").write_bytes(b"a model")
    done = wake_word_model_step(tmp_path, "Hey Jarvis")
    assert done.returncode == 0, done.stderr
    assert "models/hey_jarvis.onnx is already there" in done.stdout


def test_a_satellite_installs_the_echo_cancellers_library(tmp_path):
    # Named rather than counted on the Pi already having it: without it "Hey Nova" isn't
    # heard over the music or Nova's own replies.
    result = run_setup(tmp_path, 'root_do() { echo "$*"; }; install_system_packages')

    assert result.returncode == 0, result.stderr
    installs = next(line for line in result.stdout.splitlines() if line.startswith("apt-get install"))
    assert "libspeexdsp1" in installs.split()


def ask_about_the_brain(tmp_path, stdin="\n", service_file=True, assume_yes=False, restart_fails=False):
    """
    Runs the step which asks whether to disable the brain's service, with a scratch file
    for the service and a root_do which runs systemctl's stand-in rather than sudo. With
    restart_fails the stand-in fails for every call, as for a service which is neither
    enabled nor running.

    Returns:
        The finished process, and what the stand-in systemctl was asked.
    """
    unit = tmp_path / "nova-backend.service"
    if service_file:
        unit.write_text("")
    result = run_setup(tmp_path, f'BRAIN_SERVICE_FILE="{unit}"; ASSUME_YES={str(assume_yes).lower()}; '
                                 'root_do() { "$@"; }; offer_to_disable_brain', stdin, restart_fails=restart_fails)
    return result, restarts(tmp_path)


def test_a_satellite_which_was_a_brain_is_asked_about_the_brains_service(tmp_path):
    # Enter takes the default, which is to leave it: stopping a brain is not something to
    # do on a bare Enter, and its data is kept either way.
    result, asked = ask_about_the_brain(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "nova-backend" in result.stdout
    assert not any("disable" in line for line in asked)
    # And says how to do it later.
    assert "systemctl disable --now nova-backend" in result.stdout


def test_a_satellite_which_was_a_brain_can_have_the_brains_service_disabled(tmp_path):
    result, asked = ask_about_the_brain(tmp_path, stdin="y\n")

    assert result.returncode == 0, result.stderr
    assert "disable -q --now nova-backend" in asked


def test_the_brains_service_is_left_alone_under_yes(tmp_path):
    result, asked = ask_about_the_brain(tmp_path, stdin="", assume_yes=True)

    assert result.returncode == 0, result.stderr
    assert not any("disable" in line for line in asked)
    assert "systemctl disable --now nova-backend" in result.stdout


def test_a_satellite_which_never_was_a_brain_isnt_asked(tmp_path):
    result, asked = ask_about_the_brain(tmp_path, service_file=False)

    assert result.returncode == 0, result.stderr
    assert result.stdout == "" and asked == []


def test_a_brains_service_which_is_neither_enabled_nor_running_isnt_asked_about(tmp_path):
    # Left behind by an earlier change of role, and already dealt with.
    result, asked = ask_about_the_brain(tmp_path, restart_fails=True)

    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert not any("disable" in line for line in asked)


def test_only_a_satellite_setup_asks_about_the_brains_service():
    main = SETUP.read_text().split("\nmain() {")[1]
    satellite = main[main.index('if [ "$ROLE" = "satellite" ]; then'):main.index('if [ "$WITH_SERVICE" = true ]')]

    assert main.count("offer_to_disable_brain") == 1
    assert "offer_to_disable_brain" in satellite


def test_the_brain_doesnt_install_the_systems_pip_but_keeps_what_its_steps_call(tmp_path):
    # Its venv brings its own pip (python3-venv depends on that wheel), and install_python_packages
    # only ever runs that one - so the system's pip is one nothing uses. Everything the
    # brain's steps do call stays: the venv, wget and tar for the models, git, and the libraries.
    result = run_setup(tmp_path, 'root_do() { echo "$*"; }; install_system_packages', role="brain")

    assert result.returncode == 0, result.stderr
    installs = next(line for line in result.stdout.splitlines() if line.startswith("apt-get install"))
    packages = installs.split()
    assert "python3-pip" not in packages
    for needed in ["python3-venv", "libsndfile1", "ffmpeg", "bzip2", "wget", "tar", "git", "ca-certificates"]:
        assert needed in packages


def test_new_password_isnt_for_the_brain(tmp_path):
    env = write_env(tmp_path, "ANTHROPIC_API_KEY=a-key\n")

    result = run_setup(tmp_path, "new_password", PASSWORD + "\n", role="brain")

    assert result.returncode == 1
    assert "bash setup.sh" in result.stderr
    assert env.read_text() == "ANTHROPIC_API_KEY=a-key\n"
    assert restarts(tmp_path) == []


def test_new_password_needs_a_set_up_satellite(tmp_path):
    result = run_setup(tmp_path, "new_password", PASSWORD + "\n")

    assert result.returncode == 1
    assert "bash setup.sh" in result.stderr
    assert not (tmp_path / "config" / ".env").exists()


def test_the_password_isnt_echoed(tmp_path):
    # This checks only what the script itself prints. Typed with no terminal, as here,
    # read never echoes, so whether -s is still on read can't be told from it.
    write_env(tmp_path, "NOVA_BACKEND_TOKEN=old\n")

    result = run_setup(tmp_path, "new_password", PASSWORD + "\n")

    assert result.returncode == 0, result.stderr
    assert PASSWORD not in result.stdout + result.stderr
    # Nor given to systemctl, where ps would show it.
    assert all(PASSWORD not in line for line in restarts(tmp_path))


# The satellite's unit: nova-satellite, which was voice-assistant before 1.0.0. An install from
# before has a unit of the old name, and code from before - an update taken back, the old
# update_satellite.sh carrying out the update which brings this - restarts it by that name, so
# the old name stays as another for the new unit.

UNITS = ".config/systemd/user"


def old_install(tmp_path):
    """A scratch home with the unit as an install from before has it: a file of the old name, enabled."""
    units = tmp_path / UNITS
    (units / "default.target.wants").mkdir(parents=True)
    (units / "voice-assistant.service").write_text("[Unit]\nDescription=Voice Assistant\n")
    (units / "default.target.wants" / "voice-assistant.service").symlink_to(units / "voice-assistant.service")
    return units


def lingering(tmp_path):
    """A loginctl which says the user already lingers, so install_service asks sudo for nothing."""
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir(exist_ok=True)
    loginctl = bin_directory / "loginctl"
    loginctl.write_text("#!/bin/bash\necho Linger=yes\n")
    loginctl.chmod(0o755)


def unit_calls(tmp_path):
    """What the stand-in systemctl was asked, each with what the old name was at that moment."""
    log = tmp_path / "units.log"
    return log.read_text().splitlines() if log.exists() else []


def test_a_new_satellite_is_installed_as_nova_satellite_with_its_old_name_as_another_for_it(tmp_path):
    lingering(tmp_path)

    done = run_setup(tmp_path, "ROLE=satellite; install_service")

    assert done.returncode == 0, done.stderr
    units = tmp_path / UNITS
    text = (units / "nova-satellite.service").read_text()
    assert "\nDescription=Nova's satellite\n" in text
    assert "\nAlias=voice-assistant.service\n" in text
    assert f"ExecStart={SETUP.parent}/venv/bin/python {SETUP.parent}/satellite.py\n" in text
    assert os.readlink(units / "voice-assistant.service") == str(units / "nova-satellite.service")
    assert unit_calls(tmp_path) == ["--user daemon-reload (old name: link)", "--user enable -q nova-satellite (old name: link)"]
    assert "Installed as the nova-satellite user service" in done.stdout


def test_an_install_from_before_moves_to_the_new_name_and_is_never_without_the_old_one(tmp_path):
    # The old unit is stopped and loses its boot link while it is still a file, then the file
    # becomes the link in one step - so whatever fails after it, the old name still starts Nova.
    units = old_install(tmp_path)
    lingering(tmp_path)

    done = run_setup(tmp_path, "ROLE=satellite; install_service")

    assert done.returncode == 0, done.stderr
    assert unit_calls(tmp_path) == ["--user disable -q --now voice-assistant (old name: file)",
                                    "--user daemon-reload (old name: link)",
                                    "--user enable -q nova-satellite (old name: link)"]
    assert os.readlink(units / "voice-assistant.service") == str(units / "nova-satellite.service")
    assert "Description=Nova's satellite" in (units / "voice-assistant.service").read_text()


def test_an_install_already_moved_is_only_written_again(tmp_path):
    # As the next update finds it, after a take-back to code from before too.
    lingering(tmp_path)
    assert run_setup(tmp_path, "ROLE=satellite; install_service").returncode == 0
    (tmp_path / "units.log").unlink()

    done = run_setup(tmp_path, "ROLE=satellite; install_service")

    assert done.returncode == 0, done.stderr
    assert unit_calls(tmp_path) == ["--user daemon-reload (old name: link)", "--user enable -q nova-satellite (old name: link)"]


@pytest.mark.parametrize("before, stopped", [(True, "voice-assistant"), (False, "nova-satellite")])
def test_update_stops_the_unit_installed_then_moves_it_and_starts_nova_satellite(tmp_path, before, stopped):
    # update.sh's own stop, install and start, run as it runs them on a satellite.
    if before:
        old_install(tmp_path)
    else:
        lingering(tmp_path)
        assert run_setup(tmp_path, "ROLE=satellite; install_service").returncode == 0
        (tmp_path / "units.log").unlink()
    lingering(tmp_path)
    text = (SETUP.parent / "update.sh").read_text()
    chosen = text[text.index('if [ "$ROLE" = "brain" ]; then\n    stop_service()'):
                  text.index("# The new code reads the settings")]
    script = tmp_path / "steps.sh"
    script.write_text(chosen + "stop_service\ninstall_service\nstart_service\n")

    done = run_setup(tmp_path, f'ROLE=satellite; source "{script}"')

    assert done.returncode == 0, done.stderr
    calls = [call.split(" (")[0] for call in unit_calls(tmp_path)]
    assert calls[0] == f"--user stop {stopped}"
    assert calls[-1] == "--user start nova-satellite"
    assert os.path.islink(tmp_path / UNITS / "voice-assistant.service")


@pytest.mark.parametrize("before, restarted", [(True, "voice-assistant"), (False, "nova-satellite")])
def test_new_password_restarts_the_unit_installed(tmp_path, before, restarted):
    if before:
        old_install(tmp_path)
    write_env(tmp_path, "NOVA_BACKEND_TOKEN=old\n")

    result = run_setup(tmp_path, "new_password", PASSWORD + "\n")

    assert result.returncode == 0, result.stderr
    assert restarts(tmp_path) == [f"--user restart {restarted}"]


def test_the_closing_hint_names_the_satellites_unit(tmp_path):
    closing = run_setup(tmp_path, "say_whats_next")
    assert "journalctl --user-unit nova-satellite -f" in closing.stdout


# The brain's second speech model, Parakeet - downloaded, checked, unpacked and the
# archive removed, as Nemotron is.

def make_archive(tmp_path):
    """A stand-in for Parakeet's release archive, with its folder inside, and its SHA-256."""
    import hashlib
    import tarfile

    folder = tmp_path / "made" / "parakeet"
    folder.mkdir(parents=True)
    (folder / "encoder.int8.onnx").write_text("model")
    archive = tmp_path / "parakeet.tar.bz2"
    with tarfile.open(archive, "w:bz2") as tar:
        tar.add(folder, arcname="./parakeet")
    return archive, hashlib.sha256(archive.read_bytes()).hexdigest()


def download(tmp_path, model="parakeet", sha256=None, room=10 ** 9, wget_works=True):
    """
    Runs download_parakeet or download_nemotron into the test's own models folder, with
    a wget which copies in the stand-in archive and a df which says how much room there is.

    Args:
        tmp_path: The test's own folder.
        model: "parakeet" or "nemotron".
        sha256: The SHA-256 setup.sh expects - or None for the stand-in's own.
        room: Kilobytes free, as df says.
        wget_works: False for a wget which fails, as it does without the internet.

    Returns:
        The finished process, and the models folder.
    """
    archive, own = make_archive(tmp_path)
    models = tmp_path / "models"
    models.mkdir(exist_ok=True)
    prefix = model.upper()
    copy = f'cp "{archive}" "$4"; echo "$2" >> "{tmp_path / "wget.log"}"' if wget_works else "return 4"
    return run_setup(tmp_path, f'MODELS_DIRECTORY="{models}"; {prefix}_NAME=parakeet; '
                               f'{prefix}_SHA256={sha256 or own}; '
                               f'wget() {{ {copy}; }}; '
                               f'df() {{ echo "Filesystem 1024-blocks Used Available Capacity Mounted"; '
                               f'echo "disk 0 0 {room} 0% /"; }}; download_{model}', role="brain"), models


def test_parakeet_is_downloaded_checked_and_unpacked(tmp_path):
    result, models = download(tmp_path)

    assert result.returncode == 0, result.stderr
    assert (models / "parakeet" / "encoder.int8.onnx").read_text() == "model"
    assert sorted(path.name for path in models.iterdir()) == ["parakeet"]


@pytest.mark.parametrize("model", ["parakeet", "nemotron"])
def test_a_model_which_isnt_the_one_expected_is_never_unpacked(tmp_path, model):
    result, models = download(tmp_path, model, sha256="0" * 64)

    assert result.returncode != 0
    assert "SHA-256 doesn't match" in result.stderr
    assert list(models.iterdir()) == []


@pytest.mark.parametrize("model, stops", [("nemotron", True), ("parakeet", False)])
def test_without_room_only_nemotron_stops_setup(tmp_path, model, stops):
    # Nova can't hear without Nemotron - but without Parakeet only hears lone words
    # again by itself, so update.sh carries on and restarts it.
    result, models = download(tmp_path, model, room=1000)

    assert (result.returncode != 0) is stops
    assert "free in" in result.stderr
    assert not (tmp_path / "wget.log").exists()
    assert list(models.iterdir()) == []


@pytest.mark.parametrize("model, stops", [("nemotron", True), ("parakeet", False)])
def test_a_failed_download_only_stops_setup_for_nemotron(tmp_path, model, stops):
    result, models = download(tmp_path, model, wget_works=False)

    assert (result.returncode != 0) is stops
    assert "Couldn't download" in result.stderr
    assert list(models.iterdir()) == []


@pytest.mark.parametrize("model, stops", [("nemotron", True), ("parakeet", False)])
def test_a_model_cut_short_unpacking_is_never_taken_for_there(tmp_path, model, stops):
    # Unpacked to one side and moved into place once whole - so a broken archive, or
    # setup stopped part way, leaves no folder which a later run would skip. Only
    # Nemotron's stops setup: Parakeet's would otherwise make update.sh take back the
    # whole update over a model Nova works without.
    import hashlib
    import tarfile

    folder = tmp_path / "made" / "parakeet"
    folder.mkdir(parents=True)
    (folder / "encoder.int8.onnx").write_text("model")
    (folder / "joiner.int8.onnx").write_bytes(os.urandom(3_000_000))
    archive = tmp_path / "parakeet.tar.bz2"
    with tarfile.open(archive, "w:bz2") as tar:
        tar.add(folder / "encoder.int8.onnx", arcname="./parakeet/encoder.int8.onnx")
        tar.add(folder / "joiner.int8.onnx", arcname="./parakeet/joiner.int8.onnx")
    # Cut off part way through the second file, after the first is whole.
    archive.write_bytes(archive.read_bytes()[:2_000_000])
    sha256 = hashlib.sha256(archive.read_bytes()).hexdigest()
    models = tmp_path / "models"
    models.mkdir()
    prefix = model.upper()
    result = run_setup(tmp_path, f'MODELS_DIRECTORY="{models}"; {prefix}_NAME=parakeet; {prefix}_SHA256={sha256}; '
                                 f'wget() {{ cp "{archive}" "$4"; }}; '
                                 f'df() {{ echo "Filesystem 1024-blocks Used Available Capacity Mounted"; '
                                 f'echo "disk 0 0 {10 ** 9} 0% /"; }}; download_{model}', role="brain")

    assert (result.returncode != 0) is stops
    assert "Couldn't unpack" in result.stderr
    assert list(models.iterdir()) == []


def test_what_an_earlier_run_left_unpacking_is_cleared(tmp_path):
    (tmp_path / "models" / ".parakeet.unpacking" / "parakeet").mkdir(parents=True)
    (tmp_path / "models" / ".parakeet.unpacking" / "parakeet" / "half").write_text("")
    result, models = download(tmp_path)

    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in models.iterdir()) == ["parakeet"]
    assert sorted(path.name for path in (models / "parakeet").iterdir()) == ["encoder.int8.onnx"]


def test_parakeet_already_there_isnt_downloaded_again(tmp_path):
    models = tmp_path / "models"
    (models / "parakeet").mkdir(parents=True)
    (models / "parakeet" / "encoder.int8.onnx").write_text("model")
    result = run_setup(tmp_path, f'MODELS_DIRECTORY="{models}"; PARAKEET_NAME=parakeet; download_parakeet',
                       role="brain")

    assert result.returncode == 0
    assert not (tmp_path / "installers.log").exists()


def test_parakeets_pinned_release_is_the_one_measured():
    # The 110m model, which in the trial on the brain heard 52 of 54 recordings right
    # where Nemotron heard nothing.
    text = SETUP.read_text()
    assert 'PARAKEET_NAME="sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8"' in text
    assert 'PARAKEET_SHA256="f628312e9fdf8686374cb01a69425c41732529d540860311f16f37cbc32cfe9b"' in text
    assert "PARAKEET_KILOBYTES_NEEDED=" in text


@pytest.mark.parametrize("role", ["brain", "satellite"])
def test_only_the_brain_downloads_parakeet(tmp_path, role):
    result = run_setup(tmp_path, f'MODELS_DIRECTORY="{tmp_path / "models"}"; PYTHON=true; download_voice() {{ :; }}; '
                                 'download_nemotron() { :; }; download_parakeet() { echo parakeet; }; download_models',
                       role=role)

    assert result.returncode == 0, result.stderr
    assert ("parakeet" in result.stdout.splitlines()) == (role == "brain")


# uninstall.sh

UNINSTALL = SETUP.parent / "uninstall.sh"


def run_uninstall(tmp_path, role, arguments=("--yes",), stdin="", change=None, service_home=None, renamed=False,
                  linger=False, sudo_works=True, fresh=True, chatty=False, runs=None):
    """
    Runs a copy of uninstall.sh, in a project folder of its own with a venv and models to
    lose and a home of its own, against stand-ins for sudo, systemctl, apt-get and loginctl -
    so nothing on the machine running the tests is touched. The copies of uninstall.sh and
    setup.sh have every /etc and /usr/share/keyrings path moved into the test's own folder
    (see system_root), where a test puts the system's files it needs. The stand-ins note what
    they were asked; the stand-in sudo then runs what it was given only if every path in it is
    in the test's own folder, and never a script - otherwise it only notes it.

    Args:
        tmp_path: The test's own folder.
        role: What the scratch install's role file says, "satellite" or "brain".
        arguments: What's given to uninstall.sh.
        stdin: What's typed in, for its questions.
        change: (old, new), swapped in the copy of the script.
        service_home: Runs it as root, as under sudo, with this as the home of the user who
            owns the clone, which the stand-in getent gives - and the scratch home above as root's.
        renamed: Whether the unit is nova-satellite with voice-assistant a link to it, as an
            install from 1.0.0 on has it, rather than an install from before's voice-assistant.
        linger: Whether loginctl says the user lingers.
        sudo_works: Whether sudo -n and sudo -v succeed, as for a user sudo lets in.
        fresh: False to run the same install's uninstall.sh again, as it was left.
        runs: A unit systemd says is running, if any, whatever files there are.
        chatty: Whether loginctl's show-user says more after its answer - enough that a reader
            which stops at the answer closes the pipe while it's still writing, which ends it.

    Returns:
        The finished process, the project folder, and the file that notes what the stand-ins
        were asked (which isn't there if they weren't).
    """
    project = tmp_path / "project"
    log = tmp_path / "asked.log"
    bin_directory = tmp_path / "bin"
    home = tmp_path / "home"
    config = tmp_path / "config"
    if fresh:
        (project / "venv").mkdir(parents=True)
        (project / "venv" / "marker").write_text("")
        (project / "models").mkdir()
        script = UNINSTALL.read_text()
        if change:
            assert change[0] in script
            script = script.replace(*change)
        root = system_root(tmp_path)
        for name, text in (("setup.sh", SETUP.read_text()), ("uninstall.sh", script)):
            for system in ("/etc/", "/usr/share/keyrings/"):
                text = text.replace(system, f"{root}{system}")
            (project / name).write_text(text)

        units = home / ".config" / "systemd" / "user"
        units.mkdir(parents=True, exist_ok=True)
        if renamed:
            (units / "nova-satellite.service").write_text("")
            (units / "voice-assistant.service").symlink_to(units / "nova-satellite.service")
        else:
            (units / "voice-assistant.service").write_text("")
        config.mkdir(mode=0o700, exist_ok=True)
        (config / "role").write_text(role + "\n")

        bin_directory.mkdir()
        for name in ["systemctl", "apt-get", "tailscale"]:
            stand_in = bin_directory / name
            stand_in.write_text(f'#!/bin/bash\necho "{name} $*" >> "{log}"\n')
            stand_in.chmod(0o755)
        # Which unit systemd says is running, if any.
        with (bin_directory / "systemctl").open("a") as stand_in:
            stand_in.write(f'[ "$*" != "is-active {runs}" ] || echo active\n')
        # Purging raspotify takes its settings with it, as the real one does.
        with (bin_directory / "apt-get").open("a") as stand_in:
            stand_in.write(f'[[ "$*" != *"purge"*"raspotify"* ]] || rm -f "{root}/etc/raspotify/conf"\n')
        # Whether the user lingers is a file, which it switches as asked.
        state = tmp_path / "lingers"
        if linger:
            state.write_text("")
        stand_in = bin_directory / "loginctl"
        stand_in.write_text(f'#!/bin/bash\necho "loginctl $*" >> "{log}"\ncase "$1" in\n'
                            f'    show-user) [ -e "{state}" ] && echo Linger=yes || echo Linger=no\n'
                            f'        {"seq 1 200000 || exit 1" if chatty else ":"} ;;\n'
                            f'    enable-linger) touch "{state}" ;;\n    disable-linger) rm -f "{state}" ;;\nesac\n')
        stand_in.chmod(0o755)
        stand_in = bin_directory / "sudo"
        stand_in.write_text(f'#!/bin/bash\necho "sudo $*" >> "{log}"\n'
                            f'case "$1" in -*) exit {0 if sudo_works else 1} ;; bash|sh) exit 0 ;; esac\n'
                            'for word in "$@"; do\n'
                            f'    case "$word" in "{tmp_path}"/*) ;; /*) exit 0 ;; esac\n'
                            'done\n'
                            'exec "$@"\n')
        stand_in.chmod(0o755)
        # Not root, whoever runs the tests - unless a home for the clone's owner says it is.
        stand_in = bin_directory / "id"
        stand_in.write_text(f'#!/bin/bash\n[ "$1" = -u ] && echo {0 if service_home else 1000} || exec /usr/bin/id "$@"\n')
        stand_in.chmod(0o755)
        if service_home:
            stand_in = bin_directory / "getent"
            stand_in.write_text(f'#!/bin/bash\necho "owner:x:1000:1000::{service_home}:/bin/bash"\n')
            stand_in.chmod(0o755)

    env = dict(os.environ, PATH=f"{bin_directory}:{os.environ['PATH']}", HOME=str(home), NOVA_CONFIG=str(config))
    for name in ("NOVA_SETUP_ROLE", "NOVA_DATA"):
        env.pop(name, None)
    result = subprocess.run(["bash", str(project / "uninstall.sh"), *arguments], input=stdin, env=env,
                            capture_output=True, text=True)
    return result, project, log


def system_root(tmp_path):
    """The test's own stand-in for /, where the copies of the scripts find /etc and the keyrings."""
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True, exist_ok=True)
    return root


# A brain: uninstall.sh refused one and printed steps which left three of its four units, one of
# them enabled and watching a folder about to go. It now takes one off, as root.

BRAIN_UNITS = ["nova-update.path", "nova-backend.service", "nova-update.service", "nova-takeback.service"]


def brain_install(tmp_path):
    """
    The brain's units as setup installs them, in the uninstall's own root, with their boot
    links and a drop-in, beside units and a drop-in of someone else's; and the service user's
    home with its settings, its data and a music folder with songs set aside in it.

    Returns:
        The scratch unit folder, and the service user's home.
    """
    units = system_root(tmp_path) / "etc" / "systemd" / "system"
    (units / "multi-user.target.wants").mkdir(parents=True)
    for name in BRAIN_UNITS + ["other.service"]:
        (units / name).write_text("[Unit]\n")
    for name in ("nova-backend.service", "nova-update.path", "other.service"):
        (units / "multi-user.target.wants" / name).symlink_to(units / name)
    for name in ("nova-backend.service.d", "other.service.d"):
        (units / name).mkdir()
        (units / name / "override.conf").write_text("[Service]\nReadWritePaths=/srv/music\n")
    home = tmp_path / "nova-home"
    (home / ".local" / "share" / "nova").mkdir(parents=True)
    (home / ".local" / "share" / "nova" / "timers.json").write_text("{}")
    (home / "music" / ".nova-held").mkdir(parents=True)
    (home / "music" / ".nova-held" / "song.flac").write_text("a song")
    return units, home


def test_a_brains_uninstall_without_working_sudo_says_to_run_it_as_root_and_touches_nothing(tmp_path):
    units, home = brain_install(tmp_path)

    result, project, log = run_uninstall(tmp_path, "brain", sudo_works=False)

    assert result.returncode == 1
    assert "Run this as root: taking the brain off removes its system services." in result.stderr
    assert (project / "venv" / "marker").exists() and (project / "models").is_dir()
    assert all((units / name).exists() for name in BRAIN_UNITS)
    assert not any(line.startswith("systemctl") for line in log.read_text().splitlines())


def test_a_brains_uninstall_by_someone_whose_sudo_works_runs_itself_again_through_sudo(tmp_path):
    units, home = brain_install(tmp_path)

    result, project, log = run_uninstall(tmp_path, "brain")

    assert result.returncode == 0, result.stderr
    assert f"sudo bash {project}/uninstall.sh --yes" in log.read_text().splitlines()
    # The stand-in runs no script, so nothing more was done here.
    assert (project / "venv" / "marker").exists()
    assert all((units / name).exists() for name in BRAIN_UNITS)


def test_a_brains_uninstall_stops_and_removes_its_four_units_and_leaves_others(tmp_path):
    units, home = brain_install(tmp_path)

    result, project, log = run_uninstall(tmp_path, "brain", service_home=home)

    assert result.returncode == 0, result.stderr
    asked = log.read_text().splitlines()
    # The watcher stopped first, so it can't start an update as the rest go.
    stopped = [line.split()[-1] for line in asked if line.startswith("systemctl disable -q --now")]
    assert stopped == BRAIN_UNITS
    assert asked.index("systemctl daemon-reload") > asked.index("systemctl disable -q --now nova-takeback.service")
    for name in BRAIN_UNITS:
        assert not (units / name).exists() and not (units / "multi-user.target.wants" / name).is_symlink()
    assert not (units / "nova-backend.service.d").exists()
    # Someone else's, beside them.
    assert (units / "other.service").exists() and (units / "multi-user.target.wants" / "other.service").is_symlink()
    assert (units / "other.service.d" / "override.conf").exists()
    assert "Stopped and removed: nova-backend, its updater and its take-back" in result.stdout


def test_a_brains_uninstall_stops_a_unit_whose_file_was_deleted_by_hand(tmp_path):
    """It ran on, holding both ports, while the uninstall said it was stopped."""
    units, home = brain_install(tmp_path)
    (units / "nova-backend.service").unlink()

    result, project, log = run_uninstall(tmp_path, "brain", service_home=home, runs="nova-backend.service")

    assert result.returncode == 0, result.stderr
    asked = log.read_text().splitlines()
    assert "systemctl disable -q --now nova-backend.service" in asked
    assert "Stopped and removed: nova-backend, its updater and its take-back" in result.stdout


def test_a_brains_uninstall_says_the_tailscale_lines_and_runs_neither(tmp_path):
    units, home = brain_install(tmp_path)

    result, project, log = run_uninstall(tmp_path, "brain", service_home=home)

    assert result.returncode == 0, result.stderr
    assert "tailscale serve --tcp=10400 off" in result.stdout
    assert "tailscale serve --https=443 off" in result.stdout
    # Its stand-in notes any call.
    assert not any("tailscale" in line for line in log.read_text().splitlines())


def test_a_brains_uninstall_asks_before_the_packages_and_models_and_wants_yes_typed_for_the_data(tmp_path):
    units, home = brain_install(tmp_path)

    # The venv and the models kept, and "y" isn't "yes".
    result, project, log = run_uninstall(tmp_path, "brain", arguments=(), stdin="n\nn\ny\n", service_home=home)

    assert result.returncode == 0, result.stderr
    assert (project / "venv" / "marker").exists() and (project / "models").is_dir()
    assert (home / ".local" / "share" / "nova" / "timers.json").exists()
    assert (tmp_path / "config" / "role").exists()


def test_a_brains_uninstall_deletes_the_service_users_data_and_never_the_music(tmp_path):
    units, home = brain_install(tmp_path)
    roots = tmp_path / "home" / ".local" / "share" / "nova"
    roots.mkdir(parents=True)
    (roots / "marker").write_text("")

    result, project, log = run_uninstall(tmp_path, "brain", arguments=(), stdin="y\ny\nyes\n", service_home=home)

    assert result.returncode == 0, result.stderr
    assert not (project / "venv").exists() and not (project / "models").exists()
    assert not (home / ".local" / "share" / "nova").exists() and not (tmp_path / "config").exists()
    # Root's own, and the songs set aside, which are the user's.
    assert (roots / "marker").exists()
    assert (home / "music" / ".nova-held" / "song.flac").read_text() == "a song"
    assert "Songs Nova set aside are in .nova-held in the music folder. They're your own," in result.stdout
    # The clone and the user are left, each with the line which removes it.
    assert project.is_dir()
    assert f"rm -rf {project}" in result.stdout and "userdel " in result.stdout


def test_a_brains_models_folder_which_is_a_link_loses_only_the_link(tmp_path):
    units, home = brain_install(tmp_path)
    elsewhere = tmp_path / "big-disk" / "models"
    elsewhere.mkdir(parents=True)
    (elsewhere / "nemotron").write_text("model")
    # A first run makes the install; its models folder is then made a link to somewhere with room.
    result, project, log = run_uninstall(tmp_path, "brain", arguments=(), stdin="n\nn\nn\n", service_home=home)
    (project / "models").rmdir()
    (project / "models").symlink_to(elsewhere)

    again, project, log = run_uninstall(tmp_path, "brain", arguments=(), stdin="n\ny\nn\n", fresh=False)

    assert again.returncode == 0, again.stderr
    assert not (project / "models").is_symlink()
    assert (elsewhere / "nemotron").exists()
    assert f"the models themselves are in {elsewhere}" in again.stdout


def test_a_brain_taken_off_half_way_is_finished_by_a_second_run(tmp_path):
    # As the old printed steps, done by hand, left it: the unit file gone, its boot link, its
    # drop-in and the other three still there.
    units, home = brain_install(tmp_path)
    (units / "nova-backend.service").unlink()

    result, project, log = run_uninstall(tmp_path, "brain", service_home=home)
    assert result.returncode == 0, result.stderr
    assert not any((units / name).exists() for name in BRAIN_UNITS)
    assert not (units / "multi-user.target.wants" / "nova-backend.service").is_symlink()
    assert not (units / "nova-backend.service.d").exists()

    again, project, log = run_uninstall(tmp_path, "brain", fresh=False)

    assert again.returncode == 0, again.stderr
    assert "Services\n  – Not there" in again.stdout
    assert "Kept" not in again.stdout.split("Python packages")[0]


def test_uninstall_still_takes_a_satellite_off(tmp_path):
    result, project, log = run_uninstall(tmp_path, "satellite")

    assert result.returncode == 0, result.stderr
    assert not (project / "venv").exists()
    assert (project / "models").is_dir()
    assert "systemctl --user disable -q --now voice-assistant" in log.read_text()


def test_uninstall_takes_off_a_satellite_whose_unit_has_its_new_name(tmp_path):
    result, project, log = run_uninstall(tmp_path, "satellite", renamed=True)

    assert result.returncode == 0, result.stderr
    asked = log.read_text().splitlines()
    assert "systemctl --user disable -q --now nova-satellite" in asked
    # The old name is only a link to it, so there's nothing more to stop.
    assert not any("voice-assistant" in line for line in asked)
    assert asked.count("systemctl --user daemon-reload") == 1
    assert os.listdir(tmp_path / "home" / ".config" / "systemd" / "user") == []
    assert "Stopped and removed" in result.stdout


def test_uninstall_takes_off_an_install_from_before_by_its_old_name(tmp_path):
    result, project, log = run_uninstall(tmp_path, "satellite")

    assert result.returncode == 0, result.stderr
    asked = log.read_text().splitlines()
    assert "systemctl --user disable -q --now voice-assistant" in asked
    assert not any("nova-satellite" in line for line in asked)
    assert os.listdir(tmp_path / "home" / ".config" / "systemd" / "user") == []


def test_uninstall_purges_raspotify_so_its_settings_go_too(tmp_path):
    conf = tmp_path / "raspotify-conf"
    conf.write_text('LIBRESPOT_NAME="Voice-Assistant"\n')
    # Asked in order: the venv, the models, the settings and saved data, then raspotify.
    result, project, log = run_uninstall(tmp_path, "satellite", arguments=(), stdin="n\nn\nn\ny\nn\n",
                                         change=("/etc/raspotify/conf", str(conf)))

    assert result.returncode == 0, result.stderr
    asked = log.read_text().splitlines()
    # Removing it leaves /etc/raspotify/conf, which setup.sh then takes for raspotify
    # already being set up.
    assert "sudo apt-get purge -y -qq raspotify" in asked
    assert not any(line.startswith("sudo apt-get remove") for line in asked)
    assert (project / "venv" / "marker").exists()


def test_a_satellites_uninstall_run_as_root_changes_nothing_and_says_how_to_run_it(tmp_path):
    # Under sudo it looked for the unit in root's own home, said "Not installed" and removed the
    # venv - leaving the satellite enabled and running, to fail at its next start.
    service_home = tmp_path / "service-home"
    data = service_home / ".local" / "share" / "nova"
    data.mkdir(parents=True)
    (data / "timers.json").write_text("{}")

    result, project, log = run_uninstall(tmp_path, "satellite", service_home=service_home)

    assert result.returncode == 1
    assert "Run it as the satellite's own user, without sudo: it asks for sudo itself where it needs it." in result.stderr
    assert (project / "venv" / "marker").exists() and (project / "models").is_dir()
    assert (data / "timers.json").exists() and (tmp_path / "config" / "role").exists()
    assert (tmp_path / "home" / ".config" / "systemd" / "user" / "voice-assistant.service").exists()
    assert not log.exists()


def test_a_brain_wholly_taken_off_and_run_again_as_root_finds_nothing_rather_than_refusing(tmp_path):
    # Its role file went with its settings and its units with the first run, so it looks like
    # a satellite - one with nothing of a satellite's left either.
    units, home = brain_install(tmp_path)
    first, project, log = run_uninstall(tmp_path, "brain", arguments=(), stdin="y\ny\nyes\n", service_home=home)
    assert first.returncode == 0, first.stderr

    again, project, log = run_uninstall(tmp_path, "brain", fresh=False)

    assert again.returncode == 0, again.stderr
    assert "without sudo" not in again.stderr
    assert "Kept" not in again.stdout


# Who runs setup: the brain as root, or as someone whose sudo works; a satellite as its own
# user. Said at the first check, before anything is installed.

def installed(tmp_path):
    """What the stand-ins in INSTALLERS were asked, one call a line."""
    log = tmp_path / "installers.log"
    return log.read_text().splitlines() if log.exists() else []


def test_a_satellites_setup_run_as_root_stops_before_installing_anything(tmp_path):
    # Under sudo it installed the packages, then wrote the satellite's unit into root's own home
    # and stopped at systemd's error, with the Pi half set up.
    result = run_setup(tmp_path, "main --yes", as_root=True)

    assert result.returncode == 1
    assert "Run it as the satellite's own user, without sudo" in result.stderr
    assert installed(tmp_path) == []
    assert restarts(tmp_path) == []


def test_a_brains_setup_by_someone_whose_sudo_doesnt_work_says_to_run_it_as_root(tmp_path):
    # It stopped at the first sudo apt-get, with sudo's own refusal.
    result = run_setup(tmp_path, "main --brain --yes", role="brain")

    assert result.returncode == 1
    assert "Run this as root" in result.stderr
    assert not any("apt-get" in call for call in installed(tmp_path))


def test_a_brains_setup_by_a_user_whose_sudo_works_still_goes_on(tmp_path):
    # Asked once, at the start - with a password, if sudo wants one - rather than refused.
    prefix = bare_brain(tmp_path)
    result = run_setup(tmp_path, prefix + f'sudo() {{ echo "sudo $*" >> "{tmp_path / "sudo.log"}"; [ "$1" = -v ]; }}; '
                                          'check_system', role="brain")

    assert "Run this as root" not in result.stderr
    assert (tmp_path / "sudo.log").read_text().splitlines()[-1] == "sudo -v"


def test_an_update_of_the_brain_by_its_service_user_without_sudo_gets_past_who_runs_it(tmp_path):
    # Update Nova runs update.sh on the brain as the service user, who has no sudo: a check of
    # who runs setup in anything update.sh calls would stop every brain's update for good. So
    # update.sh's own start, to its first step, runs here as that user, with a sudo which refuses.
    config = tmp_path / "config"
    config.mkdir()
    (config / "role").write_text("brain\n")
    text = (SETUP.parent / "update.sh").read_text()
    start = text[:text.index('step "Code"')]
    sourced = 'source "$(dirname "${BASH_SOURCE[0]}")/setup.sh"\n'
    assert sourced in start
    script = tmp_path / "update-start.sh"
    script.write_text(start.replace(sourced, "") + "echo reached\n")

    result = run_setup(tmp_path, f'source "{script}"', role="")

    assert result.returncode == 0, result.stderr
    assert "Updating Nova's brain" in result.stdout and "reached" in result.stdout
    assert installed(tmp_path) == []
    # And the checks of who runs it are in no step update.sh or uninstall.sh runs.
    for name in ("update.sh", "uninstall.sh"):
        assert "check_system" not in (SETUP.parent / name).read_text()


# What a bare machine is missing, said at the first check.

def without(tmp_path, *names):
    """
    A folder of links to the machine's own programs, all but those whose names start with
    one of names - to stand for PATH on a machine which hasn't them.
    """
    folder = tmp_path / "system"
    folder.mkdir()
    for entry in os.scandir("/usr/bin"):
        if not entry.name.startswith(names):
            (folder / entry.name).symlink_to(entry.path)
    return str(folder)


@pytest.mark.parametrize("role, as_root, command", [("brain", True, "'apt install python3'"),
                                                    ("satellite", False, "'sudo apt install python3'")])
def test_with_no_python_the_first_check_says_how_to_install_it(tmp_path, role, as_root, command):
    # It said "Python 3.11 or newer is needed; this has ." - python3 --version failing too.
    result = run_setup(tmp_path, "check_system", role=role, as_root=as_root, path=without(tmp_path, "python"))

    assert result.returncode == 1
    assert f"python3 isn't installed. Install it with {command}, then run this again." in result.stderr


DEBIAN_13 = 'PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nVERSION_ID="13"\nID=debian\n'


def bare_brain(tmp_path, python="3.13.5", machine="x86_64", systemd=True, system=DEBIAN_13, zone="Europe/London"):
    """
    Stand-ins for what the first check asks of the machine - python3's version and uname -m -
    on PATH ahead of the machine's own, as run_setup puts its folder; a scratch
    /etc/os-release, and systemd's folder if it runs the machine; and a timedatectl on the
    zone, which knows three and notes each call in timedatectl.log.

    Returns:
        What to put before a step, so it reads the scratch files and asks the stand-in
        timedatectl rather than the machine's.
    """
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir(exist_ok=True)
    minor = python.rsplit(".", 1)[0]
    stand_ins = {"python3": f'[ "$1" = --version ] && echo "Python {python}" || echo "{minor}"\n',
                 "uname": f'[ "$1" = -m ] && echo {machine} || exec /usr/bin/uname "$@"\n'}
    for name, text in stand_ins.items():
        (bin_directory / name).write_text("#!/bin/bash\n" + text)
        (bin_directory / name).chmod(0o755)
    machine_files = tmp_path / "machine"
    machine_files.mkdir(exist_ok=True)
    (machine_files / "os-release").write_text(system)
    if systemd:
        (machine_files / "systemd").mkdir(exist_ok=True)
    clock = (f'timedatectl() {{ echo "timedatectl $*" >> "{tmp_path / "timedatectl.log"}"; case "$1" in '
             f'show) echo "{zone}" ;; list-timezones) printf "America/New_York\\nEtc/UTC\\nEurope/London\\n" ;; '
             f'esac; }}; ')
    return f'SYSTEMD_RUNNING="{machine_files / "systemd"}"; OS_RELEASE="{machine_files / "os-release"}"; ' + clock


@pytest.mark.parametrize("role, said", [("brain", "The brain needs Python 3.13"),
                                        ("satellite", "Python 3.11 or newer is needed")])
def test_a_python3_which_wont_run_is_said_rather_than_stopping_without_a_word(tmp_path, role, said):
    prefix = bare_brain(tmp_path)
    (tmp_path / "bin" / "python3").write_text("#!/bin/bash\nexit 1\n")

    result = run_setup(tmp_path, prefix + "check_system", role=role, as_root=role == "brain")

    assert result.returncode == 1
    assert said in result.stderr


def test_the_brains_first_check_stops_on_a_python_older_than_debian_13s(tmp_path):
    # 3.11 went through, and then pip failed on SciPy, which needs 3.12 - with the packages in.
    prefix = bare_brain(tmp_path, python="3.11.2")

    result = run_setup(tmp_path, prefix + "check_system", role="brain", as_root=True)

    assert result.returncode == 1
    assert "The brain needs Python 3.13, which Debian 13 has; this has Python 3.11.2." in result.stderr


@pytest.mark.parametrize("python, stops", [("3.11.2", False), ("3.13.5", False), ("3.10.12", True)])
def test_a_satellite_still_takes_python_3_11_or_newer(tmp_path, python, stops):
    bare_brain(tmp_path, python=python)

    result = run_setup(tmp_path, "check_system")

    assert (result.returncode == 1) is stops
    assert ("Python 3.11 or newer is needed" in result.stderr) is stops


def test_a_brain_on_a_machine_with_no_ready_made_piper_stops_at_the_first_check(tmp_path):
    # It stopped much later, at download_voice, after the packages and the Python packages.
    prefix = bare_brain(tmp_path, machine="armv7l")

    result = run_setup(tmp_path, prefix + "check_system", role="brain", as_root=True)

    assert result.returncode == 1
    assert "The brain needs an x86-64 machine, and this is armv7l." in result.stderr


def test_a_brain_on_aarch64_is_told_it_is_untried_and_carries_on(tmp_path):
    prefix = bare_brain(tmp_path, machine="aarch64")

    result = run_setup(tmp_path, prefix + "check_system", role="brain", as_root=True)

    assert result.returncode == 0, result.stderr
    assert "untried" in result.stderr


def test_the_promised_brain_passes_the_first_check(tmp_path):
    prefix = bare_brain(tmp_path)

    result = run_setup(tmp_path, prefix + "check_system", role="brain", as_root=True)

    assert result.returncode == 0, result.stderr
    assert "✓ Python 3.13.5, x86_64, as a brain" in result.stdout
    assert "✗" not in result.stderr


def test_a_brain_where_systemd_isnt_running_the_machine_stops_at_the_first_check(tmp_path):
    # In Docker it installed the packages and downloaded 0.7GB of models, then failed at
    # systemctl daemon-reload with systemd's own error.
    prefix = bare_brain(tmp_path, systemd=False)

    result = run_setup(tmp_path, prefix + "check_system", role="brain", as_root=True)

    assert result.returncode == 1
    assert "systemd isn't running this machine" in result.stderr
    assert "--no-service" in result.stderr


def test_with_no_service_a_brain_without_systemd_still_goes_on(tmp_path):
    prefix = bare_brain(tmp_path, systemd=False)

    result = run_setup(tmp_path, prefix + "WITH_SERVICE=false; check_system", role="brain", as_root=True)

    assert result.returncode == 0, result.stderr
    assert "✗" not in result.stderr


@pytest.mark.parametrize("system", ['ID=ubuntu\nVERSION_ID="25.04"\n', 'ID=debian\nVERSION_ID="12"\n', ""])
def test_a_brain_on_anything_but_debian_13_is_warned_and_carries_on(tmp_path, system):
    prefix = bare_brain(tmp_path, system=system)

    result = run_setup(tmp_path, prefix + "check_system", role="brain", as_root=True)

    assert result.returncode == 0, result.stderr
    assert "This isn't Debian 13" in result.stderr


# The brain's Claude key, without which Nova answers only its built-in commands: a blank
# one is a cross, as a satellite's blank password is, and said again at the end.

NO_CLAUDE_KEY = "No Claude API key yet, so Nova can answer only its built-in commands."


@pytest.mark.parametrize("command, typed", [("write_secrets", "\n\n\n"), ("ASSUME_YES=true; write_secrets", "")])
def test_a_brains_blank_claude_key_is_a_cross_not_a_tick(tmp_path, command, typed):
    # It was "✓ Saved", asked or under --yes, and the run ended "Done." with no word of it.
    result = run_setup(tmp_path, command, typed, role="brain")

    assert result.returncode == 0, result.stderr
    assert f"✗ {NO_CLAUDE_KEY} Add it on the settings page, under Keys" in result.stderr
    assert "✓" not in result.stdout
    assert "ANTHROPIC_API_KEY=\n" in (tmp_path / "config" / ".env").read_text()


def test_a_brains_claude_key_is_saved_with_a_tick(tmp_path):
    result = run_setup(tmp_path, "write_secrets", "a-key\n\n\n", role="brain")

    assert result.returncode == 0, result.stderr
    assert "✓ Saved to" in result.stdout
    assert "✗" not in result.stderr


@pytest.mark.parametrize("keys, crossed", [("ANTHROPIC_API_KEY=\n", True), ("ANTHROPIC_API_KEY=a-key\n", False),
                                           ("Claude_API_Key=a-key\n", False)])
def test_the_brains_closing_lines_say_again_when_it_has_no_claude_key(tmp_path, keys, crossed):
    write_env(tmp_path, keys)

    closing = run_setup(tmp_path, "say_whats_next", role="brain")

    assert closing.returncode == 0, closing.stderr
    assert ("until it has a Claude API key" in closing.stderr) is crossed


# Who the settings page lets in, and how the tailnet reaches the brain: asked and said by the
# brain's setup, as the page lets nobody in until settings_page.allow names a login.

def test_the_brains_setup_asks_whose_tailscale_login_the_settings_page_lets_in(tmp_path):
    # The speaker as it is, then the login.
    done = run_setup(tmp_path, WITH_PYTHON + "write_settings", "\nyou@example.com\n", role="brain")

    assert done.returncode == 0, done.stderr
    assert "admin page shows for you, under Users" in done.stderr
    assert saved_settings(tmp_path)["settings_page"]["allow"] == ["you@example.com"]
    assert stat.S_IMODE((tmp_path / "config" / "config.yaml").stat().st_mode) == 0o600


def test_a_login_with_a_space_a_quote_or_no_at_sign_is_asked_again_rather_than_written(tmp_path):
    typed = ["you @example.com", 'you"@example.com', "you'@example.com", "you\\@example.com", "you", " you@github \r"]
    done = run_setup(tmp_path, WITH_PYTHON + "write_settings", "\n" + "\n".join(typed) + "\n", role="brain")

    assert done.returncode == 0, done.stderr
    assert done.stderr.count("isn't a Tailscale login") == 5
    # Spaces and a carriage return around it, as a paste brings them, are only trimmed.
    assert saved_settings(tmp_path)["settings_page"]["allow"] == ["you@github"]


@pytest.mark.parametrize("command, typed", [("write_settings", "\n\n"), ("ASSUME_YES=true; write_settings", "")])
def test_no_login_lets_nobody_in_yet(tmp_path, command, typed):
    done = run_setup(tmp_path, WITH_PYTHON + command, typed, role="brain")

    assert done.returncode == 0, done.stderr
    assert "settings_page" not in saved_settings(tmp_path)


@pytest.mark.parametrize("role", ["brain", "satellite"])
def test_a_new_install_follows_releases(tmp_path, role):
    # config.yaml ships every change, which is what an install from before, with no line of its
    # own, must go on doing; so set-up, which only ever writes a settings file which isn't there
    # yet, is where a new install is put on releases - a satellite too, for update.sh by hand.
    from voice_assistant.config import Config

    done = run_setup(tmp_path, WITH_PYTHON + "ASSUME_YES=true; write_settings", role=role)

    assert done.returncode == 0, done.stderr
    assert saved_settings(tmp_path)["updates"] == {"follow": "releases"}
    # And Nova starts on what was written.
    assert Config(path=str(tmp_path / "config" / "config.yaml")).section("updates")["follow"] == "releases"


def test_a_settings_file_already_there_isnt_asked_about_or_changed(tmp_path):
    config = tmp_path / "config"
    config.mkdir()
    (config / "config.yaml").write_text("assistant:\n  name: Nova\n")

    done = run_setup(tmp_path, WITH_PYTHON + "write_settings", "\n\nyou@example.com\n", role="brain")

    assert done.returncode == 0, done.stderr
    assert "Tailscale" not in done.stdout + done.stderr
    assert (config / "config.yaml").read_text() == "assistant:\n  name: Nova\n"


def tailnet(name="nova.tail1234.ts.net."):
    """A tailscale signed in to a tailnet, as a function before the step, noting each call."""
    found = '{"Self": {"DNSName": "%s"}}' % name if name else '{"Self": {}}'
    return (f'tailscale() {{ echo "tailscale $*" >> "$HOME/tailscale.log"; '
            f'[ "$*" = "status --json" ] && echo \'{found}\'; return 0; }}; ')


def closing_lines(tmp_path, before="", allow=None):
    """The brain's closing lines, with a Claude key, and settings which let in allow's logins if any."""
    write_env(tmp_path, "ANTHROPIC_API_KEY=a-key\n")
    settings = f"settings_page:\n  allow: {allow}\n" if allow is not None else "assistant:\n  name: Nova\n"
    (tmp_path / "config" / "config.yaml").write_text(settings)
    return run_setup(tmp_path, WITH_PYTHON + before + "say_whats_next", role="brain")


def test_the_brain_with_no_tailscale_is_told_nothing_can_reach_it(tmp_path):
    # It ended "Done" and sent him to a settings page nothing could open.
    closing = closing_lines(tmp_path, allow='["you@example.com"]')

    assert closing.returncode == 0, closing.stderr
    assert "Tailscale isn't set up on this machine yet, so nothing can reach the brain until it is" in closing.stderr
    assert "tailscale serve" not in closing.stdout


def test_the_brain_on_a_tailnet_is_given_the_pages_serve_line_and_its_address(tmp_path):
    closing = closing_lines(tmp_path, tailnet(), allow='["you@example.com"]')

    assert closing.returncode == 0, closing.stderr
    # The brain listens for its satellites on its Tailscale address itself, so they need no line.
    assert "Satellites reach the brain at its Tailscale address" in closing.stdout and "10400" not in closing.stdout
    assert "tailscale serve --bg --https=443 http://127.0.0.1:8765" in closing.stdout
    assert "https://nova.tail1234.ts.net " in closing.stdout
    assert "✗" not in closing.stderr
    # It changes what the machine offers the network, so it's his to run.
    assert "serve" not in (tmp_path / "tailscale.log").read_text()


def test_the_brains_address_is_never_guessed(tmp_path):
    closing = closing_lines(tmp_path, tailnet(name=None), allow='["you@example.com"]')

    assert closing.returncode == 0, closing.stderr
    assert "https://" in closing.stdout and "tailscale serve status shows it" in closing.stdout
    assert "ts.net" not in closing.stdout


@pytest.mark.parametrize("allow, crossed", [(None, True), ("[]", True), ('["you@example.com"]', False)])
def test_the_closing_lines_say_how_to_let_a_login_in_when_none_is(tmp_path, allow, crossed):
    closing = closing_lines(tmp_path, tailnet(), allow=allow)

    assert closing.returncode == 0, closing.stderr
    assert ("No Tailscale login is let in to the settings page yet" in closing.stderr) is crossed


# The brain's time zone, which every alarm, reminder and spoken time is in. A fresh container
# is often on UTC.

def zone_check(tmp_path, zone="Etc/UTC", typed="", before=""):
    """The brain's first check on a machine in the zone, as root; returns it and what timedatectl was asked."""
    prefix = bare_brain(tmp_path, zone=zone)
    result = run_setup(tmp_path, prefix + before + "check_system", typed, role="brain", as_root=True)
    log = tmp_path / "timedatectl.log"
    return result, log.read_text().splitlines() if log.exists() else []


def test_a_brain_on_utc_is_asked_its_time_zone_and_it_is_set(tmp_path):
    # Nothing said it: "wake me at 7" rang at 8 in a British summer.
    result, asked = zone_check(tmp_path, typed="Europe/London\n")

    assert result.returncode == 0, result.stderr
    assert "This machine's time zone is Etc/UTC" in result.stdout
    assert asked[-1] == "timedatectl set-timezone Europe/London"
    assert "✓ Time zone Europe/London" in result.stdout


def test_a_zone_timedatectl_doesnt_know_is_asked_again_and_never_set(tmp_path):
    result, asked = zone_check(tmp_path, typed="Mars/Olympus\nAmerica/New_York\n")

    assert result.returncode == 0, result.stderr
    assert "'Mars/Olympus' isn't a time zone" in result.stderr
    assert [call for call in asked if "set-timezone" in call] == ["timedatectl set-timezone America/New_York"]


def test_a_zone_early_in_a_long_list_is_taken_every_time(tmp_path):
    # A real timedatectl lists some 500 zones. Piped into grep -q, which leaves at the first
    # match, it was cut off part way and, under pipefail, the zone counted as unknown.
    long_list = (f'timedatectl() {{ echo "timedatectl $*" >> "{tmp_path / "timedatectl.log"}"; case "$1" in '
                 'show) echo Etc/UTC ;; list-timezones) echo Europe/London; printf "Filler/Zone%d\\n" {1..100000} ;; '
                 'esac; }; ')

    result, asked = zone_check(tmp_path, typed="Europe/London\n", before=long_list)

    assert result.returncode == 0, result.stderr
    assert "isn't a time zone" not in result.stderr
    assert asked[-1] == "timedatectl set-timezone Europe/London"


def test_enter_keeps_utc(tmp_path):
    result, asked = zone_check(tmp_path, typed="\n")

    assert result.returncode == 0, result.stderr
    assert not any("set-timezone" in call for call in asked)
    assert "Keeping Etc/UTC" in result.stdout


@pytest.mark.parametrize("before", ["ASSUME_YES=true; ", "mkdir -p \"$NOVA_CONFIG\"; touch \"$NOVA_CONFIG/config.yaml\"; "])
def test_under_yes_or_once_set_up_utc_is_only_said_with_how_to_change_it(tmp_path, before):
    # Under --yes nothing is asked; run again, setup asks nothing it asked the first time.
    result, asked = zone_check(tmp_path, typed="Europe/London\n", before=before)

    assert result.returncode == 0, result.stderr
    assert "timedatectl set-timezone Europe/London', with your own zone" in result.stderr
    assert not any("set-timezone" in call for call in asked)


def test_a_zone_other_than_utc_is_only_said(tmp_path):
    result, asked = zone_check(tmp_path, zone="Europe/Paris", typed="America/New_York\n")

    assert result.returncode == 0, result.stderr
    assert "✓ Time zone Europe/Paris" in result.stdout
    assert not any("set-timezone" in call for call in asked)


def test_a_satellites_closing_line_says_updates_come_from_its_brain(tmp_path):
    # It said "bash .../update.sh", whose pull the brain undoes at the next connection.
    closing = run_setup(tmp_path, "say_whats_next")

    assert closing.returncode == 0, closing.stderr
    last = closing.stdout.splitlines()[-1]
    assert "the brain updates each satellite itself" in last and "Update Nova" in last
    assert "update.sh" not in closing.stdout


def test_the_brains_closing_line_names_update_nova_first_and_the_script_second(tmp_path):
    closing = run_setup(tmp_path, "say_whats_next", role="brain")

    assert closing.returncode == 0, closing.stderr
    last = closing.stdout.splitlines()[-1]
    assert last.index("press Update Nova on the settings page, under Updates") < last.index("update.sh")


def test_the_brains_install_puts_the_updater_in_place(tmp_path):
    # As root, with runuser stood in for (the test is no root), and the units written to a
    # scratch folder rather than /etc/systemd/system.
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    runuser = bin_directory / "runuser"
    runuser.write_text('#!/bin/bash\nshift 2\nexec "$@"\n')
    runuser.chmod(0o755)
    units = tmp_path / "units"
    units.mkdir()
    data = tmp_path / "data"
    done = run_setup(tmp_path, f'BRAIN_SERVICE_FILE="{units}/nova-backend.service"; NOVA_DATA="{data}"; '
                     "ROLE=brain; install_service", role="brain", as_root=True)
    assert done.returncode == 0, done.stderr
    for name in ("nova-backend.service", "nova-update.service", "nova-update.path", "nova-takeback.service"):
        text = (units / name).read_text()
        assert "__" not in text.replace("__init__", ""), name
    assert f"User={pwd.getpwuid(SETUP.parent.stat().st_uid).pw_name}\n" in (units / "nova-update.service").read_text()
    calls = restarts(tmp_path)
    assert "enable -q nova-backend" in calls and "enable -q --now nova-update.path" in calls
    assert calls.index("daemon-reload") < calls.index("enable -q --now nova-update.path")
    assert (data / "update").is_dir()


# The Pi's shared audio: /etc/asound.conf, written for what the speaker and the microphone each
# take, as their own /proc/asound/<card>/stream0 says - sample copies of which are in
# tests/fixtures/asound - and then each opened for a second. No test here opens a sound card:
# aplay and arecord are always stand-ins.

CARDS = Path(__file__).parent / "fixtures" / "asound"
HDMI = "card 0: vc4hdmi0 [vc4-hdmi-0], device 0: MAI PCM i2s-hifi-0 [MAI PCM i2s-hifi-0]\n"


def card_line(number, card):
    """A line of aplay -l or arecord -l for a USB card."""
    return f"card {number}: {card} [{card}], device 0: USB Audio [USB Audio]\n"


@pytest.mark.parametrize("card, direction, wanted, offer", [
    # The owner's own kind: a stereo speaker and a mono microphone, both at 48 kHz.
    ("Speaker", "Playback", 2, "48000 S16_LE 2"),
    ("Mic", "Capture", 1, "48000 S16_LE 1"),
    # What ALSA's dmix and dsnoop can't open with the settings written before: a microphone
    # which only offers stereo, and a speaker which only offers mono.
    ("StereoMic", "Capture", 1, "48000 S16_LE 2"),
    ("MonoSpeaker", "Playback", 2, "48000 S16_LE 1"),
    # A speakerphone whose microphone only offers 16 kHz.
    ("Speakerphone", "Capture", 1, "16000 S16_LE 1"),
    ("Speakerphone", "Playback", 2, "48000 S16_LE 2"),
    # Two settings offered: the one in 16 bits, as before.
    ("Interface", "Playback", 2, "48000 S16_LE 2"),
    # A range of rates, which 48 kHz is in, and no 16-bit setting.
    ("Interface", "Capture", 1, "48000 S24_3LE 2"),
    # No 48 kHz at all.
    ("HiFi", "Playback", 2, "44100 S32_LE 2"),
])
def test_the_shared_audio_is_chosen_from_what_each_card_offers(tmp_path, card, direction, wanted, offer):
    result = run_setup(tmp_path, f'ASOUND_PROC="{CARDS}"; card_offer {card} {direction} {wanted}')

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == offer


@pytest.mark.parametrize("card, direction", [("Broken", "Playback"), ("NoSuchCard", "Playback"), ("Speaker", "Capture")])
def test_a_card_whose_offer_cant_be_read_gives_none(tmp_path, card, direction):
    # A format the shared audio can't take, a card with no stream0 (one which isn't USB), and
    # a direction the card hasn't.
    result = run_setup(tmp_path, f'ASOUND_PROC="{CARDS}"; card_offer {card} {direction} 2')

    assert result.returncode != 0
    assert result.stdout.strip() == ""


def sound_cards(tmp_path, playback, capture, speaker_opens=True, microphone_opens=True):
    """
    Stand-ins for aplay and arecord: with -l, each lists the USB cards given (aplay the Pi's
    HDMI first, as a Pi's does); otherwise each notes its call in sound.log and succeeds or
    fails as asked, opening nothing.

    Returns:
        The log's path.
    """
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir(exist_ok=True)
    log = tmp_path / "sound.log"
    for name, cards, opens in (("aplay", playback, speaker_opens), ("arecord", capture, microphone_opens)):
        listed = HDMI if name == "aplay" else ""
        listed += "".join(card_line(number, card) for number, card in enumerate(cards, 1))
        stand_in = bin_directory / name
        stand_in.write_text(f'#!/bin/bash\nif [ "$1" = -l ]; then printf "%s" "{listed}"; exit 0; fi\n'
                            f'echo "{name} $*" >> "{log}"\nexit {0 if opens else 1}\n')
        stand_in.chmod(0o755)
    return log


def safe_sudo(tmp_path):
    """
    A sudo, as a shell function, which runs what it's given - but only when every path in it is
    in the test's own folder (or /dev/null), so a step which still names the real /etc is
    refused and fails, rather than reaching the machine's own files.
    """
    return (f'sudo() {{ local word; for word in "$@"; do case "$word" in "{tmp_path}"/*|/dev/null) ;; '
            f'/*) echo "refused: sudo $*" >> "{tmp_path / "refused.log"}"; return 1 ;; esac; done; "$@"; }}; ')


def sound_step(tmp_path, playback, capture, speaker_opens=True, microphone_opens=True, nova_running=False,
               before=None, stdin="", assume_yes=True):
    """
    Runs write_asound_conf against stand-ins: aplay -l and arecord -l list the cards given
    (with the Pi's HDMI), /proc/asound is the sample cards, /etc/asound.conf a scratch file
    (written with `before` first, if given), sudo runs what it's given, and aplay, arecord and
    systemctl note each call in sound.log - aplay and arecord succeeding or failing as asked.

    Returns:
        The finished process, the scratch asound.conf, and what was asked of the stand-ins.
    """
    log = sound_cards(tmp_path, playback, capture, speaker_opens, microphone_opens)
    conf = tmp_path / "etc" / "asound.conf"
    conf.parent.mkdir(exist_ok=True)
    if before is not None:
        conf.write_text(before)
    running = 0 if nova_running else 1
    result = run_setup(tmp_path, f'ASOUND_CONF="{conf}"; ASOUND_PROC="{CARDS}"; ASSUME_YES={str(assume_yes).lower()}; '
                                 + safe_sudo(tmp_path) +
                                 f'systemctl() {{ echo "systemctl $*" >> "{log}"; case "$*" in '
                                 f'*is-active*raspotify*) return 1 ;; *is-active*) return {running} ;; esac; }}; '
                                 'write_asound_conf', stdin)
    return result, conf, (log.read_text().splitlines() if log.exists() else [])


def slave(conf, name):
    """The slave block of one of the shared devices in an asound.conf, as {setting: value}."""
    text = conf.read_text()
    block = text[text.index(f"pcm.{name} {{"):]
    block = block[block.index("slave {") + len("slave {"):block.index("}")]
    return dict(line.split(None, 1) for line in block.strip().splitlines())


def test_the_shared_audio_is_written_for_a_mono_speaker_and_a_stereo_only_microphone(tmp_path):
    # Written for a stereo speaker and a mono microphone whatever the cards took, so neither of
    # these could be opened - and setup gave both a tick.
    result, conf, asked = sound_step(tmp_path, ["MonoSpeaker"], ["StereoMic"])

    assert result.returncode == 0, result.stderr
    speaker, microphone = slave(conf, "shared_out"), slave(conf, "shared_in")
    assert speaker["pcm"] == '"hw:CARD=MonoSpeaker,DEV=0"' and microphone["pcm"] == '"hw:CARD=StereoMic,DEV=0"'
    assert (speaker["channels"], speaker["rate"], speaker["format"]) == ("1", "48000", "S16_LE")
    assert (microphone["channels"], microphone["rate"], microphone["format"]) == ("2", "48000", "S16_LE")
    assert "Speaker MonoSpeaker (mono, 48 kHz), microphone StereoMic (stereo, 48 kHz)" in result.stdout
    # update.sh's own check for a file from before the shorter bursts still finds it Nova's, and new.
    assert "pcm.shared_out" in conf.read_text() and "period_size" in conf.read_text()


def test_the_owners_own_kind_of_cards_get_what_they_had(tmp_path):
    result, conf, asked = sound_step(tmp_path, ["Speaker"], ["Mic"])

    assert result.returncode == 0, result.stderr
    assert slave(conf, "shared_out")["channels"] == "2" and slave(conf, "shared_in")["channels"] == "1"
    assert slave(conf, "shared_out")["rate"] == "48000" and slave(conf, "shared_in")["rate"] == "48000"


def test_a_card_whose_offer_cant_be_read_gets_the_usual_settings_and_a_line_saying_so(tmp_path):
    result, conf, asked = sound_step(tmp_path, ["Broken"], ["Mic"])

    assert result.returncode == 0, result.stderr
    assert (slave(conf, "shared_out")["channels"], slave(conf, "shared_out")["rate"]) == ("2", "48000")
    assert "Couldn't read what Broken takes, so it's set up for 48 kHz stereo, as most speakers take." in result.stdout
    assert "Couldn't read what Mic" not in result.stdout


@pytest.mark.parametrize("speaker_opens, microphone_opens", [(True, True), (False, True), (True, False), (False, False)])
def test_both_are_opened_for_a_second_and_one_which_wont_is_named(tmp_path, speaker_opens, microphone_opens):
    # It gave a tick without opening either.
    result, conf, asked = sound_step(tmp_path, ["Speaker"], ["Mic"], speaker_opens, microphone_opens)

    assert result.returncode == 0, result.stderr
    # Through the shared devices just written, a second each: silence out, and what's heard to nowhere.
    played = [line for line in asked if line.startswith("aplay")]
    recorded = [line for line in asked if line.startswith("arecord")]
    assert len(played) == 1 and "-D plug:shared_out" in played[0] and "-d 1" in played[0] and "/dev/zero" in played[0]
    assert len(recorded) == 1 and "-D plug:shared_in" in recorded[0] and "-d 1" in recorded[0] and "/dev/null" in recorded[0]
    assert ("Both opened, so Nova can use them" in result.stdout) is (speaker_opens and microphone_opens)
    assert ("The speaker, Speaker, wouldn't open" in result.stderr) is not speaker_opens
    assert ("The microphone, Mic, wouldn't open" in result.stderr) is not microphone_opens


def test_nova_running_is_stopped_for_the_try_and_started_again(tmp_path):
    # Running, it holds both open with the settings from before, which the try would only join.
    result, conf, asked = sound_step(tmp_path, ["Speaker"], ["Mic"], nova_running=True)

    assert result.returncode == 0, result.stderr
    order = [line.split()[0] if not line.startswith("systemctl") else line for line in asked
             if not line.startswith("systemctl --user is-active") and "raspotify" not in line]
    assert order == ["systemctl --user stop nova-satellite", "aplay", "arecord", "systemctl --user start nova-satellite"]


def test_nova_not_running_is_left_so(tmp_path):
    result, conf, asked = sound_step(tmp_path, ["Speaker"], ["Mic"])

    assert result.returncode == 0, result.stderr
    assert not any(" stop " in line or " start " in line for line in asked)


# One USB device which is both speaker and microphone - a speakerphone, a headset - is taken for
# both, as ALSA's own default for a USB card is dmix and dsnoop on that one card. Set-up said
# "Couldn't find a USB speaker and microphone - plug them in" with it plugged in, and its first
# check counted the Pi's HDMI as a speaker.

def first_check(tmp_path, playback, capture):
    """Runs a satellite's first check, on Python 3.13, with aplay -l and arecord -l listing the cards given."""
    prefix = bare_brain(tmp_path)
    sound_cards(tmp_path, playback, capture)
    return run_setup(tmp_path, prefix + "check_system")


def test_the_first_check_names_the_speaker_and_microphone_it_found(tmp_path):
    result = first_check(tmp_path, ["Speaker"], ["Mic"])

    assert result.returncode == 0, result.stderr
    assert "✓ Found a speaker, Speaker, and a microphone, Mic" in result.stdout


def test_the_first_check_names_one_device_which_is_both(tmp_path):
    result = first_check(tmp_path, ["Speakerphone"], ["Speakerphone"])

    assert result.returncode == 0, result.stderr
    assert "✓ Found Speakerphone, which is both a speaker and a microphone" in result.stdout


def test_the_pis_hdmi_alone_isnt_taken_for_a_speaker(tmp_path):
    result = first_check(tmp_path, [], ["Mic"])

    assert result.returncode == 0, result.stderr
    assert "Found a speaker" not in result.stdout
    assert "No USB speaker found yet - plug one in before starting Nova ('aplay -l' lists it)." in result.stderr


def test_the_first_check_says_when_there_is_no_microphone(tmp_path):
    result = first_check(tmp_path, ["Speaker"], [])

    assert result.returncode == 0, result.stderr
    assert "No USB microphone found yet - plug one in before starting Nova ('arecord -l' lists it)." in result.stderr


def test_a_speakerphone_alone_is_used_as_the_speaker_and_the_microphone(tmp_path):
    result, conf, asked = sound_step(tmp_path, ["Speakerphone"], ["Speakerphone"])

    assert result.returncode == 0, result.stderr
    assert "Speakerphone is both a speaker and a microphone, so it's used for both." in result.stdout
    speaker, microphone = slave(conf, "shared_out"), slave(conf, "shared_in")
    assert speaker["pcm"] == microphone["pcm"] == '"hw:CARD=Speakerphone,DEV=0"'
    # Each half as it takes it: its microphone offers only 16 kHz.
    assert (speaker["rate"], speaker["channels"]) == ("48000", "2")
    assert (microphone["rate"], microphone["channels"]) == ("16000", "1")


def test_a_microphone_of_its_own_is_still_chosen_over_the_speakers(tmp_path):
    # A headset's microphone isn't the room's, so one on its own is taken first.
    result, conf, asked = sound_step(tmp_path, ["Speakerphone"], ["Speakerphone", "Mic"])

    assert result.returncode == 0, result.stderr
    assert slave(conf, "shared_in")["pcm"] == '"hw:CARD=Mic,DEV=0"'
    assert "used for both" not in result.stdout


@pytest.mark.parametrize("playback, capture, said", [
    ([], ["Mic"], "Couldn't find a USB speaker - plug one in and run this again."),
    (["Speaker"], [], "Couldn't find a USB microphone - plug one in and run this again."),
])
def test_what_is_missing_is_named_and_nothing_is_written(tmp_path, playback, capture, said):
    result, conf, asked = sound_step(tmp_path, playback, capture)

    assert result.returncode == 0, result.stderr
    assert said in result.stderr
    assert not conf.exists()


# Taking a satellite off puts back what was there before Nova, and only that: /etc/asound.conf
# as it was (setup keeps that once, or a marker where there was none), raspotify's apt source
# and key with raspotify, and lingering off only where setup noted switching it on.

MINE = "pcm.!default { type hw card 1 }\n"
NOVAS = "pcm.!default { type asym }\npcm.shared_out { type dmix }\n# period_size 1024\n"


def test_setup_keeps_the_file_from_before_nova_once_and_never_overwrites_it_with_novas(tmp_path):
    # It made a dated copy at every write, the second of them Nova's own.
    first, conf, asked = sound_step(tmp_path, ["Speaker"], ["Mic"], before=MINE)
    assert first.returncode == 0, first.stderr
    # Written again, as a re-run asked to does.
    again, conf, asked = sound_step(tmp_path, ["Speaker"], ["Mic"], assume_yes=False, stdin="y\n\n\n")

    assert again.returncode == 0, again.stderr
    assert "pcm.shared_out" in conf.read_text()
    assert (conf.parent / "asound.conf.before-nova").read_text() == MINE
    assert "the one before is kept as" in first.stdout and "the one before is kept as" not in again.stdout
    assert sorted(path.name for path in conf.parent.iterdir()) == ["asound.conf", "asound.conf.before-nova"]


def test_setup_on_a_pi_with_no_file_before_nova_leaves_a_marker(tmp_path):
    result, conf, asked = sound_step(tmp_path, ["Speaker"], ["Mic"])

    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in conf.parent.iterdir()) == ["asound.conf", "asound.conf.no-file-before-nova"]
    assert "kept as" not in result.stdout


def test_setup_on_an_install_from_before_keeps_no_copy_of_novas_own_file(tmp_path):
    # Its file is Nova's already, so it can't be the one from before Nova.
    result, conf, asked = sound_step(tmp_path, ["Speaker"], ["Mic"], before=NOVAS, assume_yes=False, stdin="y\n\n\n")

    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in conf.parent.iterdir()) == ["asound.conf"]


def audio_files(tmp_path, conf=None, before=None, none=False, backups=()):
    """
    Puts a scratch /etc/asound.conf in the uninstall's own root, with what setup may have kept
    beside it, and a file of the user's own which must survive whatever is chosen.

    Returns:
        The scratch /etc.
    """
    etc = system_root(tmp_path) / "etc"
    if conf is not None:
        (etc / "asound.conf").write_text(conf)
    if before is not None:
        (etc / "asound.conf.before-nova").write_text(before)
    if none:
        (etc / "asound.conf.no-file-before-nova").write_text("# none\n")
    for stamp, text in backups:
        (etc / f"asound.conf.backup.{stamp}").write_text(text)
    (etc / "asound.conf.mine").write_text(MINE)
    return etc


def remaining(etc):
    return sorted(path.name for path in etc.iterdir() if path.name.startswith("asound"))


# The venv, the models and the settings are each asked first, and kept.
KEEP_THE_REST = "n\nn\nn\n"


def test_uninstall_puts_back_the_file_from_before_nova(tmp_path):
    etc = audio_files(tmp_path, conf=NOVAS, before=MINE)

    result, project, log = run_uninstall(tmp_path, "satellite", arguments=(), stdin=KEEP_THE_REST + "y\n")

    assert result.returncode == 0, result.stderr
    assert "Put back as it was before Nova" in result.stdout
    assert (etc / "asound.conf").read_text() == MINE
    assert remaining(etc) == ["asound.conf", "asound.conf.mine"]


def test_uninstall_asks_before_putting_it_back_and_keeps_both_on_no(tmp_path):
    etc = audio_files(tmp_path, conf=NOVAS, before=MINE)

    result, project, log = run_uninstall(tmp_path, "satellite", arguments=(), stdin=KEEP_THE_REST + "n\n")

    assert result.returncode == 0, result.stderr
    assert (etc / "asound.conf").read_text() == NOVAS
    assert remaining(etc) == ["asound.conf", "asound.conf.before-nova", "asound.conf.mine"]


def test_uninstall_on_a_pi_with_no_file_before_nova_offers_to_remove_novas(tmp_path):
    # Nova's was "Left as it is", still pointing ALSA's default at its card, with nothing offered.
    etc = audio_files(tmp_path, conf=NOVAS, none=True)

    result, project, log = run_uninstall(tmp_path, "satellite", arguments=(), stdin=KEEP_THE_REST + "y\n")

    assert result.returncode == 0, result.stderr
    assert result.stdout.rstrip().splitlines()[-3:-2] == ["  ✓ Removed"]
    assert remaining(etc) == ["asound.conf.mine"]


def test_a_file_which_isnt_novas_now_is_left_and_nothing_asked(tmp_path):
    etc = audio_files(tmp_path, conf=MINE + "# changed by hand\n", before=MINE)

    # Nothing typed for the shared audio: a question would take the end of input as no, and say Kept.
    result, project, log = run_uninstall(tmp_path, "satellite", arguments=(), stdin=KEEP_THE_REST)

    assert result.returncode == 0, result.stderr
    assert "Left as it is, as it isn't Nova's now" in result.stdout
    assert remaining(etc) == ["asound.conf", "asound.conf.before-nova", "asound.conf.mine"]


def test_an_install_from_before_is_offered_its_oldest_copy_with_its_date(tmp_path):
    # Its copies were dated, one at each write, and the newest - Nova's own - was offered.
    etc = audio_files(tmp_path, conf=NOVAS, backups=[("20261020093000", MINE), ("20261101120000", NOVAS)])

    result, project, log = run_uninstall(tmp_path, "satellite", arguments=(), stdin=KEEP_THE_REST + "y\n")

    assert result.returncode == 0, result.stderr
    assert (etc / "asound.conf").read_text() == MINE
    assert "asound.conf.backup.20261020093000, from 20 October 2026" in result.stdout
    # The copies are left as they were.
    assert remaining(etc) == ["asound.conf", "asound.conf.backup.20261020093000", "asound.conf.backup.20261101120000",
                              "asound.conf.mine"]


def test_an_install_from_before_whose_oldest_copy_is_novas_is_offered_removal(tmp_path):
    # Its first write found no file, so its oldest copy is Nova's own.
    etc = audio_files(tmp_path, conf=NOVAS, backups=[("20261101120000", NOVAS), ("20261102120000", NOVAS)])

    result, project, log = run_uninstall(tmp_path, "satellite", arguments=(), stdin=KEEP_THE_REST + "y\n")

    assert result.returncode == 0, result.stderr
    assert not (etc / "asound.conf").exists()
    assert remaining(etc) == ["asound.conf.backup.20261101120000", "asound.conf.backup.20261102120000", "asound.conf.mine"]


def raspotify_files(tmp_path):
    """raspotify as setup leaves it, with an apt source and a key of someone else's beside its own."""
    root = system_root(tmp_path)
    for name, text in (("etc/raspotify/conf", 'LIBRESPOT_NAME="Voice-Assistant"\n'),
                       ("etc/apt/sources.list.d/raspotify.list", "deb raspotify\n"),
                       ("etc/apt/sources.list.d/other.list", "deb other\n"),
                       ("usr/share/keyrings/raspotify_key.asc", "key\n"),
                       ("usr/share/keyrings/other.gpg", "key\n")):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def test_raspotify_goes_with_its_apt_source_and_key(tmp_path):
    # They stayed, so every apt update after asked raspotify's site still.
    root = raspotify_files(tmp_path)

    result, project, log = run_uninstall(tmp_path, "satellite", arguments=(), stdin=KEEP_THE_REST + "y\n")

    assert result.returncode == 0, result.stderr
    assert not (root / "etc/apt/sources.list.d/raspotify.list").exists()
    assert not (root / "usr/share/keyrings/raspotify_key.asc").exists()
    assert (root / "etc/apt/sources.list.d/other.list").exists() and (root / "usr/share/keyrings/other.gpg").exists()


def test_raspotify_kept_keeps_its_apt_source_and_key(tmp_path):
    root = raspotify_files(tmp_path)

    result, project, log = run_uninstall(tmp_path, "satellite", arguments=(), stdin=KEEP_THE_REST + "n\n")

    assert result.returncode == 0, result.stderr
    assert (root / "etc/apt/sources.list.d/raspotify.list").exists() and (root / "usr/share/keyrings/raspotify_key.asc").exists()
    assert not any("purge" in line for line in log.read_text().splitlines())


def test_setup_notes_lingering_only_when_it_switched_it_on(tmp_path):
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    (bin_directory / "loginctl").write_text(f'#!/bin/bash\necho "loginctl $*" >> "{tmp_path / "sound.log"}"\n'
                                            '[ "$1" != show-user ] || echo Linger=no\n')
    (bin_directory / "loginctl").chmod(0o755)
    note = tmp_path / "config" / "lingering-by-setup"

    # Setup's own run, which main says it is.
    done = run_setup(tmp_path, safe_sudo(tmp_path) + "SETTING_UP=true; ROLE=satellite; install_service")
    assert done.returncode == 0, done.stderr
    assert note.exists()
    assert "loginctl enable-linger" in (tmp_path / "sound.log").read_text()
    note.unlink()

    # update.sh's own stop, install and start, on a Pi set up before the note, whose lingering
    # is off: it's switched on again, but the update notes nothing.
    text = (SETUP.parent / "update.sh").read_text()
    chosen = text[text.index('if [ "$ROLE" = "brain" ]; then\n    stop_service()'):text.index("# The new code reads the settings")]
    script = tmp_path / "steps.sh"
    script.write_text(chosen + "stop_service\ninstall_service\nstart_service\n")
    updated = run_setup(tmp_path, safe_sudo(tmp_path) + f'ROLE=satellite; source "{script}"')
    assert updated.returncode == 0, updated.stderr
    assert not note.exists()
    # And it is main which says it's setup's run.
    main = SETUP.read_text().split("\nmain() {")[1]
    assert main.index("SETTING_UP=true") < main.index("install_service")


def lingering_note(tmp_path):
    (tmp_path / "config").mkdir(mode=0o700, exist_ok=True)
    (tmp_path / "config" / "lingering-by-setup").write_text("noted\n")


def test_uninstall_switches_lingering_off_where_setup_switched_it_on(tmp_path):
    # It stayed on.
    lingering_note(tmp_path)

    result, project, log = run_uninstall(tmp_path, "satellite", linger=True)

    assert result.returncode == 0, result.stderr
    assert any(line.startswith("loginctl disable-linger ") for line in log.read_text().splitlines())
    assert "Switched off, as Nova's setup switched it on" in result.stdout
    assert not (tmp_path / "config" / "lingering-by-setup").exists()


def test_uninstall_leaves_lingering_which_setup_didnt_note(tmp_path):
    # On before Nova, or switched on by a setup from before the note - which can't be told apart.
    result, project, log = run_uninstall(tmp_path, "satellite", linger=True)

    assert result.returncode == 0, result.stderr
    assert not any("disable-linger" in line for line in log.read_text().splitlines())
    assert "Left on - Nova's setup didn't note switching it on" in result.stdout


def test_uninstall_leaves_lingering_while_another_service_starts_through_it(tmp_path):
    lingering_note(tmp_path)
    wants = tmp_path / "home" / ".config" / "systemd" / "user" / "default.target.wants"
    wants.mkdir(parents=True)
    (wants / "syncthing.service").symlink_to("/usr/lib/systemd/user/syncthing.service")

    result, project, log = run_uninstall(tmp_path, "satellite", linger=True)

    assert result.returncode == 0, result.stderr
    assert not any("disable-linger" in line for line in log.read_text().splitlines())
    assert "Left on, as other services of yours start at boot through it" in result.stdout


def test_uninstall_run_twice_finds_nothing_the_second_time(tmp_path):
    etc = audio_files(tmp_path, conf=NOVAS, before=MINE)
    raspotify_files(tmp_path)
    lingering_note(tmp_path)
    # Everything removed: the venv, the models, the settings, raspotify and Nova's shared audio.
    first, project, log = run_uninstall(tmp_path, "satellite", arguments=(), stdin="y\ny\nyes\ny\ny\n", linger=True)
    assert first.returncode == 0, first.stderr

    again, project, log = run_uninstall(tmp_path, "satellite", arguments=(), fresh=False)

    assert again.returncode == 0, again.stderr
    assert "Kept" not in again.stdout
    assert again.stdout.count("Not there") == 5
    assert "Not installed" in again.stdout and "Not on" in again.stdout
    assert (etc / "asound.conf").read_text() == MINE


# What a program prints is read whole before its first line is taken, or a match looked for:
# under pipefail, a reader which leaves early (head -1, grep -q) ends the writer with a closed
# pipe, and the pipeline counts as failed - which set-up's set -e stops at, or an if takes
# for "no".

def test_lingering_noted_is_switched_off_whatever_loginctl_says_after_it(tmp_path):
    # grep -q left at "Linger=yes" and loginctl died writing the rest, so it was taken for off:
    # "Not on", the note thrown away, and lingering left on.
    lingering_note(tmp_path)

    result, project, log = run_uninstall(tmp_path, "satellite", linger=True, chatty=True)

    assert result.returncode == 0, result.stderr
    assert any(line.startswith("loginctl disable-linger ") for line in log.read_text().splitlines())
    assert "Switched off, as Nova's setup switched it on" in result.stdout


def test_more_sound_cards_than_a_pipe_holds_still_give_the_first(tmp_path):
    # Enough names that the list is still being written when the first is taken.
    speakers = [f"Speaker{number:05}" for number in range(20000)]
    microphones = [f"Mic{number:05}" for number in range(20000)]

    result, conf, asked = sound_step(tmp_path, speakers, microphones)

    assert result.returncode == 0, result.stderr
    assert slave(conf, "shared_out")["pcm"] == '"hw:CARD=Speaker00000,DEV=0"'
    assert slave(conf, "shared_in")["pcm"] == '"hw:CARD=Mic00000,DEV=0"'


def test_a_long_list_of_microphones_beside_the_speakers_own_still_gives_the_first(tmp_path):
    # The speaker's own name is taken out of the list before its first is taken.
    result, conf, asked = sound_step(tmp_path, ["Speakerphone"], ["Speakerphone"] + [f"Zz{number:05}" for number in range(20000)])

    assert result.returncode == 0, result.stderr
    assert slave(conf, "shared_in")["pcm"] == '"hw:CARD=Zz00000,DEV=0"'


def test_once_raspotify_is_in_setup_sends_the_reader_to_the_music_guide_to_sign_it_in():
    # Installing raspotify needs curl, apt and sudo, which no stand-in here gives it, so the
    # step's last line is read rather than run. It named a heading of the README, which is
    # now a page of guides.
    said = [line.strip() for line in SETUP.read_text().splitlines() if "signing in to Spotify once" in line]
    assert said == ["echo \"  It needs signing in to Spotify once - see 'Spotify on a satellite' in the music guide.\""]
