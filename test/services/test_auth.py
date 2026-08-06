import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.services import auth, database


class TestAuthService(unittest.TestCase):
    """认证服务测试：使用临时 SQLite 数据库，不污染 storage/mpt.db。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_file = os.path.join(self.tmp.name, "test-auth.db")
        self.db_patcher = patch.object(database, "_DB_PATH", self.db_file)
        self.db_patcher.start()
        self.addCleanup(self.db_patcher.stop)
        database.init_db()

    def tearDown(self):
        self.tmp.cleanup()

    def test_password_hash_and_verify(self):
        hashed = auth.hash_password("secret123")
        self.assertTrue(hashed.startswith("pbkdf2$"))
        self.assertTrue(auth.verify_password("secret123", hashed))
        self.assertFalse(auth.verify_password("wrong", hashed))
        self.assertFalse(auth.verify_password("secret123", "garbage"))
        # 同一密码两次哈希结果不同（随机盐）
        self.assertNotEqual(hashed, auth.hash_password("secret123"))

    def test_first_user_becomes_admin(self):
        user = auth.register_user("boss", "password1")
        self.assertEqual(user.role, "admin")

        second = auth.register_user("worker", "password1")
        self.assertEqual(second.role, "user")

    def test_register_validation(self):
        with self.assertRaises(auth.AuthError):
            auth.register_user("a", "password1")  # 用户名太短
        auth.register_user("tester", "password1")
        with self.assertRaises(auth.AuthError):
            auth.register_user("tester", "password1")  # 重复
        with self.assertRaises(auth.AuthError):
            auth.register_user("tester2", "123")  # 密码太短

    def test_authenticate(self):
        auth.register_user("alice", "password1")
        user = auth.authenticate("alice", "password1")
        self.assertEqual(user.username, "alice")
        with self.assertRaises(auth.AuthError):
            auth.authenticate("alice", "wrong")
        with self.assertRaises(auth.AuthError):
            auth.authenticate("nobody", "password1")

    def test_disabled_user_cannot_login(self):
        # 第一个注册用户自动成为 admin；bob 必须是普通用户才允许被禁用。
        auth.register_user("root", "password1")
        user = auth.register_user("bob", "password1")
        auth.set_user_active(user.id, False)
        with self.assertRaises(auth.AuthError):
            auth.authenticate("bob", "password1")

    def test_api_token_lifecycle(self):
        user = auth.register_user("carol", "password1")
        token = auth.create_api_token(user.id)
        self.assertEqual(len(token), 64)

        verified = auth.verify_api_token(token)
        self.assertEqual(verified.id, user.id)

        auth.revoke_api_token(token)
        self.assertIsNone(auth.verify_api_token(token))

        self.assertIsNone(auth.verify_api_token(None))
        self.assertIsNone(auth.verify_api_token("bogus"))

    def test_user_management(self):
        first = auth.register_user("admin1", "password1")
        user = auth.register_user("dave", "password1")

        users, total = auth.list_users(page=1, page_size=10)
        self.assertEqual(total, 2)
        self.assertEqual({u.username for u in users}, {"admin1", "dave"})

        users, total = auth.list_users(page=1, page_size=10, search="dav")
        self.assertEqual(total, 1)
        self.assertEqual(users[0].username, "dave")

        auth.set_user_role(user.id, "admin")
        self.assertEqual(auth.get_user(user.id).role, "admin")

        auth.reset_password(user.id, "newpass1")
        self.assertTrue(auth.verify_password("newpass1", auth.get_user(user.id).password_hash))

        auth.delete_user(user.id)
        self.assertIsNone(auth.get_user(user.id))
        self.assertEqual(auth.count_users(), 1)
        # 删除用户不影响其他用户
        self.assertIsNotNone(auth.get_user(first.id))

    def test_ensure_admin_bootstrap_only_creates_once(self):
        # 空库：创建引导管理员
        auth.ensure_admin_bootstrap()
        admin = auth.get_user_by_username(auth.DEFAULT_ADMIN_USERNAME)
        self.assertIsNotNone(admin)
        self.assertEqual(admin.role, "admin")
        # 再次调用不再创建
        auth.ensure_admin_bootstrap()
        self.assertEqual(auth.count_users(), 1)

    def test_user_config_roundtrip(self):
        user = auth.register_user("eve", "password1")
        self.assertIsNone(database.load_user_config(user.id))
        cfg = {"app": {"llm_provider": "openai"}, "ui": {"hide_log": True}}
        database.save_user_config(user.id, cfg)
        loaded = database.load_user_config(user.id)
        self.assertEqual(loaded["app"]["llm_provider"], "openai")
        database.delete_user_config(user.id)
        self.assertIsNone(database.load_user_config(user.id))

    def test_settings_roundtrip(self):
        # 开放注册默认关闭（多用户场景的安全收紧），管理员开启后生效。
        self.assertFalse(database.is_open_registration())
        database.set_setting(database.OPEN_REGISTRATION_KEY, "1")
        self.assertTrue(database.is_open_registration())
        database.set_setting(database.OPEN_REGISTRATION_KEY, "0")
        self.assertFalse(database.is_open_registration())


if __name__ == "__main__":
    unittest.main()
