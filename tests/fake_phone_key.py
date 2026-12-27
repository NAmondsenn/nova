"""
The phone's half of a drive, for the tests: a real P-256 key, which on a phone is in its secure chip and
signs only just after his fingerprint, and a Driving with a phone already on an unlocked drive.
"""

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from voice_assistant.driving import Driving


class PhoneKey:
    """What the phone keeps in its secure chip, which signs only after his fingerprint."""

    def __init__(self, name="phone", curve=None):
        self.name = name
        self._key = ec.generate_private_key(curve or ec.SECP256R1())
        self.spki = self._key.public_key().public_bytes(serialization.Encoding.DER,
                                                        serialization.PublicFormat.SubjectPublicKeyInfo)

    def sign(self, challenge, how="car", name=None):
        signed = b"nova-drive|" + (name or self.name).encode() + b"|" + how.encode() + b"|" + challenge
        return self._key.sign(signed, ec.ECDSA(hashes.SHA256()))

    def unlock(self, driving, how="car"):
        """Unlocks big things on the drive it's on, as his fingerprint does."""
        return driving.start(self.name, how, self.sign(driving.challenge(self.name), how))


def on_an_unlocked_drive(folder, name="phone", **kwargs):
    """A Driving whose phone is on a drive with big things unlocked, its files in a folder."""
    driving = Driving(str(folder / "driving_keys.json"), on_a_drive=lambda satellite: satellite == name,
                      stop_minutes=lambda: 15, **kwargs)
    key = PhoneKey(name)
    driving.add_key(name, key.spki)
    driving.begin(name)
    assert key.unlock(driving)
    return driving
