# coding=utf-8
"""凭证加密工具"""

import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


def _get_fernet() -> Fernet:
    """构造 Fernet 实例

    CREDENTIAL_ENCRYPTION_KEY 必须是合法的 32 字节 base64 key。
    非法时直接失败,不做任何"兜底派生"——兜底会让配置错误被静默掩盖,
    且派生出的 key 可从源码推出,等于没有加密。
    """
    settings = get_settings()
    raw = settings.CREDENTIAL_ENCRYPTION_KEY
    try:
        return Fernet(raw.encode() if isinstance(raw, str) else raw)
    except (ValueError, TypeError) as e:
        raise RuntimeError(
            "CREDENTIAL_ENCRYPTION_KEY 非法:必须是 32 字节 urlsafe-base64 字符串。"
            "生成方式:python -c \"from cryptography.fernet import Fernet;"
            "print(Fernet.generate_key().decode())\""
        ) from e


def encrypt_credential(credential: dict[str, Any]) -> dict[str, Any]:
    """加密 credential dict,返回可入库的 dict {"enc": "<base64密文>"}"""
    if not credential:
        return {"enc": ""}
    f = _get_fernet()
    plaintext = json.dumps(credential, ensure_ascii=False).encode("utf-8")
    token = f.encrypt(plaintext)
    return {"enc": token.decode("ascii")}


def decrypt_credential(stored: dict[str, Any]) -> dict[str, Any]:
    """解密入库的 dict,返回明文 dict"""
    if not stored or not stored.get("enc"):
        return {}
    f = _get_fernet()
    try:
        plaintext = f.decrypt(stored["enc"].encode("ascii"))
        return json.loads(plaintext)
    except (InvalidToken, json.JSONDecodeError):
        return {}
