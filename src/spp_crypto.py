# SPDX-License-Identifier: AGPL-3.0-or-later
"""Session crypto for the SPP v2 handshake.

Port of Gadgetbridge's `XiaomiAuthService`: HKDF-SHA256 over the two nonces gives 64 bytes,
the first 40 of which are the decryption key, the encryption key and their 4-byte nonces.
Traffic is AES-CTR with the key itself as IV; AES-CCM appears only in the phone-info blob
of auth step 3. The handshake that uses this is `xiaomi_client.XiaomiWatch.connect()`.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import struct

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESCCM


def hmac_sha256(key: bytes, msg: bytes) -> bytes:
    return hmac.new(key, msg, hashlib.sha256).digest()


def derive_keys(secret: bytes, phone_nonce: bytes, watch_nonce: bytes) -> bytes:
    """HKDF-SHA256(salt = phone_nonce||watch_nonce, ikm = secret, info = 'miwear-auth', L = 64)."""
    prk = hmac_sha256(phone_nonce + watch_nonce, secret)
    out, t, i = b"", b"", 1
    while len(out) < 64:
        t = hmac_sha256(prk, t + b"miwear-auth" + bytes([i]))
        out += t
        i += 1
    return out[:64]


class Session:
    """Per-connection keys and the two ciphers derived from them."""

    def __init__(self, secret: bytes) -> None:
        self.secret = secret
        self.phone_nonce = secrets.token_bytes(16)
        self.enc_key = self.dec_key = self.enc_nonce = self.dec_nonce = None
        self.encrypted = False

    def set_keys(self, watch_nonce: bytes) -> None:
        k = derive_keys(self.secret, self.phone_nonce, watch_nonce)
        self.dec_key, self.enc_key = k[0:16], k[16:32]
        self.dec_nonce, self.enc_nonce = k[32:36], k[36:40]

    def ccm_encrypt(self, data: bytes, counter: int = 0) -> bytes:
        nonce = self.enc_nonce + struct.pack("<II", 0, counter)
        return AESCCM(self.enc_key, tag_length=4).encrypt(nonce, data, None)

    @staticmethod
    def _ctr(key: bytes, data: bytes) -> bytes:  # Xiaomi uses the key itself as IV, per message
        c = Cipher(algorithms.AES(key), modes.CTR(key)).encryptor()
        return c.update(data) + c.finalize()

    def encrypt_v2(self, data: bytes) -> bytes:
        return self._ctr(self.enc_key, data)

    def decrypt_v2(self, data: bytes) -> bytes:
        return self._ctr(self.dec_key, data)
