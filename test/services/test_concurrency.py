"""
并发与配置隔离（L4）：多线程并发操作时，用户配置覆盖层互不污染。

验证 thread-local override 在并发读写场景下的隔离性：
- 线程 A 与线程 B 同时读写各自覆盖层，值不串线
- 并发任务提交时配置快照互不影响
"""
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.config import config


class ConcurrencyIsolationTest(unittest.TestCase):
    """线程级配置覆盖层并发隔离。"""

    def _thread_worker(self, user_id, section_key, value, results, barrier):
        """每个线程设置自己的覆盖层并反复读写，检查值始终是自己的。"""
        override = {section_key: {"thread_value": value}}
        config.set_user_config_override(override, user_id=user_id)
        barrier.wait()
        try:
            for _ in range(200):
                got = config.app.get("thread_value")
                if got != value:
                    results.append(
                        f"thread {user_id}: expected {value}, got {got}"
                    )
                    return
        finally:
            config.clear_user_config_override()

    def test_concurrent_overrides_do_not_cross(self):
        """多线程并发读写覆盖层互不污染。"""
        results = []
        barrier = threading.Barrier(3)
        threads = [
            threading.Thread(
                target=self._thread_worker,
                args=(1, "app", "user-A-value", results, barrier),
            ),
            threading.Thread(
                target=self._thread_worker,
                args=(2, "app", "user-B-value", results, barrier),
            ),
        ]
        for t in threads:
            t.start()
        barrier.wait()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(results, [])

    def test_override_reads_section_level(self):
        """覆盖层按 section 生效：app 段读覆盖层，其他段回退全局。"""
        override = {"app": {"thread_value": "x"}}
        config.set_user_config_override(override, user_id=1)
        try:
            self.assertEqual(config.app.get("thread_value"), "x")
            # ui 段不在覆盖层中，回退全局配置
            self.assertIsInstance(config.ui.get("language", "zh-CN"), str)
        finally:
            config.clear_user_config_override()

    def test_override_write_then_clear_restores_global(self):
        """覆盖层写入后清理，全局值恢复。"""
        previous = config.app.get("thread_value")
        config.set_user_config_override({"app": {"thread_value": "tmp"}}, user_id=1)
        try:
            config.app["thread_value"] = "tmp"
        finally:
            config.clear_user_config_override()
        self.assertEqual(config.app.get("thread_value"), previous)

    def test_runtime_lock_serializes_writes(self):
        """runtime_config_lock 提供互斥写入（临界区不重叠）。"""
        import time

        critical = []  # (start, end) 区间
        results = []

        def worker():
            try:
                with config.runtime_config_lock():
                    start = time.monotonic()
                    time.sleep(0.05)
                    critical.append((start, time.monotonic()))
            except Exception as exc:  # noqa: BLE001
                results.append(str(exc))

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        self.assertEqual(results, [])
        self.assertEqual(len(critical), 2)
        # 互斥：两个临界区不重叠
        (a0, a1), (b0, b1) = critical[0], critical[1]
        self.assertTrue(a1 <= b0 or b1 <= a0, "临界区重叠，锁未生效")


if __name__ == "__main__":
    unittest.main()
