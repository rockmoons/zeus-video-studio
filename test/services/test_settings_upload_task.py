"""
设置读写矩阵（L2）：白名单 section / 密钥掩码 / 持久化回读 / 空串忽略。

上传校验：素材/音乐/音频的类型与内容校验、文件名穿越清洗。
任务生命周期：创建 → 轮询 → 失败/成功状态 → 删除。
"""
import io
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


class SettingsMatrixTest(unittest.TestCase):
    """设置接口读写矩阵（临时 SQLite）。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_file = os.path.join(cls.tmp.name, "test-settings.db")
        cls.db_patcher = patch.object(database, "_DB_PATH", cls.db_file)
        cls.db_patcher.start()
        database.init_db()
        database.set_setting("open_registration", "1")  # 测试需走注册接口
        cls._register_once("settings_user")

    @classmethod
    def _register_once(cls, username, password="password1"):
        client = TestClient(app)
        response = client.post(
            "/api/v1/auth/register",
            json={"username": username, "password": password},
        )
        payload = response.json()
        assert payload["status"] == 200, payload
        return payload["data"]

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
        response = self.client.post(
            "/api/v1/auth/login",
            json={"username": "settings_user", "password": "password1"},
        )
        payload = response.json()
        self.token = payload["data"]["token"]
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def test_settings_get_returns_whitelisted_sections(self):
        """GET /settings/config 返回白名单 section。"""
        response = self.client.get("/api/v1/settings/config", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        for section in ("app", "ui", "azure", "elevenlabs", "chatterbox"):
            self.assertIn(section, data)

    def test_settings_put_persists_and_reads_back(self):
        """PUT 后回读一致（中文值 + 数值）。"""
        response = self.client.put(
            "/api/v1/settings/config",
            json={"app": {"video_subject_marker": "测试主题"}},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        response = self.client.get("/api/v1/settings/config", headers=self.headers)
        data = response.json()["data"]
        self.assertEqual(data["app"].get("video_subject_marker"), "测试主题")

    def test_settings_persists_to_sqlite(self):
        """写入持久化到 SQLite user_configs（数据落库验证）。"""
        self.client.put(
            "/api/v1/settings/config",
            json={"ui": {"custom_lang": "zh"}},
            headers=self.headers,
        )
        from app.services import auth as auth_svc

        user = auth_svc.get_user_by_username("settings_user")
        saved = database.load_user_config(user.id)
        self.assertIsNotNone(saved)
        self.assertEqual(saved["ui"].get("custom_lang"), "zh")

    def test_settings_empty_string_keeps_old_value(self):
        """空字符串表示保持原值（文档行为）。"""
        self.client.put(
            "/api/v1/settings/config",
            json={"app": {"keep_me": "original"}},
            headers=self.headers,
        )
        self.client.put(
            "/api/v1/settings/config",
            json={"app": {"keep_me": ""}},
            headers=self.headers,
        )
        response = self.client.get("/api/v1/settings/config", headers=self.headers)
        self.assertEqual(response.json()["data"]["app"]["keep_me"], "original")

    def test_settings_masks_secrets(self):
        """密钥字段返回掩码而非明文。"""
        self.client.put(
            "/api/v1/settings/config",
            json={"app": {"moonshot_api_key": "sk-secret-value-123"}},
            headers=self.headers,
        )
        response = self.client.get("/api/v1/settings/config", headers=self.headers)
        masked = response.json()["data"]["app"]["moonshot_api_key"]
        self.assertNotIn("secret", masked)
        self.assertIn("*", masked)

    def test_settings_ignores_unknown_section(self):
        """白名单外 section 被静默忽略。"""
        response = self.client.put(
            "/api/v1/settings/config",
            json={"hacker_section": {"x": 1}},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        response = self.client.get("/api/v1/settings/config", headers=self.headers)
        self.assertNotIn("hacker_section", response.json()["data"])


class UploadValidationTest(unittest.TestCase):
    """上传接口校验矩阵（临时 SQLite + 临时存储）。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_file = os.path.join(cls.tmp.name, "test-upload.db")
        cls.db_patcher = patch.object(database, "_DB_PATH", cls.db_file)
        cls.db_patcher.start()
        database.init_db()
        database.set_setting("open_registration", "1")  # 测试需走注册接口
        cls._register_once("upload_user")

    @classmethod
    def _register_once(cls, username, password="password1"):
        client = TestClient(app)
        response = client.post(
            "/api/v1/auth/register",
            json={"username": username, "password": password},
        )
        payload = response.json()
        assert payload["status"] == 200, payload
        return payload["data"]

    @classmethod
    def tearDownClass(cls):
        cls.db_patcher.stop()
        cls.tmp.cleanup()

    def setUp(self):
        self.client = TestClient(app)
        response = self.client.post(
            "/api/v1/auth/login",
            json={"username": "upload_user", "password": "password1"},
        )
        self.token = response.json()["data"]["token"]
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def _upload(self, path, content, name):
        return self.client.post(
            path,
            files={"file": (name, io.BytesIO(content))},
            headers=self.headers,
        )

    def test_material_rejects_txt(self):
        """素材上传拒绝非允许扩展名。"""
        response = self._upload(
            "/api/v1/video_materials", b"hello", "evil.txt"
        )
        self.assertIn(response.status_code, (400, 422))

    def test_material_accepts_png(self):
        """素材上传接受图片/视频扩展名（内容校验弱）。"""
        response = self._upload(
            "/api/v1/video_materials", b"\x89PNG\r\n\x1a\nfake", "pic.png"
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertTrue(data.get("file"))

    def test_material_sanitizes_path_traversal(self):
        """文件名穿越被清洗，不落盘到目录外；文件名 UUID 化避免覆盖。"""
        response = self._upload(
            "/api/v1/video_materials", b"\x89PNG\r\n\x1a\nfake", "../../evil.png"
        )
        self.assertEqual(response.status_code, 200)
        saved = response.json()["data"]["file"]
        self.assertNotIn("..", saved)
        self.assertTrue(saved.endswith(".png"))
        # 文件名已随机化（UUID），不保留原文件名，防止同名覆盖
        self.assertNotEqual(saved, "evil.png")
        self.assertNotIn("evil", saved)

    def test_music_rejects_fake_mp3(self):
        """音乐上传校验可解码音频流（假 mp3 → 400）。"""
        response = self._upload("/api/v1/musics", b"not really mp3 data", "fake.mp3")
        self.assertIn(response.status_code, (400, 422))

    def test_audio_upload_requires_auth(self):
        """自定义配音上传需要认证。"""
        response = self.client.post(
            "/api/v1/audios",
            files={"file": ("a.txt", io.BytesIO(b"x"))},
        )
        self.assertEqual(response.status_code, 401)


class TaskLifecycleTest(unittest.TestCase):
    """任务生命周期：创建 → 状态 → 删除（临时 SQLite）。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_file = os.path.join(cls.tmp.name, "test-task.db")
        cls.db_patcher = patch.object(database, "_DB_PATH", cls.db_file)
        cls.db_patcher.start()
        database.init_db()
        database.set_setting("open_registration", "1")  # 测试需走注册接口
        cls._register_once("task_user")
        cls._register_once("task_user_b")

    @classmethod
    def _register_once(cls, username, password="password1"):
        client = TestClient(app)
        response = client.post(
            "/api/v1/auth/register",
            json={"username": username, "password": password},
        )
        payload = response.json()
        assert payload["status"] == 200, payload
        return payload["data"]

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
        response = self.client.post(
            "/api/v1/auth/login",
            json={"username": "task_user", "password": "password1"},
        )
        self.token = response.json()["data"]["token"]
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def test_task_created_and_queryable(self):
        """创建任务 → 列表可见 → 详情可查。"""
        response = self.client.post(
            "/api/v1/videos",
            json={
                "video_subject": "生命周期测试",
                "video_script": "这是一段用于生命周期测试的文案。",
                "video_source": "local",
            },
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        task_id = response.json()["data"]["task_id"]

        response = self.client.get("/api/v1/tasks", headers=self.headers)
        tasks = response.json()["data"]["tasks"]
        self.assertTrue(any(t["task_id"] == task_id for t in tasks))

        response = self.client.get(
            f"/api/v1/tasks/{task_id}", headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()["data"]
        self.assertEqual(data["task_id"], task_id)
        self.assertIn("state", data)
        self.assertIn("progress", data)

    def test_task_delete_after_completion(self):
        """任务完成/失败后可删除，删除后不可查。"""
        response = self.client.post(
            "/api/v1/videos",
            json={
                "video_subject": "删除测试",
                "video_source": "local",
                "video_materials": [],
            },
            headers=self.headers,
        )
        task_id = response.json()["data"]["task_id"]

        response = self.client.delete(
            f"/api/v1/tasks/{task_id}", headers=self.headers
        )
        self.assertEqual(response.status_code, 200)

        response = self.client.get(
            f"/api/v1/tasks/{task_id}", headers=self.headers
        )
        self.assertEqual(response.status_code, 404)

    def test_task_isolation_between_users(self):
        """用户 A 看不到用户 B 的任务。"""
        response = self.client.post(
            "/api/v1/videos",
            json={"video_subject": "A 的私有任务", "video_source": "local"},
            headers=self.headers,
        )
        task_id = response.json()["data"]["task_id"]

        # 第二个用户登录（setUpClass 已注册）
        response = self.client.post(
            "/api/v1/auth/login",
            json={"username": "task_user_b", "password": "password1"},
        )
        token_b = response.json()["data"]["token"]
        headers_b = {"Authorization": f"Bearer {token_b}"}

        response = self.client.get(f"/api/v1/tasks/{task_id}", headers=headers_b)
        self.assertEqual(response.status_code, 404)

        response = self.client.delete(
            f"/api/v1/tasks/{task_id}", headers=headers_b
        )
        self.assertEqual(response.status_code, 404)

    def test_task_pagination(self):
        """分页参数生效。"""
        for i in range(3):
            self.client.post(
                "/api/v1/videos",
                json={"video_subject": f"分页任务 {i}", "video_source": "local"},
                headers=self.headers,
            )
        response = self.client.get(
            "/api/v1/tasks?page=1&page_size=2", headers=self.headers
        )
        data = response.json()["data"]
        self.assertEqual(len(data["tasks"]), 2)
        self.assertEqual(data["total"], 3)


if __name__ == "__main__":
    unittest.main()
