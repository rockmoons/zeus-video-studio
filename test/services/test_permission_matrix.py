"""
权限矩阵：匿名 / 普通用户 / 管理员 对全部受保护路由的访问控制。

矩阵规则（与 base.py / admin.py 的 _require_admin 一致）：
- 匿名（无 token）：全部受保护接口 → 401
- 普通用户：/api/v1/admin/* → 403；其余受保护接口 → 200/400（业务校验）
- 管理员：全部 → 200/400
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


class PermissionMatrixTest(unittest.TestCase):
    """角色 × 路由权限矩阵测试（临时 SQLite）。"""

    ADMIN = "matrix_admin"
    ADMIN_PW = "adminpass1"
    USER = "matrix_user"
    USER_PW = "userpass1"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_file = os.path.join(cls.tmp.name, "test-matrix.db")
        cls.db_patcher = patch.object(database, "_DB_PATH", cls.db_file)
        cls.db_patcher.start()
        database.init_db()
        cls.admin = auth.register_user(cls.ADMIN, cls.ADMIN_PW)
        auth.set_user_role(cls.admin.id, "admin")
        cls.user = auth.register_user(cls.USER, cls.USER_PW)

    @classmethod
    def tearDownClass(cls):
        cls.db_patcher.stop()
        cls.tmp.cleanup()

    def setUp(self):
        from app.services import state as sm

        if hasattr(sm.state, "_tasks"):
            with sm.state._lock:
                sm.state._tasks.clear()
        self.client = TestClient(app)
        self.admin_token = self._login(self.ADMIN, self.ADMIN_PW)
        self.user_token = self._login(self.USER, self.USER_PW)

    def _login(self, username, password):
        response = self.client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": password},
        )
        payload = response.json()
        self.assertEqual(payload["status"], 200, payload)
        return payload["data"]["token"]

    def _call(self, method, path, token=None, json=None):
        headers = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if json is None:
            return getattr(self.client, method)(path, headers=headers)
        return getattr(self.client, method)(path, headers=headers, json=json)

    # ---- 匿名访问 ----

    def test_anonymous_rejected_on_protected_routes(self):
        """匿名访问全部受保护路由 → 401。"""
        protected = [
            ("get", "/api/v1/tasks"),
            ("get", "/api/v1/tasks/whatever"),
            ("post", "/api/v1/videos"),
            ("get", "/api/v1/auth/me"),
            ("post", "/api/v1/auth/logout"),
            ("get", "/api/v1/settings/config"),
            ("put", "/api/v1/settings/config"),
            ("post", "/api/v1/settings/llm/test"),
            ("get", "/api/v1/digital-humans"),
            ("post", "/api/v1/audios"),
            ("get", "/api/v1/admin/users"),
            ("get", "/api/v1/admin/tasks"),
            ("get", "/api/v1/admin/stats"),
            ("put", "/api/v1/admin/settings"),
        ]
        for method, path in protected:
            with self.subTest(method=method, path=path):
                response = self._call(method, path, json={} if method == "post" else None)
                self.assertEqual(response.status_code, 401, f"{method} {path}")

    def test_open_endpoints_anonymous_accessible(self):
        """安全加固后：素材/音乐/音色等接口同样要求鉴权（匿名 → 401）。

        历史上这些接口曾开放访问；多用户模式下素材与音色列表属用户数据，
        未认证访问应被拒绝。
        """
        protected_now = [
            ("get", "/api/v1/voices"),
            ("get", "/api/v1/video_materials"),
            ("get", "/api/v1/musics"),
            ("post", "/api/v1/video_materials"),
            ("post", "/api/v1/musics"),
            ("get", "/api/v1/stream/whatever.mp4"),
            ("get", "/api/v1/download/whatever.mp4"),
        ]
        for method, path in protected_now:
            with self.subTest(method=method, path=path):
                response = self._call(method, path, json={} if method == "post" else None)
                self.assertEqual(response.status_code, 401, f"{method} {path}")

    # ---- 普通用户访问 admin ----

    def test_user_rejected_on_admin_routes(self):
        """普通用户访问全部 /admin/* → 403。"""
        admin_routes = [
            ("get", "/api/v1/admin/users"),
            ("get", "/api/v1/admin/tasks"),
            ("get", "/api/v1/admin/stats"),
            ("get", "/api/v1/admin/settings"),
            ("put", "/api/v1/admin/settings"),
            ("post", "/api/v1/admin/users"),
            ("patch", "/api/v1/admin/users/1"),
            ("delete", "/api/v1/admin/users/1"),
            ("post", "/api/v1/admin/users/1/reset-password"),
        ]
        for method, path in admin_routes:
            with self.subTest(method=method, path=path):
                response = self._call(
                    method,
                    path,
                    token=self.user_token,
                    json={} if method in ("post", "put", "patch") else None,
                )
                self.assertEqual(response.status_code, 403, f"{method} {path}")

    # ---- 管理员访问 ----

    def test_admin_allows_admin_routes(self):
        """管理员访问 admin 路由不再被拦。"""
        admin_routes = [
            ("get", "/api/v1/admin/users"),
            ("get", "/api/v1/admin/tasks"),
            ("get", "/api/v1/admin/stats"),
            ("get", "/api/v1/admin/settings"),
        ]
        for method, path in admin_routes:
            with self.subTest(method=method, path=path):
                response = self._call(method, path, token=self.admin_token)
                self.assertEqual(response.status_code, 200, f"{method} {path}")

    # ---- 普通用户正常访问 ----

    def test_user_can_access_own_routes(self):
        """普通用户访问业务路由正常（业务校验 400 不算权限失败）。"""
        user_routes = [
            ("get", "/api/v1/auth/me", 200),
            ("get", "/api/v1/tasks", 200),
            ("get", "/api/v1/settings/config", 200),
            ("get", "/api/v1/voices", 200),
            ("post", "/api/v1/settings/llm/test", 200),
        ]
        for method, path, expect in user_routes:
            with self.subTest(method=method, path=path):
                response = self._call(
                    method,
                    path,
                    token=self.user_token,
                    json={} if method == "post" else None,
                )
                self.assertEqual(response.status_code, expect, f"{method} {path}")

    # ---- 伪造 / 过期 token ----

    def test_forged_token_rejected(self):
        """伪造 token → 401。"""
        response = self._call(
            "get",
            "/api/v1/tasks",
            token="a" * 64,
        )
        self.assertEqual(response.status_code, 401)

    def test_logout_invalidates_token(self):
        """登出后原 token 立即失效。"""
        response = self._call(
            "post", "/api/v1/auth/logout", token=self.user_token
        )
        self.assertEqual(response.status_code, 200)
        response = self._call("get", "/api/v1/auth/me", token=self.user_token)
        self.assertEqual(response.status_code, 401)


if __name__ == "__main__":
    unittest.main()
