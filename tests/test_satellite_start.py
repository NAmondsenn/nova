"""
Satellite Start Test
Checks what a satellite which can't start says, and where: the sentence names the files this
install keeps its settings and its password in, whichever machine it is. Needs numpy
installed (as it is on the Pi), and is skipped anywhere it isn't.
"""

import pytest

pytest.importorskip("numpy")

import satellite
from voice_assistant.config import ConfigError

# Where a PC keeps them, as its launcher sets NOVA_CONFIG.
PC_SETTINGS = r"C:\Users\someone\AppData\Local\nova\config\config.yaml"
PC_SECRETS = r"C:\Users\someone\AppData\Local\nova\config\.env"


@pytest.fixture
def pc_files(monkeypatch):
    """The settings and the password kept where a PC keeps them, and no password there yet."""
    monkeypatch.setattr(satellite.paths, "CONFIG_FILE", PC_SETTINGS)
    monkeypatch.setattr(satellite.paths, "SECRETS_FILE", PC_SECRETS)
    monkeypatch.delenv("NOVA_BACKEND_TOKEN", raising=False)


def test_a_satellite_with_no_password_names_the_file_this_install_keeps_it_in(pc_files, make_config):
    # It named ~/.config/nova/.env, the Pi's, on a PC and a Mac too - and config.yaml by no path at all.
    with pytest.raises(ConfigError) as refused:
        satellite.Satellite(make_config(backend={"address": "nova:10400"}))
    assert str(refused.value) == f"A satellite needs its password, as NOVA_BACKEND_TOKEN in {PC_SECRETS}"


def test_a_satellite_with_no_address_names_the_settings_file_and_only_what_is_missing(pc_files, make_config,
                                                                                      monkeypatch):
    monkeypatch.setenv("NOVA_BACKEND_TOKEN", "a-password")
    with pytest.raises(ConfigError) as refused:
        satellite.Satellite(make_config(backend={"address": ""}))
    assert str(refused.value) == f"A satellite needs its brain's address, as backend.address in {PC_SETTINGS}"
    # With neither, both are named, each with its file.
    monkeypatch.delenv("NOVA_BACKEND_TOKEN")
    with pytest.raises(ConfigError) as refused:
        satellite.Satellite(make_config(backend={"address": ""}))
    assert str(refused.value) == (f"A satellite needs its brain's address, as backend.address in {PC_SETTINGS}, "
                                  f"and its password, as NOVA_BACKEND_TOKEN in {PC_SECRETS}")
