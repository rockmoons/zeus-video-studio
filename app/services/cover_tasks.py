"""AI 封面生成任务管理器：按槽位顺序生成，逐槽实时更新状态。

每个任务按 ``aspects``（默认 2 张竖版 3:4 + 16:9 + 4:3）逐张生成，
每张完成后立即写入对应槽位（前端轮询即可"填一张显一张"）；
单张失败记录在槽位，不中断其余生成。
"""

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

from app.services import cover, database

POLL_INTERVAL = 3
SLOT_TIMEOUT_SECONDS = 180  # 单张生成上限（3 分钟，实测约 60 秒）
GENERATION_TOTAL_SECONDS = 600  # 整批总预算（10 分钟，4 张）
MAX_ASSETS_PER_USER = 20
MAX_CONCURRENT_PER_USER = 2  # 每用户同时进行的封面任务数

# 阶段常量
STAGE_CREATE = 5
STAGE_GENERATING = 20
STAGE_DOWNLOAD = 70
STAGE_DONE = 100

# 默认生成方向：2 张竖版 3:4（主封面，有备选）+ 16:9（抖音横封面）+ 4:3（视频号横封面）
DEFAULT_ASPECTS = ["3:4", "3:4", "16:9", "4:3"]

_ASPECT_LABELS = {
    "3:4": "竖版 3:4",
    "16:9": "横版 16:9",
    "4:3": "横版 4:3",
    "9:16": "竖版 9:16",
    "1:1": "方形 1:1",
    "auto": "自动",
}


def _aspect_label(aspect: str) -> str:
    return _ASPECT_LABELS.get(aspect, aspect)


@dataclass
class CoverTask:
    task_id: str
    user_id: int
    gen_task_id: str = ""
    mode: str = "t2i"
    prompt: str = ""
    aspect: str = "3:4"              # 主方向（展示用；实际逐槽方向见 aspects）
    aspects: list[str] = field(default_factory=lambda: list(DEFAULT_ASPECTS))
    ref_paths: list[str] = field(default_factory=list)
    source_title: str = ""
    status: str = "running"          # running / done / error
    stage: int = STAGE_CREATE
    progress: int = 0
    message: str = "创建生图任务…"
    candidates: list[dict] = field(default_factory=list)  # 成功槽位（兼容字段）
    slots: list[dict] = field(default_factory=list)       # 有序槽位：逐槽 running/done/failed
    error: str = ""
    config_snapshot: dict | None = None
    created_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    thread: Any = None


class CoverTaskManager:
    def __init__(self):
        self._tasks: dict[str, CoverTask] = {}
        self._lock = threading.RLock()
        self._user_active: dict[int, int] = {}  # user_id -> 进行中任务数

    # ---- 提交 ----
    def start(
        self, user_id: int, gen_task_id: str, mode: str, prompt: str,
        aspect: str = "", ref_paths: list[str] | None = None,
        source_title: str = "", config_snapshot: dict | None = None,
        aspects: list[str] | None = None,
    ) -> str:
        """启动任务。aspects 优先（补生成/换一张），否则 aspect（全部同方向），
        再否则用默认 2+1+1。"""
        if aspects:
            gen_aspects = [str(a) for a in aspects if a in cover.GENERATABLE_ASPECTS]
            if not gen_aspects:
                raise RuntimeError("生成方向不合法")
        elif aspect:
            gen_aspects = [str(aspect)] * 4
        else:
            gen_aspects = list(DEFAULT_ASPECTS)
        with self._lock:
            active = self._user_active.get(user_id, 0)
            if active >= MAX_CONCURRENT_PER_USER:
                raise RuntimeError("已有 2 个封面任务进行中，请稍后再试")
            self._user_active[user_id] = active + 1

        task_id = uuid.uuid4().hex[:12]
        task = CoverTask(
            task_id=task_id, user_id=user_id, gen_task_id=gen_task_id,
            mode=mode, prompt=prompt, aspect=gen_aspects[0], aspects=gen_aspects,
            ref_paths=list(ref_paths or []), source_title=source_title,
            config_snapshot=config_snapshot,
        )
        task.slots = [
            {"aspect": a, "status": "running", "path": "", "thumb_rel": "",
             "url": "", "thumb_url": "", "error": ""}
            for a in gen_aspects
        ]
        with self._lock:
            self._tasks[task_id] = task
        task.thread = threading.Thread(
            target=self._run, args=(task_id,), daemon=True,
        )
        task.thread.start()
        return task_id

    # ---- 查询 ----
    def get(self, task_id: str) -> CoverTask | None:
        with self._lock:
            return self._tasks.get(task_id)

    # ---- 后台执行 ----
    def _run(self, task_id: str):
        task = self._tasks.get(task_id)
        # 后台线程没有请求上下文：把提交时的用户配置快照设为线程覆盖层，
        # 保证 apikey 等读用户自己的配置（与抖音提取/视频生成一致）
        if task and task.config_snapshot:
            from app.config import config
            config.set_user_config_override(task.config_snapshot, user_id=task.user_id)
        try:
            self._run_inner(task)
        finally:
            if task and task.config_snapshot:
                from app.config import config
                config.clear_user_config_override()
            task.finished_at = time.time()
            with self._lock:
                self._user_active[task.user_id] = max(0, self._user_active.get(task.user_id, 1) - 1)

    def _run_inner(self, task: CoverTask):
        user_id = task.user_id
        api_key = self._api_key()
        try:
            # 1. 准备（i2i 参考图转 data URI）
            task.message = "创建生图任务…"
            ref_images = None
            if task.mode == "i2i" and task.ref_paths:
                ref_images = cover.ref_images_to_data_uris(task.ref_paths)
                if not ref_images:
                    raise RuntimeError("参考图无效（仅支持 png/jpg/webp）")

            # 2. 逐槽生成（顺序：每张独立任务，完成后立即更新槽位）
            task.stage = STAGE_GENERATING
            total_deadline = time.monotonic() + GENERATION_TOTAL_SECONDS
            task_dir = cover.user_covers_dir(user_id) / task.task_id
            for i, slot in enumerate(task.slots):
                label = _aspect_label(slot["aspect"])
                slot["status"] = "running"
                slot["error"] = ""
                task.message = f"生成中 {i + 1}/{len(task.slots)}（{label}）…"
                try:
                    urls = self._generate_one(
                        api_key, task, slot["aspect"], ref_images,
                        deadline=min(time.monotonic() + SLOT_TIMEOUT_SECONDS, total_deadline),
                        base=20 + i * 11,
                    )
                    if not urls:
                        raise RuntimeError("生图未产出图片")
                    # 逐槽下载到独立文件名（cover_{槽位+1}），避免互相覆盖
                    saved = cover.download_images(
                        urls, task_dir, filename=f"cover_{i + 1}.png")
                    if not saved:
                        raise RuntimeError("图片下载失败")
                    path = saved[0]
                    thumb = cover.make_thumb(path, user_id)
                    slot.update({
                        "status": "done",
                        "path": cover.relative_cover_path(user_id, path),
                        "thumb_rel": cover.relative_cover_path(user_id, thumb),
                        "url": f"/cover_covers/{user_id}/{task.task_id}/{path.name}",
                        "thumb_url": f"/cover_covers/{user_id}/{cover.relative_cover_path(user_id, thumb)}",
                    })
                    task.message = f"{label} 生成完成"
                    logger.info(f"封面槽位完成 task={task.task_id} aspect={slot['aspect']}")
                except RuntimeError as e:
                    slot["status"] = "failed"
                    slot["error"] = str(e)
                    task.message = f"{label} 生成失败，继续生成其余…"
                    logger.warning(f"封面槽位失败 task={task.task_id} aspect={slot['aspect']}: {e}")
                task.progress = min(20 + (i + 1) * 11, 65)

            # 3. 收尾：成功槽位入库素材库
            done = [s for s in task.slots if s["status"] == "done"]
            task.candidates = done
            if not done:
                raise RuntimeError("封面生成全部失败，请重试（发布不受影响，将使用视频抽帧）")
            self._archive_assets(task, done)
            task.status = "done"
            task.stage = STAGE_DONE
            task.progress = 100
            task.message = f"生成完成（成功 {len(done)}/{len(task.slots)}）"
        except Exception as e:  # noqa: BLE001 - 任务失败需兜底
            logger.error(f"封面生成失败 task={task.task_id}: {e}")
            task.status = "error"
            task.error = str(e)
            task.message = "生成失败"

    def _generate_one(self, api_key: str, task: CoverTask, aspect: str,
                      ref_images: list[str] | None, deadline: float, base: int) -> list[str]:
        """生成单张图片（batch_count=1，方向按槽位），轮询到出图/失败/超时。"""
        remote_id = cover.create_cover_task(
            api_key, task.mode, task.prompt, aspect, batch_count=1, ref_images=ref_images)
        return self._poll_remote(api_key, task, remote_id, deadline, base)

    def _poll_remote(self, api_key: str, task: CoverTask, remote_id: str,
                     deadline: float, base: int) -> list[str]:
        """轮询单个远端任务直到出图/失败/超时；进度按 base 推进。"""
        poll_count = 0
        wait_started = time.monotonic()
        while True:
            if time.monotonic() > deadline:
                raise RuntimeError("生图超时，请重试")
            try:
                return cover.poll_cover_task(api_key, remote_id, timeout_seconds=5)
            except RuntimeError as e:
                msg = str(e)
                if "超时" not in msg:
                    raise
                poll_count += 1
                task.progress = min(base + poll_count * 2, min(base + 12, 65))
                task.message = f"AI 生成中（已等待 {int(time.monotonic() - wait_started)} 秒）…"
                time.sleep(POLL_INTERVAL)

    def _api_key(self) -> str:
        from app.config import config
        key = str(config.douyin.get("apikey", "") or "")
        if not key:
            raise RuntimeError("请先在「系统设置 → 抖音提取」配置 rockmoons APIKey")
        return key

    def _archive_assets(self, task: CoverTask, candidates: list[dict]):
        """成功槽位全部入库 cover_assets（记录各自方向）；超上限按优先级清理。"""
        with database.db_session() as conn:
            for c in candidates:
                conn.execute(
                    """INSERT INTO cover_assets
                       (user_id, task_id, kind, path, thumb_path, prompt, mode, aspect, source_title, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (task.user_id, task.task_id, "cover", c["path"], c["thumb_rel"] or "",
                     task.prompt, task.mode, c["aspect"] or task.aspect,
                     task.source_title, time.time()),
                )
        self._enforce_limit(task.user_id)

    def _enforce_limit(self, user_id: int):
        """超过每用户上限时清理：参考图 > 未使用封面 > 使用早的；保护发布中引用的封面。"""
        with database.db_session() as conn:
            total = conn.execute(
                "SELECT COUNT(*) FROM cover_assets WHERE user_id=?", (user_id,)).fetchone()[0]
            if total <= MAX_ASSETS_PER_USER:
                return
            # 发布中引用的封面路径（竖版/16:9/4:3 三张都保护）
            protected = set()
            for row in conn.execute(
                """SELECT cover_path, cover_landscape_path, cover_43_path FROM publish_records
                   WHERE user_id=? AND status IN ('pending','running')""",
                (user_id,),
            ):
                for col in ("cover_path", "cover_landscape_path", "cover_43_path"):
                    val = row[col]
                    if val:
                        protected.add(val)
            rows = conn.execute(
                """SELECT id, path, thumb_path, kind FROM cover_assets
                   WHERE user_id=? ORDER BY (kind='reference') DESC, COALESCE(used_at, created_at) ASC""",
                (user_id,),
            ).fetchall()
            excess = total - MAX_ASSETS_PER_USER
            removed = 0
            deleted_rows = []
            for row in rows:
                if removed >= excess:
                    break
                if row["path"] in protected:
                    continue
                conn.execute("DELETE FROM cover_assets WHERE id=?", (row["id"],))
                deleted_rows.append(row)
                removed += 1
        # 文件删除在事务外（尽量不因 IO 失败回滚入库）——只删被清理记录的文件，
        # 绝不能遍历全部素材（否则一次超限会把所有封面原图/缩略图删光）
        for row in deleted_rows:
            cover.remove_asset_files(user_id, row["path"], row["thumb_path"] or "")


# 模块级单例：controller 与前端轮询共用
cover_task_manager = CoverTaskManager()
