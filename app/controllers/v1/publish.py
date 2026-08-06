"""短视频平台一键发布 API：平台账号管理、扫码登录、发布记录、定时任务。

全部端点要求 Bearer token；发布记录 / 定时任务 / 账号均按用户隔离
（账号逻辑名 = ``{user_id}__{display}``，管理员可见全部记录但账号仍为
用户私有）。发布引擎（social-auto-upload）缺失时，创建类端点返回 503。
"""

import os
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import Depends, Query, Request
from fastapi.responses import FileResponse

from app.controllers import base
from app.controllers.v1.base import new_router
from app.models.exception import HttpException
from app.models.schema import (
    PublishAccountRequest,
    PublishCreateRequest,
    PublishLoginRequest,
    PublishVerifyCodeRequest,
)
from app.services import task as task_service
from app.services.publish import ENGINE_READY, SAU_DIR, covers, store
from app.services.publish.engines import BILIBILI_TIDS, REGISTRY
from app.services.publish.engines.base import PublishRequest
from app.services.publish.login_sessions import login_sessions
from app.services.publish.scheduler import scheduler_manager
from app.services.publish.task_manager import task_manager
from app.utils import utils

router = new_router(dependencies=[Depends(base.verify_token)])

MIN_SCHEDULE_LEAD = timedelta(hours=2)  # 与引擎 base_video.MIN_SCHEDULE_LEAD_TIME 一致


def _request_user_id(request: Request) -> int | None:
    user = getattr(getattr(request, "state", None), "user", None)
    return getattr(user, "id", None)


def _is_admin_request(request: Request) -> bool:
    user = getattr(getattr(request, "state", None), "user", None)
    return user is not None and getattr(user, "role", "") == "admin"


def _require_engine() -> None:
    if not ENGINE_READY:
        raise HttpException(
            "", status_code=503,
            message="发布引擎未安装：请将 social-auto-upload 目录放入项目根目录后重启服务",
        )


def _ensure_record_accessible(request: Request, record_id: int) -> dict:
    """发布记录归属校验：普通用户只能操作自己的记录（404 不泄露存在性）。"""
    rec = store.get_record(record_id)
    if not rec:
        raise HttpException("", status_code=404, message="发布记录不存在")
    if not _is_admin_request(request) and rec["user_id"] != _request_user_id(request):
        raise HttpException("", status_code=404, message="发布记录不存在")
    return rec


def _parse_schedule(raw: str) -> datetime:
    text = str(raw or "").replace("T", " ").strip()
    try:
        dt = datetime.strptime(text, "%Y-%m-%d %H:%M")
    except ValueError:
        raise HttpException("", status_code=400, message="定时时间格式错误，应为 YYYY-MM-DD HH:MM")
    if dt <= datetime.now() + MIN_SCHEDULE_LEAD:
        raise HttpException("", status_code=400, message="定时发布需至少提前 2 小时")
    return dt


# ---------------------------------------------------------------------------
# 平台能力与账号管理
# ---------------------------------------------------------------------------


@router.get("/publish/platforms", summary="List publish platforms with account counts")
def list_publish_platforms(request: Request):
    user_id = _request_user_id(request)
    accounts = store.list_user_accounts(user_id) if user_id is not None else []
    platforms = []
    for engine in REGISTRY.values():
        desc = engine.describe()
        desc["accounts"] = [a for a in accounts if a["platform"] == engine.platform]
        platforms.append(desc)
    return utils.get_response(200, {
        "engine_ready": ENGINE_READY,
        "sau_dir": SAU_DIR,
        "platforms": platforms,
        "tids": BILIBILI_TIDS,
    })


@router.get("/publish/tids", summary="List bilibili partitions")
def list_bilibili_tids():
    return utils.get_response(200, {"tids": BILIBILI_TIDS})


@router.get("/publish/accounts", summary="List current user accounts")
def list_accounts(request: Request, platform: str | None = Query(default=None, max_length=32)):
    user_id = _request_user_id(request)
    accounts = store.list_user_accounts(user_id, platform=platform)
    return utils.get_response(200, {"accounts": accounts})


@router.post("/publish/accounts/check", summary="Check account login status")
async def check_account(request: Request, body: PublishAccountRequest):
    _require_engine()
    user_id = _request_user_id(request)
    logic = store.encode_account(user_id, body.account)
    engine = REGISTRY.get(body.platform)
    if engine is None:
        raise HttpException("", status_code=400, message=f"不支持的平台: {body.platform}")
    try:
        valid = await engine.check(logic)
    except Exception as e:
        valid = False
    return utils.get_response(200, {"valid": valid, "display": body.account})


@router.post("/publish/accounts/login", summary="Start platform QR-code login")
async def start_account_login(request: Request, body: PublishLoginRequest):
    _require_engine()
    user_id = _request_user_id(request)
    logic = store.encode_account(user_id, body.account)
    engine = REGISTRY.get(body.platform)
    if engine is None:
        raise HttpException("", status_code=400, message=f"不支持的平台: {body.platform}")
    if engine.login_mode == "terminal":
        # B站：biliup 登录必须本机交互终端，返回指引命令，前端引导用户在终端执行。
        cmd = f"{Path(SAU_DIR).parent / '.venv' / 'Scripts' / 'python.exe'} {Path(SAU_DIR) / 'sau_cli.py'} bilibili login --account {logic}"
        return utils.get_response(200, {
            "mode": "terminal",
            "message": (
                "B站登录需在本机终端完成一次扫码：请复制以下命令，打开终端（cmd / Git Bash）"
                f"进入项目目录后执行：\n{cmd}\n登录成功后回到本页点击「刷新状态」。"
            ),
            "command": cmd,
        })
    session = await login_sessions.create(user_id, body.platform, logic)
    return utils.get_response(200, {"mode": "qrcode", "login_id": session.id})


@router.get("/publish/accounts/login/{login_id}/status", summary="Poll login status")
async def login_status(request: Request, login_id: str):
    session = login_sessions.get(login_id)
    if session is None:
        raise HttpException("", status_code=404, message="登录会话不存在或已过期")
    if session.user_id != _request_user_id(request) and not _is_admin_request(request):
        raise HttpException("", status_code=404, message="登录会话不存在或已过期")
    payload = {
        "done": session.done.is_set(),
        "success": bool(session.result and session.result.get("success")),
        "message": (session.result or {}).get("message", ""),
        "image_data_url": session.image_data_url or "",
    }
    if session.done.is_set():
        await login_sessions.cleanup(login_id)
    return utils.get_response(200, payload)


@router.get("/publish/accounts/login/{login_id}/qrcode", summary="Get QR-code PNG")
async def login_qrcode(request: Request, login_id: str):
    session = login_sessions.get(login_id)
    if session is None or not session.image_path or not Path(session.image_path).exists():
        raise HttpException("", status_code=404, message="二维码尚未生成")
    return FileResponse(session.image_path, media_type="image/png")


@router.post("/publish/accounts/delete", summary="Delete an account cookie")
def delete_account(request: Request, body: PublishAccountRequest):
    user_id = _request_user_id(request)
    logic = store.encode_account(user_id, body.account)
    engine = REGISTRY.get(body.platform)
    if engine is None:
        raise HttpException("", status_code=400, message=f"不支持的平台: {body.platform}")
    account_file = engine.account_file(logic)
    if account_file.exists():
        try:
            account_file.unlink()
        except OSError as e:
            raise HttpException("", status_code=500, message=f"删除失败: {e}")
    return utils.get_response(200, {"deleted": True, "display": body.account})


# ---------------------------------------------------------------------------
# 发布记录
# ---------------------------------------------------------------------------


@router.post("/publish/records", summary="Publish task video to platforms (immediate or scheduled)")
async def create_publish_record(request: Request, body: PublishCreateRequest):
    _require_engine()
    user_id = _request_user_id(request)
    request_id = base.get_task_id(request)

    # 任务归属 + 成片选择
    task = task_service.sm.state.get_task(body.task_id)
    if not task:
        raise HttpException(request_id, status_code=404, message=f"{request_id}: task not found")
    task_owner = task.get("user_id")
    if (
        not _is_admin_request(request)
        and (task_owner is None or task_owner != user_id)
    ):
        raise HttpException(request_id, status_code=404, message=f"{request_id}: task not found")
    videos = task.get("videos") or []
    if not videos:
        raise HttpException(request_id, status_code=400, message="任务还没有生成视频，请先完成视频生成")
    if body.video_index >= len(videos):
        raise HttpException(request_id, status_code=400, message="视频序号超出范围")
    material = str(videos[body.video_index])
    if not os.path.isfile(material):
        raise HttpException(request_id, status_code=400, message="视频文件不存在，可能已被删除")

    schedule_dt = _parse_schedule(body.schedule_at) if body.schedule_at else None
    tags = [t.strip().lstrip("#") for t in (body.tags or []) if t.strip()]

    # AI 封面：校验归属 → 按平台规格适配（缓存）→ 三封面（竖 3:4 / 横 16:9 / 横 4:3）
    task_params = task.get("params") or {}
    video_aspect = str(task_params.get("video_aspect") or "9:16")
    try:
        cover_paths = covers.resolve_publish_covers(
            user_id, body.cover, body.cover_landscape, body.cover_landscape_43, video_aspect)
    except ValueError as e:
        raise HttpException(request_id, status_code=404, message=str(e))
    record_ids: list[int] = []
    schedule_ids: list[int] = []
    for item in body.platforms:
        engine = REGISTRY.get(item.platform)
        if engine is None:
            raise HttpException(request_id, status_code=400, message=f"不支持的平台: {item.platform}")
        logic = store.encode_account(user_id, item.account)
        if item.platform == "bilibili" and item.tid is None:
            raise HttpException(request_id, status_code=400, message="B站发布必须选择分区（tid）")
        req = PublishRequest(
            platform=item.platform, account=logic, material_path=Path(material),
            title=body.title, description=body.description, tags=tags,
            tid=item.tid, is_draft=item.is_draft,
            headless=task_manager._headless(),
            thumbnail=cover_paths.get("default"),
            thumbnail_landscape=cover_paths.get("landscape"),
            thumbnail_portrait=cover_paths.get("portrait"),
            thumbnail_43=cover_paths.get("landscape_43"),
            cover_rel=body.cover or "",
            cover_landscape_rel=body.cover_landscape or "",
            cover_43_rel=body.cover_landscape_43 or "",
        )
        if schedule_dt is not None:
            schedule_ids.append(scheduler_manager.add(
                user_id=user_id, task_id=body.task_id,
                platform=item.platform, account=logic, material_path=material,
                title=body.title, description=body.description, tags=tags,
                run_at=schedule_dt, tid=item.tid, is_draft=item.is_draft,
                cover_rel=body.cover or "",
                cover_landscape_rel=body.cover_landscape or "",
                cover_43_rel=body.cover_landscape_43 or "",
                video_aspect=video_aspect,
            ))
        else:
            record_ids.append(await task_manager.submit(
                req, user_id=user_id, task_id=body.task_id))
    return utils.get_response(200, {
        "record_ids": record_ids,
        "schedule_ids": schedule_ids,
        "total": len(body.platforms),
    })


@router.get("/publish/records", summary="List publish records")
def list_publish_records(
    request: Request,
    task_id: str | None = Query(default=None, max_length=64),
    platform: str | None = Query(default=None, max_length=32),
    status: str | None = Query(default=None, max_length=20),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    user_id = None if _is_admin_request(request) else _request_user_id(request)
    records, total = store.list_records(
        user_id=user_id, task_id=task_id, platform=platform, status=status,
        page=page, page_size=page_size,
    )
    for rec in records:
        rec["account"] = store.decode_account_safe(rec["account"])
    return utils.get_response(200, {"records": records, "total": total})


@router.get("/publish/records/{record_id}", summary="Get publish record detail")
def get_publish_record(request: Request, record_id: int):
    rec = _ensure_record_accessible(request, record_id)
    rec["account"] = store.decode_account_safe(rec["account"])
    return utils.get_response(200, rec)


@router.post("/publish/records/{record_id}/retry", summary="Retry a failed publish record")
async def retry_publish_record(request: Request, record_id: int):
    rec = _ensure_record_accessible(request, record_id)
    new_id = await task_manager.retry(record_id)
    if new_id is None:
        raise HttpException("", status_code=400, message="发布记录不存在")
    return utils.get_response(200, {"record_id": new_id})


@router.post("/publish/records/{record_id}/cancel", summary="Cancel a pending/running publish record")
def cancel_publish_record(request: Request, record_id: int):
    rec = _ensure_record_accessible(request, record_id)
    if rec["status"] not in ("pending", "running"):
        raise HttpException("", status_code=400, message="仅可取消排队中或执行中的发布")
    canceled = task_manager.cancel(record_id)
    if not canceled:
        raise HttpException("", status_code=400, message="任务已结束，无法取消")
    return utils.get_response(200, {"canceled": True})


@router.post("/publish/records/{record_id}/verify-code", summary="Submit Douyin SMS verify code")
def submit_verify_code(request: Request, record_id: int, body: PublishVerifyCodeRequest):
    rec = _ensure_record_accessible(request, record_id)
    if rec["platform"] != "douyin":
        raise HttpException("", status_code=400, message="仅抖音发布需要短信验证码")
    if rec["status"] not in ("pending", "running"):
        raise HttpException("", status_code=400, message="任务未在执行中")
    task_manager.write_verify_code(record_id, body.code)
    return utils.get_response(200, {"submitted": True})


@router.get("/publish/records/{record_id}/screenshot", summary="Get failure screenshot")
def get_record_screenshot(request: Request, record_id: int):
    rec = _ensure_record_accessible(request, record_id)
    path = rec.get("screenshot_path") or ""
    if not path or not os.path.isfile(path):
        raise HttpException("", status_code=404, message="无失败截图")
    # 路径防逃逸：仅允许截图目录内的文件
    try:
        shot = Path(path).resolve()
        shot.resolve().relative_to(store.screenshots_dir().resolve())
    except ValueError:
        raise HttpException("", status_code=404, message="无失败截图")
    return FileResponse(shot, media_type="image/png")


# ---------------------------------------------------------------------------
# 定时任务
# ---------------------------------------------------------------------------


@router.get("/publish/schedules", summary="List scheduled publish tasks")
def list_schedules(request: Request, task_id: str | None = Query(default=None, max_length=64)):
    user_id = None if _is_admin_request(request) else _request_user_id(request)
    schedules = store.list_schedules(user_id=user_id, task_id=task_id)
    for s in schedules:
        s["account"] = store.decode_account_safe(s["account"])
    return utils.get_response(200, {"schedules": schedules})


@router.delete("/publish/schedules/{schedule_id}", summary="Cancel a scheduled publish task")
def delete_schedule(request: Request, schedule_id: int):
    row = store.get_schedule(schedule_id)
    if not row:
        raise HttpException("", status_code=404, message="定时任务不存在")
    if not _is_admin_request(request) and row["user_id"] != _request_user_id(request):
        raise HttpException("", status_code=404, message="定时任务不存在")
    if row["status"] != "pending":
        raise HttpException("", status_code=400, message="仅可取消待执行的定时任务")
    scheduler_manager.cancel(schedule_id)
    return utils.get_response(200, {"canceled": True})
