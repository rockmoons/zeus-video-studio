"""抖音链接数据提取服务（对接 rockmoons 第三方平台 API）。

流程：链接解析 → 平台 API 查视频数据 → 下载音频 → 本地 Whisper 转写文案。
数据源：https://www.rockmoons.com（BladeX-Links 插件市场，dy_ 前缀接口）。
配置：config.toml [douyin] 段（base_url / timeout / max_audio_mb 平台级，
apikey 为用户级，见 app.controllers.base._merge_with_platform）。

提取/改写均通过 DouyinTaskManager 异步执行：任务在后台线程运行，
前端轮询 GET /api/v1/douyin/tasks/{task_id} 获取阶段进度与结果，切换页面
不丢状态。
"""
import copy
import json
import os
import re
import shutil
import tempfile
import threading
import time
import uuid

import requests
from loguru import logger

from app.config import config
from app.services import llm, subtitle

_DEFAULT_BASE_URL = "https://api.rockmoons.com/blade-links/openapi/plugin"
_DOWNLOAD_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
_AWEME_ID_RE = re.compile(r"(\d{15,25})")
_MODAL_ID_RE = re.compile(r"modal_id=(\d{15,25})")
_VIDEO_PATH_RE = re.compile(r"/video/(\d{15,25})")

# 提取阶段（与前端步骤指示器一一对应）
STAGE_RESOLVE = "resolve"        # 解析链接
STAGE_FETCH = "fetch"            # 查询视频数据
STAGE_DOWNLOAD = "download"      # 下载音频
STAGE_TRANSCRIBE = "transcribe"  # 语音识别
STAGE_DONE = "done"              # 完成


class DouyinError(Exception):
    """抖音数据提取失败，message 可直接展示给用户。"""


def _config(key: str, default=""):
    # 平台级配置：config.douyin（用户配置覆盖层按 config.toml 合并后同样可见）
    return config.douyin.get(key, default)


def parse_video_id(text: str) -> tuple[str, str] | None:
    """解析抖音链接/作品 ID，返回 (type, value)。

    type 取值：``aweme_id``（按作品 ID 查）/ ``share_url``（按分享短链查）。
    支持的格式：纯数字 ID、v.douyin.com 短链、modal_id 链接、视频直链、
    iesdouyin 分享链接。无法识别返回 None。
    """
    text = (text or "").strip()
    if not text:
        return None
    if _AWEME_ID_RE.fullmatch(text):
        return ("aweme_id", text)
    if "v.douyin.com" in text:
        return ("share_url", text)
    match = _MODAL_ID_RE.search(text)
    if match:
        return ("aweme_id", match.group(1))
    match = _VIDEO_PATH_RE.search(text)
    if match:
        return ("aweme_id", match.group(1))
    return None


def _field(data: dict, names: tuple, default=""):
    """按候选键名列表取值（兼容平台返回的中文/英文键）。"""
    for name in names:
        value = data.get(name)
        if value not in (None, ""):
            return value
    return default


def fetch_video_data(url_or_id: str) -> dict:
    """调用 rockmoons 平台 API 获取视频数据，返回 28 字段字典。"""
    apikey = _config("apikey", "")
    if not apikey:
        raise DouyinError(
            "抖音数据提取未配置 APIKey，请在 config.toml 的 [douyin] 段填写"
        )
    parsed = parse_video_id(url_or_id)
    if parsed is None:
        raise DouyinError("无法识别，请提供抖音视频链接或作品 ID（15-25 位数字）")
    kind, value = parsed
    base_url = _config("base_url", _DEFAULT_BASE_URL).rstrip("/")
    try:
        timeout = int(_config("timeout", "30") or 30)
    except (TypeError, ValueError):
        timeout = 30

    if kind == "aweme_id":
        api_path = f"{base_url}/dy_fetch_one_video_v3"
        params = {"aweme_id": value, "apikey": apikey}
    else:
        api_path = f"{base_url}/dy_fetch_video_by_share_url"
        params = {"share_url": value, "apikey": apikey}
    logger.info(f"douyin api request: {api_path}, kind={kind}")

    try:
        response = requests.get(api_path, params=params, timeout=timeout)
    except requests.RequestException as exc:
        logger.warning(f"douyin api request failed: {exc}")
        raise DouyinError("网络请求失败，请检查网络连接后重试")

    try:
        payload = response.json()
    except ValueError:
        logger.warning(f"douyin api returned non-json: {response.text[:200]}")
        raise DouyinError("接口返回异常，请稍后重试")

    code = payload.get("code")
    if code != 200:
        msg = payload.get("msg", "")
        # 平台错误码映射（对齐 dy-extract 的错误处理约定）
        if msg == "插件不存在或已禁用":
            raise DouyinError("该接口暂未上线，请联系平台")
        if msg == "上游调用失败":
            raise DouyinError("抖音接口返回错误，可能是链接无效或临时故障")
        raise DouyinError(msg or f"接口返回错误（code={code}）")

    data = payload.get("data") or {}
    metadata = data.get("metadata") or {}
    fields_raw = metadata.get("fields")
    if not fields_raw:
        raise DouyinError("视频数据为空，可能视频已删除或设为私密")
    try:
        fields = json.loads(fields_raw) if isinstance(fields_raw, str) else fields_raw
    except (ValueError, TypeError):
        raise DouyinError("接口返回数据格式异常，请稍后重试")
    if not isinstance(fields, dict):
        raise DouyinError("接口返回数据格式异常，请稍后重试")
    return fields


def download_audio(audio_url: str, dest: str) -> None:
    """下载视频音频到 dest；失败抛 DouyinError。"""
    try:
        max_mb = int(_config("max_audio_mb", "50") or 50)
    except (TypeError, ValueError):
        max_mb = 50
    max_bytes = max_mb * 1024 * 1024
    headers = {"User-Agent": _DOWNLOAD_USER_AGENT}
    try:
        with requests.get(audio_url, headers=headers, stream=True, timeout=30) as resp:
            if resp.status_code != 200:
                raise DouyinError("音频下载失败，可能是视频已删除或链接失效")
            downloaded = 0
            with open(dest, "wb") as f:
                for chunk in resp.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    downloaded += len(chunk)
                    if downloaded > max_bytes:
                        raise DouyinError(f"音频文件过大（超过 {max_mb}MB），已停止下载")
                    f.write(chunk)
    except requests.RequestException as exc:
        raise DouyinError(f"音频下载失败：{exc}")
    if not os.path.isfile(dest) or os.path.getsize(dest) == 0:
        raise DouyinError("音频下载失败：文件为空")


def _video_info_from_fields(fields: dict) -> dict:
    """从平台字段字典提取前端展示用的视频信息。"""
    duration_raw = _field(fields, ("视频时长", "duration", "duration_ms"), 0)
    try:
        duration_ms = int(duration_raw)
    except (TypeError, ValueError):
        duration_ms = 0
    return {
        "title": str(_field(fields, ("作品标题", "title", "desc", "desc_text"))),
        "author": str(_field(fields, ("作者昵称", "author_nickname", "nickname"))),
        "duration_ms": duration_ms,
        "cover_url": str(_field(fields, ("作品封面", "cover", "cover_url"))),
        "share_url": str(_field(fields, ("分享链接", "share_url", "share_link"))),
    }


def extract_text(url_or_id: str, on_stage=None) -> dict:
    """完整流程：查视频数据 → 下载音频 → Whisper 转写文案。

    ``on_stage`` 可选回调 ``(stage, progress, message, data)``，在各阶段
    切换与转写进度推进时调用，供异步任务向前端推送实时进度。阶段取值见
    模块级 ``STAGE_*`` 常量；``data`` 在 fetch 阶段携带视频信息
    （title/author/duration_ms/cover_url/share_url）。

    返回：{title, author, duration_ms, cover_url, share_url, text}。
    任一环节失败抛 DouyinError。
    """

    def report(stage, progress, message, data=None):
        if on_stage:
            try:
                on_stage(stage, progress, message, data)
            except Exception as exc:  # 回调异常不影响提取流程
                logger.warning(f"douyin stage callback failed: {exc}")

    report(STAGE_RESOLVE, 5, "正在解析链接…")
    fields = fetch_video_data(url_or_id)
    report(
        STAGE_FETCH,
        20,
        "视频数据获取成功",
        _video_info_from_fields(fields),
    )
    audio_url = _field(fields, ("视频音频", "music", "music_url", "audio_url"))
    if not audio_url:
        raise DouyinError("该视频没有可用的音频数据")

    report(STAGE_DOWNLOAD, 40, "正在下载视频音频…")
    tmp_dir = tempfile.mkdtemp(prefix="douyin_")
    try:
        audio_path = os.path.join(tmp_dir, "audio.bin")
        download_audio(audio_url, audio_path)
        report(STAGE_TRANSCRIBE, 45, "正在本地语音识别，视频约 "
               f"{_format_duration_ms(_video_info_from_fields(fields)['duration_ms'])}，"
               "预计需要 1-2 分钟…")

        def on_progress(pct):
            report(STAGE_TRANSCRIBE, 45 + int(pct * 0.5), "正在识别语音…")

        text = subtitle.transcribe_text(audio_path, on_progress=on_progress)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if not text:
        raise DouyinError("语音识别失败：无法从音频中提取文案，请重试")

    result = _video_info_from_fields(fields)
    result["text"] = text
    report(STAGE_DONE, 100, "文案提取完成", result)
    return result


def _format_duration_ms(duration_ms: int) -> str:
    total = max(int(duration_ms or 0) // 1000, 1)
    minutes, seconds = divmod(total, 60)
    return f"{minutes} 分 {seconds} 秒" if minutes else f"{seconds} 秒"


class DouyinTaskManager:
    """抖音提取/改写异步任务管理器（内存存储，按用户隔离）。

    任务在后台线程执行，前端通过 ``get()`` 轮询阶段进度与结果；任务创建
    时快照用户配置（apikey / LLM key），线程内激活 override，与视频生成
    任务的配置隔离机制一致。完成/失败结果保留 TTL 供前端恢复。
    """

    TASK_TTL_SECONDS = 86400  # 完成/失败结果保留 24 小时（用户切换页面后恢复）
    MAX_TASKS_PER_USER = 5    # 每用户最多保留的任务（超出清理最旧的）

    def __init__(self):
        self._tasks = {}
        self._lock = threading.Lock()

    def create(
        self,
        user_id: int,
        kind: str,
        payload: dict,
        config_snapshot: dict | None = None,
    ) -> str:
        task_id = uuid.uuid4().hex
        task = {
            "task_id": task_id,
            "user_id": user_id,
            "kind": kind,
            "payload": payload,
            "config_snapshot": copy.deepcopy(config_snapshot) if config_snapshot else None,
            "status": "running",
            "stage": "",
            "progress": 0,
            "message": "任务已创建",
            "result": None,
            "error": None,
            "created_at": time.time(),
            "updated_at": time.time(),
        }
        with self._lock:
            self._tasks[task_id] = task
            self._cleanup_locked(user_id)
        threading.Thread(target=self._run, args=(task_id,), daemon=True).start()
        return task_id

    def get(self, task_id: str, user_id: int) -> dict | None:
        """按归属查询任务；非本人或不存在返回 None。"""
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None or task["user_id"] != user_id:
                return None
            return self._public_task(task)

    def _public_task(self, task: dict) -> dict:
        return {
            "task_id": task["task_id"],
            "kind": task["kind"],
            "status": task["status"],
            "stage": task["stage"],
            "progress": task["progress"],
            "message": task["message"],
            "video_info": task.get("video_info"),
            "result": task["result"],
            "error": task["error"],
            "created_at": task["created_at"],
        }

    def _cleanup_locked(self, user_id: int) -> None:
        """清理过期结果，并限制每用户保留的任务数量（懒清理）。"""
        now = time.time()
        expired = [
            tid
            for tid, task in self._tasks.items()
            if task["status"] in ("done", "error")
            and now - task["updated_at"] > self.TASK_TTL_SECONDS
        ]
        for tid in expired:
            self._tasks.pop(tid, None)
        user_tasks = [
            (task["created_at"], tid)
            for tid, task in self._tasks.items()
            if task["user_id"] == user_id
        ]
        user_tasks.sort()
        for _, tid in user_tasks[: -self.MAX_TASKS_PER_USER]:
            self._tasks.pop(tid, None)

    def _run(self, task_id: str) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
        if task is None:
            return

        def on_stage(stage, progress, message, data=None):
            task["stage"] = stage
            task["progress"] = progress
            task["message"] = message
            if stage == STAGE_FETCH and isinstance(data, dict):
                task["video_info"] = data
            if stage == STAGE_DONE and isinstance(data, dict):
                task["result"] = data
            task["updated_at"] = time.time()

        if task["config_snapshot"]:
            config.set_user_config_override(
                task["config_snapshot"], user_id=task["user_id"]
            )
        try:
            if task["kind"] == "extract":
                result = extract_text(task["payload"]["url"], on_stage=on_stage)
                task["result"] = result
                task["stage"] = STAGE_DONE
                task["progress"] = 100
                task["message"] = "文案提取完成"
                task["status"] = "done"
            elif task["kind"] == "rewrite":
                payload = task["payload"]
                rewritten = llm.rewrite_script(
                    text=payload["text"],
                    mode=payload.get("mode", "dedup"),
                    target_duration=payload.get("target_duration", 60),
                    style=payload.get("style", ""),
                    split_count=payload.get("split_count", 3),
                )
                if rewritten.startswith("Error:"):
                    raise DouyinError(rewritten.removeprefix("Error:").strip())
                task["result"] = {"rewritten": rewritten}
                task["stage"] = STAGE_DONE
                task["progress"] = 100
                task["message"] = "改写完成"
                task["status"] = "done"
            else:
                raise DouyinError(f"未知任务类型: {task['kind']}")
        except DouyinError as exc:
            task["status"] = "error"
            task["error"] = str(exc)
        except Exception as exc:  # noqa: BLE001 - 兜底，任何异常都转成可查询状态
            logger.exception(f"douyin task failed: {task_id}")
            task["status"] = "error"
            task["error"] = f"提取失败：{exc}"
        finally:
            if task["config_snapshot"]:
                config.clear_user_config_override()
            task["updated_at"] = time.time()


# 模块级单例：controller 与前端轮询共用
task_manager = DouyinTaskManager()
