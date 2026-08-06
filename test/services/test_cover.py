"""AI 封面生成：API 解析/适配/越权、任务管理（隔离/并发/上限清理）、controller 端点。

引擎 API 调用全部 mock；SQLite 隔离到临时文件。
"""

import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from PIL import Image

from app.asgi import app
from app.services import cover, cover_tasks, database
from app.services.cover_tasks import cover_task_manager


def _login(client: TestClient, username: str) -> tuple[str, int]:
    database.set_setting(database.OPEN_REGISTRATION_KEY, "1")
    r = client.post("/api/v1/auth/register", json={"username": username, "password": "pass1234"})
    if r.status_code != 200:
        r = client.post("/api/v1/auth/login", json={"username": username, "password": "pass1234"})
    data = r.json()["data"]
    return data["token"], data["id"]


class CoverBaseTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="zeus_cover_test_")
        self._db_path = os.path.join(self._tmp, "test.db")
        patcher = patch.object(database, "_DB_PATH", self._db_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        database.init_db()
        # 隔离封面存储目录
        self._covers_tmp = Path(self._tmp) / "covers"
        self._refs_tmp = Path(self._tmp) / "reference"
        patcher2 = patch.object(cover, "covers_root", return_value=self._covers_tmp)
        patcher2.start()
        self.addCleanup(patcher2.stop)
        patcher3 = patch.object(cover, "reference_root", return_value=self._refs_tmp)
        patcher3.start()
        self.addCleanup(patcher3.stop)
        # 测试环境不读真实 config：mock APIKey
        patcher4 = patch.object(cover_task_manager, "_api_key", return_value="test-key")
        patcher4.start()
        self.addCleanup(patcher4.stop)
        self.client = TestClient(app, raise_server_exceptions=False)
        _login(self.client, "admin_user")
        self.token, self.user_id = _login(self.client, "pub_user")
        self.other_token, self.other_id = _login(self.client, "other_user")
        self.headers = {"Authorization": f"Bearer {self.token}"}
        self.other_headers = {"Authorization": f"Bearer {self.other_token}"}

    def tearDown(self):
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _make_image(self, path: Path, size=(900, 1600)) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", size, (120, 140, 160)).save(path)
        return path


# ---------------------------------------------------------------------------
# 客户端解析 / 适配 / 越权
# ---------------------------------------------------------------------------


class TestCoverClient(unittest.TestCase):
    def test_parse_output_result_formats(self):
        # 纯字符串 URL
        self.assertEqual(cover.parse_output_result("https://a.com/x.png"), ["https://a.com/x.png"])
        # JSON 字符串（冒烟验证的形态）
        self.assertEqual(
            cover.parse_output_result('["https://a.com/1.png","https://a.com/2.png"]'),
            ["https://a.com/1.png", "https://a.com/2.png"],
        )
        self.assertEqual(
            cover.parse_output_result('"https://a.com/x.png"'), ["https://a.com/x.png"])
        # 数组
        self.assertEqual(cover.parse_output_result(["https://a.com/1.png"]), ["https://a.com/1.png"])
        # 无效
        self.assertEqual(cover.parse_output_result(None), [])
        self.assertEqual(cover.parse_output_result("not a url"), [])

    def test_ref_images_to_data_uris(self):
        with tempfile.TemporaryDirectory() as tmp:
            png = Path(tmp) / "a.png"
            png.write_bytes(b"\x89PNG fake")
            uris = cover.ref_images_to_data_uris([str(png), str(Path(tmp) / "missing.jpg")])
            self.assertEqual(len(uris), 1)
            self.assertTrue(uris[0].startswith("data:image/png;base64,"))


class TestCoverAdapt(CoverBaseTest):
    def test_adapt_specs(self):
        src = self._make_image(self._covers_tmp / "2" / "src.png", (900, 1600))
        p34 = cover.adapt_cover(src, "3:4", self.user_id, "src")
        with Image.open(p34) as im:
            self.assertEqual(im.size, (1080, 1440))
        p169 = cover.adapt_cover(src, "16:9", self.user_id, "src")
        with Image.open(p169) as im:
            self.assertEqual(im.size, (1280, 720))
        p43 = cover.adapt_cover(src, "4:3", self.user_id, "src")
        with Image.open(p43) as im:
            self.assertEqual(im.size, (1080, 810))
        # 缓存：第二次调用返回同一文件
        p34b = cover.adapt_cover(src, "3:4", self.user_id, "src")
        self.assertEqual(p34, p34b)

    def test_make_thumb(self):
        src = self._make_image(self._covers_tmp / "2" / "src.png", (1080, 1440))
        thumb = cover.make_thumb(src, self.user_id)
        with Image.open(thumb) as im:
            self.assertEqual(im.size[0], 320)

    def test_resolve_cover_path_traversal_blocked(self):
        with self.assertRaises(ValueError):
            cover.resolve_cover_path(self.user_id, "../../etc/passwd")
        with self.assertRaises(ValueError):
            cover.resolve_cover_path(self.user_id, f"../{self.other_id}/evil.png")


# ---------------------------------------------------------------------------
# 任务管理器（mock API）
# ---------------------------------------------------------------------------


class TestCoverTaskManager(CoverBaseTest):
    def test_run_flow_done(self):
        # 默认 2+1+1：4 个槽位全部成功，方向 = 3:4, 3:4, 16:9, 4:3
        with patch("app.services.cover_tasks.cover.create_cover_task", return_value="remote-1"), \
             patch("app.services.cover_tasks.cover.poll_cover_task", return_value=["https://a.com/1.png"]), \
             patch("app.services.cover_tasks.cover.download_images") as mock_dl:
            mock_dl.return_value = [
                self._make_image(self._covers_tmp / str(self.user_id) / "t1" / "cover_1.png")]
            task_id = cover_task_manager.start(
                user_id=self.user_id, gen_task_id="g1", mode="t2i",
                prompt="测试提示词", ref_paths=[], source_title="测试视频")
            task = cover_task_manager.get(task_id)
            for _ in range(50):
                if task.status != "running":
                    break
                time.sleep(0.1)
            self.assertEqual(task.status, "done")
            self.assertEqual(len(task.slots), 4)
            self.assertEqual([s["aspect"] for s in task.slots], ["3:4", "3:4", "16:9", "4:3"])
            self.assertTrue(all(s["status"] == "done" for s in task.slots))
            self.assertEqual(len(task.candidates), 4)
            self.assertEqual(task.candidates[2]["aspect"], "16:9")
            self.assertEqual(task.candidates[3]["aspect"], "4:3")
            # 素材已入库（4 张，各带方向）
            with database.db_session() as conn:
                rows = conn.execute(
                    "SELECT aspect FROM cover_assets WHERE user_id=?", (self.user_id,)).fetchall()
            self.assertEqual(len(rows), 4)
            self.assertEqual({r["aspect"] for r in rows}, {"3:4", "16:9", "4:3"})

    def test_run_slots_partial_failure(self):
        # 指定方向失败 → 该槽位 failed，其余正常完成，任务仍 done
        def fake_poll(api_key, tid, timeout_seconds=360):
            if tid == "r-16-9":
                return []
            return [f"https://a.com/{tid}.png"]
        with patch("app.services.cover_tasks.cover.create_cover_task",
                   side_effect=lambda api_key, mode, prompt, aspect, batch_count=1, ref_images=None: f"r-{aspect.replace(':', '-')}"), \
             patch("app.services.cover_tasks.cover.poll_cover_task", side_effect=fake_poll), \
             patch("app.services.cover_tasks.cover.download_images") as mock_dl:
            mock_dl.return_value = [
                self._make_image(self._covers_tmp / str(self.user_id) / "t2" / "c.png")]
            task_id = cover_task_manager.start(
                user_id=self.user_id, gen_task_id="g1", mode="t2i",
                prompt="p", ref_paths=[])
            task = cover_task_manager.get(task_id)
            for _ in range(50):
                if task.status != "running":
                    break
                time.sleep(0.1)
            self.assertEqual(task.status, "done")  # 部分成功仍完成
            by_aspect = {s["aspect"]: s for s in task.slots}
            self.assertEqual(by_aspect["16:9"]["status"], "failed")
            self.assertEqual(by_aspect["3:4"]["status"], "done")
            self.assertEqual(len(task.candidates), 3)
            self.assertEqual(task.message, "生成完成（成功 3/4）")

    def test_run_all_failed(self):
        # 全部失败 → 任务 error，明确提示
        with patch("app.services.cover_tasks.cover.create_cover_task", return_value="r1"), \
             patch("app.services.cover_tasks.cover.poll_cover_task", return_value=[]), \
             patch("app.services.cover_tasks.cover.download_images", return_value=[]):
            task_id = cover_task_manager.start(
                user_id=self.user_id, gen_task_id="g1", mode="t2i",
                prompt="p", ref_paths=[])
            task = cover_task_manager.get(task_id)
            for _ in range(50):
                if task.status != "running":
                    break
                time.sleep(0.1)
            self.assertEqual(task.status, "error")
            self.assertIn("全部失败", task.error)
            self.assertTrue(all(s["status"] == "failed" for s in task.slots))

    def test_run_specific_aspects(self):
        # 补生成/换一张：只生成指定方向（aspects 参数）
        with patch("app.services.cover_tasks.cover.create_cover_task", return_value="r1"), \
             patch("app.services.cover_tasks.cover.poll_cover_task", return_value=["https://a.com/1.png"]), \
             patch("app.services.cover_tasks.cover.download_images") as mock_dl:
            mock_dl.return_value = [
                self._make_image(self._covers_tmp / str(self.user_id) / "t3" / "c.png")]
            task_id = cover_task_manager.start(
                user_id=self.user_id, gen_task_id="g1", mode="t2i",
                prompt="p", ref_paths=[], aspects=["16:9", "4:3"])
            task = cover_task_manager.get(task_id)
            for _ in range(50):
                if task.status != "running":
                    break
                time.sleep(0.1)
            self.assertEqual(task.status, "done")
            self.assertEqual([s["aspect"] for s in task.slots], ["16:9", "4:3"])
            self.assertEqual(len(task.candidates), 2)

    def test_download_images_filename_isolation(self):
        # 槽位逐张下载必须用独立文件名，否则互相覆盖（曾出现 4 张候选全是 cover_1）
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "task"
            urls = ["https://a.com/1.png", "https://a.com/2.png"]
            with patch("app.services.cover.requests.get") as mock_get:
                mock_get.return_value.ok = True
                mock_get.return_value.headers = {"Content-Type": "image/png"}
                mock_get.return_value.content = b"png-data"
                # filename 模式（单张）
                saved1 = cover.download_images([urls[0]], dest, filename="cover_1.png")
                saved2 = cover.download_images([urls[1]], dest, filename="cover_2.png")
            self.assertEqual(saved1[0].name, "cover_1.png")
            self.assertEqual(saved2[0].name, "cover_2.png")
            # 多张模式忽略 filename 用序号
            with patch("app.services.cover.requests.get") as mock_get:
                mock_get.return_value.ok = True
                mock_get.return_value.headers = {"Content-Type": "image/png"}
                mock_get.return_value.content = b"x"
                saved3 = cover.download_images(urls, dest, filename="ignored.png")
            self.assertEqual([p.name for p in saved3], ["cover_1.png", "cover_2.png"])

    def test_run_applies_user_config_snapshot(self):
        # 后台线程必须应用提交时的用户配置快照（apikey 等读用户自己的配置）
        snapshot = {"douyin": {"apikey": "user-key-1"}}
        with patch("app.services.cover_tasks.cover.create_cover_task", return_value="r1"), \
             patch("app.services.cover_tasks.cover.poll_cover_task", return_value=[]), \
             patch("app.services.cover_tasks.cover.download_images", return_value=[]), \
             patch("app.config.config.set_user_config_override") as mock_set, \
             patch("app.config.config.clear_user_config_override") as mock_clear:
            task_id = cover_task_manager.start(
                user_id=self.user_id, gen_task_id="g1", mode="t2i",
                prompt="p", ref_paths=[], config_snapshot=snapshot)
            task = cover_task_manager.get(task_id)
            for _ in range(50):
                if task.status != "running":
                    break
                time.sleep(0.1)
            self.assertIn(task.status, ("done", "error"))  # 线程已退出
        self.assertEqual(mock_set.call_count, 1)
        self.assertEqual(mock_set.call_args.args[0], snapshot)
        self.assertEqual(mock_set.call_args.kwargs.get("user_id"), self.user_id)
        mock_clear.assert_called_once()

    def test_concurrency_limit(self):
        # 直接验证锁：已有 2 个进行中任务时第 3 个被拒
        with cover_task_manager._lock:
            cover_task_manager._user_active[self.user_id] = 2
        with self.assertRaises(RuntimeError):
            cover_task_manager.start(self.user_id, "", "t2i", "p", "3:4", [])
        with cover_task_manager._lock:
            cover_task_manager._user_active[self.user_id] = 0

    def test_archive_limit_cleanup(self):
        # 直接入库 22 张，触发清理到 20
        with database.db_session() as conn:
            for i in range(22):
                conn.execute(
                    "INSERT INTO cover_assets (user_id, task_id, kind, path, prompt, mode, aspect, created_at) VALUES (?,?,?,?,?,?,?,?)",
                    (self.user_id, "t", "cover", f"t/cover_{i}.png", "", "t2i", "3:4", time.time()),
                )
                self._make_image(self._covers_tmp / "2" / "t" / f"cover_{i}.png")
        cover_task_manager._enforce_limit(self.user_id)
        with database.db_session() as conn:
            total = conn.execute(
                "SELECT COUNT(*) FROM cover_assets WHERE user_id=?", (self.user_id,)).fetchone()[0]
        self.assertEqual(total, 20)
        # 最早的 2 张被删（cover_0/cover_1），且文件同步删除
        self.assertFalse((self._covers_tmp / "2" / "t" / "cover_0.png").exists())
        self.assertFalse((self._covers_tmp / "2" / "t" / "cover_1.png").exists())
        # 保留的素材文件必须完好（旧 bug：文件删除循环遍历全部素材，一次超限删光所有原图）
        for i in (2, 10, 21):
            self.assertTrue(
                (self._covers_tmp / "2" / "t" / f"cover_{i}.png").exists(),
                f"保留素材 cover_{i}.png 的文件被误删")

    def test_archive_limit_protects_in_use(self):
        # 22 张 + 其中 cover_0 被发布中引用 → cover_0 保留
        with database.db_session() as conn:
            for i in range(22):
                conn.execute(
                    "INSERT INTO cover_assets (user_id, task_id, kind, path, prompt, mode, aspect, created_at) VALUES (?,?,?,?,?,?,?,?)",
                    (self.user_id, "t", "cover", f"t/cover_{i}.png", "", "t2i", "3:4", time.time()),
                )
            conn.execute(
                "INSERT INTO publish_records (user_id, task_id, platform, account, material_path, status, created_at, cover_path) VALUES (?,?,?,?,?, 'running', ?, 't/cover_0.png')",
                (self.user_id, "gt", "douyin", "1__a", "m", time.time()),
            )
        for i in range(22):
            self._make_image(self._covers_tmp / "2" / "t" / f"cover_{i}.png")
        cover_task_manager._enforce_limit(self.user_id)
        with database.db_session() as conn:
            rows = conn.execute(
                "SELECT path FROM cover_assets WHERE user_id=?", (self.user_id,)).fetchall()
        paths = {r["path"] for r in rows}
        self.assertIn("t/cover_0.png", paths)  # 使用中保护
        self.assertEqual(len(paths), 20)


# ---------------------------------------------------------------------------
# controller 端点
# ---------------------------------------------------------------------------


class TestCoverApi(CoverBaseTest):
    def test_anonymous_401(self):
        self.assertEqual(self.client.get("/api/v1/cover/assets").status_code, 401)
        self.assertEqual(self.client.post("/api/v1/cover/generate", json={}).status_code, 401)

    def test_reference_upload_and_validation(self):
        img = self._make_image(Path(self._tmp) / "up.png")
        with open(img, "rb") as f:
            r = self.client.post(
                "/api/v1/cover/reference", headers=self.headers,
                files={"file": ("up.png", f, "image/png")})
        self.assertEqual(r.status_code, 200)
        path = r.json()["data"]["path"]
        self.assertTrue((self._refs_tmp / str(self.user_id) / path).exists())
        # 非图片拒绝
        r = self.client.post(
            "/api/v1/cover/reference", headers=self.headers,
            files={"file": ("x.txt", b"hello", "text/plain")})
        self.assertEqual(r.status_code, 400)

    def test_generate_validation(self):
        # i2i 无参考图
        r = self.client.post(
            "/api/v1/cover/generate", headers=self.headers,
            json={"mode": "i2i", "prompt": "x", "aspect": "3:4"})
        self.assertEqual(r.status_code, 400)
        # 他人参考图路径
        r = self.client.post(
            "/api/v1/cover/generate", headers=self.headers,
            json={"mode": "i2i", "prompt": "x", "aspect": "3:4",
                  "ref_images": [f"../{self.other_id}/evil.png"]})
        self.assertEqual(r.status_code, 400)
        # 素材库封面（covers 目录内）可作为图生图参考
        lib_img = self._make_image(self._covers_tmp / str(self.user_id) / "t9" / "lib.png")
        lib_rel = cover.relative_cover_path(self.user_id, lib_img)
        with patch("app.services.cover_tasks.cover.create_cover_task", return_value="r-lib"), \
             patch("app.services.cover_tasks.cover.poll_cover_task", return_value=[]), \
             patch("app.services.cover_tasks.cover.download_images", return_value=[]):
            r = self.client.post(
                "/api/v1/cover/generate", headers=self.headers,
                json={"mode": "i2i", "prompt": "x", "aspect": "3:4",
                      "ref_images": [lib_rel]})
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json()["data"]["task_id"])
        # 他人的素材库封面不可用（目录穿越被归属校验拦截）
        other_img = self._make_image(self._covers_tmp / str(self.other_id) / "t9" / "lib.png")
        r = self.client.post(
            "/api/v1/cover/generate", headers=self.headers,
            json={"mode": "i2i", "prompt": "x", "aspect": "3:4",
                  "ref_images": [f"../{self.other_id}/t9/lib.png"]})
        self.assertEqual(r.status_code, 400)
        # 超并发：直接占满用户任务槽，第 3 个请求被拒
        with cover_task_manager._lock:
            cover_task_manager._user_active[self.user_id] = 2
        r = self.client.post(
            "/api/v1/cover/generate", headers=self.headers,
            json={"mode": "t2i", "prompt": "p", "aspect": "3:4"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("进行中", r.json()["message"])
        with cover_task_manager._lock:
            cover_task_manager._user_active[self.user_id] = 0

    def test_task_ownership(self):
        with patch("app.services.cover_tasks.cover.create_cover_task", return_value="r1"), \
             patch("app.services.cover_tasks.cover.poll_cover_task", return_value=[]), \
             patch("app.services.cover_tasks.cover.download_images", return_value=[]):
            r = self.client.post(
                "/api/v1/cover/generate", headers=self.headers,
                json={"mode": "t2i", "prompt": "p", "aspect": "3:4", "source_title": "我的视频"})
            task_id = r.json()["data"]["task_id"]
        # 本人可见
        r = self.client.get(f"/api/v1/cover/tasks/{task_id}", headers=self.headers)
        self.assertEqual(r.status_code, 200)
        # 他人 404
        r = self.client.get(f"/api/v1/cover/tasks/{task_id}", headers=self.other_headers)
        self.assertEqual(r.status_code, 404)

    def test_assets_list_and_delete(self):
        # 造一条素材（含缩略图）
        img = self._make_image(self._covers_tmp / str(self.user_id) / "t1" / "cover_1.png")
        thumb = cover.make_thumb(img, self.user_id)
        thumb_rel = cover.relative_cover_path(self.user_id, thumb)
        with database.db_session() as conn:
            conn.execute(
                "INSERT INTO cover_assets (user_id, task_id, kind, path, thumb_path, prompt, mode, aspect, source_title, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (self.user_id, "t1", "cover", "t1/cover_1.png", thumb_rel, "提示词", "t2i", "3:4", "来源视频", time.time()),
            )
        r = self.client.get("/api/v1/cover/assets", headers=self.headers)
        self.assertEqual(r.status_code, 200)
        data = r.json()["data"]
        self.assertEqual(data["total"], 1)
        asset = data["assets"][0]
        self.assertEqual(asset["source_title"], "来源视频")
        self.assertTrue(asset["thumb_url"].startswith("/cover_covers/"))
        # 删除
        r = self.client.delete(f"/api/v1/cover/assets/{asset['id']}", headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(img.exists())
        # 他人删除 404
        img2 = self._make_image(self._covers_tmp / str(self.user_id) / "t2" / "c.png")
        with database.db_session() as conn:
            conn.execute(
                "INSERT INTO cover_assets (user_id, task_id, kind, path, prompt, mode, aspect, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (self.user_id, "t2", "cover", "t2/c.png", "", "t2i", "3:4", time.time()),
            )
            aid = conn.execute("SELECT id FROM cover_assets WHERE path='t2/c.png'").fetchone()[0]
        r = self.client.delete(f"/api/v1/cover/assets/{aid}", headers=self.other_headers)
        self.assertEqual(r.status_code, 404)


class TestPublishWithCover(CoverBaseTest):
    def test_publish_uses_three_covers_and_records_paths(self):
        from app.services import task as task_service
        from app.services.publish.task_manager import task_manager

        # 造任务 + 竖/横三张封面素材
        task_id = f"task-{time.time_ns()}"
        task_service.sm.state.update_task(
            task_id, state=1, progress=100, user_id=self.user_id,
            videos=[f"{self._tmp}/v.mp4"], aspect="9:16", created_at=time.time(),
        )
        Path(self._tmp, "v.mp4").touch()
        src = self._make_image(self._covers_tmp / str(self.user_id) / "t1" / "cover_1.png")
        rel = cover.relative_cover_path(self.user_id, src)
        src169 = self._make_image(self._covers_tmp / str(self.user_id) / "t1" / "cover_169.png", (1600, 900))
        rel169 = cover.relative_cover_path(self.user_id, src169)
        src43 = self._make_image(self._covers_tmp / str(self.user_id) / "t1" / "cover_43.png", (1200, 900))
        rel43 = cover.relative_cover_path(self.user_id, src43)
        with database.db_session() as conn:
            for i, (r, asp) in enumerate([(rel, "3:4"), (rel169, "16:9"), (rel43, "4:3")]):
                conn.execute(
                    "INSERT INTO cover_assets (user_id, task_id, kind, path, prompt, mode, aspect, created_at) VALUES (?,?,?,?,?,?,?,?)",
                    (self.user_id, "t1", "cover", r, "", "t2i", asp, time.time()),
                )
        # mock 发布提交，捕获 PublishRequest
        captured = {}
        async def fake_submit(req, **kwargs):
            captured["req"] = req
            return 99
        with patch.object(task_manager, "submit", new=fake_submit):
            r = self.client.post(
                "/api/v1/publish/records", headers=self.headers,
                json={"task_id": task_id, "platforms": [{"platform": "douyin", "account": "老王"}],
                      "title": "t", "cover": rel,
                      "cover_landscape": rel169, "cover_landscape_43": rel43})
            self.assertEqual(r.status_code, 200)
        req = captured["req"]
        # 三封面适配：竖 3:4 / 横 16:9 / 横 4:3 + 主规格（9:16 视频 → 3:4）
        self.assertIsNotNone(req.thumbnail_portrait)
        self.assertIsNotNone(req.thumbnail_landscape)
        self.assertIsNotNone(req.thumbnail_43)
        self.assertEqual(req.thumbnail, req.thumbnail_portrait)
        self.assertEqual(req.cover_rel, rel)
        self.assertEqual(req.cover_landscape_rel, rel169)
        self.assertEqual(req.cover_43_rel, rel43)
        # 适配产物尺寸正确
        with Image.open(req.thumbnail_portrait) as im:
            self.assertEqual(im.size, (1080, 1440))
        with Image.open(req.thumbnail_landscape) as im:
            self.assertEqual(im.size, (1280, 720))
        with Image.open(req.thumbnail_43) as im:
            self.assertEqual(im.size, (1080, 810))
        # 落库三路径 + used_at 更新（submit 内的逻辑，单元级验证）
        from app.services.publish import store as publish_store
        rid = publish_store.create_record(
            user_id=self.user_id, task_id=task_id, platform="douyin",
            account=f"{self.user_id}__x", material_path="m",
            cover_path=rel, cover_landscape_path=rel169, cover_43_path=rel43)
        with database.db_session() as conn:
            rec = conn.execute(
                "SELECT cover_path, cover_landscape_path, cover_43_path FROM publish_records WHERE id=?",
                (rid,)).fetchone()
        self.assertEqual(rec["cover_path"], rel)
        self.assertEqual(rec["cover_landscape_path"], rel169)
        self.assertEqual(rec["cover_43_path"], rel43)
        for rel_ in (rel, rel169, rel43):
            publish_store.touch_cover_asset(self.user_id, rel_)
        with database.db_session() as conn:
            used = conn.execute("SELECT used_at FROM cover_assets WHERE path=?", (rel,)).fetchone()
        self.assertIsNotNone(used["used_at"])
        # 越权封面路径
        r = self.client.post(
            "/api/v1/publish/records", headers=self.headers,
            json={"task_id": task_id, "platforms": [{"platform": "douyin", "account": "老王"}],
                  "cover": f"../{self.other_id}/evil.png"})
        self.assertEqual(r.status_code, 404)

    def test_publish_cover_fallback_chain(self):
        # 只传竖版：16:9 / 4:3 从竖版兜底适配
        from app.services import task as task_service
        from app.services.publish.task_manager import task_manager

        task_id = f"task-fb-{time.time_ns()}"
        task_service.sm.state.update_task(
            task_id, state=1, progress=100, user_id=self.user_id,
            videos=[f"{self._tmp}/v.mp4"], aspect="9:16", created_at=time.time(),
        )
        Path(self._tmp, "v.mp4").touch()
        src = self._make_image(self._covers_tmp / str(self.user_id) / "t9" / "cover_1.png")
        rel = cover.relative_cover_path(self.user_id, src)
        captured = {}
        async def fake_submit(req, **kwargs):
            captured["req"] = req
            return 99
        with patch.object(task_manager, "submit", new=fake_submit):
            r = self.client.post(
                "/api/v1/publish/records", headers=self.headers,
                json={"task_id": task_id, "platforms": [{"platform": "tencent", "account": "老王"}],
                      "title": "t", "cover": rel})
            self.assertEqual(r.status_code, 200)
        req = captured["req"]
        self.assertIsNotNone(req.thumbnail_portrait)
        self.assertIsNotNone(req.thumbnail_landscape)  # 16:9 从竖版裁
        self.assertIsNotNone(req.thumbnail_43)          # 4:3 从竖版裁
        self.assertEqual(req.cover_landscape_rel, "")
        self.assertEqual(req.cover_43_rel, "")


if __name__ == "__main__":
    unittest.main()
