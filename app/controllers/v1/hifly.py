"""hifly 数字人管理接口：音色列表/克隆、数字人克隆。"""

import json
import os
import tempfile
import time
from pathlib import Path

from fastapi import Depends, File, Form, Request, UploadFile
from pydantic import BaseModel
from loguru import logger

from app.controllers import base
from app.controllers.v1.base import new_router
from app.models import const
from app.services import hifly, state as sm
from app.utils import utils

router = new_router(dependencies=[Depends(base.verify_token)])

_VOICE_EXTENSIONS = ("mp3", "m4a", "wav")
_AVATAR_VIDEO_EXTENSIONS = ("mp4", "mov")
_AVATAR_IMAGE_EXTENSIONS = ("jpg", "jpeg", "png")
# 与 hifly 服务层的文档限制保持一致：声音训练音频 20MB、克隆视频 500MB。
_MAX_VOICE_BYTES = 20 * 1024 * 1024
_MAX_AVATAR_VIDEO_BYTES = 500 * 1024 * 1024
_MAX_AVATAR_IMAGE_BYTES = 20 * 1024 * 1024


class VoiceEditRequest(BaseModel):
    rate: float = 1.0
    volume: float = 1.0
    pitch: float = 1.0


def _save_upload(upload: UploadFile, suffix: str, max_bytes: int) -> str:
    """分块保存上传文件到临时目录，返回本地路径。

    边写边累计字节数，超过限制立即中止并清理，避免超大文件整读入内存或
    耗尽磁盘后才被服务层拒绝。
    """
    temp_dir = utils.storage_dir("temp", create=True)
    descriptor, temp_path = tempfile.mkstemp(
        prefix=".hifly-api-",
        suffix=suffix,
        dir=temp_dir,
    )
    os.close(descriptor)
    total_bytes = 0
    try:
        with open(temp_path, "wb") as buffer:
            while True:
                chunk = upload.file.read(1024 * 1024)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise ValueError("file exceeds the size limit")
                buffer.write(chunk)
    except Exception:
        try:
            os.remove(temp_path)
        except OSError:
            pass
        raise
    return temp_path


def _remove_temp(temp_path: str) -> None:
    try:
        os.remove(temp_path)
    except OSError as exc:
        logger.warning(
            f"failed to remove hifly api temp file: path={temp_path}, error={exc}"
        )


def _validate_extension(filename: str | None, allowed: tuple[str, ...]) -> str:
    if not filename:
        raise ValueError("missing file name")
    suffix = Path(filename).suffix.lower().lstrip(".")
    if suffix not in allowed:
        raise ValueError(f"unsupported file type: .{suffix}")
    return suffix


@router.get(
    "/digital-humans/credit",
    summary="Query hifly account credits",
    description=(
        "Returns the remaining hifly account credits by testing the API "
        "connection. Requires a configured hifly API token."
    ),
)
def get_digital_human_credits(request: Request):
    try:
        credits = hifly.test_connection()
    except hifly.HiflyError as exc:
        return utils.get_response(400, {"credits": 0, "error": str(exc)})
    return utils.get_response(200, {"credits": credits})


@router.patch(
    "/digital-human-voices/{voice}",
    summary="Adjust a cloned voice parameters",
    description=(
        "Adjust rate/volume/pitch of a hifly voice. rate 0.5~2.0, "
        "volume/pitch 0.1~2.0; all three values are required by hifly."
    ),
)
def edit_digital_human_voice(
    request: Request,
    voice: str,
    body: VoiceEditRequest,
):
    try:
        hifly.edit_voice(
            voice, rate=body.rate, volume=body.volume, pitch=body.pitch
        )
    except hifly.HiflyError as exc:
        return utils.get_response(400, {"error": str(exc)})
    return utils.get_response(200)


@router.get(
    "/digital-human-voices",
    summary="List hifly voices",
    description=(
        "Returns the hifly voice list (own clones and public voices) from the "
        "voice/list API. Requires a configured hifly API token."
    ),
)
def list_digital_human_voices(request: Request):
    try:
        voices = hifly.list_voices()
    except hifly.HiflyError as exc:
        return utils.get_response(400, {"voices": [], "error": str(exc)})
    return utils.get_response(200, {"voices": voices})


@router.post(
    "/digital-human-voices",
    summary="Clone a hifly voice",
    description=(
        "Upload training audio (mp3/m4a/wav, 5s~3min, up to 20MB) and clone a "
        "voice. Blocks until the clone task finishes."
    ),
)
def clone_digital_human_voice(
    request: Request,
    file: UploadFile = File(...),  # noqa: B008 - FastAPI 要求参数默认值中构造依赖
    title: str = Form(""),
):
    try:
        suffix = _validate_extension(file.filename, _VOICE_EXTENSIONS)
        temp_path = _save_upload(file, f".{suffix}", _MAX_VOICE_BYTES)
        try:
            result = hifly.create_voice(title=title, audio_file=temp_path)
        finally:
            _remove_temp(temp_path)
    except ValueError as exc:
        return utils.get_response(400, {"error": str(exc)})
    except hifly.HiflyError as exc:
        return utils.get_response(400, {"error": str(exc)})
    return utils.get_response(
        200,
        {
            "voice": result.get("voice"),
            "demo_url": result.get("demo_url"),
        },
    )


@router.post(
    "/digital-human-clones",
    summary="Clone a digital human avatar",
    description=(
        "Upload a video (mp4/mov, up to 500MB) or an image (jpg/png) and clone "
        "a digital human avatar. Image cloning consumes credits. Blocks until "
        "the clone task finishes."
    ),
)
def clone_digital_human(
    request: Request,
    file: UploadFile = File(...),  # noqa: B008 - FastAPI 要求参数默认值中构造依赖
    clone_type: str = Form("video"),
    title: str = Form(""),
    model: int = Form(2),
):
    try:
        if clone_type == "video":
            suffix = _validate_extension(file.filename, _AVATAR_VIDEO_EXTENSIONS)
            temp_path = _save_upload(file, f".{suffix}", _MAX_AVATAR_VIDEO_BYTES)
            try:
                result = hifly.create_avatar_by_video(
                    video_file=temp_path, title=title
                )
            finally:
                _remove_temp(temp_path)
        elif clone_type == "image":
            suffix = _validate_extension(file.filename, _AVATAR_IMAGE_EXTENSIONS)
            temp_path = _save_upload(file, f".{suffix}", _MAX_AVATAR_IMAGE_BYTES)
            try:
                result = hifly.create_avatar_by_image(
                    image_file=temp_path, title=title, model=model
                )
            finally:
                _remove_temp(temp_path)
        else:
            return utils.get_response(
                400, {"error": "clone_type must be 'video' or 'image'"}
            )
    except ValueError as exc:
        return utils.get_response(400, {"error": str(exc)})
    except hifly.HiflyError as exc:
        return utils.get_response(400, {"error": str(exc)})
    return utils.get_response(
        200,
        {
            "avatar": result.get("avatar"),
        },
    )


class AudioTtsRequest(BaseModel):
    voice: str = ""  # hifly 音色 ID
    text: str = ""  # 文案，≤10000 字
    title: str = ""  # 可选，作品名称 ≤20 字


@router.post(
    "/audio-tts",
    summary="Generate pure audio via hifly TTS",
    description=(
        "Synthesize audio from text using a hifly voice (audio/create_by_tts). "
        "Blocks until the task finishes and returns a local downloadable URL "
        "under /tasks/... Consumes hifly credits."
    ),
)
def generate_audio_tts(request: Request, body: AudioTtsRequest):
    voice = str(body.voice or "").strip()
    text = str(body.text or "").strip()
    if not voice:
        return utils.get_response(400, {"error": "hifly 音色（voice）未指定"})
    if not text:
        return utils.get_response(400, {"error": "文案不能为空"})
    if len(text) > 10000:
        return utils.get_response(400, {"error": "文案不能超过 10000 字"})
    task_id = utils.get_uuid()
    # 归属：与视频任务一致，登记 user_id 并写 owner.json，普通用户可管理、
    # 重启后可恢复，无主任务不会出现。
    user = getattr(getattr(request, "state", None), "user", None)
    user_id = user.id if user is not None else None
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
    # 登记任务状态：产物可被任务列表/删除/重启恢复逻辑纳管，不再成为孤儿文件。
    try:
        sm.state.update_task(
            task_id,
            state=const.TASK_STATE_PROCESSING,
            progress=10,
            user_id=user_id,
            params={"video_subject": body.title or "Hifly 纯音频", "video_source": "hifly"},
            created_at=time.time(),
        )
        output_path = hifly.generate_audio_by_tts(
            task_id=task_id,
            voice=voice,
            text=text,
            title=body.title or "",
        )
        sm.state.update_task(
            task_id,
            state=const.TASK_STATE_COMPLETE,
            progress=100,
            videos=[output_path],
            script=text,
        )
    except Exception as exc:
        # 只捕获 HiflyError 时 OSError/超时等会让任务永久卡在 PROCESSING
        # （无法删除）；任何失败都收敛为 FAILED 状态。
        sm.state.update_task(
            task_id, state=const.TASK_STATE_FAILED, progress=0, error=str(exc)
        )
        logger.exception(f"hifly audio-tts task failed, task_id: {task_id}")
        return utils.get_response(400, {"error": str(exc)})
    filename = os.path.basename(output_path)
    download_url = f"/tasks/{task_id}/{filename}"
    return utils.get_response(
        200,
        {
            "task_id": task_id,
            "url": download_url,
            "filename": filename,
        },
    )
