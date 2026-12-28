"""providers.crypto：AESGCM 加解密、篡改拒绝与旧 enc1 迁移测试。"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets

import pytest

from providers.crypto import (
    decrypt_secret,
    encrypt_secret,
    is_encrypted,
    is_legacy_encrypted,
    normalize_master,
)
from providers.store import ProviderStore


def _make_legacy_enc1(plaintext: str, secret: str) -> str:
    """独立按旧算法构造 enc1 密文夹具（不调用 crypto 私有函数，防自证循环）。"""
    master = hashlib.sha256(secret.encode("utf-8")).digest()
    nonce = secrets.token_bytes(16)

    def hkdf(info: bytes) -> bytes:
        prk = hmac.new(nonce, master, hashlib.sha256).digest()
        out = b""
        t = b""
        counter = 1
        while len(out) < 32:
            t = hmac.new(prk, t + info + bytes([counter]), hashlib.sha256).digest()
            out += t
            counter += 1
        return out[:32]

    enc_key = hkdf(b"futurebi.providers.apikey/enc")
    mac_key = hkdf(b"futurebi.providers.apikey/mac")
    data = plaintext.encode("utf-8")
    stream = b"".join(
        hmac.new(enc_key, nonce + i.to_bytes(4, "big"), hashlib.sha256).digest()
        for i in range((len(data) + 31) // 32)
    )
    ciphertext = bytes(a ^ b for a, b in zip(data, stream, strict=False))
    tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).hexdigest()
    return f"enc1${nonce.hex()}${ciphertext.hex()}${tag}"


def test_encrypt_decrypt_roundtrip():
    master = normalize_master("test-master-secret")
    token = encrypt_secret("sk-live-123456", master)
    assert token.startswith("enc2$")
    assert "sk-live-123456" not in token
    assert is_encrypted(token) and not is_legacy_encrypted(token)
    assert decrypt_secret(token, master) == "sk-live-123456"


def test_encrypt_random_nonce_produces_distinct_ciphertext():
    master = normalize_master("test-master-secret")
    assert encrypt_secret("same-key", master) != encrypt_secret("same-key", master)


def test_wrong_master_and_tamper_rejected():
    master = normalize_master("right-secret")
    other = normalize_master("wrong-secret")
    token = encrypt_secret("sk-sensitive", master)
    with pytest.raises(ValueError, match="校验失败"):
        decrypt_secret(token, other)

    nonce_hex, ct_hex = token.split("$")[1:]
    raw_ct = bytearray.fromhex(ct_hex)
    raw_ct[0] ^= 1  # 翻转密文首字节
    forged = f"enc2${nonce_hex}${bytes(raw_ct).hex()}"
    with pytest.raises(ValueError, match="校验失败"):
        decrypt_secret(forged, master)


def test_plaintext_and_empty_passthrough():
    master = normalize_master("m")
    assert encrypt_secret("", master) == ""
    assert decrypt_secret("", master) == ""
    assert decrypt_secret("plain-key", master) == "plain-key"
    assert not is_encrypted("plain-key")


def test_legacy_enc1_decrypts_and_store_migrates_to_enc2(tmp_path, monkeypatch):
    from config import settings

    secret = "master-for-legacy"
    monkeypatch.setattr(settings, "PROVIDERS_ENC_SECRET", secret)
    master = normalize_master(secret)
    legacy_token = _make_legacy_enc1("sk-old-key-999", secret)
    assert decrypt_secret(legacy_token, master) == "sk-old-key-999"
    assert is_encrypted(legacy_token) and is_legacy_encrypted(legacy_token)

    path = tmp_path / "providers.json"
    path.write_text(
        json.dumps(
            [
                {
                    "id": "p_old",
                    "name": "Old",
                    "is_preset": False,
                    "enabled": True,
                    "base_url": "https://old/v1",
                    "api_key": legacy_token,
                    "protocol": "openai_chat",
                    "models": [],
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    store = ProviderStore(path)
    assert store.reveal_key("p_old") == "sk-old-key-999"
    raw = path.read_text(encoding="utf-8")
    assert "enc2$" in raw and "enc1$" not in raw and "sk-old-key-999" not in raw
