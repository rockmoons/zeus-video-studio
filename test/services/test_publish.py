"""短视频平台一键发布：账号隔离、发布记录、API 端点、任务删除保护。

引擎真实浏览器/上传用 mock 隔离；SQLite 隔离到临时文件。
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient

from app.asgi import app
from app.services import database
from app.services.publish import store
from app.services.publish.engines.base import PublishRequest


def _register_and_login(client: TestClient, username: str) -> tuple[str, int]:
    database.set_setting(database.OPEN_REGISTRATION_KEY, "1")
    r = client.post("/api/v1/auth/register", json={"username": username, "password": "pass1234"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login", json={"username": username, "password": "pass1234"})
    data = r.json()["data"]
    return data["token"], data["id"]


class PublishServiceTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="zeus_publish_test_")
        self._db_path = os.path.join(self._tmp, "test.db")
        patcher = patch.object(database, "_DB_PATH", self._db_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        database.init_db()
        self.client = TestClient(app, raise_server_exceptions=False)
        # 首个注册用户自动成为 admin：先注册管理员占位，测试用户保持普通角色。
        _register_and_login(self.client, "admin_user")
        self.token, self.user_id = _register_and_login(self.client, "pub_user")
        self.other_token, self.other_id = _register_and_login(self.client, "other_user")
        self.headers = {"Authorization": f"Bearer {self.token}"}
        self.other_headers = {"Authorization": f"Bearer {self.other_token}"}

    def tearDown(self):
        shutil.rmtree(self._tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# 账号逻辑名（用户级隔离核心）
# ---------------------------------------------------------------------------


class TestAccountEncoding(unittest.TestCase):
    def test_encode_decode_roundtrip(self):
        logic = store.encode_account(3, "老王")
        self.assertEqual(logic, "3__老王")
        self.assertEqual(store.decode_account(3, logic), "老王")

    def test_display_validation(self):
        with self.assertRaises(ValueError):
            store.encode_account(1, "AI 助手")  # 空格不允许
        with self.assertRaises(ValueError):
            store.encode_account(1, "工具人😀")  # emoji 不允许
        with self.assertRaises(ValueError):
            store.encode_account(1, "x" * 25)  # 超长不允许

    def test_cross_user_decoding_blocked(self):
        logic = store.encode_account(3, "老王")
        with self.assertRaises(ValueError):
            store.decode_account(4, logic)  # 他人账号不可解码
        self.assertFalse(store.account_matches_user(4, logic))
        self.assertTrue(store.account_matches_user(3, logic))


class TestAccountScanning(PublishServiceTestBase):
    def test_list_user_accounts_filters_by_user(self):
        # 模拟 cookie 文件：本用户 + 他人 + 无前缀（老格式）
        cookie_dir = Path(self._tmp) / "cookies"
        cookie_dir.mkdir(parents=True, exist_ok=True)
        (cookie_dir / f"douyin_{self.user_id}__老王.json").touch()
        (cookie_dir / f"xiaohongshu_{self.user_id}__小美.json").touch()
        (cookie_dir / f"douyin_{self.other_id}__别人.json").touch()
        (cookie_dir / "douyin_legacy.json").touch()

        with patch("app.services.publish.store.cookies_dir", return_value=cookie_dir):
            accounts = store.list_user_accounts(self.user_id)
            names = {(a["platform"], a["display"]) for a in accounts}
            self.assertIn(("douyin", "老王"), names)
            self.assertIn(("xiaohongshu", "小美"), names)
            self.assertNotIn(("douyin", "别人"), names)
            self.assertNotIn(("douyin", "legacy"), names)

            filtered = store.list_user_accounts(self.user_id, platform="douyin")
            self.assertEqual(len(filtered), 1)


# ---------------------------------------------------------------------------
# 发布记录 store
# ---------------------------------------------------------------------------


class TestPublishStore(PublishServiceTestBase):
    def test_create_and_get_record(self):
        rid = store.create_record(
            user_id=self.user_id, task_id="task-1", platform="douyin",
            account="1__老王", material_path="C:/videos/final-1.mp4",
            title="标题", description="简介", tags=["a", "b"],
        )
        rec = store.get_record(rid)
        self.assertEqual(rec["platform"], "douyin")
        self.assertEqual(rec["status"], "pending")
        self.assertEqual(rec["tags"], "a,b")

    def test_records_isolated_by_user(self):
        store.create_record(user_id=self.user_id, task_id="t", platform="douyin", account="a", material_path="m")
        store.create_record(user_id=self.other_id, task_id="t", platform="douyin", account="a", material_path="m")
        mine, total = store.list_records(user_id=self.user_id)
        self.assertEqual(total, 1)
        self.assertEqual(mine[0]["user_id"], self.user_id)

    def test_publish_summary_latest_per_account(self):
        store.create_record(user_id=self.user_id, task_id="t1", platform="douyin", account="1__老王",
                            material_path="m", title="", description="", tags=[])
        rid2 = store.create_record(user_id=self.user_id, task_id="t1", platform="douyin", account="1__老王",
                                   material_path="m", title="", description="", tags=[])
        store.update_record(rid2, status="success")
        summary = store.publish_summary("t1", user_id=self.user_id)
        self.assertEqual(len(summary), 1)  # 同平台同账号只取最新一条
        self.assertEqual(summary[0]["status"], "success")
        self.assertEqual(summary[0]["account"], "老王")  # 显示名剥离

    def test_active_records_guard(self):
        rid = store.create_record(user_id=self.user_id, task_id="t2", platform="douyin",
                                  account="1__老王", material_path="m", title="", description="", tags=[])
        self.assertEqual(store.active_record_ids_for_task("t2"), [rid])
        store.update_record(rid, status="success")
        self.assertEqual(store.active_record_ids_for_task("t2"), [])


# ---------------------------------------------------------------------------
# controller 端点
# ---------------------------------------------------------------------------


class TestPublishApi(PublishServiceTestBase):
    def test_anonymous_401(self):
        r = self.client.get("/api/v1/publish/platforms")
        self.assertEqual(r.status_code, 401)
        r = self.client.post("/api/v1/publish/records", json={})
        self.assertEqual(r.status_code, 401)

    def test_platforms_and_tids(self):
        r = self.client.get("/api/v1/publish/platforms", headers=self.headers)
        self.assertEqual(r.status_code, 200)
        data = r.json()["data"]
        self.assertTrue(data["engine_ready"])
        platforms = {p["platform"] for p in data["platforms"]}
        self.assertEqual(platforms, {"douyin", "xiaohongshu", "tencent", "bilibili"})
        r = self.client.get("/api/v1/publish/tids", headers=self.headers)
        self.assertEqual(len(r.json()["data"]["tids"]), 13)

    def test_engine_missing_returns_503(self):
        with patch("app.controllers.v1.publish.ENGINE_READY", False):
            r = self.client.post(
                "/api/v1/publish/accounts/login",
                headers=self.headers,
                json={"platform": "douyin", "account": "老王"},
            )
            self.assertEqual(r.status_code, 503)

    def test_bilibili_login_returns_qrcode_session(self):
        # B站走 qrcode 模式（TV 扫码协议），不再返回终端指引
        from app.services.publish import login_sessions

        engine = MagicMock()
        engine.login_mode = "qrcode"
        engine.login = AsyncMock(return_value={"success": True, "message": "登录成功"})
        with patch.object(login_sessions, "REGISTRY", new_callable=dict) as mock_registry:
            mock_registry["bilibili"] = engine
            r = self.client.post(
                "/api/v1/publish/accounts/login",
                headers=self.headers,
                json={"platform": "bilibili", "account": "老王"},
            )
        self.assertEqual(r.status_code, 200)
        data = r.json()["data"]
        self.assertEqual(data["mode"], "qrcode")
        login_id = data["login_id"]
        self.assertTrue(login_id)
        # 引擎收到用户级逻辑账号名（隔离）
        self.assertEqual(engine.login.call_args.args[0], f"{self.user_id}__老王")
        # 轮询状态 → 登录完成且成功
        r = self.client.get(
            f"/api/v1/publish/accounts/login/{login_id}/status",
            headers=self.headers)
        self.assertEqual(r.status_code, 200)
        payload = r.json()["data"]
        self.assertTrue(payload["done"])
        self.assertTrue(payload["success"])

    @patch("app.services.publish.login_sessions.REGISTRY", new_callable=dict)
    def test_qrcode_login_flow(self, mock_registry):
        engine = MagicMock()
        engine.login_mode = "qrcode"
        engine.login = AsyncMock(return_value={"success": True, "message": "登录成功"})
        mock_registry["douyin"] = engine
        r = self.client.post(
            "/api/v1/publish/accounts/login",
            headers=self.headers,
            json={"platform": "douyin", "account": "老王"},
        )
        self.assertEqual(r.status_code, 200)
        login_id = r.json()["data"]["login_id"]
        self.assertTrue(login_id)
        # 他人访问登录会话 → 404
        r = self.client.get(f"/api/v1/publish/accounts/login/{login_id}/status", headers=self.other_headers)
        self.assertEqual(r.status_code, 404)
        # 本人轮询：引擎扫码成功 → done + success
        r = self.client.get(f"/api/v1/publish/accounts/login/{login_id}/status", headers=self.headers)
        self.assertEqual(r.status_code, 200)
        data = r.json()["data"]
        self.assertTrue(data["done"])
        self.assertTrue(data["success"])
        # 会话清理后再次轮询 → 404
        r = self.client.get(f"/api/v1/publish/accounts/login/{login_id}/status", headers=self.headers)
        self.assertEqual(r.status_code, 404)

    def test_account_check(self):
        from app.services.publish.engines import REGISTRY as real_registry
        engine = real_registry["douyin"]
        with patch.object(engine, "check", new=AsyncMock(return_value=True)):
            r = self.client.post(
                "/api/v1/publish/accounts/check",
                headers=self.headers,
                json={"platform": "douyin", "account": "老王"},
            )
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json()["data"]["valid"])

    def test_create_immediate_record(self):
        from app.services.publish.task_manager import task_manager

        task_id = self._seed_completed_task()
        mock_submit = AsyncMock(return_value=11)
        with patch.object(task_manager, "submit", new=mock_submit):
            r = self.client.post(
                "/api/v1/publish/records",
                headers=self.headers,
                json={
                    "task_id": task_id,
                    "platforms": [
                        {"platform": "douyin", "account": "老王"},
                        {"platform": "bilibili", "account": "老B", "tid": 129},
                    ],
                    "title": "标题", "description": "简介", "tags": ["x", "#y"],
                },
            )
            self.assertEqual(r.status_code, 200)
            data = r.json()["data"]
            self.assertEqual(len(data["record_ids"]), 2)
            self.assertEqual(data["total"], 2)
            self.assertEqual(mock_submit.call_count, 2)
            # 提交的账号必须是逻辑名（用户级隔离）
            for call in mock_submit.call_args_list:
                req: PublishRequest = call.kwargs["req"] if "req" in call.kwargs else call.args[0]
                self.assertTrue(req.account.startswith(f"{self.user_id}__"))

    def test_create_record_validations(self):
        # 未生成视频的任务
        task_id = self._seed_task(state=4)
        r = self.client.post(
            "/api/v1/publish/records",
            headers=self.headers,
            json={"task_id": task_id, "platforms": [{"platform": "douyin", "account": "老王"}]},
        )
        self.assertEqual(r.status_code, 400)
        # B站缺分区
        task_id = self._seed_completed_task()
        r = self.client.post(
            "/api/v1/publish/records",
            headers=self.headers,
            json={"task_id": task_id, "platforms": [{"platform": "bilibili", "account": "老B"}]},
        )
        self.assertEqual(r.status_code, 400)
        # 定时时间不足 2 小时
        import datetime as dt
        too_soon = (dt.datetime.now() + dt.timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")
        r = self.client.post(
            "/api/v1/publish/records",
            headers=self.headers,
            json={
                "task_id": task_id,
                "platforms": [{"platform": "douyin", "account": "老王"}],
                "schedule_at": too_soon,
            },
        )
        self.assertEqual(r.status_code, 400)
        # 他人任务 → 404
        other_task = self._seed_completed_task(user_id=self.other_id)
        r = self.client.post(
            "/api/v1/publish/records",
            headers=self.headers,
            json={"task_id": other_task, "platforms": [{"platform": "douyin", "account": "老王"}]},
        )
        self.assertEqual(r.status_code, 404)

    def test_records_ownership(self):
        rid = store.create_record(
            user_id=self.other_id, task_id="t", platform="douyin",
            account=f"{self.other_id}__别人", material_path="m",
            title="", description="", tags=[],
        )
        # 他人记录本人不可见/不可操作
        r = self.client.get(f"/api/v1/publish/records/{rid}", headers=self.headers)
        self.assertEqual(r.status_code, 404)
        r = self.client.post(f"/api/v1/publish/records/{rid}/retry", headers=self.headers)
        self.assertEqual(r.status_code, 404)
        # 本人列表只见自己的
        r = self.client.get("/api/v1/publish/records", headers=self.headers)
        self.assertEqual(r.json()["data"]["total"], 0)

    def test_verify_code_channel(self):
        rid = store.create_record(
            user_id=self.user_id, task_id="t", platform="douyin",
            account=f"{self.user_id}__老王", material_path="m",
            title="", description="", tags=[],
        )
        store.update_record(rid, status="running")
        r = self.client.post(
            f"/api/v1/publish/records/{rid}/verify-code",
            headers=self.headers, json={"code": "123456"},
        )
        self.assertEqual(r.status_code, 200)
        self.assertTrue(store.verify_code_path(rid).exists())
        self.assertEqual(store.verify_code_path(rid).read_text(encoding="utf-8"), "123456")
        # 非抖音平台拒绝
        rid2 = store.create_record(
            user_id=self.user_id, task_id="t", platform="bilibili",
            account=f"{self.user_id}__老B", material_path="m",
            title="", description="", tags=[], tid=129,
        )
        store.update_record(rid2, status="running")
        r = self.client.post(
            f"/api/v1/publish/records/{rid2}/verify-code",
            headers=self.headers, json={"code": "123456"},
        )
        self.assertEqual(r.status_code, 400)

    def test_schedule_create_and_list(self):
        import datetime as dt
        from app.services.publish.scheduler import scheduler_manager

        run_at = (dt.datetime.now() + dt.timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M")
        task_id = self._seed_completed_task()
        with patch.object(scheduler_manager.scheduler, "add_job") as mock_add:
            r = self.client.post(
                "/api/v1/publish/records",
                headers=self.headers,
                json={
                    "task_id": task_id,
                    "platforms": [{"platform": "douyin", "account": "老王"}],
                    "title": "定时标题",
                    "schedule_at": run_at,
                },
            )
        self.assertEqual(r.status_code, 200)
        schedule_id = r.json()["data"]["schedule_ids"][0]
        self.assertTrue(schedule_id)
        self.assertTrue(mock_add.called)
        schedules = store.list_schedules(user_id=self.user_id)
        self.assertEqual(len(schedules), 1)
        self.assertEqual(schedules[0]["status"], "pending")
        # 他人不可取消
        r = self.client.delete(f"/api/v1/publish/schedules/{schedule_id}", headers=self.other_headers)
        self.assertEqual(r.status_code, 404)

    def test_task_delete_guard_when_publishing(self):
        """任务下存在进行中发布记录时，任务删除被 409 拒绝。"""
        from app.services import task as task_service
        from app.models import const
        task_id = self._seed_task(state=const.TASK_STATE_COMPLETE)
        rid = store.create_record(
            user_id=self.user_id, task_id=task_id, platform="douyin",
            account=f"{self.user_id}__老王", material_path="m",
            title="", description="", tags=[],
        )
        store.update_record(rid, status="running")
        task = task_service.sm.state.get_task(task_id)
        self.assertTrue(task_service.is_task_busy(task))
        r = self.client.delete(f"/api/v1/tasks/{task_id}", headers=self.headers)
        self.assertEqual(r.status_code, 409)
        store.update_record(rid, status="success")
        self.assertFalse(task_service.is_task_busy(task_service.sm.state.get_task(task_id)))

    # ---- helpers ----
    def _seed_task(self, state: int = 1, user_id: int | None = None) -> str:
        from app.models import const
        from app.services import state as sm
        import time
        task_id = f"task-{time.time_ns()}"
        sm.state.update_task(
            task_id, state=state, progress=100 if state == 1 else 30,
            user_id=user_id if user_id is not None else self.user_id,
            videos=[f"{self._tmp}/{task_id}/final-1.mp4"],
            created_at=time.time(),
        )
        return task_id

    def _seed_completed_task(self, user_id: int | None = None) -> str:
        task_id = self._seed_task(state=1, user_id=user_id)
        video_dir = Path(self._tmp) / task_id
        video_dir.mkdir(parents=True, exist_ok=True)
        (video_dir / "final-1.mp4").touch()
        return task_id


if __name__ == "__main__":
    unittest.main()
