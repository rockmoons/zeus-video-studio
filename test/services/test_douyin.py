"""抖音链接提取 + 文案改写（rockmoons API + 异步任务）的单元测试。"""
import os
import tempfile
import time
import unittest
from unittest.mock import MagicMock, Mock, patch

from app.controllers.v1 import douyin as douyin_controller
from app.models.schema import DouyinExtractRequest, DouyinRewriteRequest
from app.services import douyin, llm
from app.services.douyin import (
    STAGE_DONE,
    STAGE_DOWNLOAD,
    STAGE_FETCH,
    STAGE_RESOLVE,
    STAGE_TRANSCRIBE,
    DouyinError,
    DouyinTaskManager,
)

VALID_ID = "7661571300523085094"
FIELDS_JSON = (
    '{"作者昵称": "测试作者", "作品标题": "测试视频", "视频时长": 731267, '
    '"视频音频": "https://example.com/audio.mp3", "作品封面": "https://example.com/cover.jpg"}'
)


def _payload(fields=FIELDS_JSON, code=200, msg="操作成功"):
    return {
        "code": code,
        "success": code == 200,
        "msg": msg,
        "data": {
            "metadata": {"fields": fields},
            "video_urls": ["https://example.com/v.mp4"],
        },
    }


class TestParseVideoId(unittest.TestCase):
    def test_pure_numeric_id(self):
        self.assertEqual(douyin.parse_video_id(VALID_ID), ("aweme_id", VALID_ID))

    def test_share_short_link(self):
        url = "https://v.douyin.com/abc123/"
        self.assertEqual(douyin.parse_video_id(url), ("share_url", url))

    def test_modal_id_link(self):
        url = f"https://www.douyin.com/jingxuan?modal_id={VALID_ID}"
        self.assertEqual(douyin.parse_video_id(url), ("aweme_id", VALID_ID))

    def test_video_path_link(self):
        url = f"https://www.douyin.com/video/{VALID_ID}"
        self.assertEqual(douyin.parse_video_id(url), ("aweme_id", VALID_ID))

    def test_iesdouyin_share_link(self):
        url = f"https://www.iesdouyin.com/share/video/{VALID_ID}/"
        self.assertEqual(douyin.parse_video_id(url), ("aweme_id", VALID_ID))

    def test_invalid_input(self):
        self.assertIsNone(douyin.parse_video_id(""))
        self.assertIsNone(douyin.parse_video_id("hello world"))
        self.assertIsNone(douyin.parse_video_id("123"))
        self.assertIsNone(douyin.parse_video_id(None))


class TestFetchVideoData(unittest.TestCase):
    def test_missing_api_key(self):
        with patch.object(douyin.config.douyin, "get", return_value=""):
            with self.assertRaises(DouyinError) as ctx:
                douyin.fetch_video_data(VALID_ID)
        self.assertIn("APIKey", str(ctx.exception))

    def test_unrecognized_input(self):
        with patch.object(douyin.config.douyin, "get", return_value="key"):
            with self.assertRaises(DouyinError) as ctx:
                douyin.fetch_video_data("not a douyin link")
        self.assertIn("无法识别", str(ctx.exception))

    def test_network_failure(self):
        with patch.object(douyin.config.douyin, "get", return_value="key"):
            with patch.object(
                douyin.requests, "get", side_effect=douyin.requests.Timeout("timeout")
            ):
                with self.assertRaises(DouyinError) as ctx:
                    douyin.fetch_video_data(VALID_ID)
        self.assertIn("网络请求失败", str(ctx.exception))

    def test_non_json_response(self):
        mock_resp = Mock()
        mock_resp.text = "not json"
        mock_resp.json.side_effect = ValueError("not json")
        with patch.object(douyin.config.douyin, "get", return_value="key"):
            with patch.object(douyin.requests, "get", return_value=mock_resp):
                with self.assertRaises(DouyinError) as ctx:
                    douyin.fetch_video_data(VALID_ID)
        self.assertIn("接口返回异常", str(ctx.exception))

    def test_error_code_mapping(self):
        cases = [
            (501, "插件不存在或已禁用", "该接口暂未上线"),
            (502, "上游调用失败", "抖音接口返回错误"),
            (403, "积分不足", "积分不足"),
        ]
        for code, msg, expected in cases:
            mock_resp = Mock()
            mock_resp.json.return_value = _payload(code=code, msg=msg)
            with patch.object(douyin.config.douyin, "get", return_value="key"):
                with patch.object(douyin.requests, "get", return_value=mock_resp):
                    with self.assertRaises(DouyinError) as ctx:
                        douyin.fetch_video_data(VALID_ID)
            self.assertIn(expected, str(ctx.exception))

    def test_empty_fields(self):
        mock_resp = Mock()
        mock_resp.json.return_value = _payload(fields="")
        with patch.object(douyin.config.douyin, "get", return_value="key"):
            with patch.object(douyin.requests, "get", return_value=mock_resp):
                with self.assertRaises(DouyinError) as ctx:
                    douyin.fetch_video_data(VALID_ID)
        self.assertIn("视频数据为空", str(ctx.exception))

    def test_success_by_aweme_id(self):
        mock_resp = Mock()
        mock_resp.json.return_value = _payload()
        with patch.object(douyin.config.douyin, "get", return_value="key"):
            with patch.object(douyin.requests, "get", return_value=mock_resp) as get:
                fields = douyin.fetch_video_data(VALID_ID)
        get.assert_called_once()
        args, kwargs = get.call_args
        self.assertIn("dy_fetch_one_video_v3", args[0])
        self.assertEqual(kwargs["params"]["aweme_id"], VALID_ID)
        self.assertEqual(fields["作者昵称"], "测试作者")

    def test_success_by_share_url(self):
        url = "https://v.douyin.com/abc123/"
        mock_resp = Mock()
        mock_resp.json.return_value = _payload()
        with patch.object(douyin.config.douyin, "get", return_value="key"):
            with patch.object(douyin.requests, "get", return_value=mock_resp) as get:
                douyin.fetch_video_data(url)
        args, kwargs = get.call_args
        self.assertIn("dy_fetch_video_by_share_url", args[0])
        self.assertEqual(kwargs["params"]["share_url"], url)


class TestDownloadAudio(unittest.TestCase):
    def test_http_error(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 403
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.iter_content.return_value = []
        with patch.object(douyin.requests, "get", return_value=mock_resp):
            with self.assertRaises(DouyinError) as ctx:
                douyin.download_audio("https://example.com/a.mp3", "tmp.mp3")
        self.assertIn("下载失败", str(ctx.exception))

    def test_success_download(self):
        chunks = [b"data1", b"data2"]
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.iter_content.return_value = chunks
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "audio.mp3")
            with patch.object(douyin.requests, "get", return_value=mock_resp):
                douyin.download_audio("https://example.com/a.mp3", dest)
            self.assertEqual(os.path.getsize(dest), 10)

    def test_empty_file_rejected(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.iter_content.return_value = []
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "audio.mp3")
            with patch.object(douyin.requests, "get", return_value=mock_resp):
                with self.assertRaises(DouyinError):
                    douyin.download_audio("https://example.com/a.mp3", dest)


class TestExtractText(unittest.TestCase):
    def test_success(self):
        fields = {
            "作者昵称": "测试作者",
            "作品标题": "测试视频",
            "视频时长": 731267,
            "视频音频": "https://example.com/audio.mp3",
        }
        with patch.object(douyin, "fetch_video_data", return_value=fields):
            with patch.object(douyin, "download_audio") as download:
                with patch.object(
                    douyin.subtitle, "transcribe_text", return_value="这是识别出的文案"
                ):
                    result = douyin.extract_text(VALID_ID)
        download.assert_called_once()
        self.assertEqual(result["title"], "测试视频")
        self.assertEqual(result["author"], "测试作者")
        self.assertEqual(result["duration_ms"], 731267)
        self.assertEqual(result["text"], "这是识别出的文案")

    def test_stage_callbacks_in_order(self):
        """阶段回调顺序：解析 → 查询（带视频信息）→ 下载 → 转写 → 完成。"""
        fields = {
            "作者昵称": "作者A",
            "作品标题": "标题A",
            "视频时长": 60000,
            "视频音频": "https://example.com/audio.mp3",
        }
        stages = []

        def on_stage(stage, progress, message, data=None):
            stages.append((stage, progress, message, data))

        with patch.object(douyin, "fetch_video_data", return_value=fields):
            with patch.object(douyin, "download_audio"):
                with patch.object(
                    douyin.subtitle, "transcribe_text", return_value="文案"
                ):
                    douyin.extract_text(VALID_ID, on_stage=on_stage)

        keys = [s[0] for s in stages]
        self.assertEqual(
            keys, [STAGE_RESOLVE, STAGE_FETCH, STAGE_DOWNLOAD, STAGE_TRANSCRIBE, STAGE_DONE]
        )
        # fetch 阶段回调带视频信息，供前端提前展示
        fetch_data = next(s[3] for s in stages if s[0] == STAGE_FETCH)
        self.assertEqual(fetch_data["title"], "标题A")
        self.assertEqual(fetch_data["author"], "作者A")
        # 进度单调递增
        progresses = [s[1] for s in stages]
        self.assertEqual(progresses, sorted(progresses))
        self.assertEqual(stages[-1][1], 100)

    def test_transcribe_progress_reported(self):
        """转写进度回调应推进 progress（45 + pct*0.5）。"""
        fields = {"视频时长": 60000, "视频音频": "https://example.com/a.mp3"}

        def fake_transcribe(audio, on_progress=None):
            if on_progress:
                on_progress(10)
                on_progress(80)
            return "文案"

        stage_progresses = []

        def on_stage(stage, progress, message, data=None):
            stage_progresses.append((stage, progress))

        with patch.object(douyin, "fetch_video_data", return_value=fields):
            with patch.object(douyin, "download_audio"):
                with patch.object(douyin.subtitle, "transcribe_text", fake_transcribe):
                    douyin.extract_text(VALID_ID, on_stage=on_stage)
        transcribe_progresses = [
            p for s, p in stage_progresses if s == STAGE_TRANSCRIBE and p > 45
        ]
        self.assertEqual(transcribe_progresses, [50, 85])

    def test_no_audio_url(self):
        with patch.object(douyin, "fetch_video_data", return_value={"作者昵称": "x"}):
            with self.assertRaises(DouyinError) as ctx:
                douyin.extract_text(VALID_ID)
        self.assertIn("没有可用的音频数据", str(ctx.exception))

    def test_empty_transcription(self):
        fields = {"视频音频": "https://example.com/audio.mp3"}
        with patch.object(douyin, "fetch_video_data", return_value=fields):
            with patch.object(douyin, "download_audio"):
                with patch.object(douyin.subtitle, "transcribe_text", return_value=""):
                    with self.assertRaises(DouyinError) as ctx:
                        douyin.extract_text(VALID_ID)
        self.assertIn("语音识别失败", str(ctx.exception))


class TestRewriteScript(unittest.TestCase):
    def test_empty_text_rejected(self):
        self.assertTrue(llm.rewrite_script("").startswith("Error:"))

    def test_unknown_mode_rejected(self):
        self.assertTrue(llm.rewrite_script("文案", mode="nope").startswith("Error:"))

    def test_success_dedup(self):
        with patch.object(llm, "_generate_response", return_value="改写后的文案"):
            result = llm.rewrite_script("原文文案", mode="dedup")
        self.assertEqual(result, "改写后的文案")

    def test_success_shorten_forwards_params(self):
        with patch.object(llm, "_generate_response", return_value="缩写版") as generate:
            result = llm.rewrite_script("原文", mode="shorten", target_duration=30)
        self.assertEqual(result, "缩写版")
        self.assertIn("30 秒", generate.call_args.kwargs["prompt"])

    def test_all_retries_fail(self):
        with patch.object(llm, "_generate_response", return_value=""):
            result = llm.rewrite_script("原文")
        self.assertTrue(result.startswith("Error:"))


class TestUserLevelApiKey(unittest.TestCase):
    """douyin.apikey 为纯用户级配置：平台 config.toml 的值不带给任何用户。"""

    def _merge(self, user_config):
        from app.controllers.base import _merge_with_platform

        return _merge_with_platform(user_config)

    def test_user_with_saved_key_keeps_it(self):
        merged = self._merge({"douyin": {"apikey": "user-own-key"}})
        self.assertEqual(merged["douyin"]["apikey"], "user-own-key")

    def test_new_user_without_key_gets_empty(self):
        # 平台 config.toml 即使配置了 apikey，也不应合并给用户
        with patch.object(
            douyin.config, "get_platform_config_copy",
            return_value={"douyin": {"apikey": "platform-key", "timeout": 30}},
        ):
            merged = self._merge({})
        self.assertEqual(merged["douyin"]["apikey"], "")
        # 非敏感平台参数（如 timeout）仍保留
        self.assertEqual(merged["douyin"]["timeout"], 30)

    def test_admin_from_platform_snapshot_gets_empty(self):
        """admin 走平台快照初始化，同样不能继承平台 apikey（真实调用链）。"""
        from app.config import config
        from app.controllers.base import user_config_scope

        request = Mock()
        user = Mock()
        user.id = 99999
        user.role = "admin"
        request.state.user = user
        platform_copy = {
            "douyin": {"apikey": "platform-key", "timeout": 30},
            "app": {},
        }
        with patch.object(
            douyin.config, "get_platform_config_copy", return_value=platform_copy
        ):
            with patch("app.services.database.load_user_config", return_value=None):
                ctx = user_config_scope(request)
                try:
                    ctx.send(None)  # 进入覆盖层
                    self.assertEqual(config.douyin.get("apikey"), "")
                    self.assertEqual(config.douyin.get("timeout"), 30)
                finally:
                    try:
                        ctx.send(None)
                    except StopIteration:
                        pass
        self.assertFalse(config.is_user_config_active())


class TestDouyinTaskManager(unittest.TestCase):
    def _wait_done(self, mgr, task_id, user_id, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            task = mgr.get(task_id, user_id)
            if task and task["status"] in ("done", "error"):
                return task
            time.sleep(0.02)
        return mgr.get(task_id, user_id)

    def test_extract_task_completes_with_result(self):
        mgr = DouyinTaskManager()
        fields = {
            "作者昵称": "作者A",
            "作品标题": "标题A",
            "视频时长": 60000,
            "视频音频": "https://example.com/a.mp3",
        }
        with patch.object(douyin, "fetch_video_data", return_value=fields):
            with patch.object(douyin, "download_audio"):
                with patch.object(douyin.subtitle, "transcribe_text", return_value="文案"):
                    task_id = mgr.create(user_id=1, kind="extract", payload={"url": VALID_ID})
                    task = self._wait_done(mgr, task_id, 1)
        self.assertEqual(task["status"], "done")
        self.assertEqual(task["progress"], 100)
        self.assertEqual(task["result"]["text"], "文案")
        self.assertEqual(task["stage"], STAGE_DONE)

    def test_rewrite_task_completes(self):
        mgr = DouyinTaskManager()
        with patch.object(llm, "rewrite_script", return_value="改写结果"):
            task_id = mgr.create(
                user_id=1,
                kind="rewrite",
                payload={"text": "原文", "mode": "dedup"},
            )
            task = self._wait_done(mgr, task_id, 1)
        self.assertEqual(task["status"], "done")
        self.assertEqual(task["result"]["rewritten"], "改写结果")

    def test_rewrite_llm_error_becomes_task_error(self):
        mgr = DouyinTaskManager()
        with patch.object(llm, "rewrite_script", return_value="Error: 改写失败"):
            task_id = mgr.create(
                user_id=1,
                kind="rewrite",
                payload={"text": "原文", "mode": "dedup"},
            )
            task = self._wait_done(mgr, task_id, 1)
        self.assertEqual(task["status"], "error")
        self.assertIn("改写失败", task["error"])

    def test_task_isolation_between_users(self):
        """任务按用户隔离：非本人查询返回 None（前端据此 404）。"""
        mgr = DouyinTaskManager()
        task_id = mgr.create(user_id=1, kind="extract", payload={"url": "x"})
        self.assertIsNone(mgr.get(task_id, 2))
        self.assertIsNotNone(mgr.get(task_id, 1))

    def test_task_snapshot_activated_in_thread(self):
        """任务线程内应激活用户配置快照（apikey/LLM key 隔离）。"""
        from app.config import config

        mgr = DouyinTaskManager()
        snapshot = {"douyin": {"apikey": "user-key"}, "app": {}}
        seen = {}

        def fake_extract(url, on_stage=None):
            seen["apikey"] = config.douyin.get("apikey")
            seen["override_active"] = config.is_user_config_active()
            on_stage(STAGE_DONE, 100, "done", {"text": "x"})
            return {"text": "x"}

        with patch.object(douyin, "extract_text", fake_extract):
            task_id = mgr.create(
                user_id=1, kind="extract", payload={"url": "x"}, config_snapshot=snapshot
            )
            task = self._wait_done(mgr, task_id, 1)
        self.assertEqual(task["status"], "done")
        self.assertEqual(seen["apikey"], "user-key")
        self.assertTrue(seen["override_active"])
        # 线程结束后 override 已清理
        self.assertFalse(config.is_user_config_active())

    def test_cleanup_limits_per_user(self):
        mgr = DouyinTaskManager()
        with patch.object(douyin, "extract_text", side_effect=DouyinError("x")):
            task_ids = [
                mgr.create(user_id=1, kind="extract", payload={"url": "x"})
                for _ in range(mgr.MAX_TASKS_PER_USER + 2)
            ]
        # 超出上限的最旧任务被清理
        self.assertIsNone(mgr.get(task_ids[0], 1))
        self.assertIsNotNone(mgr.get(task_ids[-1], 1))


class TestDouyinController(unittest.TestCase):
    def _fake_request(self, user_id=1):
        request = Mock()
        user = Mock()
        user.id = user_id
        request.state.user = user
        return request

    def test_extract_returns_task_id(self):
        body = DouyinExtractRequest(url=VALID_ID)
        request = self._fake_request()
        with patch.object(
            douyin_controller.douyin.task_manager, "create", return_value="abc123"
        ) as create:
            with patch("app.config.config.douyin.get", return_value="user-key"):
                response = douyin_controller.extract_douyin_text(request, body)
        self.assertEqual(response["status"], 200)
        self.assertEqual(response["data"]["task_id"], "abc123")
        self.assertEqual(response["data"]["status"], "running")
        payload = create.call_args.kwargs["payload"]
        self.assertEqual(payload["url"], VALID_ID)

    def test_extract_rejects_without_user_key(self):
        """未配置用户级 apikey 时立即 400，不创建任务。"""
        body = DouyinExtractRequest(url=VALID_ID)
        request = self._fake_request()
        with patch.object(
            douyin_controller.douyin.task_manager, "create"
        ) as create:
            with patch("app.config.config.douyin.get", return_value=""):
                with self.assertRaises(Exception) as ctx:
                    douyin_controller.extract_douyin_text(request, body)
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("APIKey", str(ctx.exception.message))
        create.assert_not_called()

    def test_rewrite_forwards_all_params(self):
        body = DouyinRewriteRequest(text="原文", mode="split", split_count=4)
        request = self._fake_request()
        with patch.object(
            douyin_controller.douyin.task_manager, "create", return_value="tid"
        ) as create:
            response = douyin_controller.rewrite_douyin_text(request, body)
        self.assertEqual(response["data"]["task_id"], "tid")
        payload = create.call_args.kwargs["payload"]
        self.assertEqual(payload["text"], "原文")
        self.assertEqual(payload["mode"], "split")
        self.assertEqual(payload["split_count"], 4)

    def test_get_task_returns_public_fields(self):
        request = self._fake_request()
        task = {
            "task_id": "tid",
            "kind": "extract",
            "status": "done",
            "stage": STAGE_DONE,
            "progress": 100,
            "message": "完成",
            "result": {"text": "文案"},
            "error": None,
            "created_at": 1,
        }
        with patch.object(douyin_controller.douyin.task_manager, "get", return_value=task):
            response = douyin_controller.get_douyin_task(request, "tid")
        self.assertEqual(response["data"]["result"]["text"], "文案")

    def test_get_task_not_found(self):
        request = self._fake_request()
        with patch.object(douyin_controller.douyin.task_manager, "get", return_value=None):
            with self.assertRaises(Exception) as ctx:
                douyin_controller.get_douyin_task(request, "nope")
        self.assertEqual(ctx.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
