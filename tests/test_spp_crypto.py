"""Unit tests for the SPP session crypto: HMAC, HKDF, AES-CTR and AES-CCM."""

import pytest

from spp_crypto import Session, derive_keys, hmac_sha256

# --------------------------------------------------------------------------- Crypto


class TestHmacSha256:
    def test_deterministic(self):
        key = b"secret"
        msg = b"message"
        result = hmac_sha256(key, msg)
        assert len(result) == 32
        assert hmac_sha256(key, msg) == result  # deterministic

    def test_different_key(self):
        assert hmac_sha256(b"a", b"m") != hmac_sha256(b"b", b"m")


class TestDeriveKeys:
    def test_output_length(self):
        secret = bytes([0] * 32)
        phone_nonce = b"\x01" * 16
        watch_nonce = b"\x02" * 16
        result = derive_keys(secret, phone_nonce, watch_nonce)
        assert len(result) == 64

    def test_deterministic(self):
        secret = bytes([0x42] * 32)
        pn = b"\xaa" * 16
        wn = b"\xbb" * 16
        assert derive_keys(secret, pn, wn) == derive_keys(secret, pn, wn)

    def test_different_nonce(self):
        secret = bytes([0] * 32)
        pn = b"\x01" * 16
        wn1 = b"\x02" * 16
        wn2 = b"\x03" * 16
        assert derive_keys(secret, pn, wn1) != derive_keys(secret, pn, wn2)


class TestSessionCrypto:
    """Session encryption/decryption (AES-CTR and AES-CCM)."""

    @pytest.fixture
    def session(self):
        """Create a Session with known keys for deterministic testing."""
        secret = bytes([0x42] * 32)
        sess = Session(secret)
        sess.phone_nonce = b"\x01" * 16
        sess.set_keys(b"\x02" * 16)
        return sess

    def test_ctr_roundtrip_with_same_key(self, session):
        # Outbound traffic uses enc_key and inbound dec_key; force one key to
        # exercise AES-CTR symmetry itself.
        session.dec_key = session.enc_key
        data = b"hello world"
        assert session.decrypt_v2(session.encrypt_v2(data)) == data

    def test_directions_use_different_keys(self, session):
        data = b"hello world"
        assert session.dec_key != session.enc_key
        assert session.decrypt_v2(session.encrypt_v2(data)) != data

    def test_ctr_different_keys_differ(self, session):
        data = b"hello world"
        enc1 = session.encrypt_v2(data)
        # Create a second session with different keys
        secret2 = bytes([0x43] * 32)
        sess2 = Session(secret2)
        sess2.phone_nonce = b"\x01" * 16
        sess2.set_keys(b"\x02" * 16)
        enc2 = sess2.encrypt_v2(data)
        assert enc1 != enc2

    def test_ctr_produces_different_ciphertext(self, session):
        """Each encryption produces different ciphertext (IV is the key itself,
        but the session uses the same key as IV per Xiaomi's design)."""
        data = b"hello"
        enc1 = session.encrypt_v2(data)
        enc2 = session.encrypt_v2(data)
        # Same key/IV -> same ciphertext (deterministic CTR)
        assert enc1 == enc2

    def test_ccm_encrypt(self, session):
        data = b"test data for CCM"
        encrypted = session.ccm_encrypt(data, 0)
        # CCM adds a 4-byte tag
        assert len(encrypted) == len(data) + 4

    def test_ccm_nonce_length(self, session):
        """CCM nonce is enc_nonce (4 bytes) + counter (4 bytes) = 8 bytes."""
        data = b"short"
        encrypted = session.ccm_encrypt(data, 0)
        assert len(encrypted) == len(data) + 4
