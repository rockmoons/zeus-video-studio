"""SQLite 数据访问层：用户、用户配置、API Token、平台设置。

数据库文件位于 ``storage/mpt.db``。所有写操作使用单连接串行化（``RLock``），
避免 Streamlit 多会话与 API 线程并发写 SQLite 时出现锁竞争；读操作也走同一
连接，保证简单可靠（单机部署规模下足够）。
"""

import hashlib
import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any

from loguru import logger

from app.utils import utils

_DB_PATH: str | None = None
_db_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    last_login_at REAL
);

CREATE TABLE IF NOT EXISTS user_configs (
    user_id INTEGER PRIMARY KEY,
    config_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS api_tokens (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS publish_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    task_id TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL,
    account TEXT NOT NULL,
    material_path TEXT NOT NULL,
    material_name TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT NOT NULL DEFAULT '',
    task_log TEXT NOT NULL DEFAULT '',
    screenshot_path TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    retry_count INTEGER NOT NULL DEFAULT 0,
    is_scheduled INTEGER NOT NULL DEFAULT 0,
    schedule_at TEXT NOT NULL DEFAULT '',
    tid INTEGER,
    is_draft INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_publish_records_user ON publish_records(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_publish_records_task ON publish_records(task_id);
CREATE INDEX IF NOT EXISTS idx_publish_records_status ON publish_records(status);

CREATE TABLE IF NOT EXISTS scheduled_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    task_id TEXT NOT NULL DEFAULT '',
    platform TEXT NOT NULL,
    account TEXT NOT NULL,
    material_path TEXT NOT NULL,
    material_name TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    run_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    last_error TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    tid INTEGER,
    is_draft INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_scheduled_tasks_user ON scheduled_tasks(user_id);
CREATE INDEX IF NOT EXISTS idx_scheduled_tasks_status ON scheduled_tasks(status);

CREATE TABLE IF NOT EXISTS cover_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    task_id TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'cover',
    path TEXT NOT NULL,
    thumb_path TEXT NOT NULL DEFAULT '',
    prompt TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL DEFAULT 't2i',
    aspect TEXT NOT NULL DEFAULT '3:4',
    source_title TEXT NOT NULL DEFAULT '',
    used_at REAL,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cover_assets_user ON cover_assets(user_id, created_at);
"""


def _migrate(connection: sqlite3.Connection) -> None:
    """轻量迁移：为历史表补充新增列（幂等，重复调用安全）。

    129 的建表是 CREATE TABLE IF NOT EXISTS，已存在的表不会自动加新列，
    因此所有“给既有表加列”的变更必须在此登记。
    """
    # publish_records.cover_path：发布时记录使用的封面（可追溯 + 重试用原封面）
    record_cols = {r[1] for r in connection.execute("PRAGMA table_info(publish_records)")}
    if "cover_path" not in record_cols:
        connection.execute(
            "ALTER TABLE publish_records ADD COLUMN cover_path TEXT NOT NULL DEFAULT ''"
        )
    # 2+1+1 三封面：cover_landscape_path（16:9 抖音横封面）、cover_43_path（4:3 视频号横封面）
    if "cover_landscape_path" not in record_cols:
        connection.execute(
            "ALTER TABLE publish_records ADD COLUMN cover_landscape_path TEXT NOT NULL DEFAULT ''"
        )
    if "cover_43_path" not in record_cols:
        connection.execute(
            "ALTER TABLE publish_records ADD COLUMN cover_43_path TEXT NOT NULL DEFAULT ''"
        )
    # scheduled_tasks：定时发布沿用三封面 + 视频比例（主规格选择用）
    schedule_cols = {r[1] for r in connection.execute("PRAGMA table_info(scheduled_tasks)")}
    for col in ("cover_path", "cover_landscape_path", "cover_43_path", "video_aspect"):
        if col not in schedule_cols:
            connection.execute(
                f"ALTER TABLE scheduled_tasks ADD COLUMN {col} TEXT NOT NULL DEFAULT ''"
            )
    # api_tokens.token_hash：登录 token 不再明文落库（泄库也不泄露有效 token）。
    # 存量明文 token 行迁移为哈希，同时把 token 列替换为哈希（清掉明文），
    # 幂等：token == token_hash 的行跳过。
    token_cols = {r[1] for r in connection.execute("PRAGMA table_info(api_tokens)")}
    if "token_hash" not in token_cols:
        connection.execute(
            "ALTER TABLE api_tokens ADD COLUMN token_hash TEXT NOT NULL DEFAULT ''"
        )
    rows = connection.execute(
        "SELECT token, token_hash FROM api_tokens"
    ).fetchall()
    for row in rows:
        raw = row["token"] or ""
        digest = row["token_hash"] or (
            hashlib.sha256(raw.encode("utf-8")).hexdigest() if raw else ""
        )
        if digest and row["token"] != digest:
            connection.execute(
                "UPDATE api_tokens SET token=?, token_hash=? WHERE token=?",
                (digest, digest, row["token"]),
            )
    # users.must_change_password：引导管理员（admin/admin123）强制首次改密
    user_cols = {r[1] for r in connection.execute("PRAGMA table_info(users)")}
    if "must_change_password" not in user_cols:
        connection.execute(
            "ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0"
        )


def db_path() -> str:
    """返回 SQLite 数据库文件路径（首次调用时确定并建目录）。"""
    global _DB_PATH
    if _DB_PATH is None:
        _DB_PATH = os.path.join(utils.storage_dir("", create=True), "mpt.db")
    return _DB_PATH


def get_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(db_path(), check_same_thread=False)
    connection.row_factory = sqlite3.Row
    return connection


@contextmanager
def db_session():
    """事务化数据库会话：成功提交、异常回滚、始终关闭。"""
    with _db_lock:
        connection = get_connection()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()


def init_db() -> None:
    """建表；幂等，可安全重复调用。"""
    with db_session() as connection:
        connection.executescript(SCHEMA)
        _migrate(connection)
    logger.info(f"database ready: {db_path()}")


# -----------------------------------------------------------------------------
# 用户配置（每用户一份完整配置快照）
# -----------------------------------------------------------------------------


def load_user_config(user_id: int) -> dict[str, Any] | None:
    """读取用户配置快照；密文自动解密，旧明文行兼容解析并自动重存为密文。"""
    from app.services import security

    with db_session() as connection:
        row = connection.execute(
            "SELECT config_json FROM user_configs WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    if row is None:
        return None
    raw = row["config_json"] or ""
    if security.is_encrypted(raw):
        payload = security.decrypt_dict(raw)
        if payload is not None:
            return payload
        # 密文无法解密（密钥变更/数据损坏）：按缺失处理，不丢旧明文
        logger.warning(f"cannot decrypt user config, user_id={user_id}")
        return None
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning(f"invalid user config json, user_id={user_id}")
        return None
    if not isinstance(payload, dict):
        return None
    # 旧明文行：自动迁移为密文落库（下次写入即加密）
    try:
        save_user_config(user_id, payload)
    except Exception:  # noqa: BLE001 - 迁移失败不影响读取
        logger.warning(f"migrate user config to encrypted failed, user_id={user_id}")
    return payload


def save_user_config(user_id: int, config_dict: dict[str, Any]) -> None:
    """保存用户配置快照（Fernet 加密落库，DB 文件不再含明文密钥）。"""
    from app.services import security

    serialized = security.encrypt_dict(config_dict)
    with db_session() as connection:
        connection.execute(
            "INSERT INTO user_configs (user_id, config_json) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET config_json = excluded.config_json",
            (user_id, serialized),
        )


def delete_user_config(user_id: int) -> None:
    with db_session() as connection:
        connection.execute(
            "DELETE FROM user_configs WHERE user_id = ?", (user_id,)
        )


# -----------------------------------------------------------------------------
# 平台设置（key/value）
# -----------------------------------------------------------------------------

OPEN_REGISTRATION_KEY = "open_registration"


def get_setting(key: str, default: Any = None) -> Any:
    with db_session() as connection:
        row = connection.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ).fetchone()
    if row is None:
        return default
    return row["value"]


def set_setting(key: str, value: Any) -> None:
    with db_session() as connection:
        connection.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )


def is_open_registration() -> bool:
    """开放注册开关，默认关闭（多用户场景下先由管理员在后台开启）。"""
    return str(get_setting(OPEN_REGISTRATION_KEY, "0")).strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
    )
