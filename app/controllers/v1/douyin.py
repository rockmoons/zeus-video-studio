import copy

from fastapi import Depends, Request

from app.controllers import base
from app.controllers.v1.base import new_router
from app.models.exception import HttpException
from app.models.schema import (
    DouyinExtractRequest,
    DouyinExtractResponse,
    DouyinRewriteRequest,
    DouyinRewriteResponse,
)
from app.services import douyin
from app.utils import utils

# authentication dependency
router = new_router(dependencies=[Depends(base.verify_token)])


def _request_user_id(request: Request) -> int | None:
    user = getattr(getattr(request, "state", None), "user", None)
    return getattr(user, "id", None)


def _user_config_snapshot() -> dict | None:
    """捕获当前请求线程的用户配置快照，随任务传给后台线程。

    提取/改写依赖用户自己的 apikey 与 LLM key；后台线程不能访问请求
    上下文，提交时固化（与视频生成任务的配置隔离机制一致）。
    """
    from app.config import config as app_config

    current_override = app_config.get_user_config_override()
    if current_override:
        return copy.deepcopy(current_override)
    return None


@router.post(
    "/douyin/extract",
    response_model=DouyinExtractResponse,
    summary="Extract video script text from a Douyin link (async)",
    description=(
        "Resolves a Douyin video link / ID, fetches video data from the "
        "rockmoons platform API, downloads the audio and transcribes it "
        "locally with Whisper. Runs in a background task: the endpoint "
        "returns a task_id immediately; poll GET /douyin/tasks/{task_id} "
        "for stage progress and the final result. Each user must configure "
        "their own rockmoons API key (系统设置 → 抖音提取)."
    ),
)
def extract_douyin_text(request: Request, body: DouyinExtractRequest):
    # 抖音 apikey 为纯用户级配置：创建任务前立即校验，避免用户等到
    # 后台线程跑完才发现未配置（线程内仍会兜底校验，防快照失效）。
    from app.config import config as app_config

    if not app_config.douyin.get("apikey", ""):
        raise HttpException(
            "",
            status_code=400,
            message="请先在「系统设置 → 抖音提取」中配置你的抖音 APIKey",
        )
    user_id = _request_user_id(request)
    task_id = douyin.task_manager.create(
        user_id=user_id,
        kind="extract",
        payload={"url": body.url.strip()},
        config_snapshot=_user_config_snapshot(),
    )
    return utils.get_response(200, {"task_id": task_id, "status": "running"})


@router.post(
    "/douyin/rewrite",
    response_model=DouyinRewriteResponse,
    summary="Rewrite extracted Douyin script text (async, 6 modes)",
    description=(
        "AI rewrite for Douyin-extracted script text. Modes: dedup (default, "
        "voiceover-friendly), shorten, expand, style, quotes, split. Runs in "
        "a background task; poll GET /douyin/tasks/{task_id} for the result."
    ),
)
def rewrite_douyin_text(request: Request, body: DouyinRewriteRequest):
    user_id = _request_user_id(request)
    task_id = douyin.task_manager.create(
        user_id=user_id,
        kind="rewrite",
        payload={
            "text": body.text,
            "mode": body.mode,
            "target_duration": body.target_duration,
            "style": body.style,
            "split_count": body.split_count,
        },
        config_snapshot=_user_config_snapshot(),
    )
    return utils.get_response(200, {"task_id": task_id, "status": "running"})


@router.get(
    "/douyin/tasks/{task_id}",
    summary="Poll Douyin extract/rewrite task status",
    description=(
        "Returns the task stage/progress/result. Tasks are user-scoped: "
        "querying another user's task returns 404."
    ),
)
def get_douyin_task(request: Request, task_id: str):
    user_id = _request_user_id(request)
    task = douyin.task_manager.get(task_id, user_id)
    if task is None:
        raise HttpException("", status_code=404, message=f"task not found: {task_id}")
    return utils.get_response(200, task)
