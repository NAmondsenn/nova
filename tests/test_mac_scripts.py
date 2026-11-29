"""
Mac Scripts Test
Checks, by reading them as text (nothing here can run macOS's tools), that install.sh needs
python.org's Python 3.13, builds Nova.app only when what it's built from changed and signs it
ad hoc, writes the two LaunchAgents with --logon in the first alone, and never touches the
password or the logon choice; that deploy_mac.sh stops when the Mac can't be reached, sends
only the brain's commit and starts Nova again only if it was running; that check_app.sh only
looks; that Nova.app's Info.plist names Nova and asks for the microphone; that the Mac's
packages are pinned; and that install.sh is written for the Mac's bash 3.2. The real proof
is the first deploy on the Mac.
"""

import importlib.machinery
import importlib.util
import os
import plistlib
import re
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAC = os.path.join(ROOT, "scripts", "mac")
INSTALL = os.path.join(MAC, "install.sh")
CHECK_APP = os.path.join(MAC, "check_app.sh")
DEPLOY = os.path.join(ROOT, "scripts", "deploy_mac.sh")
REQUIREMENTS = os.path.join(ROOT, "requirements-mac.txt")


def load_launcher():
    """Imports scripts/mac/launcher.py by its path."""
    loader = importlib.machinery.SourceFileLoader("mac_launcher", os.path.join(MAC, "launcher.py"))
    spec = importlib.util.spec_from_loader("mac_launcher", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def read(path: str) -> str:
    with open(path, encoding="ascii") as file:
        return file.read()


def code(path: str) -> str:
    """A shell script's text with its comment lines left out."""
    return "\n".join(line for line in read(path).splitlines() if not line.lstrip().startswith("#"))


def function(script: str, name: str) -> str:
    """The body of a shell function in a script."""
    return re.search(r"^" + name + r"\(\) \{\n(.*?)\n\}$", script, re.MULTILINE | re.DOTALL).group(1)


def deploy_remote() -> str:
    """The script deploy_mac.sh runs on the Mac, as written between its MAC marks."""
    return re.search(r"<<'MAC'\n(.*?)\nMAC\n", read(DEPLOY), re.DOTALL).group(1)


def agent(label: str) -> str:
    """The LaunchAgent plist install.sh writes for this label, between its marks."""
    found = re.findall(r"<<PLIST\n(.*?)\nPLIST\n", read(INSTALL), re.DOTALL)
    found = [text for text in found if f"<string>{label}</string>" in text]
    assert len(found) == 1
    return found[0]


def test_install_needs_python_3_13_from_python_org():
    script = code(INSTALL)
    assert "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13" in script
    refusal = script.index("Python 3.13")
    assert refusal < script.index("rsync")
    assert "-m venv" in script
    # Apple's own Python is never used.
    assert "/usr/bin/python3" not in script


def test_install_rebuilds_nova_app_only_when_its_sources_change():
    script = code(INSTALL)
    for name in ("nova_launcher.swift", "Info.plist", "icons/Nova.iconset"):
        assert name in script
        assert os.path.exists(os.path.join(MAC, *name.split("/")))
    assert '"$venv/nova-app.sha256"' in script
    # The mark is compared before anything is built, and written only once the new app is in
    # place, which happens only once it's built and signed.
    assert re.search(r'^if \[ "\$app_hash" = "\$\(cat "\$app_mark".*\] && \[ -x "\$nova" \]; then\n'
                     r'\s*echo "Nova.app is as', script, re.MULTILINE)
    assert re.search(r"if make_bundle compile_nova && place_bundle; then\n\s*printf '%s\\n' \"\$app_hash\" > \"\$app_mark\"",
                     script)
    assert script.count('> "$app_mark"') == 1
    assert "swiftc -O" in function(script, "compile_nova")
    # Built in Swift 5's language mode, as Task 0's draft was proven, whatever swiftc's default.
    assert "-swift-version 5" in function(script, "compile_nova")
    placed = function(script, "place_bundle")
    assert placed.index('mv "$bundle" "$bundle.old"') < placed.index('mv "$build/Nova.app" "$bundle"')
    assert "iconutil -c icns" in script
    # Without the Command Line Tools: an earlier Nova is kept, else a shell-script Nova.
    assert "xcode-select -p" in script
    assert 'exec "$venv/bin/python3"' in read(INSTALL)


def test_a_failed_swift_build_on_a_first_install_leaves_the_script_nova():
    script = code(INSTALL)
    failed = re.search(r"if make_bundle compile_nova && place_bundle; then\n.*?\n    else\n(.*?)\n    fi\n", script,
                       re.DOTALL).group(1)
    assert 'if [ ! -x "$nova" ]' in failed
    assert failed.index('build=$(mktemp -d') < failed.index("make_bundle script_nova && place_bundle")
    # No mark, so the next install tries Swift again.
    assert "app_mark" not in failed


def test_a_bundle_which_cant_be_moved_into_place_puts_the_old_one_back():
    placed = function(code(INSTALL), "place_bundle")
    back = re.search(r'if ! mv "\$build/Nova.app" "\$bundle"; then\n(.*?)\n    fi', placed, re.DOTALL).group(1)
    assert 'mv "$bundle.old" "$bundle"' in back and "return 1" in back


def test_the_swift_launcher_keeps_to_task_0s_draft():
    swift = read(os.path.join(MAC, "nova_launcher.swift"))
    # No mutable top-level state read from a function, and no stderr global.
    assert not re.search(r"^var arguments", swift, re.MULTILINE)
    assert "func fallback(_ arguments: [String], _ why: String)" in swift
    assert "stderr" not in swift and "fputs" not in swift
    assert 'perror("execv")' in swift


def test_the_swift_fallback_says_why_before_it_runs_python3():
    swift = read(os.path.join(MAC, "nova_launcher.swift"))
    body = swift[swift.index("func fallback("):]
    body = body[:body.index("\n}\n")]
    # One line on stderr, unbuffered, so it reaches satellite-stderr.log even though execv
    # replaces the process (print's buffer would be lost with it).
    assert body.index("FileHandle.standardError.write") < body.index("execv(")
    # Every way to the fallback says which step failed.
    calls = re.findall(r"fallback\(arguments(.*?)\)\s*}", swift)
    assert len(calls) == 4 and all(call.startswith(", ") for call in calls), calls


def test_no_grep_q_under_pipefail():
    # grep -q ends at its first match, which can kill what writes to it with SIGPIPE.
    for path in (INSTALL, DEPLOY, CHECK_APP):
        assert "grep -q" not in code(path)


def test_the_agents_are_written_without_heredocs_in_command_substitution():
    # bash 3.2 misparses some heredocs inside $(...).
    script = read(INSTALL)
    assert "$(cat <<" not in script
    for name in ("write_logon_plist", "write_start_plist"):
        assert 'cat > "$1" <<PLIST' in function(code(INSTALL), name)


def test_install_signs_the_app_ad_hoc():
    made = function(code(INSTALL), "make_bundle")
    assert made.index('"$executable" "$build/Nova.app/Contents/MacOS/Nova"') < made.index(
        'codesign --force --sign - "$build/Nova.app"')


def test_both_agents_and_logon_only_on_the_first():
    logon = plistlib.loads(agent("uk.amondsen.nova").replace("$launcher", "L").replace("$nova", "N").encode())
    start = plistlib.loads(agent("uk.amondsen.nova.start").replace("$launcher", "L").replace("$nova", "N").encode())
    assert logon["Label"] == "uk.amondsen.nova"
    assert start["Label"] == "uk.amondsen.nova.start"
    assert logon["ProgramArguments"] == ["N", "L", "--logon"]
    assert start["ProgramArguments"] == ["N", "L"]
    assert logon["RunAtLoad"] is True
    assert logon["KeepAlive"] == {"SuccessfulExit": False}
    # SuccessfulExit implies RunAtLoad, which would start the deploy's agent at every login
    # beside the logon one, whatever "Start at login" says - so it has neither.
    assert "RunAtLoad" not in start and "KeepAlive" not in start
    for plist in (logon, start):
        assert plist["LimitLoadToSessionType"] == "Aqua"
        assert plist["ProcessType"] == "Interactive"
    script = code(INSTALL)
    # Written only when it differs, and loaded only when launchd hasn't it.
    assert "cmp -s" in script
    assert 'launchctl print "gui/$uid/$label"' in script
    assert 'launchctl bootstrap "gui/$uid"' in script


def test_install_never_touches_env_or_the_logon_mark():
    script = code(INSTALL)
    assert "no_logon_start" not in script
    # It says where the password goes, and never writes it.
    assert not re.search(r">\s*\"?\$config/\.env", script)
    assert '"$config/.env"' in script
    for starting in ("kickstart", "pkill", "kill "):
        assert starting not in script
    # The settings are written only if there are none.
    assert re.search(r'if \[ ! -f "\$settings" \]', script)


def test_the_settings_install_writes_are_ones_nova_accepts(tmp_path):
    from voice_assistant.config import Config

    written = re.search(r"<<'YAML'\n(.*?)\nYAML\n", read(INSTALL), re.DOTALL).group(1)
    (tmp_path / "config.yaml").write_text(written + "\n")
    section = Config(path=str(tmp_path / "config.yaml")).section
    assert section("backend")["address"] == "nova:10400"
    assert section("backend")["satellite"] == "mac"
    assert section("satellite")["trigger"] == "push_to_talk"


def test_install_pins_the_echo_cancellers_library():
    script = code(INSTALL)
    assert "https://conda.anaconda.org/conda-forge/osx-arm64/speexdsp-1.2.1-" in script
    assert re.search(r'speex_package_hash="[0-9a-f]{64}"', script)
    assert re.search(r'speex_hash="[0-9a-f]{64}"', script)
    assert "unpack_library.py" in script
    assert "lib/libspeexdsp.1.dylib" in script


def test_deploy_stops_when_the_mac_cant_be_reached():
    script = code(DEPLOY)
    reached = script.index("ssh -o BatchMode=yes -o ConnectTimeout=5 mac true")
    said = script.index("The Mac can't be reached (asleep, or off Tailscale), so nothing was deployed.")
    assert reached < said < script.index("git -C \"$repo\" archive")
    assert "exit 1" in script[said:said + 200]


def test_deploy_starts_only_what_was_running():
    script = deploy_remote()
    noted = max(script.index("was_running="), script.index("first_install="))
    assert noted < script.index("pkill -TERM")
    assert noted < script.index("install.sh")
    assert "pgrep -f" in script[:noted]
    started = script.index('launchctl kickstart "gui/$uid/uk.amondsen.nova.start"')
    env_check = script.index('-f "$base/config/.env"')
    assert script.index('"$was_running" = yes') < env_check < started
    assert script.count("kickstart") == 1
    # A kickstart which fails opens Nova.app instead.
    assert started < script.index('open "$HOME/Applications/Nova.app"')
    assert "Nova wasn't running, so it is left stopped" in script
    # Up to 15 seconds for the launchers to end, then, for anything left, more than the
    # launcher's own wait for its satellite.
    assert re.search(r"-lt 30", script) and "sleep 0.5" in script
    second = int(re.findall(r'-lt (\d+) \]; do sleep 0\.5', script)[1])
    assert second * 0.5 > load_launcher().STOP_WAIT


def test_an_install_which_fails_says_nova_was_stopped():
    script = deploy_remote()
    failed = re.search(r'if ! bash "\$src/scripts/mac/install.sh" --source "\$src"; then\n(.*?)\n\s*exit 1\n\s*fi',
                       script, re.DOTALL)
    assert failed and "stopped" in failed.group(1)


def deploy_patterns(nova: str, app: str) -> tuple:
    """The deploy's patterns for all of Nova's processes and for its launchers, as bash makes them."""
    script = deploy_remote()
    lines = [line for line in script.splitlines() if line.startswith(("pattern=", "launchers="))]
    assert len(lines) == 2
    made = subprocess.run(["bash", "-c", "\n".join(lines) + '\nprintf "%s\\n" "$pattern" "$launchers"'],
                          env={"nova": nova, "app": app, "PATH": os.environ["PATH"]},
                          capture_output=True, text=True, check=True).stdout.splitlines()
    return made[0], made[1]


def test_the_deploy_stops_a_nova_opened_by_hand():
    # Opened from Finder, Nova.app's executable runs with no arguments (or an older macOS's
    # -psn_ one) and is the launcher itself.
    nova = "/Users/u/Applications/Nova.app/Contents/MacOS/Nova"
    app = "/Users/u/Library/Application Support/Nova/app"
    everything, launchers = deploy_patterns(nova, app)
    for line in (nova, nova + " -psn_0_12345", f"{nova} {app}/scripts/mac/launcher.py --logon",
                 f"{nova} {app}/scripts/mac/launcher.py"):
        assert re.search(launchers, line), line
        assert re.search(everything, line), line
    for line in (f"{nova} {app}/satellite.py",
                 f"/Library/Frameworks/Python.framework/Versions/3.13/Resources/Python.app/Contents/MacOS/Python {app}/satellite.py"):
        assert not re.search(launchers, line), line
        assert re.search(everything, line), line
    for line in ("bash -s -- 0123", f"{nova}-other", "/usr/bin/vim notes.txt"):
        assert not re.search(everything, line), line


def test_deploy_sends_only_the_brains_commit():
    script = code(DEPLOY)
    assert "ssh nova 'sudo -n -u nova git -C /home/nova/Home-Assistant rev-parse HEAD'" in script
    assert 'cat-file -e "${commit}^{commit}"' in script
    assert 'archive --format=tar -o "$work/nova.tar" "$commit"' in script
    assert "mac:/tmp/nova-deploy.tar" in script
    assert 'install.sh" --source' in deploy_remote()
    assert '> "$app/COMMIT"' in deploy_remote()


def test_check_app_only_looks():
    script = code(CHECK_APP)
    for name in ("pgrep", "launchctl print", "codesign -dv", "no_logon_start", "COMMIT", "--version"):
        assert name in script
    for changing in ("rm ", "mv ", "cp ", "kill", "bootstrap", "bootout", "kickstart", "pip install", "tee", "mkdir",
                     "touch", "codesign --sign", "defaults write"):
        assert changing not in script
    # No output goes anywhere but the screen.
    assert not re.search(r">\s*(?!&|/dev/null)", script.replace("2>&1", ""))


def test_the_plist_names_nova_and_asks_for_the_microphone():
    with open(os.path.join(MAC, "Info.plist"), "rb") as file:
        plist = plistlib.load(file)
    assert plist["CFBundleIdentifier"] == "uk.amondsen.nova"
    assert plist["CFBundleName"] == plist["CFBundleExecutable"] == "Nova"
    assert plist["CFBundleIconFile"] == "Nova"
    assert plist["LSUIElement"] is True
    assert plist["LSMinimumSystemVersion"] == "13.0"
    assert plist["NSMicrophoneUsageDescription"] == "Nova listens when you press its shortcut."
    assert plist["NSAppleEventsUsageDescription"] == (
        "Nova asks System Events to shut down or restart the Mac when you tell it to.")
    assert plist["CFBundlePackageType"] == "APPL"


def test_the_launcher_runs_the_venv_and_opens_with_no_arguments():
    swift = read(os.path.join(MAC, "nova_launcher.swift"))
    assert "Library/Application Support/Nova/app/venv" in swift
    assert '"/pyvenv.cfg"' in swift
    assert '"/Python"' in swift
    assert '"PYTHONEXECUTABLE"' in swift
    assert '"Py_BytesMain"' in swift
    assert '"-psn_"' in swift
    assert '"/scripts/mac/launcher.py"' in swift and '"--open"' in swift
    assert "execv(" in swift


def test_the_mac_requirements_are_pinned():
    lines = [line for line in read(REQUIREMENTS).splitlines() if line and not line.startswith("#")]
    pins = dict(line.split("==") for line in lines)
    assert all(re.fullmatch(r"[A-Za-z0-9_.-]+==[0-9][0-9A-Za-z.!]*", line) for line in lines)
    objc = {name: version for name, version in pins.items() if name.startswith("pyobjc-")}
    assert len(set(objc.values())) == 1
    for name in ("pyobjc-core", "pyobjc-framework-Cocoa", "pyobjc-framework-Quartz",
                 "pyobjc-framework-LocalAuthentication", "pyobjc-framework-MediaPlayer",
                 "pyobjc-framework-ApplicationServices"):
        assert name in objc
    # The computer's audio stack, at the PC's versions.
    pc = dict(line.split("==") for line in read(os.path.join(ROOT, "requirements-pc.txt")).splitlines()
              if line and not line.startswith("#"))
    for name in ("cffi", "numpy", "pycparser", "python-dotenv", "PyYAML", "sounddevice", "soundfile", "soxr",
                 "typing_extensions", "zstandard"):
        assert pins[name] == pc[name]


@pytest.mark.parametrize("path", [INSTALL, DEPLOY, CHECK_APP])
def test_install_is_bash_3_2(path):
    # The Mac's own bash is 3.2, which has none of these.
    script = code(path)
    for newer in ("declare -A", "mapfile", "readarray", "${", "&>>", "|&", "coproc"):
        if newer == "${":
            assert not re.search(r"\$\{\w+(,,|\^\^|,|\^)\}", script)
            assert not re.search(r"\$\{\w+@[QEPAa]\}", script)
        else:
            assert newer not in script
