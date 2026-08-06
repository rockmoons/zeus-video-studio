import copy
import glob
import json
import os
import pathlib
import shutil
import time
from typing import Union

from fastapi import BackgroundTasks, Depends, Path, Query, Request, UploadFile
from fastapi.params import File
from fastapi.responses import FileResponse, StreamingResponse
from loguru import logger

from app.config import config
from app.controllers import base
from app.controllers.manager.base_manager import TaskQueueFullError
from app.controllers.manager.memory_manager import InMemoryTaskManager
from app.controllers.manager.redis_manager import RedisTaskManager
from app.controllers.v1.base import new_router
from app.models.exception import HttpException
from app.models.schema import (
    AudioRequest,
    BgmRetrieveResponse,
    BgmUploadResponse,
    SubtitleRequest,
    TaskDeletionResponse,
    TaskListResponse,
    TaskQueryRequest,
    TaskQueryResponse,
    TaskResponse,
    TaskVideoRequest,
    VideoMaterialUploadResponse,
    VideoMaterialRetrieveResponse
)
from app.services import bgm as bgm_service
from app.services import state as sm
from app.services import task as tm
from app.utils import file_security, utils

# 认证依赖项
# router = new_router(dependencies=[Depends(base.verify_token)])
router = new_router()

_enable_redis = config.app.get("enable_redis", False)
_redis_host = config.app.get("redis_host", "localhost")
_redis_port = config.app.get("redis_port", 6379)
_redis_db = config.app.get("redis_db", 0)
_redis_password = config.app.get("redis_password", None)
_max_concurrent_tasks = config.app.get("max_concurrent_tasks", 5)
_max_queued_tasks = config.app.get("max_queued_tasks", 100)

redis_url = f"redis://:{_redis_password}@{_redis_host}:{_redis_port}/{_redis_db}"
# 根据配置选择合适的任务管理器
if _enable_redis:
    task_manager = RedisTaskManager(
        max_concurrent_tasks=_max_concurrent_tasks,
        redis_url=redis_url,
        max_queued_tasks=_max_queued_tasks,
    )
else:
    task_manager = InMemoryTaskManager(
        max_concurrent_tasks=_max_concurrent_tasks,
        max_queued_tasks=_max_queued_tasks,
    )


def _sanitize_upload_filename(filename: str, request_id: str) -> str:
    # 浏览器或客户端有时会附带目录信息，甚至可能夹带 ../ 这类穿越片段。
    # 这里只保留纯文件名，避免上传接口把文件写到目标目录之外。
    normalized_name = (filename or "").replace("\\", "/").split("/")[-1].strip()
    if not normalized_name or normalized_name in {".", ".."}:
        raise HttpException(
            task_id=request_id,
            status_code=400,
            message=f"{request_id}: invalid filename",
        )
    return normalized_name


def _resolve_path_within_directory(base_dir: str, unsafe_path: str, request_id: str) -> str:
    try:
        return file_security.resolve_path_within_directory(base_dir, unsafe_path)
    except ValueError as exc:
        logger.warning(
            f"reject unsafe file path, request_id: {request_id}, path: {unsafe_path}, "
            f"error: {str(exc)}"
        )
        raise HttpException(
            task_id=request_id,
            status_code=404 if str(exc) == "file does not exist" else 403,
            message=f"{request_id}: invalid file path",
        )


def _public_task_data(task: dict) -> dict:
    """复制任务状态并移除仅用于服务端进程协调的内部字段。"""
    public_task = dict(task)
    public_task.pop("cross_post_owner", None)
    return public_task


def _task_file_to_uri(file: str, endpoint: str, task_dir: str, request_id: str) -> str:
    if not isinstance(file, str):
        return file

    if file.startswith(("http://", "https://")):
        return file

    try:
        resolved_path = file_security.resolve_path_within_directory(task_dir, file)
    except ValueError as exc:
        # 任务状态理论上只应保存任务目录内的产物路径。这里不再继续拼接 URL，
        # 避免把异常路径包装成可访问链接；同时保留原值，便于排查历史脏数据。
        logger.warning(
            f"skip unsafe task output path, request_id: {request_id}, path: {file}, "
            f"error: {str(exc)}"
        )
        return file

    relative_path = os.path.relpath(resolved_path, task_dir).replace("\\", "/")
    uri_path = f"tasks/{relative_path}"
    if endpoint:
        return f"{endpoint.rstrip('/')}/{uri_path}"
    return f"/{uri_path}"


def _parse_byte_range(
    range_header: str | None, file_size: int, request_id: str
) -> tuple[int, int]:
    """解析单段 HTTP Range，并把无效或越界请求稳定转换成 416。"""
    if file_size <= 0:
        raise HttpException(
            task_id=request_id,
            status_code=416,
            message=f"{request_id}: requested range is not satisfiable",
        )

    if not range_header:
        return 0, file_size - 1

    try:
        # 视频播放器这里只需要单段 bytes range。拒绝多段请求可以避免返回体
        # 与 Content-Range 不一致，也避免异常字符串落入 int() 产生 500。
        if not range_header.startswith("bytes=") or "," in range_header:
            raise ValueError("unsupported range format")
        start_text, end_text = range_header[6:].split("-", 1)
        if not start_text and not end_text:
            raise ValueError("empty range")

        if not start_text:
            suffix_length = int(end_text)
            if suffix_length <= 0:
                raise ValueError("invalid suffix length")
            start = max(file_size - suffix_length, 0)
            end = file_size - 1
        else:
            start = int(start_text)
            end = int(end_text) if end_text else file_size - 1
            if start < 0 or start >= file_size or end < start:
                raise ValueError("range outside file")
            end = min(end, file_size - 1)
    except (TypeError, ValueError) as exc:
        logger.warning(
            f"reject invalid video range, request_id: {request_id}, "
            f"range: {range_header}, file_size: {file_size}, error: {str(exc)}"
        )
        raise HttpException(
            task_id=request_id,
            status_code=416,
            message=f"{request_id}: requested range is not satisfiable",
        ) from exc

    return start, end


@router.post(
    "/videos",
    response_model=TaskResponse,
    summary="Generate a short video",
    dependencies=[Depends(base.verify_token)],
)
def create_video(
    background_tasks: BackgroundTasks, request: Request, body: TaskVideoRequest
):
    return create_task(request, body, stop_at="video")


@router.post(
    "/subtitle",
    response_model=TaskResponse,
    summary="Generate subtitle only",
    dependencies=[Depends(base.verify_token)],
)
def create_subtitle(
    background_tasks: BackgroundTasks, request: Request, body: SubtitleRequest
):
    return create_task(request, body, stop_at="subtitle")


@router.post(
    "/audio",
    response_model=TaskResponse,
    summary="Generate audio only",
    dependencies=[Depends(base.verify_token)],
)
def create_audio(
    background_tasks: BackgroundTasks, request: Request, body: AudioRequest
):
    return create_task(request, body, stop_at="audio")


def create_task(
    request: Request,
    body: Union[TaskVideoRequest, SubtitleRequest, AudioRequest],
    stop_at: str,
):
    task_id = utils.get_uuid()
    request_id = base.get_task_id(request)
    # 多用户：任务归属当前认证用户；平台 key 或无鉴权调用视为平台任务。
    user_id = _request_user_id(request)
    # 空内容任务直接拒绝：subject 与 script 均为空时任务必然失败。
    subject = str(getattr(body, "video_subject", "") or "").strip()
    script = str(getattr(body, "video_script", "") or "").strip()
    if not subject and not script:
        raise HttpException(
            task_id=task_id,
            status_code=400,
            message=f"{request_id}: video_subject and video_script cannot both be empty",
        )
    try:
        task = {
            "task_id": task_id,
            "request_id": request_id,
            "params": body.model_dump(),
        }
        # params 必须随任务记录一起持久化：作品页标题、最近作品等展示都依赖它。
        sm.state.update_task(
            task_id,
            user_id=user_id,
            params=task["params"],
            created_at=time.time(),
        )
        # 归属写入磁盘（owner.json），进程重启后恢复逻辑能还原 user_id。
        if user_id is not None:
            try:
                task_owner_dir = utils.task_dir(task_id)
                os.makedirs(task_owner_dir, exist_ok=True)
                with open(
                    os.path.join(task_owner_dir, "owner.json"),
                    "w",
                    encoding="utf-8",
                ) as owner_file:
                    json.dump({"user_id": user_id}, owner_file)
            except OSError as exc:
                logger.warning(
                    f"failed to write task owner file, task_id={task_id}, error={exc}"
                )
        # 捕获当前请求线程的用户配置快照，随任务传给工作线程（仿 WebUI）：
        # 任务全程使用该用户自己的 LLM/TTS/素材配置，避免 API 与 WebUI 行为分裂。
        from app.config import config as app_config

        user_config_snapshot = None
        current_override = app_config.get_user_config_override()
        if current_override:
            user_config_snapshot = copy.deepcopy(current_override)
        task_manager.add_task(
            tm.start,
            task_id=task_id,
            params=body,
            stop_at=stop_at,
            _user_config=user_config_snapshot,
            _user_id=user_id,
        )
        logger.success(f"Task created: {utils.to_json(task)}")
        return utils.get_response(200, task)
    except TaskQueueFullError as e:
        sm.state.delete_task(task_id)
        # 队列拒绝时任务从未开始执行：任务目录里只有 owner.json 空壳，
        # 一并清理，避免磁盘残留无意义目录。
        try:
            shutil.rmtree(utils.task_dir(task_id), ignore_errors=True)
        except OSError:
            pass
        logger.warning(
            f"reject task because queue is full, request_id: {request_id}, task_id: {task_id}"
        )
        raise HttpException(
            task_id=task_id, status_code=429, message=f"{request_id}: {str(e)}"
        )
    except ValueError as e:
        raise HttpException(
            task_id=task_id, status_code=400, message=f"{request_id}: {str(e)}"
        )


def _request_user_id(request: Request) -> int | None:
    """当前请求的用户 id；平台 key / 匿名调用返回 None。"""
    user = getattr(getattr(request, "state", None), "user", None)
    return user.id if user is not None else None


def _is_admin_request(request: Request) -> bool:
    user = getattr(getattr(request, "state", None), "user", None)
    return user is not None and user.role == "admin"


def _ensure_task_accessible(request: Request, task_id: str) -> None:
    """文件访问的归属校验：普通用户只能访问自己的任务文件。

    与 get_task/delete_video 同一套规则——管理员可见全部；无主（平台）任务
    仅管理员可见；非本人直接 404（不泄露任务是否存在）。
    """
    request_id = base.get_task_id(request)
    task = sm.state.get_task(task_id)
    if not task:
        raise HttpException(
            task_id=task_id,
            status_code=404,
            message=f"{request_id}: task not found",
        )
    task_owner = task.get("user_id")
    if (
        not _is_admin_request(request)
        and (task_owner is None or task_owner != _request_user_id(request))
    ):
        raise HttpException(
            task_id=task_id,
            status_code=404,
            message=f"{request_id}: task not found",
        )


@router.get(
    "/tasks",
    response_model=TaskListResponse,
    summary="Get all tasks",
    dependencies=[Depends(base.verify_token)],
)
def get_all_tasks(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1),
):
    user_id = _request_user_id(request)
    if _is_admin_request(request) or user_id is None:
        # 管理员与平台访问可见全部任务；普通用户只看到自己的。
        tasks, total = sm.state.get_all_tasks(page, page_size)
    else:
        tasks, total = sm.state.get_all_tasks(page, page_size, user_id=user_id)

    task_dir = utils.task_dir()
    request_id = base.get_task_id(request)
    endpoint = config.app.get("endpoint", "").rstrip("/")

    def _task_item(task: dict) -> dict:
        item = _public_task_data(task)
        # 列表接口也返回可访问的产物 URL：作品页播放/下载无需二次请求。
        for key in ("videos", "combined_videos", "materials"):
            if task.get(key):
                item[key] = [
                    _task_file_to_uri(v, endpoint, task_dir, request_id)
                    for v in task[key]
                ]
        for key in ("cover", "audio_file", "subtitle_path"):
            if task.get(key):
                item[key] = _task_file_to_uri(task[key], endpoint, task_dir, request_id)
        # 短视频平台发布摘要（步骤6/作品页徽章聚合；普通用户只见自己的记录）。
        # 仅真实任务（含 task_id）附加，避免历史/测试任务引入多余字段。
        if task.get("task_id"):
            try:
                from app.services.publish import store as publish_store
                item["publish_summary"] = publish_store.publish_summary(
                    task["task_id"],
                    user_id=None if _is_admin_request(request) else _request_user_id(request),
                )
            except Exception:
                item["publish_summary"] = []
        return item

    response = {
        "tasks": [_task_item(task) for task in tasks],
        "total": total,
        "page": page,
        "page_size": page_size,
    }
    return utils.get_response(200, response)



@router.get(
    "/tasks/{task_id}",
    response_model=TaskQueryResponse,
    summary="Query task status",
    dependencies=[Depends(base.verify_token)],
)
def get_task(
    request: Request,
    task_id: str = Path(..., description="Task ID"),
    query: TaskQueryRequest = Depends(),
):
    request_id = base.get_task_id(request)
    endpoint = config.app.get("endpoint", "").rstrip("/")
    task = sm.state.get_task(task_id)
    if task:
        # 归属校验：普通用户只能查询自己的任务；无主平台任务仅管理员可见。
        task_owner = task.get("user_id")
        if (
            not _is_admin_request(request)
            and (task_owner is None or task_owner != _request_user_id(request))
        ):
            raise HttpException(
                task_id=task_id,
                status_code=404,
                message=f"{request_id}: task not found",
            )
        task_dir = utils.task_dir()
        response_task = _public_task_data(task)

        if "videos" in task:
            response_task["videos"] = [
                _task_file_to_uri(v, endpoint, task_dir, request_id)
                for v in task["videos"]
            ]
        if "combined_videos" in task:
            response_task["combined_videos"] = [
                _task_file_to_uri(v, endpoint, task_dir, request_id)
                for v in task["combined_videos"]
            ]
        if "materials" in task:
            response_task["materials"] = [
                _task_file_to_uri(v, endpoint, task_dir, request_id)
                for v in task["materials"]
            ]
        if task.get("cover"):
            response_task["cover"] = _task_file_to_uri(
                task["cover"], endpoint, task_dir, request_id
            )
        if task.get("audio_file"):
            response_task["audio_file"] = _task_file_to_uri(
                task["audio_file"], endpoint, task_dir, request_id
            )
        if task.get("subtitle_path"):
            response_task["subtitle_path"] = _task_file_to_uri(
                task["subtitle_path"], endpoint, task_dir, request_id
            )
        # 短视频平台发布摘要（步骤6/作品页徽章聚合）
        if task.get("task_id"):
            try:
                from app.services.publish import store as publish_store
                response_task["publish_summary"] = publish_store.publish_summary(
                    task["task_id"],
                    user_id=None if _is_admin_request(request) else _request_user_id(request),
                )
            except Exception:
                response_task["publish_summary"] = []
        return utils.get_response(200, response_task)

    raise HttpException(
        task_id=task_id, status_code=404, message=f"{request_id}: task not found"
    )


@router.delete(
    "/tasks/{task_id}",
    response_model=TaskDeletionResponse,
    summary="Delete a generated short video task",
    dependencies=[Depends(base.verify_token)],
)
def delete_video(request: Request, task_id: str = Path(..., description="Task ID")):
    request_id = base.get_task_id(request)
    task = sm.state.get_task(task_id)
    if task:
        # 归属校验：普通用户只能删除自己的任务；无主平台任务仅管理员可删。
        task_owner = task.get("user_id")
        if (
            not _is_admin_request(request)
            and (task_owner is None or task_owner != _request_user_id(request))
        ):
            raise HttpException(
                task_id=task_id,
                status_code=404,
                message=f"{request_id}: task not found",
            )
        if tm.is_task_busy(task):
            logger.warning(
                f"refuse to delete busy task, request_id: {request_id}, "
                f"task_id: {task_id}, state: {task.get('state')}, "
                f"cross_post_state: {task.get('cross_post_state')}"
            )
            raise HttpException(
                task_id=task_id,
                status_code=409,
                message=f"{request_id}: task is still running",
            )

        tasks_dir = utils.task_dir()
        current_task_dir = os.path.join(tasks_dir, task_id)
        if os.path.exists(current_task_dir):
            shutil.rmtree(current_task_dir)

        sm.state.delete_task(task_id)
        logger.success(f"video deleted: {utils.to_json(task)}")
        return utils.get_response(200)

    raise HttpException(
        task_id=task_id, status_code=404, message=f"{request_id}: task not found"
    )


@router.get(
    "/musics", response_model=BgmRetrieveResponse, summary="Retrieve local BGM files",
    dependencies=[Depends(base.verify_token)],
)
def get_bgm_list(request: Request):
    bgm_list = []
    for file in bgm_service.list_bgm_files():
        filename = os.path.basename(file)
        bgm_list.append(
            {
                "name": filename,
                "size": os.path.getsize(file),
                # 只返回文件名，避免把服务器绝对路径暴露给调用方。服务端会
                # 在 storage/bgm 和 resource/songs 两个白名单目录中重新解析。
                "file": filename,
            }
        )
    response = {"files": bgm_list}
    return utils.get_response(200, response)


@router.post(
    "/musics",
    response_model=BgmUploadResponse,
    summary="Upload a background music file",
    description=(
        "Validate an MP3, M4A, AAC, WAV, FLAC, OGG, OPUS, or WMA file up to "
        "30 MB and store it under an immutable UUID filename in storage/bgm."
    ),
    responses={
        400: {"description": "The filename, format, size, or audio stream is invalid"},
        500: {"description": "FFmpeg validation or persistent storage is unavailable"},
    },
    dependencies=[Depends(base.verify_token)],
)
def upload_bgm_file(request: Request, file: UploadFile = File(...)):
    request_id = base.get_task_id(request)
    try:
        safe_filename = bgm_service.save_bgm_upload(file.filename, file.file)
    except bgm_service.BgmUploadError as exc:
        # 上传失败通常可以由用户更换文件后恢复，因此记录 request_id 和明确原因，
        # 但不输出文件内容或绝对路径，避免日志泄露用户数据。
        logger.warning(
            f"background music upload rejected: request_id={request_id}, error={str(exc)}"
        )
        raise HttpException(
            task_id=request_id,
            status_code=400,
            message=f"{request_id}: {str(exc)}",
        )
    except bgm_service.BgmServiceError as exc:
        # 工具链或存储故障属于服务端问题，不能伪装成用户文件错误。日志保留
        # request_id 和内部原因，HTTP 响应只返回稳定文案，避免暴露服务器路径。
        logger.error(
            f"background music upload failed: request_id={request_id}, error={str(exc)}"
        )
        raise HttpException(
            task_id=request_id,
            status_code=500,
            message=f"{request_id}: background music validation is unavailable",
        )

    response = {"file": safe_filename}
    return utils.get_response(200, response)

@router.get(
    "/video_materials", response_model=VideoMaterialRetrieveResponse, summary="Retrieve local video materials",
    dependencies=[Depends(base.verify_token)],
)
def get_video_materials_list(request: Request):
    allowed_suffixes = ("mp4", "mov", "avi", "flv", "mkv", "jpg", "jpeg", "png")
    local_videos_dir = utils.storage_dir("local_videos", create=True)
    files = []
    for suffix in allowed_suffixes:
        files.extend(glob.glob(os.path.join(local_videos_dir, f"*.{suffix}")))
    # 文件系统枚举顺序不稳定，直接返回会导致“顺序拼接”在不同机器或不同
    # 时刻表现不一致。这里统一按文件名排序，至少保证服务端返回顺序可预测。
    files.sort(key=lambda file_path: os.path.basename(file_path).lower())
    video_materials_list = []
    for file in files:
        filename = os.path.basename(file)
        video_materials_list.append(
            {
                "name": filename,
                "size": os.path.getsize(file),
                # 与 BGM 一样，只返回文件名；创建任务时再在 local_videos
                # 白名单目录内解析，避免 API 泄露宿主机绝对路径。
                "file": filename,
            }
        )
    response = {"files": video_materials_list}
    return utils.get_response(200, response)


@router.post(
    "/video_materials",
    response_model=VideoMaterialUploadResponse,
    summary="Upload the video material file to the local videos directory",
    dependencies=[Depends(base.verify_token)],
)
def upload_video_material_file(request: Request, file: UploadFile = File(...)):
    request_id = base.get_task_id(request)
    safe_filename = _sanitize_upload_filename(file.filename, request_id)
    # check file ext
    allowed_suffixes = ("mp4", "mov", "avi", "flv", "mkv", "jpg", "jpeg", "png")
    suffix = pathlib.Path(safe_filename).suffix.lower().lstrip(".")
    # 按完整扩展名校验，既兼容 .MOV 这类大写后缀，也避免 photojpg 这种没有
    # 点号的文件名因为 endswith("jpg") 被误当成合法图片。
    if suffix in allowed_suffixes:
        local_videos_dir = utils.storage_dir("local_videos", create=True)
        # 随机文件名，避免同名覆盖他人素材；保留扩展名便于下游识别。
        stored_name = f"{utils.get_uuid()}.{suffix}"
        save_path = os.path.join(local_videos_dir, stored_name)
        # 魔数兜底校验：扩展名白名单可被改名绕过，文件头签名不可伪造常见格式
        file.file.seek(0)
        head = file.file.read(16)
        detected = file_security.detect_media_type(head)
        if detected == "jpeg":
            detected = "jpg"
        if detected not in {"mp4", "mov", "avi", "flv", "mkv", "jpg", "png"}:
            raise HttpException(
                "", status_code=400,
                message=f"{request_id}: file content does not match allowed media types",
            )
        file.file.seek(0)
        # 流式分块写入并限制单文件大小，避免整文件读入内存导致 DoS。
        max_bytes = 500 * 1024 * 1024  # 500 MB
        total_bytes = 0
        try:
            with open(save_path, "wb+") as buffer:
                file.file.seek(0)
                while True:
                    chunk = file.file.read(1024 * 1024)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > max_bytes:
                        raise ValueError(
                            f"video material exceeds {max_bytes // (1024 * 1024)} MB"
                        )
                    buffer.write(chunk)
        except Exception:
            if os.path.exists(save_path):
                os.remove(save_path)
            raise
        response = {"file": stored_name}
        return utils.get_response(200, response)

    raise HttpException(
        "", status_code=400, message=f"{request_id}: Only files with extensions {', '.join(allowed_suffixes)} can be uploaded"
    )


@router.get(
    "/voices",
    summary="List available TTS voices grouped by provider",
    dependencies=[Depends(base.verify_token)],
)
def list_voices(request: Request):
    """返回按 TTS provider 分组的音色列表，名称格式与任务参数 voice_name 一致。"""
    from app.services import voice as voice_service

    groups = []

    # Edge TTS / Azure V1（免费，默认）
    edge_voices = [
        {"value": "zh-CN-XiaoxiaoNeural-Female", "label": "晓晓 · 温暖自然", "meta": "普通话 · 女声 · Edge TTS"},
        {"value": "zh-CN-YunxiNeural-Male", "label": "云希 · 沉稳讲述", "meta": "普通话 · 男声 · Edge TTS"},
        {"value": "zh-CN-YunyangNeural-Male", "label": "云扬 · 新闻播报", "meta": "普通话 · 男声 · Edge TTS"},
        {"value": "zh-CN-XiaoyiNeural-Female", "label": "晓伊 · 活泼少女", "meta": "普通话 · 女声 · Edge TTS"},
        {"value": "zh-CN-XiaohanNeural-Female", "label": "晓涵 · 温柔知性", "meta": "普通话 · 女声 · Edge TTS"},
        {"value": "zh-CN-YunjianNeural-Male", "label": "云健 · 影视解说", "meta": "普通话 · 男声 · Edge TTS"},
        {"value": "zh-HK-HiuGaaiNeural-Female", "label": "曉佳 · 粤语女声", "meta": "粤语 · 女声 · Edge TTS"},
        {"value": "zh-TW-HsiaoChenNeural-Female", "label": "曉臻 · 台普女声", "meta": "国语（台湾）· 女声 · Edge TTS"},
        {"value": "en-US-JennyNeural-Female", "label": "Jenny · Conversational", "meta": "English · Female · Edge TTS"},
        {"value": "en-US-GuyNeural-Male", "label": "Guy · Professional", "meta": "English · Male · Edge TTS"},
        {"value": "en-US-AriaNeural-Female", "label": "Aria · Expressive", "meta": "English · Female · Edge TTS"},
        {"value": "ja-JP-NanamiNeural-Female", "label": "Nanami · Natural", "meta": "日本語 · 女声 · Edge TTS"},
        {"value": "ko-KR-SunHiNeural-Female", "label": "SunHi · Bright", "meta": "한국어 · 女声 · Edge TTS"},
    ]
    groups.append({"provider": "edge-tts", "name": "Edge TTS", "voices": edge_voices})

    # Azure V2
    try:
        azure_v2 = voice_service.get_all_azure_voices()
        if azure_v2:
            azure_voices = []
            for v in azure_v2[:30]:
                parts = v.split("-")
                label = v
                meta = "Azure TTS V2"
                if len(parts) >= 3:
                    label = parts[-1]
                    meta = f"{'-'.join(parts[:2])} · Azure TTS V2"
                azure_voices.append({"value": f"azure-v2:{v}", "label": label, "meta": meta})
            if azure_voices:
                groups.append({"provider": "azure-tts-v2", "name": "Azure TTS V2", "voices": azure_voices})
    except Exception as e:
        logger.debug(f"azure v2 voices unavailable: {e}")

    # SiliconFlow
    try:
        sf_voices = voice_service.get_siliconflow_voices()
        if sf_voices:
            sf_list = [{"value": f"siliconflow:{v}", "label": v.split("::")[-1] if "::" in v else v, "meta": "SiliconFlow TTS"} for v in sf_voices]
            groups.append({"provider": "siliconflow", "name": "SiliconFlow", "voices": sf_list})
    except Exception as e:
        logger.debug(f"siliconflow voices unavailable: {e}")

    # ElevenLabs（需要 API key）
    try:
        api_key = config.app.get("elevenlabs_api_key", "") or ""
        if api_key.strip():
            el_voices = voice_service.get_elevenlabs_voices(api_key.strip())
            if el_voices:
                el_list = [{"value": f"elevenlabs:{v}", "label": v, "meta": "ElevenLabs"} for v in el_voices]
                groups.append({"provider": "elevenlabs", "name": "ElevenLabs", "voices": el_list})
    except Exception as e:
        logger.debug(f"elevenlabs voices unavailable: {e}")

    # Gemini
    try:
        gem_voices = voice_service.get_gemini_voices()
        if gem_voices:
            gem_list = [{"value": f"gemini:{v}", "label": v, "meta": "Gemini TTS"} for v in gem_voices]
            groups.append({"provider": "gemini-tts", "name": "Gemini TTS", "voices": gem_list})
    except Exception as e:
        logger.debug(f"gemini voices unavailable: {e}")

    # MiMo
    try:
        mimo_voices = voice_service.get_mimo_voices()
        if mimo_voices:
            mimo_list = [{"value": f"mimo:{v}", "label": v, "meta": "MiMo TTS"} for v in mimo_voices]
            groups.append({"provider": "mimo-tts", "name": "MiMo TTS", "voices": mimo_list})
    except Exception as e:
        logger.debug(f"mimo voices unavailable: {e}")

    # Chatterbox
    try:
        cb_voices = voice_service.get_chatterbox_voices()
        if cb_voices:
            cb_list = [{"value": f"chatterbox:{v}", "label": v, "meta": "Chatterbox TTS"} for v in cb_voices]
            groups.append({"provider": "chatterbox", "name": "Chatterbox", "voices": cb_list})
    except Exception as e:
        logger.debug(f"chatterbox voices unavailable: {e}")

    return utils.get_response(200, {"groups": groups})


@router.post(
    "/audios",
    summary="Upload a custom narration audio file",
    dependencies=[Depends(base.verify_token)],
)
def upload_custom_audio_file(request: Request, file: UploadFile = File(...)):
    """保存新 Web 前端上传的自定义配音，返回项目根目录内的安全相对路径。"""
    request_id = base.get_task_id(request)
    safe_filename = _sanitize_upload_filename(file.filename, request_id)
    allowed_suffixes = ("mp3", "m4a", "aac", "wav", "flac", "ogg", "opus", "wma")
    suffix = pathlib.Path(safe_filename).suffix.lower().lstrip(".")
    if suffix not in allowed_suffixes:
        raise HttpException(
            task_id=request_id,
            status_code=400,
            message=f"{request_id}: unsupported custom audio type",
        )

    upload_dir = utils.storage_dir("custom_audio", create=True)
    stored_name = f"{utils.get_uuid()}.{suffix}"
    save_path = os.path.join(upload_dir, stored_name)
    # 魔数兜底校验：扩展名可被改名绕过，文件头签名不可伪造常见音频格式
    file.file.seek(0)
    head = file.file.read(16)
    detected = file_security.detect_media_type(head)
    if detected not in {"mp3", "m4a", "wav", "flac", "ogg"}:
        raise HttpException(
            "", status_code=400,
            message=f"{request_id}: file content does not match allowed audio types",
        )
    file.file.seek(0)
    total_bytes = 0
    max_bytes = 100 * 1024 * 1024
    try:
        with open(save_path, "wb") as buffer:
            while True:
                chunk = file.file.read(1024 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise ValueError("custom audio exceeds 100 MB")
                buffer.write(chunk)
    except Exception:
        if os.path.exists(save_path):
            os.remove(save_path)
        raise

    relative_path = os.path.relpath(save_path, utils.root_dir()).replace("\\", "/")
    return utils.get_response(200, {"file": relative_path})

@router.get("/stream/{file_path:path}", dependencies=[Depends(base.verify_token)])
async def stream_video(request: Request, file_path: str):
    request_id = base.get_task_id(request)
    tasks_dir = utils.task_dir()
    video_path = _resolve_path_within_directory(tasks_dir, file_path, request_id)
    # 归属校验：file_path 形如 {task_id}/{filename}，首段即任务 id。
    _ensure_task_accessible(request, file_path.split("/", 1)[0])
    range_header = request.headers.get("Range")
    video_size = os.path.getsize(video_path)
    start, end = _parse_byte_range(range_header, video_size, request_id)
    length = end - start + 1

    def file_iterator(file_path, offset=0, bytes_to_read=None):
        with open(file_path, "rb") as f:
            f.seek(offset, os.SEEK_SET)
            remaining = bytes_to_read or video_size
            while remaining > 0:
                bytes_to_read = min(4096, remaining)
                data = f.read(bytes_to_read)
                if not data:
                    break
                remaining -= len(data)
                yield data

    response = StreamingResponse(
        file_iterator(video_path, start, length), media_type="video/mp4"
    )
    response.headers["Content-Range"] = f"bytes {start}-{end}/{video_size}"
    response.headers["Accept-Ranges"] = "bytes"
    response.headers["Content-Length"] = str(length)
    response.status_code = 206  # Partial Content

    return response


@router.get("/download/{file_path:path}", dependencies=[Depends(base.verify_token)])
async def download_video(request: Request, file_path: str):
    """
    download video
    :param request: Request request
    :param file_path: video file path, eg: /cd1727ed-3473-42a2-a7da-4faafafec72b/final-1.mp4
    :return: video file
    """
    request_id = base.get_task_id(request)
    tasks_dir = utils.task_dir()
    video_path = _resolve_path_within_directory(tasks_dir, file_path, request_id)
    _ensure_task_accessible(request, file_path.split("/", 1)[0])
    file_path = pathlib.Path(video_path)
    filename = file_path.stem
    extension = file_path.suffix
    headers = {"Content-Disposition": f"attachment; filename={filename}{extension}"}
    return FileResponse(
        path=video_path,
        headers=headers,
        filename=f"{filename}{extension}",
        media_type=f"video/{extension[1:]}",
    )
