"""API Key 落盘加密（存储加密；基于 cryptography 库 AES-256-GCM）。

威胁模型：providers.json 落盘内容不得出现 API Key 明文（备份 / 泄露 / 误提交
仓库时密钥不直接暴露）。内存中明文仍存在（适配器调用 API 必需），网络层由
认证网关保护；「查看密钥」需显式调用受认证保护的 reveal 端点并记审计日志。

算法（认证加密 AEAD，不再自研流加密与 MAC 拼接）：
- 使用 ``cryptography.hazmat.primitives.ciphers.aead.AESGCM``（AES-256-GCM）；
- 主密钥为任意口令串的 SHA-256 摘要（32 字节，直接作为 AES-256 密钥）；
- 每条密文独立 12 字节随机 nonce，认证标签由 AESGCM 内置生成并随密文返回；
- AAD 绑定固定用途串 ``dataagent.providers.apikey/v2``，区分密文用途。

密文格式：``enc2$<nonce_hex>$<ciphertext_hex>``（ciphertext 尾部含 16 字节 tag）。
历史 ``enc1$``（旧自研 HMAC-CTR + Encrypt-then-MAC）与非加密明文仍可解密读取，
加载时会自动重加密为 ``enc2$`` 写回；``enc1$`` 旧实现仅保留解密路径供迁移使用。

主密钥来源：``settings.PROVIDERS_ENC_SECRET``（优先），缺省回退
``settings.AUTH_JWT_SECRET``。**更换主密钥后已存密钥将无法解密**（校验失败
即抛错，不静默吞掉），需重新在各供应商配置里填写 Key。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_MAGIC = "enc2"
_LEGACY_MAGIC = "enc1"
_NONCE_BYTES = 12
_AAD = b"dataagent.providers.apikey/v2"

# 以下为 enc1 旧格式参数，仅用于历史密文迁移解密，严禁用于新加密（改则旧密文不可解）
_LEGACY_NONCE_BYTES = 16
_LEGACY_INFO_ENC = b"futurebi.providers.apikey/enc"
_LEGACY_INFO_MAC = b"futurebi.providers.apikey/mac"


def normalize_master(secret: str) -> bytes:
    """把任意长度的口令串归一化为 32 字节主密钥。"""
    return hashlib.sha256(str(secret).encode("utf-8")).digest()


def is_encrypted(value: str) -> bool:
    """判断值是否为已知加密格式（enc2 或旧 enc1）。"""
    text = str(value)
    return text.startswith(_MAGIC + "$") or text.startswith(_LEGACY_MAGIC + "$")


def is_legacy_encrypted(value: str) -> bool:
    """判断值是否为旧 enc1 格式（需重加密迁移到 enc2）。"""
    return str(value).startswith(_LEGACY_MAGIC + "$")


def encrypt_secret(plaintext: str, master: bytes) -> str:
    """用 AES-256-GCM 加密字符串 -> enc2 密文；空串原样返回（无密可加密）。"""
    if not plaintext:
        return ""
    nonce = secrets.token_bytes(_NONCE_BYTES)
    ciphertext = AESGCM(master).encrypt(nonce, plaintext.encode("utf-8"), _AAD)
    return f"{_MAGIC}${nonce.hex()}${ciphertext.hex()}"


def _decrypt_enc2(token: str, master: bytes) -> str:
    parts = token.split("$")
    if len(parts) != 3:
        raise ValueError("API Key 密文格式非法")
    try:
        nonce = bytes.fromhex(parts[1])
        ciphertext = bytes.fromhex(parts[2])
    except ValueError as exc:
        raise ValueError("API Key 密文编码非法") from exc
    if len(nonce) != _NONCE_BYTES:
        raise ValueError("API Key 密文 nonce 长度非法")
    try:
        plain = AESGCM(master).decrypt(nonce, ciphertext, _AAD)
    except InvalidTag as exc:
        raise ValueError("API Key 密文校验失败（主密钥不匹配或数据被篡改）") from exc
    return plain.decode("utf-8")


def _hkdf_sha256_legacy(master: bytes, salt: bytes, info: bytes) -> bytes:
    """旧 enc1 的 HKDF-SHA256（仅迁移解密用，禁止新代码调用）。"""
    prk = hmac.new(salt, master, hashlib.sha256).digest()
    okm = b""
    t = b""
    counter = 1
    while len(okm) < 32:
        t = hmac.new(prk, t + info + bytes([counter]), hashlib.sha256).digest()
        okm += t
        counter += 1
    return okm[:32]


def _decrypt_legacy_enc1(token: str, master: bytes) -> str:
    """解密旧 enc1 密文（仅历史迁移用）；校验失败抛 ValueError。"""
    parts = token.split("$")
    if len(parts) != 4:
        raise ValueError("API Key 旧密文格式非法")
    try:
        nonce = bytes.fromhex(parts[1])
        ciphertext = bytes.fromhex(parts[2])
    except ValueError as exc:
        raise ValueError("API Key 旧密文编码非法") from exc
    if len(nonce) != _LEGACY_NONCE_BYTES:
        raise ValueError("API Key 旧密文 nonce 长度非法")
    mac_key = _hkdf_sha256_legacy(master, nonce, _LEGACY_INFO_MAC)
    expected = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, parts[3]):
        raise ValueError("API Key 密文校验失败（主密钥不匹配或数据被篡改）")
    enc_key = _hkdf_sha256_legacy(master, nonce, _LEGACY_INFO_ENC)
    out = bytearray()
    counter = 0
    while len(out) < len(ciphertext):
        block = hmac.new(enc_key, nonce + counter.to_bytes(4, "big"), hashlib.sha256).digest()
        chunk = ciphertext[len(out) : len(out) + len(block)]
        out += bytes(a ^ b for a, b in zip(chunk, block, strict=False))
        counter += 1
    return bytes(out).decode("utf-8")


def decrypt_secret(token: str, master: bytes) -> str:
    """解密 enc2 / 历史 enc1 密文；非加密格式（历史明文）原样返回；校验失败抛 ValueError。"""
    value = str(token)
    if not value:
        return ""
    if value.startswith(_MAGIC + "$"):
        return _decrypt_enc2(value, master)
    if is_legacy_encrypted(value):
        return _decrypt_legacy_enc1(value, master)
    return value  # 兼容历史明文（加载时自动迁移）


__all__ = [
    "decrypt_secret",
    "encrypt_secret",
    "is_encrypted",
    "is_legacy_encrypted",
    "normalize_master",
]
