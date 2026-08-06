"""用户认证与用户管理：注册/登录/密码哈希/API Token/管理员操作。

密码使用标准库 ``hashlib.pbkdf2_hmac`` 加盐哈希（格式
``pbkdf2$<iterations>$<salt_hex>$<digest_hex>``），不存明文。
"""

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from typing import Any

from loguru import logger

from app.services import database

PBKDF2_ITERATIONS = 200_000
TOKEN_LIFETIME_SECONDS = 30 * 24 * 3600  # 30 天
MIN_USERNAME_LENGTH = 2
MIN_PASSWORD_LENGTH = 6
DEFAULT_ADMIN_USERNAME = "admin"
DEFAULT_ADMIN_PASSWORD = "admin123"
# 登录失败锁定：连续失败 5 次锁定 15 分钟（防在线爆破）。
MAX_LOGIN_ATTEMPTS = 5
LOGIN_LOCK_SECONDS = 15 * 60
_LOGIN_FAIL_PREFIX = "login_fail:"
_LOGIN_LOCK_PREFIX = "login_lock:"


class AuthError(ValueError):
    """表示注册、登录或用户管理操作的业务错误。"""


@dataclass
class User:
    id: int
    username: str
    role: str
    is_active: bool
    created_at: float
    last_login_at: float | None
    password_hash: str = ""
    must_change_password: bool = False


def _row_to_user(row: Any) -> User | None:
    if row is None:
        return None
    # 兼容旧库：users 表迁移前可能没有 must_change_password 列
    must_change = False
    if "must_change_password" in row.keys():
        must_change = bool(row["must_change_password"])
    return User(
        id=int(row["id"]),
        username=str(row["username"]),
        role=str(row["role"]),
        is_active=bool(row["is_active"]),
        created_at=float(row["created_at"]),
        last_login_at=float(row["last_login_at"]) if row["last_login_at"] is not None else None,
        password_hash=str(row["password_hash"]),
        must_change_password=must_change,
    )


# -----------------------------------------------------------------------------
# 密码
# -----------------------------------------------------------------------------


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), PBKDF2_ITERATIONS
    )
    return f"pbkdf2${PBKDF2_ITERATIONS}${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations_text, salt, expected = str(stored).split("$")
        if scheme != "pbkdf2":
            return False
        iterations = int(iterations_text)
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt), iterations
        )
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, TypeError):
        return False


# -----------------------------------------------------------------------------
# 用户
# -----------------------------------------------------------------------------


def get_user(user_id: int) -> User | None:
    with database.db_session() as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    return _row_to_user(row)


def get_user_by_username(username: str) -> User | None:
    with database.db_session() as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE username = ?", (username.strip(),)
        ).fetchone()
    return _row_to_user(row)


def register_user(username: str, password: str) -> User:
    """注册新用户；第一个注册用户自动成为 admin。"""
    username = (username or "").strip()
    if len(username) < MIN_USERNAME_LENGTH:
        raise AuthError("用户名至少 2 个字符")
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise AuthError(f"密码至少 {MIN_PASSWORD_LENGTH} 位")

    with database.db_session() as connection:
        exists = connection.execute(
            "SELECT id FROM users WHERE username = ?", (username,)
        ).fetchone()
        if exists is not None:
            # 通用文案：不暴露用户名是否已被注册（防账号枚举探测）
            raise AuthError("注册失败，请检查用户名与密码后重试")
        user_count = connection.execute(
            "SELECT COUNT(*) FROM users"
        ).fetchone()[0]
        role = "admin" if user_count == 0 else "user"
        cursor = connection.execute(
            "INSERT INTO users (username, password_hash, role, is_active, created_at) "
            "VALUES (?, ?, ?, 1, ?)",
            (username, hash_password(password), role, time.time()),
        )
        user_id = int(cursor.lastrowid)
    logger.info(f"user registered: username={username}, role={role}, id={user_id}")
    return get_user(user_id)


def _record_login_failure(username: str) -> None:
    """记录一次登录失败；达到阈值后锁定该用户名 15 分钟。"""
    fail_key = f"{_LOGIN_FAIL_PREFIX}{username}"
    try:
        count = int(database.get_setting(fail_key) or 0) + 1
    except (TypeError, ValueError):
        count = 1
    if count >= MAX_LOGIN_ATTEMPTS:
        database.set_setting(
            _LOGIN_LOCK_PREFIX + username, str(time.time() + LOGIN_LOCK_SECONDS)
        )
        database.set_setting(fail_key, "0")
        logger.warning(
            f"login locked after {count} failed attempts, username: {username}"
        )
    else:
        database.set_setting(fail_key, str(count))


def _clear_login_failures(username: str) -> None:
    database.set_setting(f"{_LOGIN_FAIL_PREFIX}{username}", "0")


def authenticate(username: str, password: str) -> User:
    """校验用户名密码，成功返回用户并更新最后登录时间。"""
    username = (username or "").strip()
    lock_key = f"{_LOGIN_LOCK_PREFIX}{username}"
    try:
        lock_until = float(database.get_setting(lock_key) or 0)
    except (TypeError, ValueError):
        lock_until = 0
    if lock_until > time.time():
        remaining_minutes = int(lock_until - time.time()) // 60 + 1
        raise AuthError(
            f"登录失败次数过多，账号已锁定，请 {remaining_minutes} 分钟后再试"
        )
    user = get_user_by_username(username)
    if user is None or not verify_password(password, user.password_hash):
        _record_login_failure(username)
        raise AuthError("用户名或密码不正确")
    _clear_login_failures(username)
    if not user.is_active:
        raise AuthError("账号已被禁用")
    with database.db_session() as connection:
        connection.execute(
            "UPDATE users SET last_login_at = ? WHERE id = ?",
            (time.time(), user.id),
        )
    return user


def ensure_admin_bootstrap() -> None:
    """首次启动时创建引导管理员账号。"""
    with database.db_session() as connection:
        user_count = connection.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if user_count > 0:
        return
    admin = register_user(DEFAULT_ADMIN_USERNAME, DEFAULT_ADMIN_PASSWORD)
    # 引导管理员使用默认口令 admin123：强制首次登录改密
    with database.db_session() as connection:
        connection.execute(
            "UPDATE users SET must_change_password = 1 WHERE id = ?", (admin.id,)
        )
    logger.warning(
        f"bootstrap admin created: username={DEFAULT_ADMIN_USERNAME}, "
        f"password={DEFAULT_ADMIN_PASSWORD} (must change after login)"
    )
    return admin


# -----------------------------------------------------------------------------
# 管理员操作
# -----------------------------------------------------------------------------


def list_users(page: int = 1, page_size: int = 20, search: str = "") -> tuple[list[User], int]:
    """分页查询用户，可选按用户名模糊搜索。"""
    search = (search or "").strip()
    with database.db_session() as connection:
        if search:
            total = connection.execute(
                "SELECT COUNT(*) FROM users WHERE username LIKE ?",
                (f"%{search}%",),
            ).fetchone()[0]
            rows = connection.execute(
                "SELECT * FROM users WHERE username LIKE ? "
                "ORDER BY id ASC LIMIT ? OFFSET ?",
                (f"%{search}%", page_size, (page - 1) * page_size),
            ).fetchall()
        else:
            total = connection.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            rows = connection.execute(
                "SELECT * FROM users ORDER BY id ASC LIMIT ? OFFSET ?",
                (page_size, (page - 1) * page_size),
            ).fetchall()
    return [_row_to_user(row) for row in rows], int(total)


def count_users() -> int:
    with database.db_session() as connection:
        return int(connection.execute("SELECT COUNT(*) FROM users").fetchone()[0])


def _ensure_not_last_admin(target: User | None) -> None:
    """禁止删除/禁用/降级最后一个启用的管理员，避免锁死管理入口。"""
    if target is None or target.role != "admin":
        return
    with database.db_session() as connection:
        admin_count = int(
            connection.execute(
                "SELECT COUNT(*) FROM users WHERE role = 'admin' AND is_active = 1"
            ).fetchone()[0]
        )
    if admin_count <= 1:
        raise AuthError("不能删除、禁用或降级最后一个管理员")


def set_user_active(user_id: int, is_active: bool) -> None:
    target = get_user(user_id)
    if not is_active:
        _ensure_not_last_admin(target)
    with database.db_session() as connection:
        connection.execute(
            "UPDATE users SET is_active = ? WHERE id = ?",
            (1 if is_active else 0, user_id),
        )
    if not is_active:
        # 禁用账号的同时吊销全部登录态，避免已签发 Token 继续可用。
        revoke_all_user_tokens(user_id)


def set_user_role(user_id: int, role: str) -> None:
    if role not in ("admin", "user"):
        raise AuthError("无效的角色")
    target = get_user(user_id)
    if target is not None and target.role == "admin" and role == "user":
        _ensure_not_last_admin(target)
    with database.db_session() as connection:
        connection.execute(
            "UPDATE users SET role = ? WHERE id = ?", (role, user_id)
        )


def reset_password(user_id: int, new_password: str) -> None:
    if len(new_password or "") < MIN_PASSWORD_LENGTH:
        raise AuthError(f"密码至少 {MIN_PASSWORD_LENGTH} 位")
    with database.db_session() as connection:
        connection.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(new_password), user_id),
        )
    # 密码重置后旧登录态全部失效（防泄露 Token 继续使用）。
    revoke_all_user_tokens(user_id)


def change_password(user_id: int, old_password: str, new_password: str) -> None:
    """用户自助改密：校验旧密码 → 更新哈希 → 清除强制改密标记 → 吊销旧登录态。

    与 reset_password 的区别：这是用户本人操作，必须验证旧密码；
    同时清除 must_change_password 标记（引导 admin 首次强制改密场景）。
    """
    user = get_user(user_id)
    if user is None:
        raise AuthError("用户不存在")
    if not verify_password(old_password or "", user.password_hash):
        raise AuthError("原密码不正确")
    if len(new_password or "") < MIN_PASSWORD_LENGTH:
        raise AuthError(f"新密码至少 {MIN_PASSWORD_LENGTH} 位")
    with database.db_session() as connection:
        connection.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
            (hash_password(new_password), user_id),
        )
    revoke_all_user_tokens(user_id)


def delete_user(user_id: int) -> None:
    """删除用户及其配置与 API Token。任务目录由调用方决定是否清理。"""
    _ensure_not_last_admin(get_user(user_id))
    with database.db_session() as connection:
        connection.execute("DELETE FROM users WHERE id = ?", (user_id,))
        connection.execute("DELETE FROM user_configs WHERE user_id = ?", (user_id,))
        connection.execute("DELETE FROM api_tokens WHERE user_id = ?", (user_id,))


# -----------------------------------------------------------------------------
# API Token
# -----------------------------------------------------------------------------


def _token_hash(token: str) -> str:
    """登录 token 的 SHA-256 摘要：DB 只存哈希，明文 token 不落库。"""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_api_token(user_id: int) -> str:
    token = secrets.token_hex(32)
    token_hash = _token_hash(token)
    now = time.time()
    with database.db_session() as connection:
        # 顺带清理过期 Token，避免表无限增长。
        connection.execute(
            "DELETE FROM api_tokens WHERE expires_at < ?", (now,)
        )
        # token 列写入哈希值（主键非空约束），明文只存在于响应/前端存储中
        connection.execute(
            "INSERT INTO api_tokens (token, token_hash, user_id, created_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (token_hash, token_hash, user_id, now, now + TOKEN_LIFETIME_SECONDS),
        )
    return token


def verify_api_token(token: str | None) -> User | None:
    """校验 API Token，返回对应有效用户；无效返回 None。"""
    if not token:
        return None
    with database.db_session() as connection:
        row = connection.execute(
            "SELECT u.* FROM api_tokens t JOIN users u ON u.id = t.user_id "
            "WHERE t.token_hash = ? AND t.expires_at > ? AND u.is_active = 1",
            (_token_hash(token), time.time()),
        ).fetchone()
    return _row_to_user(row)


def revoke_api_token(token: str | None) -> None:
    if not token:
        return
    with database.db_session() as connection:
        connection.execute(
            "DELETE FROM api_tokens WHERE token_hash = ?", (_token_hash(token),)
        )


def revoke_all_user_tokens(user_id: int) -> None:
    with database.db_session() as connection:
        connection.execute("DELETE FROM api_tokens WHERE user_id = ?", (user_id,))
