"""敏感数据加密工具：Fernet 对称加密（基于 cryptography 库）。

密钥来源优先级：
1. 环境变量 ``MPT_ENCRYPTION_KEY``（Fernet 格式 base64 urlsafe key）
2. 首次启动自动生成 ``storage/secret.key``（权限 600，仅所有者可读写）

⚠️ 加密 key 丢失 = 已加密数据（用户配置快照里的 API 密钥等）无法解密，
需要用户重新填写。部署时请备份 ``storage/secret.key``，或通过环境变量
``MPT_ENCRYPTION_KEY`` 固定密钥（多实例/迁移场景保持一致）。

注意：密钥不要写入 config.toml——config.toml 是明文文件，且 [app] 段的键
会被用户配置覆盖层合并带给所有用户线程。
"""
import os
from pathlib import Path

from app.utils import utils

_KEY_ENV = "MPT_ENCRYPTION_KEY"
_KEY_FILE_NAME = "secret.key"

# Fernet token 的 base64 固定前缀（用于判断存量数据是否已加密）
_FERNET_PREFIX = "gAAAA"

_fernet = None  # 惰性初始化（避免 import 阶段就生成 key 文件）


def _key_file() -> Path:
    return Path(utils.storage_dir(_KEY_FILE_NAME))


def get_fernet():
    """获取 Fernet 实例（惰性初始化，首次调用时确定密钥）。"""
    global _fernet
    if _fernet is not None:
        return _fernet
    from cryptography.fernet import Fernet

    env_key = os.getenv(_KEY_ENV, "").strip()
    if env_key:
        _fernet = Fernet(env_key.encode())
        return _fernet

    path = _key_file()
    if path.exists():
        key = path.read_bytes().strip()
    else:
        key = Fernet.generate_key()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(key + b"\n")
        try:
            os.chmod(path, 0o600)  # 仅所有者可读写（Windows 无实际效果，POSIX 生效）
        except OSError:
            pass
    _fernet = Fernet(key)
    return _fernet


def is_encrypted(value: str) -> bool:
    """粗略判断字符串是否为 Fernet 密文（依据固定前缀，非安全判定）。"""
    return bool(value) and value.startswith(_FERNET_PREFIX)


def encrypt_text(plain: str) -> str:
    """加密字符串，返回可存 TEXT 列的密文（空串原样返回）。"""
    if not plain:
        return plain
    return get_fernet().encrypt(plain.encode("utf-8")).decode("ascii")


def decrypt_text(cipher: str) -> str:
    """解密字符串；密钥错误/损坏时抛 ValueError（由调用方决定兜底）。"""
    return get_fernet().decrypt(cipher.encode("ascii")).decode("utf-8")


def encrypt_dict(payload: dict) -> str:
    """序列化并加密整个字典（用于 user_configs.config_json）。"""
    import json

    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    return get_fernet().encrypt(serialized.encode("utf-8")).decode("ascii")


def decrypt_dict(cipher: str) -> dict | None:
    """解密并解析配置快照；失败返回 None（调用方按旧明文兼容）。"""
    import json

    try:
        text = get_fernet().decrypt(cipher.encode("ascii")).decode("utf-8")
        payload = json.loads(text)
    except Exception:  # noqa: BLE001 - 密钥不匹配/数据损坏统一走明文兼容
        return None
    return payload if isinstance(payload, dict) else None
