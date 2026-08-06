"""
回归防线：多智能体交叉审计（2026-08）修复问题的防回归用例。

覆盖上次审计修复的 6 个后端问题：
- 空字符串必填字段被受理（video_subject / video_script）→ 应 400
- 管理后台非法 role / 弱密码重置 → HTTP 500 → 应 400
- hifly_api_key 等平台密钥在用户配置覆盖层中缺失（base 层合并修复）
- hifly_api_key 纯用户级化：平台 config.toml 的 key 不带给任何用户（含 admin）
- admin 引导账号可正常登录（平台配置副本含全部密钥）
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from fastapi.testclient import TestClient

from app.asgi import app
from app.services import auth, database


class RegressionFixesTest(unittest.TestCase):
    """回归测试：临时 SQLite + 独立任务状态。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_file = os.path.join(cls.tmp.name, "test-regress.db")
        cls.db_patcher = patch.object(database, "_DB_PATH", cls.db_file)
        cls.db_patcher.start()
        database.init_db()

    @classmethod
    def tearDownClass(cls):
        cls.db_patcher.stop()
        cls.tmp.cleanup()

    def setUp(self):
        from app.services import state as sm

        if hasattr(sm.state, "_tasks"):
            with sm.state._lock:
                sm.state._tasks.clear()
        # 测试用例通过注册接口建用户：临时库上开启开放注册
        database.set_setting("open_registration", "1")

    def _register(self, client, username, password="password1"):
        response = client.post(
            "/api/v1/auth/register",
            json={"username": username, "password": password},
        )
        payload = response.json()
        return payload["data"]

    def _login(self, client, username, password):
        response = client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": password},
        )
        payload = response.json()
        self.assertEqual(payload["status"], 200)
        return payload["data"]["token"]

    def _make_admin(self, username, password):
        """直接通过服务层创建管理员（绕开注册权限限制）。"""
        user = auth.register_user(username, password)
        auth.set_user_role(user.id, "admin")
        return user.id

    def test_empty_video_subject_rejected(self):
        """回归 B-3：空字符串 video_subject 应 400，不再受理成任务。"""
        client = TestClient(app)
        data = self._register(client, "empty_subject_user")
        headers = {"Authorization": f"Bearer {data['token']}"}
        response = client.post(
            "/api/v1/videos",
            json={"video_subject": "", "video_source": "local"},
            headers=headers,
        )
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("task_id", response.json().get("data") or {})

    def test_empty_audio_script_rejected(self):
        """回归 B-3：/audio 空 video_script 应 400。"""
        client = TestClient(app)
        data = self._register(client, "empty_script_user")
        headers = {"Authorization": f"Bearer {data['token']}"}
        response = client.post(
            "/api/v1/audio", json={"video_script": ""}, headers=headers
        )
        self.assertEqual(response.status_code, 400)

    def test_empty_subtitle_script_rejected(self):
        """回归 B-3：/subtitle 空 video_script 应 400。"""
        client = TestClient(app)
        data = self._register(client, "empty_subtitle_user")
        headers = {"Authorization": f"Bearer {data['token']}"}
        response = client.post(
            "/api/v1/subtitle", json={"video_script": ""}, headers=headers
        )
        self.assertEqual(response.status_code, 400)

    def test_admin_invalid_role_returns_400(self):
        """回归 B-1：非法 role 不再导致 HTTP 500。"""
        client = TestClient(app)
        self._make_admin("admin_invalid_role", "adminpass1")
        token = self._login(client, "admin_invalid_role", "adminpass1")
        headers = {"Authorization": f"Bearer {token}"}
        response = client.patch(
            "/api/v1/admin/users/1",
            json={"role": "superuser"},
            headers=headers,
        )
        self.assertEqual(response.status_code, 400)
        payload = response.json()
        self.assertIn("角色", str(payload.get("message") or payload))

    def test_admin_weak_password_reset_returns_400(self):
        """回归 B-2：弱密码重置不再导致 HTTP 500。"""
        client = TestClient(app)
        self._make_admin("admin_weak_pw", "adminpass1")
        token = self._login(client, "admin_weak_pw", "adminpass1")
        headers = {"Authorization": f"Bearer {token}"}
        response = client.post(
            "/api/v1/admin/users/1/reset-password",
            json={"password": "123"},
            headers=headers,
        )
        self.assertEqual(response.status_code, 400)
        payload = response.json()
        self.assertIn("密码", str(payload.get("message") or payload))

    def test_platform_config_merge_keeps_platform_keys(self):
        """回归 B-hifly：用户快照缺失的普通键从平台配置补全，但 hifly_api_key
        是纯用户级密钥，不补全（平台值不带给任何用户）。"""
        from app.controllers.base import _merge_with_platform

        # 模拟用户快照：只保存了自定义 llm_provider，缺 hifly_api_key 等平台键
        user_snapshot = {"app": {"llm_provider": "openai"}}
        merged = _merge_with_platform(user_snapshot)
        self.assertEqual(merged["app"]["llm_provider"], "openai")
        # 平台配置中存在的键应保留（不因快照缺失而丢失）
        self.assertIn("llm_provider", merged["app"])
        # hifly_api_key 是纯用户级：快照未保存时必须是空，不继承平台值
        self.assertEqual(merged["app"]["hifly_api_key"], "")
        self.assertIsInstance(merged, dict)

    def test_hifly_key_uses_user_snapshot_value(self):
        """用户快照保存了自己的 Hifly key → 合并结果用用户自己的值。"""
        from app.controllers.base import _merge_with_platform

        platform_copy = {"app": {"hifly_api_key": "platform-key", "llm_provider": "moonshot"}}
        user_snapshot = {"app": {"hifly_api_key": "user-key-a"}}
        with patch("app.config.config.get_platform_config_copy", return_value=platform_copy):
            merged = _merge_with_platform(user_snapshot)
        self.assertEqual(merged["app"]["hifly_api_key"], "user-key-a")
        # 未覆盖的普通键仍从平台补全
        self.assertEqual(merged["app"]["llm_provider"], "moonshot")

    def test_hifly_key_never_inherited_from_platform(self):
        """平台 config.toml 配了 Hifly key，用户快照没填 → 合并结果为空，
        平台 key 不泄漏给任何用户。"""
        from app.controllers.base import _merge_with_platform

        platform_copy = {"app": {"hifly_api_key": "platform-secret"}}
        user_snapshot = {"app": {"llm_provider": "openai"}}
        with patch("app.config.config.get_platform_config_copy", return_value=platform_copy):
            merged = _merge_with_platform(user_snapshot)
        self.assertEqual(merged["app"]["hifly_api_key"], "")

    def test_hifly_key_cleared_for_admin_no_snapshot(self):
        """集成：无快照 admin（平台副本初始化）的请求，Hifly key 必须为空——
        即使平台 config.toml 配了 key，也不会进入任何用户配置覆盖层。"""
        client = TestClient(app)
        self._make_admin("hifly_admin_check", "adminpass1")
        token = self._login(client, "hifly_admin_check", "adminpass1")
        headers = {"Authorization": f"Bearer {token}"}
        platform_copy = {"app": {"hifly_api_key": "platform-secret", "llm_provider": "moonshot"}}
        with patch("app.config.config.get_platform_config_copy", return_value=platform_copy):
            response = client.get("/api/v1/settings/config", headers=headers)
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["app"]["hifly_api_key"], "")
        self.assertEqual(data["app"]["llm_provider"], "moonshot")

    def test_user_snapshot_overrides_platform_value(self):
        """合并语义：用户值优先于平台默认值。"""
        from app.controllers.base import _merge_with_platform

        user_snapshot = {"ui": {"language": "zh-CN"}}
        merged = _merge_with_platform(user_snapshot)
        self.assertEqual(merged["ui"]["language"], "zh-CN")

    def test_admin_bootstrap_login_works(self):
        """引导管理员（平台配置副本）登录后可正常使用。"""
        client = TestClient(app)
        self._make_admin("bootstrap_admin", "adminpass1")
        token = self._login(client, "bootstrap_admin", "adminpass1")
        headers = {"Authorization": f"Bearer {token}"}
        response = client.get("/api/v1/auth/me", headers=headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["role"], "admin")


if __name__ == "__main__":
    unittest.main()
