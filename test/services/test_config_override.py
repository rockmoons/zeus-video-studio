import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.config import config


class TestConfigOverride(unittest.TestCase):
    """多用户配置覆盖层测试：线程本地 override 的读写隔离。"""

    def setUp(self):
        config.clear_user_config_override()

    def tearDown(self):
        config.clear_user_config_override()

    def test_override_reads_user_config(self):
        override = {"app": {"llm_provider": "openai"}, "ui": {"hide_log": True}}
        config.set_user_config_override(override, user_id=7)
        try:
            # config.app 读取应落到 override
            self.assertEqual(config.app.get("llm_provider"), "openai")
            self.assertEqual(config.ui.get("hide_log"), True)
            self.assertIn("llm_provider", config.app)
            self.assertEqual(config.get_user_config_override(), override)
            self.assertEqual(config.get_override_user_id(), 7)
        finally:
            config.clear_user_config_override()

    def test_override_writes_to_user_config(self):
        override = {"app": {}, "ui": {}}
        config.set_user_config_override(override, user_id=3)
        try:
            # 平台全局配置的当前值（可能是任意值，取决于 config.toml）
            platform_llm_before = config.get_platform_config_copy().get(
                "app", {}
            ).get("llm_provider")
            config.ui["hide_log"] = False
            config.app.update({"llm_provider": "deepseek"})
            # 写入应落在 override 而不是全局
            self.assertEqual(override["ui"]["hide_log"], False)
            self.assertEqual(override["app"]["llm_provider"], "deepseek")
            # 平台全局配置不应被 override 写入污染（保持写入前的值）
            self.assertEqual(
                config.get_platform_config_copy().get("app", {}).get("llm_provider"),
                platform_llm_before,
            )
        finally:
            config.clear_user_config_override()

    def test_clear_override_restores_global(self):
        global_provider = config.app.get("llm_provider")
        override = {"app": {"llm_provider": "openai"}}
        config.set_user_config_override(override)
        self.assertEqual(config.app.get("llm_provider"), "openai")
        config.clear_user_config_override()
        self.assertEqual(config.app.get("llm_provider"), global_provider)
        self.assertIsNone(config.get_user_config_override())

    def test_override_is_thread_local(self):
        """不同线程的 override 互不干扰。"""
        import threading

        results = {}

        def worker(name, value):
            config.set_user_config_override({"app": {"llm_provider": value}})
            try:
                results[name] = config.app.get("llm_provider")
            finally:
                config.clear_user_config_override()

        threads = [
            threading.Thread(target=worker, args=("a", "openai")),
            threading.Thread(target=worker, args=("b", "deepseek")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(results["a"], "openai")
        self.assertEqual(results["b"], "deepseek")
        # 主线程不受影响
        self.assertIsNone(config.get_user_config_override())


if __name__ == "__main__":
    unittest.main()
