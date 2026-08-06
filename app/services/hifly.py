"""Hifly 飞影数字人 API 服务封装。

能力覆盖：
1. 数字人视频创作：音频驱动（``create_by_audio``，复用项目 TTS 音频）与
   文本驱动（``create_by_tts``，使用 hifly 音色）；
2. 声音克隆：上传训练音频克隆音色（``voice/create``）、音色列表与参数调整；
3. 数字人克隆：用视频/图片克隆专属形象（``avatar/create_by_video|image``）。

视频创作流程：上传文件拿到 ``file_id`` → 提交任务拿到 hifly ``task_id`` →
轮询任务状态 → 完成后立即下载临时 ``video_Url`` 并落盘到任务目录。

接口文档：https://api.hifly.cc/hifly.html
"""

import math
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from typing import Any

import requests
from loguru import logger

from app.config import config
from app.utils import utils

DEFAULT_BASE_URL = "https://hfw-api.hifly.cc"
CREATE_UPLOAD_URL_PATH = "/api/v2/hifly/tool/create_upload_url"
CREATE_VIDEO_BY_AUDIO_PATH = "/api/v2/hifly/video/create_by_audio"
CREATE_VIDEO_BY_TTS_PATH = "/api/v2/hifly/video/create_by_tts"
CREATE_VIDEO_BY_TEMPLATE_PATH = "/api/v2/hifly/video/create_by_template"
CREATE_AUDIO_BY_TTS_PATH = "/api/v2/hifly/audio/create_by_tts"
VIDEO_TASK_PATH = "/api/v2/hifly/video/task"
AVATAR_LIST_PATH = "/api/v2/hifly/avatar/list"
AVATAR_CREATE_BY_VIDEO_PATH = "/api/v2/hifly/avatar/create_by_video"
AVATAR_CREATE_BY_IMAGE_PATH = "/api/v2/hifly/avatar/create_by_image"
AVATAR_TASK_PATH = "/api/v2/hifly/avatar/task"
VOICE_LIST_PATH = "/api/v2/hifly/voice/list"
VOICE_CREATE_PATH = "/api/v2/hifly/voice/create"
VOICE_EDIT_PATH = "/api/v2/hifly/voice/edit"
VOICE_TASK_PATH = "/api/v2/hifly/voice/task"
ACCOUNT_CREDIT_PATH = "/api/v2/hifly/account/credit"

# 文档限制：音频驱动 ≤100MB、5 秒 ~ 30 分钟；作品名 ≤20 字。
MAX_AUDIO_BYTES = 100 * 1024 * 1024
MIN_AUDIO_DURATION_SECONDS = 5
MAX_AUDIO_DURATION_SECONDS = 30 * 60
MAX_TITLE_LENGTH = 20
# 文本驱动：文案 ≤10000 字。
MAX_TTS_TEXT_LENGTH = 10000
# 声音克隆：训练音频 ≤20MB、5 秒 ~ 3 分钟；名称 ≤20 字；目前只支持 voice_type=8。
MAX_VOICE_AUDIO_BYTES = 20 * 1024 * 1024
MIN_VOICE_AUDIO_DURATION_SECONDS = 5
MAX_VOICE_AUDIO_DURATION_SECONDS = 3 * 60
MAX_VOICE_TITLE_LENGTH = 20
VOICE_TYPE_BASIC_V2 = 8
# 数字人克隆：视频 ≤500MB。
MAX_AVATAR_VIDEO_BYTES = 500 * 1024 * 1024

# 任务状态：1 等待中、2 处理中、3 完成、4 失败。
STATUS_WAITING = 1
STATUS_PROCESSING = 2
STATUS_COMPLETE = 3
STATUS_FAILED = 4


class HiflyError(RuntimeError):
    """表示 Hifly 请求、响应协议或数字人视频生成失败。"""

    def __init__(self, message: str, code: Any = None):
        super().__init__(message)
        self.code = code


# 文档错误码 → 面向用户的提示。未收录的错误码保留服务端 message。
_ERROR_CODE_MESSAGES = {
    11: "hifly 参数不正确",
    14: "hifly 找不到资源",
    1001: "hifly 正在生成中的作品数量达到上限，请稍后再试",
    1002: "hifly 积分不足，请前往个人中心充值",
    1005: "hifly 需要开通会员才能使用",
    1006: "hifly 会员等级不够",
    1009: "hifly 高保真声音已售罄",
    1011: "hifly 声音与名人相似，无法使用",
    1013: "hifly 声音克隆数量达到上限",
    1015: "hifly 提交的作品数量达到上限",
    2003: "hifly Token 无效，请在个人中心检查 API Token",
    2011: "hifly 文件大小超过限制",
    2012: "hifly 文件类型不支持",
    2013: "hifly 获取音频资源失败",
    2014: "hifly 获取视频资源失败",
    2015: "hifly 数字人克隆失败",
    2016: "hifly 获取图片资源失败",
}


def _error_message(code: Any, fallback: str) -> str:
    try:
        normalized_code = int(code)
    except (TypeError, ValueError):
        normalized_code = 0
    if normalized_code in _ERROR_CODE_MESSAGES:
        return _ERROR_CODE_MESSAGES[normalized_code]
    return fallback or f"hifly request failed (code={normalized_code})"


def get_api_key() -> str:
    """优先读取 WebUI 保存的配置，未配置时允许使用环境变量。"""
    configured_key = str(config.app.get("hifly_api_key", "") or "").strip()
    return configured_key or os.getenv("HIFLY_API_KEY", "").strip()


def is_enabled() -> bool:
    return bool(get_api_key())


def _base_url() -> str:
    return str(
        config.app.get("hifly_base_url", DEFAULT_BASE_URL) or DEFAULT_BASE_URL
    ).rstrip("/")


def _request_timeout() -> tuple[int, int]:
    """限制配置值范围，避免无穷大或负数让请求永久挂起或立即失败。"""
    raw_timeout = config.app.get("hifly_timeout", 600)
    try:
        read_timeout = float(raw_timeout)
    except (TypeError, ValueError):
        read_timeout = 600
    if not math.isfinite(read_timeout) or read_timeout <= 0:
        read_timeout = 600
    return 15, max(1, math.ceil(min(read_timeout, 1800)))


def _poll_interval() -> float:
    """轮询间隔，配置值限定在 1 ~ 120 秒（默认 15，与 config.example.toml 一致）。"""
    raw_interval = config.app.get("hifly_poll_interval", 15)
    try:
        interval = float(raw_interval)
    except (TypeError, ValueError):
        interval = 15
    if not math.isfinite(interval) or interval <= 0:
        interval = 15
    return min(interval, 120)


def _max_wait_seconds() -> float:
    """轮询总等待上限。"""
    raw_wait = config.app.get("hifly_max_wait_seconds", 1800)
    try:
        wait = float(raw_wait)
    except (TypeError, ValueError):
        wait = 1800
    if not math.isfinite(wait) or wait <= 0:
        wait = 1800
    return wait


def _safe_response_error(response: requests.Response) -> str:
    """仅保留简短响应信息，既方便定位又避免异常页面污染日志。"""
    body = (response.text or "").strip().replace("\n", " ")[:500]
    return body or response.reason or "request failed"


def _parse_business_payload(response: requests.Response) -> dict[str, Any]:
    """
    解析 Hifly 统一响应结构。

    Token 无效时返回 HTTP 401；其余业务异常返回 200 且 ``code != 0``。
    成功时 ``code == 0``，个别字段缺失的响应不视为业务失败。
    """
    if response.status_code == 401:
        raise HiflyError(_ERROR_CODE_MESSAGES[2003], code=2003)
    if not response.ok:
        raise HiflyError(
            f"hifly request failed ({response.status_code}): "
            f"{_safe_response_error(response)}"
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise HiflyError("hifly returned an invalid JSON response") from exc
    if not isinstance(payload, dict):
        raise HiflyError("hifly returned an unexpected response")

    code = payload.get("code")
    try:
        normalized_code = int(code)
    except (TypeError, ValueError):
        normalized_code = 0
    if normalized_code != 0:
        message = str(payload.get("message") or "").strip()
        raise HiflyError(_error_message(normalized_code, message), code=normalized_code)
    return payload


def test_connection() -> int:
    """使用账户积分接口验证 Token，返回积分余额（WebUI 连接测试用）。"""
    api_key = get_api_key()
    if not api_key:
        raise HiflyError("hifly API Token 未配置，请在设置中填写")
    try:
        response = requests.get(
            f"{_base_url()}{ACCOUNT_CREDIT_PATH}",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=(15, 30),
        )
    except requests.RequestException as exc:
        raise HiflyError(f"failed to connect to hifly: {exc}") from exc
    payload = _parse_business_payload(response)
    try:
        left = int(payload.get("left") or 0)
    except (TypeError, ValueError):
        raise HiflyError("hifly returned an invalid credit response")
    logger.info(f"hifly connection test succeeded, credits left: {left}")
    return left


def _list_digital_humans_page(
    page: int, size: int, kind: int
) -> list[dict[str, Any]]:
    """查询单类数字人列表（kind=1 自己的 / kind=2 公共）。"""
    try:
        response = requests.get(
            f"{_base_url()}{AVATAR_LIST_PATH}",
            params={"page": page, "size": size, "kind": kind},
            headers={"Authorization": f"Bearer {get_api_key()}"},
            timeout=(15, 30),
        )
    except requests.RequestException as exc:
        raise HiflyError(f"failed to load hifly digital humans: {exc}") from exc
    try:
        payload = _parse_business_payload(response)
    except HiflyError as exc:
        # Hifly 对"自己的数字人为空"返回 code=11（参数不正确）；参数本身
        # 有效（kind=2 用相同参数可正常返回），此处视为空列表而不是错误。
        if exc.code == 11 and kind == 1:
            return []
        raise
    data = payload.get("data")
    if not isinstance(data, list):
        raise HiflyError("hifly returned an invalid digital human list")

    items = []
    for item in data:
        if not isinstance(item, dict):
            continue
        avatar = str(item.get("avatar") or "").strip()
        if not avatar:
            continue
        items.append(
            {
                "avatar": avatar,
                "kind": item.get("kind", kind),
                "title": str(item.get("title") or avatar),
            }
        )
    return items


def list_digital_humans(
    page: int = 1, size: int = 100, kind: int | None = None
) -> list[dict[str, Any]]:
    """查询数字人列表。

    按 Hifly 文档，``avatar/list`` 仅支持 ``kind=2``（公共数字人），
    ``kind=None`` 时同样只返回公共数字人；自己克隆的数字人由克隆任务
    结果中的 ``avatar`` 标识维护，平台不提供列表查询。
    """
    api_key = get_api_key()
    if not api_key:
        raise HiflyError("hifly API Token 未配置，请在设置中填写")
    return _list_digital_humans_page(page, size, 2)


def _create_upload_url(file_extension: str) -> tuple[str, str, str]:
    """获取 OSS 签名上传地址，返回 ``(upload_url, content_type, file_id)``。"""
    extension = str(file_extension or "").strip().lower().lstrip(".")
    if not extension:
        raise HiflyError("hifly upload file extension is required")
    try:
        response = requests.post(
            f"{_base_url()}{CREATE_UPLOAD_URL_PATH}",
            json={"file_extension": extension},
            headers={"Authorization": f"Bearer {get_api_key()}"},
            timeout=_request_timeout(),
        )
    except requests.RequestException as exc:
        raise HiflyError(f"failed to create hifly upload url: {exc}") from exc
    payload = _parse_business_payload(response)
    upload_url = str(payload.get("upload_url") or "")
    content_type = str(payload.get("content_type") or "")
    file_id = str(payload.get("file_id") or "")
    if not upload_url or not content_type or not file_id:
        raise HiflyError("hifly returned an invalid upload url response")
    return upload_url, content_type, file_id


def _upload_file(file_path: str) -> str:
    """上传本地文件（音频/视频/图片）到 OSS 签名地址，返回 ``file_id``。"""
    extension = Path(file_path).suffix.lower().lstrip(".") or "bin"
    upload_url, content_type, file_id = _create_upload_url(extension)
    try:
        with open(file_path, "rb") as source:
            response = requests.put(
                upload_url,
                data=source,
                headers={"Content-Type": content_type},
                timeout=_request_timeout(),
            )
    except requests.RequestException as exc:
        raise HiflyError(f"failed to upload file to hifly: {exc}") from exc
    if response.status_code >= 300:
        raise HiflyError(
            f"hifly file upload failed ({response.status_code}): "
            f"{_safe_response_error(response)}"
        )
    logger.info(
        f"hifly file uploaded: file={file_path}, size={os.path.getsize(file_path)} bytes"
    )
    return file_id


def _safe_report(progress: Callable[[int], None] | None, percent: int) -> None:
    """报告进度；回调来自任务编排层，不能让它破坏 hifly 流程。"""
    if progress is not None:
        try:
            progress(percent)
        except Exception as exc:  # noqa: BLE001 - 回调来自外部调用方
            logger.warning(f"hifly progress callback failed: {exc}")


# 计费并发闸门：每次提交/生成都真实消耗平台积分，无限并发提交（尤其匿名
# 或被盗 token）会打爆配额/积分并拖垮服务。同一进程同时进行的 hifly 计费
# 任务数上限 2，超出时排队最多 10 秒仍无空位则立即失败提示稍后重试。
_CREDIT_OP_MAX_CONCURRENT = 2
_CREDIT_OP_QUEUE_SECONDS = 10.0
_credit_gate = threading.Semaphore(_CREDIT_OP_MAX_CONCURRENT)


@contextmanager
def _credit_operation():
    """持有计费闸门名额（提交 + 轮询 + 下载全程）；超时抛出 HiflyError。"""
    if not _credit_gate.acquire(timeout=_CREDIT_OP_QUEUE_SECONDS):
        raise HiflyError(
            f"hifly 计费任务并发已满（同时最多 {_CREDIT_OP_MAX_CONCURRENT} 个），"
            "请稍后重试"
        )
    try:
        yield
    finally:
        _credit_gate.release()


def _credit_gated(func: Callable) -> Callable:
    """装饰器：包住整个计费流程（提交/轮询/下载均占名额）。"""

    @wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        with _credit_operation():
            return func(*args, **kwargs)

    return wrapper


def _create_video_by_audio(
    file_id: str,
    avatar: str,
    title: str = "",
    aigc_flag: int = 0,
    video_start_msec: int = 0,
) -> str:
    """提交音频驱动视频创作任务，返回 hifly ``task_id``。"""
    payload: dict[str, Any] = {"file_id": file_id, "avatar": avatar}
    if title:
        payload["title"] = title
    if aigc_flag:
        payload["aigc_flag"] = aigc_flag
    if video_start_msec:
        payload["video_start_msec"] = video_start_msec
    try:
        response = requests.post(
            f"{_base_url()}{CREATE_VIDEO_BY_AUDIO_PATH}",
            json=payload,
            headers={"Authorization": f"Bearer {get_api_key()}"},
            timeout=_request_timeout(),
        )
    except requests.RequestException as exc:
        raise HiflyError(f"failed to create hifly video task: {exc}") from exc
    response_payload = _parse_business_payload(response)
    hifly_task_id = str(response_payload.get("task_id") or "").strip()
    if not hifly_task_id:
        raise HiflyError("hifly returned an invalid video task response")
    logger.info(f"hifly video task created: task_id={hifly_task_id}, avatar={avatar}")
    return hifly_task_id


def _query_task(
    path: str,
    hifly_task_id: str,
    description: str,
    retries: int = 3,
) -> dict[str, Any]:
    """查询 hifly 任务状态，网络瞬时错误重试，业务失败立即抛出。

    轮询期间的偶发网络抖动不应让已提交的任务直接失败——用户重试会重新
    提交生成任务并重复消耗积分。网络类错误按 1s/2s/4s 退避重试，
    业务响应（401、业务 code 等）不重试。
    """
    api_key = get_api_key()
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            response = requests.get(
                f"{_base_url()}{path}",
                params={"task_id": hifly_task_id},
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=(15, 30),
            )
        except requests.RequestException as exc:
            last_error = exc
            if attempt < retries - 1:
                time.sleep(min(2**attempt, 8))
                continue
            raise HiflyError(
                f"failed to query {description}: {last_error}"
            ) from last_error
        return _parse_business_payload(response)
    raise HiflyError(f"failed to query {description}: {last_error}")


def _get_video_task(hifly_task_id: str) -> dict[str, Any]:
    return _query_task(VIDEO_TASK_PATH, hifly_task_id, "hifly video task")


def _poll_video_task(
    hifly_task_id: str,
    progress: Callable[[int], None] | None = None,
) -> dict[str, Any]:
    """
    轮询视频创作任务直到完成或失败。

    返回包含 ``video_Url`` 与 ``duration`` 的完成响应；等待期间通过
    ``progress`` 回调报告 0~100 的完成度。
    """
    deadline = time.monotonic() + _max_wait_seconds()
    interval = _poll_interval()
    while True:
        payload = _get_video_task(hifly_task_id)
        try:
            status = int(payload.get("status"))
        except (TypeError, ValueError):
            status = 0

        if status == STATUS_COMPLETE:
            video_url = str(payload.get("video_Url") or "").strip()
            if not video_url:
                raise HiflyError("hifly video task completed without a download url")
            _safe_report(progress, 100)
            return payload

        if status == STATUS_FAILED:
            message = str(payload.get("message") or "").strip()
            raise HiflyError(
                _error_message(
                    payload.get("code"),
                    message or "hifly video generation failed",
                ),
                code=payload.get("code"),
            )

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise HiflyError(
                f"hifly video generation timed out after {_max_wait_seconds():.0f}s"
            )

        if progress is not None:
            elapsed_ratio = 1.0 - remaining / _max_wait_seconds()
            _safe_report(progress, max(1, min(99, int(elapsed_ratio * 99))))
        time.sleep(min(interval, remaining))


def _download_video(video_url: str, output_path: str) -> str:
    """
    流式下载数字人视频。

    ``video_Url`` 是带签名 query 参数的 OSS 临时地址，必须整 URL 直连并尽快
    转存；先写临时文件，下载完成后原子替换，避免中断留下半个文件。
    """
    output_dir = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(output_dir, exist_ok=True)
    descriptor, temp_path = tempfile.mkstemp(
        prefix=".hifly-video-",
        suffix=".mp4",
        dir=output_dir,
    )
    os.close(descriptor)
    total_bytes = 0
    try:
        try:
            with requests.get(
                video_url, stream=True, timeout=_request_timeout()
            ) as response:
                if not response.ok:
                    raise HiflyError(
                        f"hifly video download failed ({response.status_code}): "
                        f"{_safe_response_error(response)}"
                    )
                with open(temp_path, "wb") as output:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if not chunk:
                            continue
                        output.write(chunk)
                        total_bytes += len(chunk)
                    output.flush()
                    os.fsync(output.fileno())
        except requests.RequestException as exc:
            raise HiflyError(f"failed to download hifly video: {exc}") from exc

        if total_bytes <= 0:
            raise HiflyError("hifly returned an empty video file")
        os.replace(temp_path, output_path)
        temp_path = ""
        logger.info(
            f"hifly video downloaded: output={output_path}, size={total_bytes} bytes"
        )
        return output_path
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError as exc:
                logger.warning(
                    f"failed to remove hifly temporary video: "
                    f"path={temp_path}, error={exc}"
                )


def _get_audio_duration_seconds(audio_file: str) -> float:
    """用 FFmpeg 探测音频时长（秒）。"""
    try:
        result = subprocess.run(
            [
                utils.get_ffprobe_binary(),
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                audio_file,
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HiflyError(f"failed to probe hifly audio duration: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().replace("\n", " ")
        raise HiflyError(f"failed to probe hifly audio duration: {detail[:300]}")
    try:
        duration = float((result.stdout or "").strip())
    except ValueError as exc:
        raise HiflyError("failed to parse hifly audio duration") from exc
    return duration


@_credit_gated
def generate_digital_human_video(
    task_id: str,
    params: Any,
    audio_file: str,
    progress: Callable[[int], None] | None = None,
) -> str:
    """
    生成一条数字人口播视频并下载到任务目录。

    输入为本地 TTS 音频（复用现有流水线产物），通过 hifly 音频驱动接口生成
    数字人视频。返回本地 mp4 路径；任何失败都以 ``HiflyError`` 抛出，由任务
    编排层按素材失败降级处理。
    """
    if not get_api_key():
        raise HiflyError("hifly API Token 未配置，请在设置中填写")

    avatar = str(getattr(params, "digital_human_avatar", "") or "").strip()
    if not avatar:
        raise HiflyError("hifly 数字人（avatar）未指定")

    if not os.path.isfile(audio_file):
        raise HiflyError("hifly 音频文件不存在")
    audio_size = os.path.getsize(audio_file)
    if audio_size > MAX_AUDIO_BYTES:
        raise HiflyError("hifly 音频超过 100MB 上传限制")

    audio_duration = _get_audio_duration_seconds(audio_file)
    if audio_duration < MIN_AUDIO_DURATION_SECONDS:
        raise HiflyError(
            f"hifly 要求音频至少 {MIN_AUDIO_DURATION_SECONDS} 秒"
            f"（当前 {audio_duration:.1f}s，请加长文案或语速）"
        )
    if audio_duration > MAX_AUDIO_DURATION_SECONDS:
        raise HiflyError(
            f"hifly 要求音频不超过 {MAX_AUDIO_DURATION_SECONDS // 60} 分钟"
            f"（当前 {audio_duration:.0f}s）"
        )

    title = str(getattr(params, "digital_human_title", "") or "").strip()
    if not title:
        title = str(getattr(params, "video_subject", "") or "").strip()
    title = title[:MAX_TITLE_LENGTH]

    aigc_flag = int(getattr(params, "digital_human_aigc_flag", 0) or 0)
    video_start_msec = int(getattr(params, "digital_human_video_start_msec", 0) or 0)

    _safe_report(progress, 5)
    file_id = _upload_file(audio_file)
    _safe_report(progress, 20)
    hifly_task_id = _create_video_by_audio(
        file_id,
        avatar,
        title=title,
        aigc_flag=aigc_flag,
        video_start_msec=video_start_msec,
    )
    _safe_report(progress, 30)
    logger.info(
        f"hifly digital human generation started, local_task_id={task_id}, "
        f"hifly_task_id={hifly_task_id}, avatar={avatar}"
    )
    result = _poll_video_task(hifly_task_id, progress=progress)
    output_path = os.path.join(utils.task_dir(task_id), "digital-human-1.mp4")
    _download_video(str(result.get("video_Url") or ""), output_path)
    duration = result.get("duration")
    logger.info(
        f"hifly digital human video ready, local_task_id={task_id}, "
        f"duration={duration}s, output={output_path}"
    )
    return output_path


# -----------------------------------------------------------------------------
# 声音系统：音色列表、克隆、参数调整
# -----------------------------------------------------------------------------


def _list_voices_page(page: int, size: int, kind: int) -> list[dict[str, Any]]:
    """查询单类音色列表（kind=1 自己克隆的 / kind=2 公共音色）。"""
    try:
        response = requests.get(
            f"{_base_url()}{VOICE_LIST_PATH}",
            params={"page": page, "size": size, "kind": kind},
            headers={"Authorization": f"Bearer {get_api_key()}"},
            timeout=(15, 30),
        )
    except requests.RequestException as exc:
        raise HiflyError(f"failed to load hifly voices: {exc}") from exc
    payload = _parse_business_payload(response)
    data = payload.get("data")
    if not isinstance(data, list):
        raise HiflyError("hifly returned an invalid voice list")

    items = []
    for item in data:
        if not isinstance(item, dict):
            continue
        voice = str(item.get("voice") or "").strip()
        if not voice:
            continue
        items.append(
            {
                "voice": voice,
                "type": item.get("type"),
                "title": str(item.get("title") or voice),
                "rate": item.get("rate"),
                "volume": item.get("volume"),
                "pitch": item.get("pitch"),
                "kind": item.get("kind", kind),
                "demo_url": item.get("demo_url"),
            }
        )
    return items


def list_voices(page: int = 1, size: int = 100, kind: int | None = None) -> list[dict[str, Any]]:
    """查询音色列表；``kind`` 为 None 时合并自己克隆的与公共音色。"""
    api_key = get_api_key()
    if not api_key:
        raise HiflyError("hifly API Token 未配置，请在设置中填写")
    if kind is None:
        items = _list_voices_page(page, size, 1)
        items.extend(_list_voices_page(page, size, 2))
        return items
    return _list_voices_page(page, size, kind)


def _poll_voice_task(
    hifly_task_id: str,
    progress: Callable[[int], None] | None = None,
) -> dict[str, Any]:
    """轮询声音克隆任务直到完成或失败。"""
    deadline = time.monotonic() + _max_wait_seconds()
    interval = _poll_interval()
    while True:
        payload = _query_task(VOICE_TASK_PATH, hifly_task_id, "hifly voice clone task")
        try:
            status = int(payload.get("status"))
        except (TypeError, ValueError):
            status = 0

        if status == STATUS_COMPLETE:
            voice = str(payload.get("voice") or "").strip()
            if not voice:
                raise HiflyError("hifly voice clone completed without a voice id")
            _safe_report(progress, 100)
            return payload

        if status == STATUS_FAILED:
            message = str(payload.get("message") or "").strip()
            raise HiflyError(
                _error_message(
                    payload.get("code"),
                    message or "hifly voice clone failed",
                ),
                code=payload.get("code"),
            )

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise HiflyError(
                f"hifly voice clone timed out after {_max_wait_seconds():.0f}s"
            )

        if progress is not None:
            elapsed_ratio = 1.0 - remaining / _max_wait_seconds()
            _safe_report(progress, max(1, min(99, int(elapsed_ratio * 99))))
        time.sleep(min(interval, remaining))


@_credit_gated
def create_voice(
    title: str,
    audio_file: str,
    languages: str = "",
    progress: Callable[[int], None] | None = None,
) -> dict[str, Any]:
    """
    克隆声音：上传训练音频 → 提交克隆任务 → 轮询到完成。

    返回包含 ``voice``（音色标识）与 ``demo_url``（试听地址）的响应。
    """
    if not get_api_key():
        raise HiflyError("hifly API Token 未配置，请在设置中填写")

    title = str(title or "").strip()
    if not title:
        raise HiflyError("hifly 声音名称不能为空")
    title = title[:MAX_VOICE_TITLE_LENGTH]

    if not os.path.isfile(audio_file):
        raise HiflyError("hifly 声音训练音频不存在")
    if os.path.getsize(audio_file) > MAX_VOICE_AUDIO_BYTES:
        raise HiflyError("hifly 声音训练音频超过 20MB 限制")
    duration = _get_audio_duration_seconds(audio_file)
    if duration < MIN_VOICE_AUDIO_DURATION_SECONDS:
        raise HiflyError(
            f"hifly 声音训练音频至少 {MIN_VOICE_AUDIO_DURATION_SECONDS} 秒"
            f"（当前 {duration:.1f}s）"
        )
    if duration > MAX_VOICE_AUDIO_DURATION_SECONDS:
        raise HiflyError(
            f"hifly 声音训练音频不超过 {MAX_VOICE_AUDIO_DURATION_SECONDS // 60} 分钟"
            f"（当前 {duration:.0f}s）"
        )

    _safe_report(progress, 10)
    file_id = _upload_file(audio_file)
    _safe_report(progress, 30)

    payload: dict[str, Any] = {
        "title": title,
        "voice_type": VOICE_TYPE_BASIC_V2,
        "file_id": file_id,
    }
    if languages:
        payload["languages"] = languages
    try:
        response = requests.post(
            f"{_base_url()}{VOICE_CREATE_PATH}",
            json=payload,
            headers={"Authorization": f"Bearer {get_api_key()}"},
            timeout=_request_timeout(),
        )
    except requests.RequestException as exc:
        raise HiflyError(f"failed to create hifly voice clone: {exc}") from exc
    response_payload = _parse_business_payload(response)
    hifly_task_id = str(response_payload.get("task_id") or "").strip()
    if not hifly_task_id:
        raise HiflyError("hifly returned an invalid voice clone task response")
    _safe_report(progress, 40)

    result = _poll_voice_task(hifly_task_id, progress=progress)
    logger.info(
        f"hifly voice clone completed: title={title}, voice={result.get('voice')}"
    )
    return result


def edit_voice(
    voice: str,
    rate: float = 1.0,
    volume: float = 1.0,
    pitch: float = 1.0,
) -> None:
    """调整声音参数：rate 0.5~2.0，volume/pitch 0.1~2.0（文档要求全部必填）。"""
    if not get_api_key():
        raise HiflyError("hifly API Token 未配置，请在设置中填写")
    voice = str(voice or "").strip()
    if not voice:
        raise HiflyError("hifly 音色（voice）未指定")

    def _clamp(value: Any, minimum: float, maximum: float) -> float:
        try:
            number = float(value)
        except (TypeError, ValueError):
            number = 1.0
        return max(minimum, min(maximum, number))

    payload = {
        "voice": voice,
        "rate": f"{_clamp(rate, 0.5, 2.0):.2f}",
        "volume": f"{_clamp(volume, 0.1, 2.0):.2f}",
        "pitch": f"{_clamp(pitch, 0.1, 2.0):.2f}",
    }
    try:
        response = requests.post(
            f"{_base_url()}{VOICE_EDIT_PATH}",
            json=payload,
            headers={"Authorization": f"Bearer {get_api_key()}"},
            timeout=_request_timeout(),
        )
    except requests.RequestException as exc:
        raise HiflyError(f"failed to edit hifly voice: {exc}") from exc
    _parse_business_payload(response)
    logger.info(
        f"hifly voice updated: voice={voice}, rate={payload['rate']}, "
        f"volume={payload['volume']}, pitch={payload['pitch']}"
    )


# -----------------------------------------------------------------------------
# 数字人克隆：视频 / 图片
# -----------------------------------------------------------------------------


def _poll_avatar_task(
    hifly_task_id: str,
    progress: Callable[[int], None] | None = None,
) -> dict[str, Any]:
    """轮询数字人克隆任务直到完成或失败。"""
    deadline = time.monotonic() + _max_wait_seconds()
    interval = _poll_interval()
    while True:
        payload = _query_task(AVATAR_TASK_PATH, hifly_task_id, "hifly avatar clone task")
        try:
            status = int(payload.get("status"))
        except (TypeError, ValueError):
            status = 0

        if status == STATUS_COMPLETE:
            avatar = str(payload.get("avatar") or "").strip()
            if not avatar:
                raise HiflyError("hifly avatar clone completed without an avatar id")
            _safe_report(progress, 100)
            return payload

        if status == STATUS_FAILED:
            message = str(payload.get("message") or "").strip()
            raise HiflyError(
                _error_message(
                    payload.get("code"),
                    message or "hifly avatar clone failed",
                ),
                code=payload.get("code"),
            )

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise HiflyError(
                f"hifly avatar clone timed out after {_max_wait_seconds():.0f}s"
            )

        if progress is not None:
            elapsed_ratio = 1.0 - remaining / _max_wait_seconds()
            _safe_report(progress, max(1, min(99, int(elapsed_ratio * 99))))
        time.sleep(min(interval, remaining))


@_credit_gated
def create_avatar_by_video(
    video_file: str,
    title: str = "",
    aigc_flag: int = 0,
    progress: Callable[[int], None] | None = None,
) -> dict[str, Any]:
    """用视频克隆数字人形象，返回包含 ``avatar`` 标识的响应。"""
    if not get_api_key():
        raise HiflyError("hifly API Token 未配置，请在设置中填写")
    if not os.path.isfile(video_file):
        raise HiflyError("hifly 克隆视频不存在")
    if os.path.getsize(video_file) > MAX_AVATAR_VIDEO_BYTES:
        raise HiflyError("hifly 克隆视频超过 500MB 限制")

    title = str(title or "").strip()[:MAX_TITLE_LENGTH]
    _safe_report(progress, 10)
    file_id = _upload_file(video_file)
    _safe_report(progress, 30)

    payload: dict[str, Any] = {"title": title or "未命名", "file_id": file_id}
    if aigc_flag:
        payload["aigc_flag"] = aigc_flag
    try:
        response = requests.post(
            f"{_base_url()}{AVATAR_CREATE_BY_VIDEO_PATH}",
            json=payload,
            headers={"Authorization": f"Bearer {get_api_key()}"},
            timeout=_request_timeout(),
        )
    except requests.RequestException as exc:
        raise HiflyError(f"failed to create hifly avatar clone: {exc}") from exc
    response_payload = _parse_business_payload(response)
    hifly_task_id = str(response_payload.get("task_id") or "").strip()
    if not hifly_task_id:
        raise HiflyError("hifly returned an invalid avatar clone task response")
    _safe_report(progress, 40)

    result = _poll_avatar_task(hifly_task_id, progress=progress)
    logger.info(
        f"hifly avatar clone completed: title={title}, avatar={result.get('avatar')}"
    )
    return result


@_credit_gated
def create_avatar_by_image(
    image_file: str,
    title: str = "",
    model: int = 2,
    aigc_flag: int = 0,
    progress: Callable[[int], None] | None = None,
) -> dict[str, Any]:
    """用图片克隆数字人形象（消耗积分），返回包含 ``avatar`` 标识的响应。"""
    if not get_api_key():
        raise HiflyError("hifly API Token 未配置，请在设置中填写")
    if not os.path.isfile(image_file):
        raise HiflyError("hifly 克隆图片不存在")

    title = str(title or "").strip()[:MAX_TITLE_LENGTH]
    try:
        model_value = int(model)
    except (TypeError, ValueError):
        model_value = 2
    if model_value not in (1, 2):
        model_value = 2

    _safe_report(progress, 10)
    file_id = _upload_file(image_file)
    _safe_report(progress, 30)

    payload: dict[str, Any] = {
        "title": title or "未命名",
        "file_id": file_id,
        "model": model_value,
    }
    if aigc_flag:
        payload["aigc_flag"] = aigc_flag
    try:
        response = requests.post(
            f"{_base_url()}{AVATAR_CREATE_BY_IMAGE_PATH}",
            json=payload,
            headers={"Authorization": f"Bearer {get_api_key()}"},
            timeout=_request_timeout(),
        )
    except requests.RequestException as exc:
        raise HiflyError(f"failed to create hifly avatar clone: {exc}") from exc
    response_payload = _parse_business_payload(response)
    hifly_task_id = str(response_payload.get("task_id") or "").strip()
    if not hifly_task_id:
        raise HiflyError("hifly returned an invalid avatar clone task response")
    _safe_report(progress, 40)

    result = _poll_avatar_task(hifly_task_id, progress=progress)
    logger.info(
        f"hifly avatar clone completed: title={title}, avatar={result.get('avatar')}"
    )
    return result


# -----------------------------------------------------------------------------
# 文本驱动：使用 hifly 音色直接由文案驱动数字人
# -----------------------------------------------------------------------------


def create_video_by_tts(
    voice: str,
    text: str,
    avatar: str,
    title: str = "",
    subtitle_show: bool = True,
    subtitle_font_name: str = "",
    subtitle_font_size: int = 100,
    subtitle_primary_color: str = "#FFFFFF",
    subtitle_outline_color: str = "#000000",
    subtitle_width: int = 600,
    subtitle_height: int = 100,
    subtitle_pos_x: int = 60,
    subtitle_pos_y: int = 900,
    aigc_flag: int = 0,
    video_start_msec: int = 0,
) -> str:
    """提交文本驱动视频创作任务（使用 hifly 音色），返回 hifly ``task_id``。"""
    voice = str(voice or "").strip()
    avatar = str(avatar or "").strip()
    text = str(text or "").strip()
    if not voice:
        raise HiflyError("hifly 音色（voice）未指定")
    if not avatar:
        raise HiflyError("hifly 数字人（avatar）未指定")
    if not text:
        raise HiflyError("hifly 文案不能为空")
    if len(text) > MAX_TTS_TEXT_LENGTH:
        raise HiflyError(
            f"hifly 文案超过 {MAX_TTS_TEXT_LENGTH} 字（当前 {len(text)} 字）"
        )

    payload: dict[str, Any] = {
        "voice": voice,
        "text": text,
        "avatar": avatar,
        "st_show": 1 if subtitle_show else 0,
    }
    if title:
        payload["title"] = str(title).strip()[:MAX_TITLE_LENGTH]
    if subtitle_show:
        if subtitle_font_name:
            payload["st_font_name"] = str(subtitle_font_name).strip()
        payload["st_font_size"] = int(subtitle_font_size or 100)
        payload["st_primary_color"] = str(subtitle_primary_color or "#FFFFFF")
        payload["st_outline_color"] = str(subtitle_outline_color or "#000000")
        if subtitle_width:
            payload["st_width"] = int(subtitle_width)
        if subtitle_height:
            payload["st_height"] = int(subtitle_height)
        if subtitle_pos_x:
            payload["st_pos_x"] = int(subtitle_pos_x)
        if subtitle_pos_y:
            payload["st_pos_y"] = int(subtitle_pos_y)
    if aigc_flag:
        payload["aigc_flag"] = aigc_flag
    if video_start_msec:
        payload["video_start_msec"] = video_start_msec

    try:
        response = requests.post(
            f"{_base_url()}{CREATE_VIDEO_BY_TTS_PATH}",
            json=payload,
            headers={"Authorization": f"Bearer {get_api_key()}"},
            timeout=_request_timeout(),
        )
    except requests.RequestException as exc:
        raise HiflyError(f"failed to create hifly tts video task: {exc}") from exc
    response_payload = _parse_business_payload(response)
    hifly_task_id = str(response_payload.get("task_id") or "").strip()
    if not hifly_task_id:
        raise HiflyError("hifly returned an invalid tts video task response")
    logger.info(
        f"hifly tts video task created: task_id={hifly_task_id}, avatar={avatar}"
    )
    return hifly_task_id


@_credit_gated
def generate_digital_human_video_tts(
    task_id: str,
    params: Any,
    progress: Callable[[int], None] | None = None,
) -> str:
    """文本驱动生成数字人视频并下载到任务目录（hifly 端合成语音）。"""
    if not get_api_key():
        raise HiflyError("hifly API Token 未配置，请在设置中填写")

    avatar = str(getattr(params, "digital_human_avatar", "") or "").strip()
    if not avatar:
        raise HiflyError("hifly 数字人（avatar）未指定")
    voice = str(getattr(params, "digital_human_voice", "") or "").strip()
    if not voice:
        raise HiflyError("hifly 文本驱动模式必须选择音色（voice）")
    text = str(getattr(params, "video_script", "") or "").strip()
    if not text:
        raise HiflyError("hifly 文本驱动模式需要视频文案")
    if len(text) > MAX_TTS_TEXT_LENGTH:
        raise HiflyError(
            f"hifly 文案超过 {MAX_TTS_TEXT_LENGTH} 字（当前 {len(text)} 字）"
        )

    title = str(getattr(params, "digital_human_title", "") or "").strip()
    if not title:
        title = str(getattr(params, "video_subject", "") or "").strip()
    title = title[:MAX_TITLE_LENGTH]

    subtitle_show = bool(getattr(params, "digital_human_subtitle_show", True))
    subtitle_font_name = str(
        getattr(params, "digital_human_subtitle_font_name", "") or ""
    ).strip()
    subtitle_font_size = int(
        getattr(params, "digital_human_subtitle_font_size", 100) or 100
    )
    subtitle_primary_color = str(
        getattr(params, "digital_human_subtitle_primary_color", "") or "#FFFFFF"
    )
    subtitle_outline_color = str(
        getattr(params, "digital_human_subtitle_outline_color", "") or "#000000"
    )
    subtitle_width = int(getattr(params, "digital_human_subtitle_width", 600) or 600)
    subtitle_height = int(
        getattr(params, "digital_human_subtitle_height", 100) or 100
    )
    subtitle_pos_x = int(getattr(params, "digital_human_subtitle_pos_x", 60) or 60)
    subtitle_pos_y = int(getattr(params, "digital_human_subtitle_pos_y", 900) or 900)
    aigc_flag = int(getattr(params, "digital_human_aigc_flag", 0) or 0)
    video_start_msec = int(getattr(params, "digital_human_video_start_msec", 0) or 0)

    _safe_report(progress, 10)
    hifly_task_id = create_video_by_tts(
        voice=voice,
        text=text,
        avatar=avatar,
        title=title,
        subtitle_show=subtitle_show,
        subtitle_font_name=subtitle_font_name,
        subtitle_font_size=subtitle_font_size,
        subtitle_primary_color=subtitle_primary_color,
        subtitle_outline_color=subtitle_outline_color,
        subtitle_width=subtitle_width,
        subtitle_height=subtitle_height,
        subtitle_pos_x=subtitle_pos_x,
        subtitle_pos_y=subtitle_pos_y,
        aigc_flag=aigc_flag,
        video_start_msec=video_start_msec,
    )
    _safe_report(progress, 30)
    logger.info(
        f"hifly tts digital human generation started, local_task_id={task_id}, "
        f"hifly_task_id={hifly_task_id}, avatar={avatar}, voice={voice}"
    )
    result = _poll_video_task(hifly_task_id, progress=progress)
    output_path = os.path.join(utils.task_dir(task_id), "digital-human-1.mp4")
    _download_video(str(result.get("video_Url") or ""), output_path)
    duration = result.get("duration")
    logger.info(
        f"hifly tts digital human video ready, local_task_id={task_id}, "
        f"duration={duration}s, output={output_path}"
    )
    return output_path


def extract_audio(video_path: str, output_path: str) -> str:
    """从数字人视频中提取音频（文本驱动模式用于 BGM 混音与 whisper 字幕）。"""
    if not os.path.isfile(video_path):
        raise HiflyError("hifly 视频文件不存在")
    output_dir = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(output_dir, exist_ok=True)
    command = [
        utils.get_ffmpeg_binary(),
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-i",
        video_path,
        "-vn",
        "-acodec",
        "libmp3lame",
        "-q:a",
        "4",
        output_path,
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise HiflyError(f"failed to extract hifly video audio: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().replace("\n", " ")
        raise HiflyError(f"failed to extract hifly video audio: {detail[:300]}")
    if not os.path.isfile(output_path) or os.path.getsize(output_path) <= 0:
        raise HiflyError("hifly audio extraction produced an empty file")
    logger.info(f"hifly video audio extracted: output={output_path}")
    return output_path


def create_video_by_template(
    voice: str,
    text: str,
    avatar: str,
    template: str,
    title: str = "",
    aigc_flag: int = 0,
    video_start_msec: int = 0,
) -> str:
    """提交网感模板视频创作任务，返回 hifly ``task_id``。"""
    voice = str(voice or "").strip()
    avatar = str(avatar or "").strip()
    text = str(text or "").strip()
    template = str(template or "").strip()
    if not voice:
        raise HiflyError("hifly 音色（voice）未指定")
    if not avatar:
        raise HiflyError("hifly 数字人（avatar）未指定")
    if not text:
        raise HiflyError("hifly 文案不能为空")
    if not template:
        raise HiflyError("hifly 网感模板（template）未指定，请在个人中心查看模板 ID")
    if len(text) > MAX_TTS_TEXT_LENGTH:
        raise HiflyError(
            f"hifly 文案超过 {MAX_TTS_TEXT_LENGTH} 字（当前 {len(text)} 字）"
        )

    payload: dict[str, Any] = {
        "voice": voice,
        "text": text,
        "avatar": avatar,
        "template": template,
    }
    if title:
        payload["title"] = str(title).strip()[:MAX_TITLE_LENGTH]
    if aigc_flag:
        payload["aigc_flag"] = aigc_flag
    if video_start_msec:
        payload["video_start_msec"] = video_start_msec

    try:
        response = requests.post(
            f"{_base_url()}{CREATE_VIDEO_BY_TEMPLATE_PATH}",
            json=payload,
            headers={"Authorization": f"Bearer {get_api_key()}"},
            timeout=_request_timeout(),
        )
    except requests.RequestException as exc:
        raise HiflyError(f"failed to create hifly template video task: {exc}") from exc
    response_payload = _parse_business_payload(response)
    hifly_task_id = str(response_payload.get("task_id") or "").strip()
    if not hifly_task_id:
        raise HiflyError("hifly returned an invalid template video task response")
    logger.info(
        f"hifly template video task created: task_id={hifly_task_id}, "
        f"avatar={avatar}, template={template}"
    )
    return hifly_task_id


@_credit_gated
def generate_digital_human_video_template(
    task_id: str,
    params: Any,
    progress: Callable[[int], None] | None = None,
) -> str:
    """网感模板驱动生成数字人视频并下载到任务目录（hifly 端合成语音与排版）。"""
    if not get_api_key():
        raise HiflyError("hifly API Token 未配置，请在设置中填写")

    avatar = str(getattr(params, "digital_human_avatar", "") or "").strip()
    if not avatar:
        raise HiflyError("hifly 数字人（avatar）未指定")
    voice = str(getattr(params, "digital_human_voice", "") or "").strip()
    if not voice:
        raise HiflyError("hifly 文本驱动模式必须选择音色（voice）")
    template = str(getattr(params, "digital_human_template", "") or "").strip()
    text = str(getattr(params, "video_script", "") or "").strip()
    if not text:
        raise HiflyError("hifly 文本驱动模式需要视频文案")
    if len(text) > MAX_TTS_TEXT_LENGTH:
        raise HiflyError(
            f"hifly 文案超过 {MAX_TTS_TEXT_LENGTH} 字（当前 {len(text)} 字）"
        )

    title = str(getattr(params, "digital_human_title", "") or "").strip()
    if not title:
        title = str(getattr(params, "video_subject", "") or "").strip()
    title = title[:MAX_TITLE_LENGTH]

    aigc_flag = int(getattr(params, "digital_human_aigc_flag", 0) or 0)
    video_start_msec = int(getattr(params, "digital_human_video_start_msec", 0) or 0)

    _safe_report(progress, 10)
    hifly_task_id = create_video_by_template(
        voice=voice,
        text=text,
        avatar=avatar,
        template=template,
        title=title,
        aigc_flag=aigc_flag,
        video_start_msec=video_start_msec,
    )
    _safe_report(progress, 30)
    logger.info(
        f"hifly template digital human generation started, local_task_id={task_id}, "
        f"hifly_task_id={hifly_task_id}, avatar={avatar}, template={template}"
    )
    result = _poll_video_task(hifly_task_id, progress=progress)
    output_path = os.path.join(utils.task_dir(task_id), "digital-human-1.mp4")
    _download_video(str(result.get("video_Url") or ""), output_path)
    duration = result.get("duration")
    logger.info(
        f"hifly template digital human video ready, local_task_id={task_id}, "
        f"duration={duration}s, output={output_path}"
    )
    return output_path


@_credit_gated
def generate_audio_by_tts(
    task_id: str,
    voice: str,
    text: str,
    title: str = "",
    aigc_flag: int = 0,
    progress: Callable[[int], None] | None = None,
) -> str:
    """纯音频创作：使用 hifly 音色合成音频并下载到任务目录，返回本地路径。

    与数字人视频共用 ``video/task`` 轮询，完成时 ``video_Url`` 即为音频地址。
    """
    if not get_api_key():
        raise HiflyError("hifly API Token 未配置，请在设置中填写")
    voice = str(voice or "").strip()
    text = str(text or "").strip()
    if not voice:
        raise HiflyError("hifly 音色（voice）未指定")
    if not text:
        raise HiflyError("hifly 文案不能为空")
    if len(text) > MAX_TTS_TEXT_LENGTH:
        raise HiflyError(
            f"hifly 文案超过 {MAX_TTS_TEXT_LENGTH} 字（当前 {len(text)} 字）"
        )

    payload: dict[str, Any] = {"voice": voice, "text": text}
    if title:
        payload["title"] = str(title).strip()[:MAX_TITLE_LENGTH]
    if aigc_flag:
        payload["aigc_flag"] = aigc_flag
    try:
        response = requests.post(
            f"{_base_url()}{CREATE_AUDIO_BY_TTS_PATH}",
            json=payload,
            headers={"Authorization": f"Bearer {get_api_key()}"},
            timeout=_request_timeout(),
        )
    except requests.RequestException as exc:
        raise HiflyError(f"failed to create hifly audio task: {exc}") from exc
    response_payload = _parse_business_payload(response)
    hifly_task_id = str(response_payload.get("task_id") or "").strip()
    if not hifly_task_id:
        raise HiflyError("hifly returned an invalid audio task response")

    _safe_report(progress, 20)
    logger.info(
        f"hifly audio generation started, local_task_id={task_id}, "
        f"hifly_task_id={hifly_task_id}, voice={voice}"
    )
    result = _poll_video_task(hifly_task_id, progress=progress)
    output_path = os.path.join(utils.task_dir(task_id), "audio-tts.mp3")
    _download_video(str(result.get("video_Url") or ""), output_path)
    duration = result.get("duration")
    logger.info(
        f"hifly audio ready, local_task_id={task_id}, duration={duration}s, "
        f"output={output_path}"
    )
    return output_path
