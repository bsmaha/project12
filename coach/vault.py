"""The member's provider key, encrypted at rest. Adapted from Mostrava (bsmaha/tutorial-studio @ee7244e):
`Secret` from providers/ai/credentials.py, and the AES-256-GCM-with-associated-data blob from shared/vault.py.

Mostrava seals to a public key because a separate runner process makes the calls. Project12 makes the call inside the
web request, so the same process must decrypt; a public-key split would add a key pair without separating anything.
What stays: the encryption secret lives only in the env file (P12_COACH_SECRET), not in the database, so a database
dump or backup alone cannot reveal keys; each blob is bound to its owner through the associated data, so it cannot be
copied onto another account; nothing here ever puts a key or plaintext into an error message."""
import base64
import binascii
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings

MAGIC = b"P12K1"


class VaultError(Exception):
    """Encryption is not configured, or a blob could not be opened. Never contains key material."""


class Secret:
    """A string that does not print (Mostrava providers/ai/credentials.py)."""

    __slots__ = ("_v",)

    def __init__(self, value):
        self._v = value

    def reveal(self):
        return self._v

    def __repr__(self):
        return "Secret(****)"

    __str__ = __repr__


def _key():
    raw = settings.COACH_SECRET or ""
    try:
        key = base64.b64decode(raw, validate=True) if raw else b""
    except (binascii.Error, ValueError):
        key = b""
    if len(key) != 32:
        raise VaultError("The AI Coach is not set up on this server yet.")
    return key


def configured():
    try:
        _key()
        return True
    except VaultError:
        return False


def _aad(user_id, purpose):
    return f"project12/{purpose}/v1/user:{user_id}".encode()


def seal(user_id, api_key, purpose="coach-key"):
    """`purpose` keeps one kind of secret from being opened as another: photos.drive has its own."""
    nonce = os.urandom(12)
    return MAGIC + nonce + AESGCM(_key()).encrypt(nonce, api_key.encode(), _aad(user_id, purpose))


def unseal(user_id, blob, purpose="coach-key"):
    blob = bytes(blob or b"")
    if not blob.startswith(MAGIC) or len(blob) < len(MAGIC) + 12 + 16:
        raise VaultError("No saved key.")
    try:
        return Secret(AESGCM(_key()).decrypt(blob[5:17], blob[17:], _aad(user_id, purpose)).decode())
    except (InvalidTag, ValueError):
        raise VaultError("The saved key can't be opened. Remove it and add it again.") from None
