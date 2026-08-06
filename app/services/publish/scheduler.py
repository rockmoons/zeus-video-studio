"""定时发布调度：APScheduler 持久化到 SQLite，重启后恢复未执行的定时任务。

移植自 128 backend/scheduler.py，差异：
- 数据访问基于 store（scheduled_tasks 带 user_id/task_id）；
- 去掉每日 B站数据统计 job（stats_fetcher 未迁移）；
- 到点执行时按记录的 user_id/task_id 还原发布请求。
"""

from datetime import datetime
from pathlib import Path

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.date import DateTrigger

from app.services.publish import covers, store
from app.services.publish.engines.base import PublishRequest
from app.services.publish.task_manager import task_manager

RUN_AT_FORMAT = "%Y-%m-%d %H:%M"


class SchedulerManager:
    def __init__(self):
        self.scheduler = AsyncIOScheduler()
        self._handles: dict[int, str] = {}  # scheduled_tasks.id -> job_id

    def start(self):
        self.scheduler.start()
        self._restore_pending()

    def _restore_pending(self):
        """进程重启后，把未执行的 pending 定时任务重新挂载。"""
        # 中断时无法确认平台是否已发布，不自动重试，避免重复内容。
        for row in store.list_schedules():
            if row["status"] == "running":
                store.update_schedule(
                    row["id"], status="failed", last_error="服务中断，无法确认上次发布结果")
            elif row["status"] != "pending":
                continue
            try:
                run_at = datetime.strptime(row["run_at"], RUN_AT_FORMAT)
            except (ValueError, TypeError):
                store.update_schedule(row["id"], status="failed", last_error="时间格式异常")
                continue
            if run_at <= datetime.now():
                store.update_schedule(row["id"], status="failed", last_error="错过执行时间（重启恢复时已过期）")
                continue
            self._schedule_job(row)

    def _schedule_job(self, row: dict) -> str:
        run_at = datetime.strptime(row["run_at"], RUN_AT_FORMAT)
        job = self.scheduler.add_job(
            self._fire, trigger=DateTrigger(run_date=run_at),
            args=[row["id"]], misfire_grace_time=600,
            id=f"scheduled_{row['id']}", replace_existing=True,
        )
        self._handles[row["id"]] = job.id
        return job.id

    async def _fire(self, scheduled_id: int):
        self._handles.pop(scheduled_id, None)
        row = store.get_schedule(scheduled_id)
        if not row or row["status"] != "pending":
            return
        # 定时发布沿用提交时的三封面（重新解析适配，文件被清理则回落抽帧）
        try:
            cover_paths = covers.resolve_publish_covers(
                row["user_id"],
                row.get("cover_path") or "",
                row.get("cover_landscape_path") or "",
                row.get("cover_43_path") or "",
                str(row.get("video_aspect") or "9:16"),
            )
        except ValueError:
            cover_paths = {"default": None, "portrait": None, "landscape": None, "landscape_43": None}
        req = PublishRequest(
            platform=row["platform"], account=row["account"],
            material_path=Path(row["material_path"]),
            title=row["title"], description=row["description"],
            tags=[t for t in (row.get("tags") or "").split(",") if t],
            tid=row.get("tid"), is_draft=bool(row.get("is_draft")),
            thumbnail=cover_paths.get("default"),
            thumbnail_landscape=cover_paths.get("landscape"),
            thumbnail_portrait=cover_paths.get("portrait"),
            thumbnail_43=cover_paths.get("landscape_43"),
            cover_rel=row.get("cover_path") or "",
            cover_landscape_rel=row.get("cover_landscape_path") or "",
            cover_43_rel=row.get("cover_43_path") or "",
        )
        try:
            store.update_schedule(scheduled_id, status="running", last_error="")
            await task_manager.submit(
                req, user_id=row["user_id"], task_id=row["task_id"],
                is_scheduled=True, schedule_at=row["run_at"],
                scheduled_id=scheduled_id)
        except Exception as e:
            store.update_schedule(
                scheduled_id, status="failed", last_error=str(e)[:1000])

    def add(
        self, user_id: int, task_id: str, platform: str, account: str,
        material_path: str, title: str, description: str, tags: list[str],
        run_at: datetime, tid: int | None = None, is_draft: bool = False,
        cover_rel: str = "", cover_landscape_rel: str = "", cover_43_rel: str = "",
        video_aspect: str = "9:16",
    ) -> int:
        row_id = store.create_schedule(
            user_id=user_id, task_id=task_id, platform=platform, account=account,
            material_path=material_path, title=title, description=description,
            tags=tags, run_at=run_at.strftime(RUN_AT_FORMAT),
            tid=tid, is_draft=is_draft,
            cover_path=cover_rel, cover_landscape_path=cover_landscape_rel,
            cover_43_path=cover_43_rel, video_aspect=video_aspect,
        )
        self._schedule_job(store.get_schedule(row_id))
        return row_id

    def cancel(self, scheduled_id: int) -> bool:
        job_id = self._handles.pop(scheduled_id, None)
        if job_id:
            try:
                self.scheduler.remove_job(job_id)
            except Exception:
                pass
        store.update_schedule(scheduled_id, status="canceled")
        return True


scheduler_manager = SchedulerManager()
