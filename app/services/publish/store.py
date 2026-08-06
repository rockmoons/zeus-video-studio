"""发布数据访问层：账号逻辑名编解码、发布记录、定时任务（基于 129 db_session）。

账号逻辑名 = ``{user_id}__{display}``（user_id 为数字，display 为用户输入名），
直接拼进 cookie 文件名实现用户级隔离；API 层只与 display 打交道。
"""

import os
import re
import time
from pathlib import Path
from typing import Any

from loguru import logger

from app.services import database
from app.services.publish import PROJECT_ROOT, SAU_DIR

_DISPLAY_RE = re.compile(r"^[A-Za-z0-9_\-一-鿿]{1,24}$")


def encode_account(user_id: int, display: str) -> str:
    """display → 逻辑账号名（校验后）。"""
    display = str(display or "").strip()
    if not _DISPLAY_RE.fullmatch(display):
        raise ValueError("账号名仅支持 1~24 位中文、字母、数字、下划线和短横线")
    return f"{int(user_id)}__{display}"


def decode_account(user_id: int, account: str) -> str:
    """逻辑账号名 → display（归属校验：前缀必须匹配当前用户，否则抛 ValueError）。"""
    prefix, sep, display = str(account or "").partition("__")
    if not sep or prefix != str(int(user_id)):
        raise ValueError("账号不存在")
    return display


def account_matches_user(user_id: int, account: str) -> bool:
    prefix, sep, _ = str(account or "").partition("__")
    return bool(sep) and prefix == str(int(user_id))


def cookies_dir() -> Path:
    return Path(SAU_DIR) / "cookies"


def list_user_accounts(user_id: int, platform: str | None = None) -> list[dict]:
    """扫描 cookie 目录，返回当前用户已登录账号（platform 可选过滤）。"""
    prefix = f"{int(user_id)}__"
    directory = cookies_dir()
    if not directory.is_dir():
        return []
    accounts: dict[str, dict] = {}
    for p in sorted(directory.glob("*.json")):
        name = p.stem  # {platform}_{user_id}__{display}
        platform_part, sep, logic = name.partition("_")
        if not sep or not logic.startswith(prefix):
            continue
        display = logic[len(prefix):]
        if not display:
            continue
        if platform is not None and platform_part != platform:
            continue
        accounts.setdefault((platform_part, display), {"platform": platform_part, "display": display, "file": str(p)})
    return list(accounts.values())


def verify_code_path(record_id: int) -> Path:
    """抖音短信验证码文件（按记录隔离，防多任务并发串码）。"""
    directory = PROJECT_ROOT / "storage" / "publish"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"verify_{record_id}.txt"


def screenshots_dir() -> Path:
    directory = PROJECT_ROOT / "storage" / "publish" / "screenshots"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


# ---------------------------------------------------------------------------
# 发布记录
# ---------------------------------------------------------------------------


def create_record(
    user_id: int, task_id: str, platform: str, account: str, material_path: str,
    title: str = "", description: str = "", tags: list[str] | None = None,
    is_scheduled: bool = False, schedule_at: str = "",
    tid: int | None = None, is_draft: bool = False, cover_path: str = "",
    cover_landscape_path: str = "", cover_43_path: str = "",
) -> int:
    with database.db_session() as conn:
        cur = conn.execute(
            """INSERT INTO publish_records
               (user_id, task_id, platform, account, material_path, material_name,
                title, description, tags, status, created_at, is_scheduled, schedule_at, tid, is_draft,
                cover_path, cover_landscape_path, cover_43_path)
               VALUES (?,?,?,?,?,?,?,?,?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, task_id, platform, account, str(material_path),
             Path(material_path).name, title, description, ",".join(tags or []),
             time.time(), 1 if is_scheduled else 0, schedule_at, tid, 1 if is_draft else 0,
             cover_path, cover_landscape_path, cover_43_path),
        )
        return int(cur.lastrowid)


def update_record(record_id: int, **fields: Any) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    values = list(fields.values()) + [record_id]
    with database.db_session() as conn:
        conn.execute(f"UPDATE publish_records SET {cols} WHERE id=?", values)


def get_record(record_id: int) -> dict | None:
    with database.db_session() as conn:
        row = conn.execute("SELECT * FROM publish_records WHERE id=?", (record_id,)).fetchone()
    return dict(row) if row else None


def list_records(
    user_id: int | None = None, task_id: str | None = None,
    platform: str | None = None, status: str | None = None,
    page: int = 1, page_size: int = 20,
) -> tuple[list[dict], int]:
    where: list[str] = []
    args: list[Any] = []
    if user_id is not None:
        where.append("user_id=?")
        args.append(user_id)
    if task_id:
        where.append("task_id=?")
        args.append(task_id)
    if platform:
        where.append("platform=?")
        args.append(platform)
    if status:
        where.append("status=?")
        args.append(status)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    with database.db_session() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM publish_records {clause}", args).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM publish_records {clause} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            args + [page_size, (max(1, page) - 1) * page_size],
        ).fetchall()
    return [dict(r) for r in rows], int(total)


def list_records_by_task(task_id: str, user_id: int | None = None) -> list[dict]:
    """任务维度的发布记录（步骤6 / 作品页徽章聚合用，仅取展示字段）。"""
    where = "task_id=?"
    args: list[Any] = [task_id]
    if user_id is not None:
        where += " AND user_id=?"
        args.append(user_id)
    with database.db_session() as conn:
        rows = conn.execute(
            f"SELECT id, platform, account, status, error, is_scheduled, schedule_at, created_at, finished_at, screenshot_path FROM publish_records WHERE {where} ORDER BY id DESC",
            args,
        ).fetchall()
    return [dict(r) for r in rows]


def publish_summary(task_id: str, user_id: int | None = None) -> list[dict]:
    """任务发布状态摘要（供任务列表/详情接口透传 publish_summary 字段）。"""
    records = list_records_by_task(task_id, user_id=user_id)
    seen: dict[str, dict] = {}
    for r in records:
        key = (r["platform"], r["account"])
        if key in seen:
            continue
        seen[key] = {
            "record_id": r["id"],
            "platform": r["platform"],
            "account": decode_account_safe(r["account"]),
            "status": r["status"],
            "error": r["error"][:200],
            "is_scheduled": bool(r["is_scheduled"]),
            "schedule_at": r["schedule_at"],
        }
    return list(seen.values())


def decode_account_safe(account: str) -> str:
    _, sep, display = str(account or "").partition("__")
    return display if sep else account


def active_record_ids_for_task(task_id: str) -> list[int]:
    """任务下仍处于 pending/running 的发布记录（删除任务保护用）。"""
    with database.db_session() as conn:
        rows = conn.execute(
            "SELECT id FROM publish_records WHERE task_id=? AND status IN ('pending','running')",
            (task_id,),
        ).fetchall()
    return [int(r["id"]) for r in rows]


def delete_records_of_user(user_id: int) -> None:
    """删除用户全部发布记录（admin 删用户时调用）。"""
    with database.db_session() as conn:
        conn.execute("DELETE FROM publish_records WHERE user_id=?", (user_id,))


def touch_cover_asset(user_id: int, cover_rel: str) -> None:
    """发布使用封面素材后更新 used_at（清理优先级用）。"""
    with database.db_session() as conn:
        conn.execute(
            "UPDATE cover_assets SET used_at=? WHERE user_id=? AND path=?",
            (time.time(), user_id, cover_rel),
        )


# ---------------------------------------------------------------------------
# 定时任务
# ---------------------------------------------------------------------------


def create_schedule(
    user_id: int, task_id: str, platform: str, account: str, material_path: str,
    title: str, description: str, tags: list[str], run_at: str,
    tid: int | None = None, is_draft: bool = False,
    cover_path: str = "", cover_landscape_path: str = "", cover_43_path: str = "",
    video_aspect: str = "9:16",
) -> int:
    with database.db_session() as conn:
        cur = conn.execute(
            """INSERT INTO scheduled_tasks
               (user_id, task_id, platform, account, material_path, material_name,
                title, description, tags, run_at, status, created_at, tid, is_draft,
                cover_path, cover_landscape_path, cover_43_path, video_aspect)
               VALUES (?,?,?,?,?,?,?,?,?,?, 'pending', ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, task_id, platform, account, str(material_path),
             Path(material_path).name, title, description, ",".join(tags),
             run_at, time.time(), tid, 1 if is_draft else 0,
             cover_path, cover_landscape_path, cover_43_path, video_aspect),
        )
        return int(cur.lastrowid)


def get_schedule(schedule_id: int) -> dict | None:
    with database.db_session() as conn:
        row = conn.execute("SELECT * FROM scheduled_tasks WHERE id=?", (schedule_id,)).fetchone()
    return dict(row) if row else None


def list_schedules(user_id: int | None = None, task_id: str | None = None) -> list[dict]:
    where: list[str] = []
    args: list[Any] = []
    if user_id is not None:
        where.append("user_id=?")
        args.append(user_id)
    if task_id:
        where.append("task_id=?")
        args.append(task_id)
    clause = ("WHERE " + " AND ".join(where)) if where else ""
    with database.db_session() as conn:
        rows = conn.execute(
            f"SELECT * FROM scheduled_tasks {clause} ORDER BY run_at ASC",
            args,
        ).fetchall()
    return [dict(r) for r in rows]


def update_schedule(schedule_id: int, **fields: Any) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    values = list(fields.values()) + [schedule_id]
    with database.db_session() as conn:
        conn.execute(f"UPDATE scheduled_tasks SET {cols} WHERE id=?", values)


def delete_schedules_of_user(user_id: int) -> None:
    with database.db_session() as conn:
        conn.execute("DELETE FROM scheduled_tasks WHERE user_id=?", (user_id,))


def log_import_error() -> None:
    """引擎缺失时记录一条错误日志（发布功能将不可用）。"""
    if not Path(SAU_DIR).is_dir():
        logger.error(f"发布引擎目录不存在: {SAU_DIR}，请将 social-auto-upload 放入项目根目录")
