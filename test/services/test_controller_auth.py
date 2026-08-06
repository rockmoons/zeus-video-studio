import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from fastapi.testclient import TestClient

from app.asgi import app
from app.services import database


class TestControllerAuth(unittest.TestCase):
    """API 鉴权与任务归属隔离测试（临时 SQLite）。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_file = os.path.join(cls.tmp.name, "test-api.db")
        cls.db_patcher = patch.object(database, "_DB_PATH", cls.db_file)
        cls.db_patcher.start()
        database.init_db()
        database.set_setting("open_registration", "1")  # 测试需走注册接口

    @classmethod
    def tearDownClass(cls):
        cls.db_patcher.stop()
        cls.tmp.cleanup()

    def setUp(self):
        # 隔离：每个测试清理任务状态，避免互相影响
        from app.services import state as sm

        if hasattr(sm.state, "_tasks"):
            with sm.state._lock:
                sm.state._tasks.clear()

    def _register(self, client, username, password="password1"):
        response = client.post(
            "/api/v1/auth/register",
            json={"username": username, "password": password},
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["status"], 200)
        return payload["data"]

    def test_register_login_me_logout_flow(self):
        with TestClient(app) as client:
            data = self._register(client, "api_user1")
            self.assertEqual(data["role"], "user")
            self.assertIn("token", data)

            me = client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {data['token']}"},
            )
            self.assertEqual(me.json()["data"]["username"], "api_user1")

            login = client.post(
                "/api/v1/auth/login",
                json={"username": "api_user1", "password": "password1"},
            )
            self.assertEqual(login.json()["data"]["username"], "api_user1")

            logout = client.post(
                "/api/v1/auth/logout",
                headers={"Authorization": f"Bearer {data['token']}"},
            )
            self.assertEqual(logout.json()["status"], 200)
            # token 吊销后不可再用
            me = client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {data['token']}"},
            )
            self.assertEqual(me.json()["status"], 401)

    def test_protected_endpoints_require_token(self):
        with TestClient(app) as client:
            # 无 token 访问任务接口 → 401
            response = client.get("/api/v1/tasks")
            self.assertEqual(response.status_code, 401)

            # 无效 token → 401
            response = client.get(
                "/api/v1/tasks",
                headers={"Authorization": "Bearer bogus-token"},
            )
            self.assertEqual(response.status_code, 401)

    def test_platform_api_key_removed(self):
        """安全加固：x-api-key 平台静态 key 兼容已移除——静态 key 永不过期、
        不可吊销、无法按用户隔离，即使配置了 config.toml [app] api_key 也
        不再放行任何请求（必须走 Bearer token 用户鉴权）。"""
        from app.config import config as config_module

        platform_app_config = {
            "api_key": "platform-secret",
            "llm_provider": "moonshot",
        }
        with (
            TestClient(app) as client,
            patch.object(config_module, "app", platform_app_config),
        ):
            response = client.get(
                "/api/v1/tasks", headers={"x-api-key": "platform-secret"}
            )
            self.assertEqual(response.status_code, 401)

    def test_task_isolation_between_users(self):
        with TestClient(app) as client:
            alice = self._register(client, "alice_api")
            bob = self._register(client, "bob_api")

            # 用 patch 让任务创建不真正执行流水线
            from app.controllers.v1 import video as video_controller

            def fake_add_task(func, *args, **kwargs):
                pass

            with patch.object(
                video_controller.task_manager, "add_task", side_effect=fake_add_task
            ):
                # Alice 创建任务
                alice_task = client.post(
                    "/api/v1/videos",
                    headers={"Authorization": f"Bearer {alice['token']}"},
                    json={"video_subject": "alice subject"},
                )
                self.assertEqual(alice_task.status_code, 200)
                alice_task_id = alice_task.json()["data"]["task_id"]

            # Alice 能看到自己的任务
            alice_tasks = client.get(
                "/api/v1/tasks",
                headers={"Authorization": f"Bearer {alice['token']}"},
            )
            self.assertEqual(alice_tasks.json()["data"]["total"], 1)
            self.assertEqual(
                alice_tasks.json()["data"]["tasks"][0]["task_id"], alice_task_id
            )

            # Bob 看不到 Alice 的任务
            bob_tasks = client.get(
                "/api/v1/tasks",
                headers={"Authorization": f"Bearer {bob['token']}"},
            )
            self.assertEqual(bob_tasks.json()["data"]["total"], 0)

            # Bob 查询 Alice 的任务 → 404
            bob_query = client.get(
                f"/api/v1/tasks/{alice_task_id}",
                headers={"Authorization": f"Bearer {bob['token']}"},
            )
            self.assertEqual(bob_query.status_code, 404)

            # Bob 删除 Alice 的任务 → 404
            bob_delete = client.delete(
                f"/api/v1/tasks/{alice_task_id}",
                headers={"Authorization": f"Bearer {bob['token']}"},
            )
            self.assertEqual(bob_delete.status_code, 404)


if __name__ == "__main__":
    unittest.main()
