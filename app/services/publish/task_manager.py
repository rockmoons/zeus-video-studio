"""发布任务管理器：提交/执行/重试/取消 + 平台日志捕获 + 失败截图 + 验证码通道。

移植自 128 项目 backend/tasks.py，与上游差异：
- 数据访问基于 129 的 store（publish_records 带 user_id/task_id）；
- 并发/间隔配置读 129 的 ``config.publish``（用户级快照自动生效）；
- 账号锁粒度升级为 (user_id, platform, account)，多用户互不阻塞；
- 抖音验证码文件按发布记录隔离（store.verify_code_path）；
- 失败截图落 ``storage/publish/screenshots/``（任务目录无关，任务删除后仍可查）；
- 去掉 EventBus/SSE（129 前端统一轮询发布记录）。
"""

import asyncio
import os
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from loguru import logger as loguru_logger

from app.config import config
from app.services.publish import covers, store
from app.services.publish.engines import REGISTRY
from app.services.publish.engines.base import PublishRequest

# 失败截图：各平台创作者页面（登录态有效时截图当前状态辅助排查）
FAILURE_PAGE_URLS = {
    "douyin": "https://creator.douyin.com/creator-micro/content/upload",
    "xiaohongshu": "https://creator.xiaohongshu.com/publish/publish",
    "tencent": "https://channels.weixin.qq.com/platform/post/create",
}

_VIDEO_EXTS = (".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm", ".flv", ".wmv")


async def capture_failure_screenshot(engine, account: str, record_id: int) -> str:
    """任务失败后尽力重开平台页面截图（约 10-60s），返回截图路径；失败返回空串，不抛异常。"""
    url = FAILURE_PAGE_URLS.get(engine.platform)
    if not url:
        return ""
    try:
        account_file = engine.account_file(account)
    except Exception:
        return ""
    if not account_file.exists():
        return ""
    shot_path = store.screenshots_dir() / f"fail_{record_id}.png"
    try:
        from patchright.async_api import async_playwright
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(storage_state=str(account_file))
            page = await context.new_page()
            await page.goto(url, timeout=45000, wait_until="domcontentloaded")
            await page.wait_for_timeout(4000)
            await page.screenshot(path=str(shot_path))
            await browser.close()
        return str(shot_path)
    except Exception:
        return ""


# ---------------- 平台日志捕获（引擎 import 完成后挂载） ----------------
platform_buffers: dict[str, deque] = {}
_sink_installed = False


def _install_log_sink() -> None:
    global _sink_installed
    if _sink_installed:
        return

    def sink(msg):
        try:
            record = msg.record
            name = record["extra"].get("business_name", "app")
            line = f"{record['time'].strftime('%H:%M:%S')} {record['level'].name}: {record['message']}"
            platform_buffers.setdefault(name, deque(maxlen=2000)).append(line)
        except Exception:
            pass

    loguru_logger.add(sink, level="INFO")
    _sink_installed = True


class TaskError(RuntimeError):
    def __init__(self, message: str, code: str = "failed"):
        super().__init__(message)
        self.code = code


class TaskManager:
    def __init__(self):
        self._tasks: dict[int, asyncio.Task] = {}
        self._limit_condition = asyncio.Condition()
        self._active_count = 0
        self._start_lock = asyncio.Lock()
        self._last_task_start: float = 0.0
        self._account_locks: dict[tuple[int, str, str], asyncio.Lock] = {}

    # ---- 配置（用户级快照经 config override 自动生效） ----
    def _concurrency(self) -> int:
        return max(1, min(5, int(config.publish.get("concurrency", 2) or 2)))

    def _interval_seconds(self) -> int:
        return max(0, int(config.publish.get("platform_interval_seconds", 10) or 10))

    def _headless(self) -> bool:
        return bool(config.publish.get("headless", True))

    async def _acquire_slot(self):
        async with self._limit_condition:
            await self._limit_condition.wait_for(
                lambda: self._active_count < self._concurrency())
            self._active_count += 1

    async def _release_slot(self):
        async with self._limit_condition:
            self._active_count = max(0, self._active_count - 1)
            self._limit_condition.notify_all()

    async def refresh_limits(self):
        """设置页修改并发数后立即唤醒排队任务。"""
        async with self._limit_condition:
            self._limit_condition.notify_all()

    async def _wait_publish_interval(self):
        """并发场景下仍保证任意两个任务的启动时间达到设定间隔（防风控）。"""
        async with self._start_lock:
            interval = self._interval_seconds()
            if interval > 0 and self._last_task_start:
                wait = self._last_task_start + interval - time.monotonic()
                if wait > 0:
                    await asyncio.sleep(wait)
            self._last_task_start = time.monotonic()

    # ---- 提交 ----
    async def submit(
        self, req: PublishRequest, user_id: int, task_id: str,
        is_scheduled: bool = False, schedule_at: str = "",
        retry_of: int | None = None, scheduled_id: int | None = None,
    ) -> int:
        """插入记录并启动执行任务，返回 record_id。"""
        retry_count = 0
        if retry_of:
            old = store.get_record(retry_of)
            retry_count = int((old or {}).get("retry_count", 0) or 0) + 1
        record_id = store.create_record(
            user_id=user_id, task_id=task_id,
            platform=req.platform, account=req.account,
            material_path=str(req.material_path),
            title=req.title, description=req.description, tags=req.tags,
            is_scheduled=is_scheduled, schedule_at=schedule_at,
            tid=req.tid, is_draft=req.is_draft, cover_path=req.cover_rel,
            cover_landscape_path=req.cover_landscape_rel,
            cover_43_path=req.cover_43_rel,
        )
        # 素材 used_at 更新：本次发布使用了这些封面素材（三张都保护/标记）
        for cover_rel in (req.cover_rel, req.cover_landscape_rel, req.cover_43_rel):
            if cover_rel:
                try:
                    store.touch_cover_asset(user_id, cover_rel)
                except Exception:
                    pass
        if retry_count:
            store.update_record(record_id, retry_count=retry_count)
        # 注入抖音验证码文件（按记录隔离；记录 id 此刻才确定）
        req.verify_code_file = store.verify_code_path(record_id)
        self._tasks[record_id] = asyncio.create_task(
            self._run(record_id, req, user_id, task_id, scheduled_id))
        return record_id

    async def _run(self, record_id: int, req: PublishRequest,
                   user_id: int, task_id: str, scheduled_id: int | None = None):
        engine = REGISTRY[req.platform]
        buffer = platform_buffers.setdefault(req.platform, deque(maxlen=2000))
        start_idx = len(buffer)

        def emit(status: str, error: str = ""):
            rec = store.get_record(record_id) or {}
            fields = {"status": status, "error": error[:2000]}
            if status == "running" and not rec.get("started_at"):
                fields["started_at"] = time.time()
            if status in ("success", "failed", "canceled"):
                fields["finished_at"] = time.time()
            store.update_record(record_id, **fields)

        # 抖音任务开始前清掉本任务验证码文件（防残留误触发）
        verify_file = store.verify_code_path(record_id)
        if req.platform == "douyin" and verify_file.exists():
            try:
                verify_file.unlink()
            except OSError:
                pass

        slot_acquired = False
        try:
            await self._acquire_slot()
            slot_acquired = True
            account_lock = self._account_locks.setdefault(
                (user_id, req.platform, req.account), asyncio.Lock())
            async with account_lock:
                await self._wait_publish_interval()
                emit("running")
                # 1. 登录态预检
                if not await engine.check(req.account):
                    raise TaskError(
                        f"{engine.display_name} 账号「{store.decode_account_safe(req.account)}」登录已过期，请重新扫码登录",
                        code="cookie_expired")
                # 2. 执行发布（产物均为视频）
                result = await engine.upload_video(req)
                # 3. 记录平台外链 ID（如 B站 BV 号），追加进任务日志便于追溯
                ext_id = (result or {}).get("bvid") or ""
                if ext_id:
                    rec = store.get_record(record_id) or {}
                    store.update_record(
                        record_id,
                        task_log=((rec.get("task_log") or "") + f"\nBV: {ext_id}")[-4000:],
                    )
            emit("success")
        except asyncio.CancelledError:
            emit("canceled", "任务已取消")
            raise
        except TaskError as e:
            emit("failed", str(e))
            if e.code != "cookie_expired":
                await self._try_failure_screenshot(record_id, req, engine)
        except Exception as e:
            msg = str(e) or e.__class__.__name__
            if "cookie" in msg.lower() and ("expired" in msg.lower() or "missing" in msg.lower()):
                msg = f"{engine.display_name} 账号登录已失效：{msg}。请重新扫码登录。"
            else:
                await self._try_failure_screenshot(record_id, req, engine)
            emit("failed", msg)
        finally:
            if slot_acquired:
                await self._release_slot()
            # 保存任务日志（该任务期间的平台日志，截断 4000 字符）
            try:
                task_log = "\n".join(list(buffer)[start_idx:])
                if task_log:
                    store.update_record(record_id, task_log=task_log[-4000:])
            except Exception:
                pass
            if scheduled_id is not None:
                try:
                    rec = store.get_record(record_id) or {}
                    task_status = rec.get("status", "failed")
                    scheduled_status = "done" if task_status == "success" else task_status
                    store.update_schedule(
                        scheduled_id, status=scheduled_status,
                        last_error=(rec.get("error", "") or "")[:1000])
                except Exception:
                    pass
            self._tasks.pop(record_id, None)

    # ---- 外部操作 ----
    async def _try_failure_screenshot(self, record_id: int, req: PublishRequest, engine):
        """失败截图（尽力而为，不阻塞任务收尾）。"""
        try:
            path = await asyncio.wait_for(
                capture_failure_screenshot(engine, req.account, record_id), timeout=75)
            if path:
                store.update_record(record_id, screenshot_path=path)
        except Exception:
            pass

    def cancel(self, record_id: int) -> bool:
        task = self._tasks.get(record_id)
        if task and not task.done():
            task.cancel()
            return True
        return False

    def running_ids(self) -> list[int]:
        return [rid for rid, t in self._tasks.items() if not t.done()]

    async def retry(self, record_id: int) -> int | None:
        rec = store.get_record(record_id)
        if not rec:
            return None
        # 重试沿用原三封面（重新适配，文件可能已被清理则回落抽帧）
        try:
            cover_paths = covers.resolve_publish_covers(
                rec["user_id"],
                rec.get("cover_path") or "",
                rec.get("cover_landscape_path") or "",
                rec.get("cover_43_path") or "",
            )
        except ValueError:
            cover_paths = {"default": None, "portrait": None, "landscape": None, "landscape_43": None}
        req = PublishRequest(
            platform=rec["platform"], account=rec["account"],
            material_path=Path(rec["material_path"]),
            title=rec["title"], description=rec["description"],
            tags=[t for t in (rec.get("tags") or "").split(",") if t],
            tid=rec.get("tid"), is_draft=bool(rec.get("is_draft")),
            cover_rel=rec.get("cover_path") or "",
            cover_landscape_rel=rec.get("cover_landscape_path") or "",
            cover_43_rel=rec.get("cover_43_path") or "",
            thumbnail=cover_paths.get("default"),
            thumbnail_landscape=cover_paths.get("landscape"),
            thumbnail_portrait=cover_paths.get("portrait"),
            thumbnail_43=cover_paths.get("landscape_43"),
            verify_code_file=store.verify_code_path(record_id),
        )
        return await self.submit(
            req, user_id=rec["user_id"], task_id=rec["task_id"], retry_of=record_id)

    def write_verify_code(self, record_id: int, code: str):
        path = store.verify_code_path(record_id)
        path.write_text(code.strip(), encoding="utf-8")

    def clear_verify_code(self, record_id: int):
        path = store.verify_code_path(record_id)
        try:
            if path.exists():
                path.unlink()
        except OSError:
            pass


task_manager = TaskManager()

# 引擎 import 已完成（上面 import engines），挂载日志 sink（幂等）
_install_log_sink()
