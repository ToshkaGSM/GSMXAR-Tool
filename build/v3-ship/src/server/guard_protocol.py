"""MTK Guard v1 offline handshake. Shared by the GUI and the Telegram service."""
import base64
import hashlib
import hmac
import math
import re
import struct
import time
from dataclasses import dataclass

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

if __package__:
    from .guard_public import SERVER_PUBLIC
else:
    from guard_public import SERVER_PUBLIC

TTL = 900
PREFIX = "MTK1."
_CONTEXT = b"MTKClientPro/offline/v1\x00"
_PAYLOAD = struct.Struct(">4sI6s32s")
_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def public_bytes(key):
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _digest(data, size):
    return hashlib.sha256(data).digest()[:size]


def _encode(data):
    return PREFIX + base64.urlsafe_b64encode(data + _digest(data, 4)).decode().rstrip("=")


@dataclass(frozen=True)
class Request:
    blob: str
    created: int
    machine: str
    ephemeral: bytes

    @property
    def id(self):
        return _digest(self.blob.encode(), 12).hex()

    @property
    def label(self):
        return self.id[:8].upper()


def parse_request(blob, server_public=SERVER_PUBLIC):
    if not re.fullmatch(r"MTK1\.[a-zA-Z0-9_-]{67}", blob):
        raise ValueError("Скопируйте запрос MTK1 целиком.")
    payload = base64.urlsafe_b64decode(blob[len(PREFIX):] + "=")[:-4]
    if _encode(payload) != blob:
        raise ValueError("В запросе опечатка. Скопируйте команду ещё раз.")
    pin, created, machine, ephemeral = _PAYLOAD.unpack(payload)
    if pin != _digest(server_public, 4):
        raise ValueError("Ключ Guard не соответствует версии клиента.")
    return Request(blob, created, machine.hex().upper(), ephemeral)


def response_code(key, peer, request, server_public=SERVER_PUBLIC):
    """Both public keys, version, machine tag and time are bound to the response."""
    shared = key.exchange(X25519PublicKey.from_public_bytes(peer))
    derived = HKDF(algorithm=hashes.SHA256(), length=10, salt=None,
                   info=_CONTEXT + server_public + request.blob.encode("ascii")).derive(shared)
    value = int.from_bytes(derived, "big")
    code = "".join(_ALPHABET[(value >> shift) & 31] for shift in range(75, -1, -5))
    return "-".join(code[i:i + 4] for i in range(0, 16, 4))


def normalize_code(text):
    return re.sub(r"[\s-]", "", text).upper().translate(str.maketrans("OIL", "011"))


class Challenge:
    """The ephemeral secret belongs to one open dialog. Never persist it."""
    def __init__(self, hwid, device_key, server_public=SERVER_PUBLIC):
        self._key = X25519PrivateKey.generate()
        self._pin = server_public
        self._end = time.monotonic() + TTL
        tag = hmac.digest(device_key.encode(), _CONTEXT + hwid.encode(), "sha256")[:6]
        payload = _PAYLOAD.pack(_digest(server_public, 4), int(time.time()), tag, public_bytes(self._key))
        self.request = parse_request(_encode(payload), server_public)
        self.attempts = 5

    @property
    def remaining(self):
        return max(0, math.ceil(min(self._end - time.monotonic(),
                                   self.request.created + TTL - time.time()))) if self._key else 0

    def cancel(self):
        self._key = None

    def consume(self, text):
        if not self.remaining:
            self.cancel()
            return False
        code = normalize_code(text)
        if len(code) != 16 or any(ch not in _ALPHABET for ch in code):
            return False
        expected = response_code(self._key, self._pin, self.request, self._pin)
        ok = hmac.compare_digest(code, normalize_code(expected))
        self.attempts -= 1
        if ok or not self.attempts:
            self.cancel()
        return ok
