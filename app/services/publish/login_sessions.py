"""登录会话管理：网页扫码登录（引擎 qrcode_callback → 状态轮询 + data-url 二维码）。

与上游（128 login_sessions.py）差异：
- 去掉 SSE 队列：qrcode_callback 只保存最新 image_path / image_data_url，
  前端轮询 ``GET /login/{id}/status`` 拿最新状态与二维码（data-url 直接可显示），
  避免无消费方时 asyncio.Queue 满阻塞引擎登录协程；
- 会话带 user_id（归属校验），带 TTL 兜底清理（防止轮询中断导致会话泄漏）。
"""

import asyncio
import time
import uuid
from pathlib import Path

from loguru import logger

from app.services.publish.engines import REGISTRY

_SESSION_TTL_SECONDS = 900  # 15 分钟无轮询自动清理
_SESSION_GC_INTERVAL = 60


class LoginSession:
    def __init__(self, login_id: str, platform: str, account: str, engine):
        self.id = login_id
        self.platform = platform
        self.account = account
        self.engine = engine
        self.image_data_url: str | None = None
        self.image_path: str | None = None
        self.task: asyncio.Task | None = None
        self.result: dict | None = None
        self.done = asyncio.Event()
        self.last_poll_at = time.monotonic()


class LoginSessionManager:
    def __init__(self):
        self.sessions: dict[str, LoginSession] = {}
        self._gc_task: asyncio.Task | None = None

    def start_gc(self):
        if self._gc_task is None or self._gc_task.done():
            self._gc_task = asyncio.create_task(self._gc_loop())

    async def _gc_loop(self):
        while True:
            await asyncio.sleep(_SESSION_GC_INTERVAL)
            now = time.monotonic()
            for login_id, s in list(self.sessions.items()):
                if now - s.last_poll_at > _SESSION_TTL_SECONDS and not s.done.is_set():
                    await self.cleanup(login_id)
                    logger.info(f"登录会话超时清理: {login_id}")

    async def create(self, user_id: int, platform: str, account: str) -> LoginSession:
        engine = REGISTRY[platform]
        session = LoginSession(uuid.uuid4().hex[:12], platform, account, engine)
        session.user_id = user_id

        async def qrcode_callback(payload: dict):
            # 只保存最新值（轮询模式下无队列消费者，绝不能 await put）
            data_url = payload.get("image_data_url") or ""
            if data_url:
                session.image_data_url = data_url
            path = payload.get("image_path") or ""
            if path and Path(path).exists():
                session.image_path = path

        async def run():
            try:
                result = await engine.login(account, qrcode_callback=qrcode_callback)
                session.result = result if isinstance(result, dict) else {"success": bool(result)}
            except Exception as e:
                session.result = {"success": False, "message": str(e)}
            finally:
                session.done.set()

        session.task = asyncio.create_task(run())
        self.sessions[session.id] = session
        self.start_gc()
        return session

    def get(self, login_id: str) -> LoginSession | None:
        session = self.sessions.get(login_id)
        if session is not None:
            session.last_poll_at = time.monotonic()
        return session

    async def cleanup(self, login_id: str):
        session = self.sessions.pop(login_id, None)
        if session and session.task and not session.task.done():
            session.task.cancel()


login_sessions = LoginSessionManager()
