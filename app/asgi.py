"""Application implementation - ASGI."""

import os
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from loguru import logger

from app.config import config
from app.controllers import base
from app.models.exception import HttpException
from app.router import root_api_router
from app.utils import utils


@asynccontextmanager
async def application_lifespan(_: FastAPI):
    """集中处理 API 进程启动恢复和关闭日志。"""
    logger.info("startup event")

    # 多用户体系：初始化 SQLite 并引导首个管理员账号（幂等）。
    from app.services import auth as auth_service
    from app.services import database as db

    db.init_db()
    auth_service.ensure_admin_bootstrap()

    # 跨平台发布由当前进程线程池执行，不会在服务重启后恢复。启动时把 Redis
    # 中确认已失去执行进程的活动状态收敛为失败，避免任务永久无法删除。
    from app.services import task as task_service

    task_service.recover_interrupted_cross_posts()

    # 短视频平台发布：定时调度器（重启恢复未执行的定时任务，running 置 failed）。
    try:
        from app.services.publish.scheduler import scheduler_manager

        scheduler_manager.start()
    except Exception as exc:  # noqa: BLE001 - 发布引擎缺失时不阻断服务启动
        logger.warning(f"publish scheduler start failed: {exc}")
    try:
        yield
    finally:
        logger.info("shutdown event")
        try:
            from app.services.publish.scheduler import scheduler_manager

            scheduler_manager.scheduler.shutdown(wait=False)
        except Exception:
            pass


def exception_handler(request: Request, e: HttpException):
    return JSONResponse(
        status_code=e.status_code,
        content=utils.get_response(e.status_code, e.data, e.message),
    )


def validation_exception_handler(request: Request, e: RequestValidationError):
    # 从校验错误详情生成可读消息（如「参数错误（video_materials）：List should have
    # at most 50 items」）；data 保留完整 errors() 供前端逐条展示。
    errors = e.errors()
    first = errors[0] if errors else {}
    loc = list(first.get("loc") or [])
    field = str(loc[-1]) if len(loc) >= 2 else (str(loc[0]) if loc else "")
    msg = str(first.get("msg") or "field required")
    message = f"参数错误（{field}）：{msg}" if field else f"参数错误：{msg}"
    return JSONResponse(
        status_code=400,
        content=utils.get_response(status=400, data=errors, message=message),
    )


def get_application() -> FastAPI:
    """Initialize FastAPI application.

    Returns:
       FastAPI: Application object instance.

    """
    instance = FastAPI(
        title=config.project_name,
        description=config.project_description,
        version=config.project_version,
        debug=False,
        lifespan=application_lifespan,
        # 生产环境关闭交互式 API 文档（/docs、/redoc），避免完整接口
        # schema 暴露给未认证用户；/openapi.json 保留（契约测试依赖）。
        docs_url=None,
        redoc_url=None,
        # 认证用户配置隔离：每个带用户身份的请求使用自己的配置覆盖层，
        # 请求结束自动清理；未认证请求不产生副作用。
        dependencies=[Depends(base.user_config_scope)],
    )
    instance.include_router(root_api_router)
    instance.add_exception_handler(HttpException, exception_handler)
    instance.add_exception_handler(RequestValidationError, validation_exception_handler)
    return instance


app = get_application()

# Configures the CORS middleware for the FastAPI app.
# 默认只放行本地开发前端（vite dev server），生产部署前后端同源不需要 CORS；
# 其它部署形态通过 CORS_ALLOWED_ORIGINS 环境变量或 config.toml
# [app] cors_allowed_origins（逗号分隔）显式声明，不再反射任意 Origin。
cors_allowed_origins_str = os.getenv("CORS_ALLOWED_ORIGINS", "").strip()
if cors_allowed_origins_str:
    origins = [o.strip() for o in cors_allowed_origins_str.split(",") if o.strip()]
else:
    configured = str(config.app.get("cors_allowed_origins", "") or "")
    origins = [o.strip() for o in configured.split(",") if o.strip()] or [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 静态文件扩展名白名单：/tasks 目录内除媒体/字幕/封面外，还有 script.json、
# owner.json 等敏感文件；/custom_audio 只允许音频。匿名可访问的静态挂载
# 只放行白名单扩展名，其余一律 404（视频标签无法携带 Bearer，播放必须匿名，
# 敏感文件则改走带鉴权的接口）。
_TASKS_MEDIA_EXTENSIONS = {
    ".mp4", ".webm", ".mov", ".mkv", ".m3u8",
    ".mp3", ".wav", ".m4a", ".ogg", ".opus", ".flac",
    ".srt", ".jpg", ".jpeg", ".png", ".webp", ".gif",
}
_CUSTOM_AUDIO_EXTENSIONS = {
    ".mp3", ".m4a", ".aac", ".wav", ".flac", ".ogg", ".opus", ".wma",
}
# AI 封面素材 / 参考图：只放行图片扩展名（目录内为 uuid 命名，不可枚举）
_COVER_IMAGE_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".webp",
}

# 登录/注册 IP 级限流：与按用户名的失败锁定（auth.py）双维度防护。
# IP 阈值比用户名维度宽松（NAT 出口共享场景）。
# 中间件只做前置拦截（读计数 → 429）；计数累加/成功清零由
# auth 控制器层处理（那里能拿到 request 且能判定业务成败）。
_IP_MAX_LOGIN_ATTEMPTS = 20
_IP_LOCK_SECONDS = 15 * 60
_AUTH_ENDPOINTS = ("/api/v1/auth/login", "/api/v1/auth/register")


@app.middleware("http")
async def rate_limit_auth(request: Request, call_next):
    path = request.url.path
    if path not in _AUTH_ENDPOINTS:
        return await call_next(request)
    ip = request.client.host if request.client else ""
    if not ip:
        return await call_next(request)
    from app.services import database

    ip_lock_key = f"ip_lock:{ip}"
    ip_fail_key = f"ip_fail:{ip}"
    try:
        lock_until = float(database.get_setting(ip_lock_key, 0) or 0)
    except (TypeError, ValueError):
        lock_until = 0
    if lock_until > time.time():
        return JSONResponse(
            status_code=429,
            content={"detail": "登录尝试过于频繁，请稍后再试"},
            headers={"Retry-After": str(int(lock_until - time.time()))},
        )
    try:
        fail_count = int(database.get_setting(ip_fail_key, 0) or 0)
    except (TypeError, ValueError):
        fail_count = 0
    if fail_count >= _IP_MAX_LOGIN_ATTEMPTS:
        database.set_setting(ip_lock_key, time.time() + _IP_LOCK_SECONDS)
        database.set_setting(ip_fail_key, 0)
        return JSONResponse(
            status_code=429,
            content={"detail": "登录尝试过于频繁，请 15 分钟后再试"},
        )
    return await call_next(request)


@app.middleware("http")
async def security_headers_and_openapi(request: Request, call_next):
    # /openapi.json 接口 schema 鉴权：无有效 Bearer 一律拒绝
    # （/docs、/redoc 已关闭；schema 不再匿名可读，降低接口枚举面）
    if request.url.path == "/openapi.json":
        from app.controllers.base import get_bearer_token
        from app.services import auth

        token = get_bearer_token(request)
        if not token or auth.verify_api_token(token) is None:
            return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
    response = await call_next(request)
    # 安全响应头：防点击劫持 / MIME 嗅探 / Referrer 泄漏
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.middleware("http")
async def restrict_static_media(request: Request, call_next):
    path = request.url.path
    if path.startswith("/tasks/") and "/" in path:
        extension = os.path.splitext(path)[1].lower()
        if extension not in _TASKS_MEDIA_EXTENSIONS:
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
    elif path.startswith("/custom_audio/") and "/" in path:
        extension = os.path.splitext(path)[1].lower()
        if extension not in _CUSTOM_AUDIO_EXTENSIONS:
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
    elif (path.startswith("/cover_covers/") or path.startswith("/cover_refs/")) and "/" in path:
        extension = os.path.splitext(path)[1].lower()
        if extension not in _COVER_IMAGE_EXTENSIONS:
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
    return await call_next(request)

task_dir = utils.task_dir()
app.mount(
    "/tasks",
    StaticFiles(directory=task_dir, html=False, follow_symlink=False),
    name="",
)

custom_audio_dir = os.path.join(utils.root_dir(), "storage", "custom_audio")
if os.path.isdir(custom_audio_dir):
    app.mount(
        "/custom_audio",
        StaticFiles(directory=custom_audio_dir, html=False),
        name="custom_audio",
    )

# AI 封面素材（生成图/缩略图/适配缓存）与图生图参考图
from app.services import cover as cover_service  # noqa: E402

cover_covers_dir = cover_service.covers_root()
if os.path.isdir(cover_covers_dir):
    app.mount(
        "/cover_covers",
        StaticFiles(directory=cover_covers_dir, html=False),
        name="cover_covers",
    )
cover_refs_dir = cover_service.reference_root()
if os.path.isdir(cover_refs_dir):
    app.mount(
        "/cover_refs",
        StaticFiles(directory=cover_refs_dir, html=False),
        name="cover_refs",
    )

public_dir = utils.public_dir()
app.mount("/", StaticFiles(directory=public_dir, html=True), name="")
