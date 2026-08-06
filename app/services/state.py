import ast
import copy
import json
import os
import threading
from abc import ABC, abstractmethod

from app.config import config
from app.models import const
from app.utils import utils


_PATCH_EXISTING_TASK_SCRIPT = """
if redis.call("EXISTS", KEYS[1]) == 0 then
    return 0
end

for index = 1, #ARGV, 2 do
    redis.call("HSET", KEYS[1], ARGV[index], ARGV[index + 1])
end

return 1
"""


def _created_at_sort_key(task: dict) -> float:
    """任务按 created_at 倒序排序的健壮 key：缺失/非法时间戳排最后。"""
    created = task.get("created_at")
    try:
        return float(created)
    except (TypeError, ValueError):
        return 0.0


# Base class for state management
class BaseState(ABC):
    @abstractmethod
    def update_task(self, task_id: str, state: int, progress: int = 0, **kwargs):
        pass

    @abstractmethod
    def get_task(self, task_id: str):
        pass

    @abstractmethod
    def get_all_tasks(self, page: int, page_size: int, user_id: int | None = None):
        pass

    @abstractmethod
    def patch_task(self, task_id: str, **kwargs) -> bool:
        """只更新已有任务的指定字段；任务不存在时返回 False。"""
        pass


# Memory state management
class MemoryState(BaseState):
    def __init__(self):
        self._tasks = {}
        self._lock = threading.RLock()
        self._restore_from_disk()

    def _restore_from_disk(self):
        """
        启动时扫描任务目录，把有完整产物（script.json + 成片）的任务恢复为
        已完成记录。任务状态保存在内存中，进程重启会丢失；成片与脚本文件
        仍在磁盘上，恢复后作品页不丢数据。恢复失败只记告警，不影响启动。
        """
        try:
            tasks_root = utils.task_dir()
            if not os.path.isdir(tasks_root):
                return
            for entry in os.listdir(tasks_root):
                task_dir = os.path.join(tasks_root, entry)
                if not os.path.isdir(task_dir) or not os.path.isdir(task_dir):
                    continue
                try:
                    script_file = os.path.join(task_dir, "script.json")
                    if not os.path.exists(script_file):
                        continue
                    with open(script_file, "r", encoding="utf-8") as f:
                        script_data = json.load(f)
                    params = script_data.get("params") or {}
                    if not isinstance(params, dict):
                        continue

                    # 找成片：final-*.mp4（按序号）> combined-*.mp4。
                    # digital-human-1.mp4 是 hifly 生成中间产物：失败/中断的
                    # 任务也可能已下载它，不能据此恢复为"已完成"。
                    videos = sorted(
                        [f for f in os.listdir(task_dir) if f.startswith("final-") and f.endswith(".mp4")]
                    ) or sorted(
                        [f for f in os.listdir(task_dir) if f.startswith("combined-") and f.endswith(".mp4")]
                    )
                    if not videos:
                        continue
                    # 与正常运行的任务保持一致：产物存绝对路径，API 层再转 URL
                    video_abs = [os.path.join(task_dir, f) for f in videos]

                    cover = "cover.jpg" if os.path.exists(
                        os.path.join(task_dir, "cover.jpg")
                    ) else None
                    if cover is None:
                        # 补生成封面；失败不影响任务恢复
                        if utils.generate_video_cover(
                            os.path.join(task_dir, videos[0]),
                            os.path.join(task_dir, "cover.jpg"),
                        ):
                            cover = "cover.jpg"

                    restored = {
                        "task_id": entry,
                        "state": const.TASK_STATE_COMPLETE,
                        "progress": 100,
                        "params": params,
                        "videos": video_abs,
                        "script": script_data.get("script", ""),
                        "cover": os.path.join(task_dir, cover) if cover else None,
                        "created_at": os.path.getmtime(script_file),
                        "restored": True,
                    }
                    if os.path.exists(os.path.join(task_dir, "audio.mp3")):
                        restored["audio_file"] = os.path.join(task_dir, "audio.mp3")
                    if os.path.exists(os.path.join(task_dir, "subtitle.srt")):
                        restored["subtitle_path"] = os.path.join(task_dir, "subtitle.srt")
                    # 还原任务归属：WebUI 与 API 创建任务都会写 owner.json，
                    # 恢复时带上 user_id，避免重启后普通用户历史任务消失、
                    # 或恢复任务变成可被任意用户删除的无主任务。
                    owner_path = os.path.join(task_dir, "owner.json")
                    if os.path.isfile(owner_path):
                        try:
                            with open(owner_path, encoding="utf-8") as owner_file:
                                owner_data = json.load(owner_file)
                            owner_id = int(owner_data.get("user_id"))
                            if owner_id is not None:
                                restored["user_id"] = owner_id
                        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
                            pass
                    self._tasks[entry] = restored
                except Exception as exc:
                    from loguru import logger

                    logger.warning(
                        f"skip restoring task dir {entry}: {str(exc)}"
                    )
        except Exception as exc:
            from loguru import logger

            logger.warning(f"task restore scan failed: {str(exc)}")

    def get_all_tasks(self, page: int, page_size: int, user_id: int | None = None):
        start = (page - 1) * page_size
        end = start + page_size
        with self._lock:
            if user_id is not None:
                tasks = [
                    copy.deepcopy(task)
                    for task in self._tasks.values()
                    if task.get("user_id") == user_id
                ]
            else:
                tasks = [copy.deepcopy(task) for task in self._tasks.values()]
            # 最新的任务排最前：作品页/最近作品默认展示最近生成的内容。
            # 有 created_at 的按时间倒序；历史任务（无时间戳）排末尾。
            tasks.sort(key=lambda t: t.get("created_at") or 0, reverse=True)
            total = len(tasks)
        return tasks[start:end], total

    def update_task(
        self,
        task_id: str,
        state: int = const.TASK_STATE_PROCESSING,
        progress: int = 0,
        **kwargs,
    ):
        progress = int(progress)
        if progress > 100:
            progress = 100

        with self._lock:
            existing = self._tasks.get(task_id)
            if existing is not None:
                # 任务创建时已经记录归属，后续阶段更新不得覆盖或丢失 user_id；
                # 无归属的平台任务不额外写入 None 字段，保持状态记录简洁。
                existing_user_id = existing.get("user_id")
                if existing_user_id is not None:
                    kwargs.setdefault("user_id", existing_user_id)
            # 合并更新：只覆盖本次传入的字段，保留 params 等既有字段。
            # 之前这里是整体替换，任何一次阶段更新都会丢掉 params（标题等），
            # 导致作品页/最近作品取不到 video_subject。
            patch = {
                "task_id": task_id,
                "state": state,
                "progress": progress,
                **kwargs,
            }
            if existing is not None:
                existing.update(patch)
            else:
                self._tasks[task_id] = patch

    def get_task(self, task_id: str):
        with self._lock:
            task = self._tasks.get(task_id, None)
            return copy.deepcopy(task) if task is not None else None

    def patch_task(self, task_id: str, **kwargs) -> bool:
        # 异步发布只应补充发布状态，不能覆盖已经保存的视频、字幕等结果。
        # 在同一把锁内完成存在性判断和字段合并，也可避免任务删除后
        # 被后台线程重建。
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return False
            task.update(copy.deepcopy(kwargs))
            return True

    def delete_task(self, task_id: str):
        with self._lock:
            self._tasks.pop(task_id, None)


# Redis state management
class RedisState(BaseState):
    """
    Redis-backed task state.

    Trust boundary: Redis is expected to be private to this application. Task
    values are written by Zeus and converted back from strings for
    compatibility with existing state records. Do not expose this Redis database
    to untrusted writers without replacing deserialization with a stricter
    schema-based format.
    """

    def __init__(self, host="localhost", port=6379, db=0, password=None):
        import redis

        self._redis = redis.StrictRedis(host=host, port=port, db=db, password=password)

    def get_all_tasks(self, page: int, page_size: int, user_id: int | None = None):
        start = (page - 1) * page_size
        end = start + page_size
        tasks = []
        cursor = 0
        total = 0
        while True:
            # Redis 数据库中除了任务 Hash，还可能存在 RedisTaskManager 使用的
            # List 队列。只扫描 Hash 可以避免对队列执行 HGETALL 时触发
            # WRONGTYPE，同时保证 total 只统计真正的任务记录。
            cursor, keys = self._redis.scan(
                cursor,
                count=page_size,
                _type="HASH",
            )
            batch_start = total
            batch_size = len(keys)
            total += batch_size

            # Redis SCAN 是分批返回 key。分页切片必须基于“当前批次起始索引”
            # 计算，而不能用累积后的 total 反推，否则第一页会切到空数组，
            # 第二页也可能只返回部分数据。
            if batch_start < end and total > start:
                slice_start = max(0, start - batch_start)
                slice_end = min(batch_size, end - batch_start)
                for key in keys[slice_start:slice_end]:
                    task_data = self._redis.hgetall(key)
                    task = {
                        k.decode("utf-8"): self._convert_to_original_type(v)
                        for k, v in task_data.items()
                    }
                    if user_id is not None and task.get("user_id") != user_id:
                        continue
                    tasks.append(task)

            # 即使当前页已经取满，也要继续 SCAN 到 cursor=0，
            # 因为调用方需要准确 total 来渲染分页信息。
            if cursor == 0:
                break

        # 与 MemoryState 保持一致：最新的任务排最前（created_at 倒序）。
        tasks.sort(key=_created_at_sort_key, reverse=True)
        return tasks, total

    def update_task(
        self,
        task_id: str,
        state: int = const.TASK_STATE_PROCESSING,
        progress: int = 0,
        **kwargs,
    ):
        progress = int(progress)
        if progress > 100:
            progress = 100

        fields = {
            "task_id": task_id,
            "state": state,
            "progress": progress,
            **kwargs,
        }

        for field, value in fields.items():
            self._redis.hset(task_id, field, str(value))

    def get_task(self, task_id: str):
        task_data = self._redis.hgetall(task_id)
        if not task_data:
            return None

        task = {
            key.decode("utf-8"): self._convert_to_original_type(value)
            for key, value in task_data.items()
        }
        return task

    def patch_task(self, task_id: str, **kwargs) -> bool:
        if not kwargs:
            return False

        arguments = []
        for field, value in kwargs.items():
            arguments.extend((field, str(value)))

        # EXISTS 和 HSET 如果分成两条命令，后台发布线程与删除请求并发时，
        # HSET 可能在删除后重新创建一条残缺任务。Lua 脚本由 Redis 原子执行，
        # 可以保证任务不存在时不写入，且不会改变现有字段之外的数据。
        updated = self._redis.eval(
            _PATCH_EXISTING_TASK_SCRIPT,
            1,
            task_id,
            *arguments,
        )
        return bool(updated)

    def delete_task(self, task_id: str):
        self._redis.delete(task_id)

    @staticmethod
    def _convert_to_original_type(value):
        """
        Convert values written by this application back to common Python types.

        This compatibility parser assumes Redis is inside the application's
        trust boundary. If Redis can be written by untrusted clients, task state
        should move to a strict JSON/schema parser instead of open-ended literal
        conversion.
        """
        value_str = value.decode("utf-8")

        try:
            # try to convert byte string array to list
            return ast.literal_eval(value_str)
        except (ValueError, SyntaxError):
            pass

        if value_str.isdigit():
            return int(value_str)
        # Add more conversions here if needed
        return value_str


# Global state
_enable_redis = config.app.get("enable_redis", False)
_redis_host = config.app.get("redis_host", "localhost")
_redis_port = config.app.get("redis_port", 6379)
_redis_db = config.app.get("redis_db", 0)
_redis_password = config.app.get("redis_password", None)

state = (
    RedisState(
        host=_redis_host, port=_redis_port, db=_redis_db, password=_redis_password
    )
    if _enable_redis
    else MemoryState()
)
