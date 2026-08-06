import os
import tempfile
import types
import unittest
from unittest.mock import patch

from app.services import hifly


class _FakeResponse:
    """提供 hifly 服务使用的 requests.Response 最小接口。"""

    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self.reason = "OK" if self.ok else "Request failed"
        self.text = text
        self.payload = payload

    def json(self):
        return self.payload


class _FakeDownloadResponse:
    """模拟下载数字人视频的流式响应。"""

    def __init__(self, chunks, status_code=200):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self.reason = "OK" if self.ok else "Request failed"
        self.text = ""
        self.chunks = chunks

    def iter_content(self, chunk_size):
        return iter(self.chunks)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def _params(avatar="av_test_123", **overrides):
    values = {
        "digital_human_avatar": avatar,
        "digital_human_title": "",
        "digital_human_aigc_flag": 0,
        "digital_human_video_start_msec": 0,
        "video_subject": "测试主题",
    }
    values.update(overrides)
    return types.SimpleNamespace(**values)


class TestHiflyService(unittest.TestCase):
    def test_api_key_prefers_config_and_falls_back_to_environment(self):
        with (
            patch.object(hifly.config, "app", {"hifly_api_key": "config-token"}),
            patch.dict(os.environ, {"HIFLY_API_KEY": "env-token"}),
        ):
            self.assertEqual(hifly.get_api_key(), "config-token")

        with (
            patch.object(hifly.config, "app", {"hifly_api_key": ""}),
            patch.dict(os.environ, {"HIFLY_API_KEY": "env-token"}),
        ):
            self.assertEqual(hifly.get_api_key(), "env-token")

    def test_is_enabled(self):
        with patch.object(hifly.config, "app", {"hifly_api_key": "token"}):
            self.assertTrue(hifly.is_enabled())
        with patch.object(hifly.config, "app", {"hifly_api_key": ""}):
            self.assertFalse(hifly.is_enabled())

    def test_request_timeout_clamps_invalid_values(self):
        test_cases = [
            (0.5, (15, 1)),
            (1.1, (15, 2)),
            (1800.5, (15, 1800)),
            (0, (15, 600)),
            (float("inf"), (15, 600)),
            ("invalid", (15, 600)),
        ]
        for configured_timeout, expected in test_cases:
            with self.subTest(configured_timeout=configured_timeout), patch.object(
                hifly.config, "app", {"hifly_timeout": configured_timeout}
            ):
                self.assertEqual(hifly._request_timeout(), expected)

    def test_poll_interval_and_max_wait_are_clamped(self):
        with patch.object(
            hifly.config, "app", {"hifly_poll_interval": 0, "hifly_max_wait_seconds": -5}
        ):
            self.assertEqual(hifly._poll_interval(), 15)
            self.assertEqual(hifly._max_wait_seconds(), 1800)
        with patch.object(
            hifly.config,
            "app",
            {"hifly_poll_interval": 999, "hifly_max_wait_seconds": "invalid"},
        ):
            self.assertEqual(hifly._poll_interval(), 120)
            self.assertEqual(hifly._max_wait_seconds(), 1800)

    def test_error_message_maps_documented_codes(self):
        self.assertIn("积分不足", hifly._error_message(1002, ""))
        self.assertIn("Token 无效", hifly._error_message(2003, ""))
        self.assertEqual(
            hifly._error_message(99999, "server says no"), "server says no"
        )

    def test_parse_business_payload_rejects_http_401(self):
        with self.assertRaises(hifly.HiflyError) as ctx:
            hifly._parse_business_payload(_FakeResponse(status_code=401))
        self.assertEqual(ctx.exception.code, 2003)

    def test_parse_business_payload_rejects_http_error(self):
        with self.assertRaises(hifly.HiflyError):
            hifly._parse_business_payload(_FakeResponse(status_code=500, text="boom"))

    def test_parse_business_payload_rejects_business_code(self):
        response = _FakeResponse(payload={"code": 1002, "message": ""})
        with self.assertRaises(hifly.HiflyError) as ctx:
            hifly._parse_business_payload(response)
        self.assertEqual(ctx.exception.code, 1002)
        self.assertIn("积分不足", str(ctx.exception))

    def test_parse_business_payload_returns_success_payload(self):
        payload = {"code": 0, "message": "", "left": 100}
        self.assertEqual(hifly._parse_business_payload(_FakeResponse(payload=payload)), payload)

    def test_test_connection_requires_api_key(self):
        with (
            patch.object(hifly, "get_api_key", return_value=""),
            self.assertRaises(hifly.HiflyError),
        ):
            hifly.test_connection()

    def test_test_connection_returns_credits(self):
        with (
            patch.object(hifly, "get_api_key", return_value="token"),
            patch.object(
                hifly.requests,
                "get",
                return_value=_FakeResponse(payload={"code": 0, "left": 42}),
            ) as mock_get,
        ):
            self.assertEqual(hifly.test_connection(), 42)
            self.assertIn("account/credit", mock_get.call_args.args[0])

    def test_list_digital_humans_parses_data(self):
        payload = {
            "code": 0,
            "data": [
                {"avatar": "av_a", "kind": 2, "title": "数字人A"},
                {"avatar": "av_b", "kind": 2, "title": "数字人B"},
                {"not_an_avatar": True},
            ],
        }
        with (
            patch.object(hifly, "get_api_key", return_value="token"),
            patch.object(
                hifly.requests,
                "get",
                return_value=_FakeResponse(payload=payload),
            ) as mock_get,
        ):
            items = hifly.list_digital_humans()
        # avatar/list 仅支持 kind=2（公共数字人），无效条目被过滤
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["avatar"], "av_a")
        self.assertEqual(mock_get.call_count, 1)
        self.assertEqual(
            2, mock_get.call_args.kwargs["params"]["kind"]
        )

    def test_upload_file_returns_file_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio_path = os.path.join(tmp, "audio.mp3")
            with open(audio_path, "wb") as f:
                f.write(b"fake-mp3-data")

            upload_response = _FakeResponse(
                payload={
                    "code": 0,
                    "upload_url": "https://oss.example.com/audio.mp3?sig=abc",
                    "content_type": "audio/mpeg",
                    "file_id": "file_123",
                }
            )
            with (
                patch.object(hifly, "get_api_key", return_value="token"),
                patch.object(
                    hifly.requests,
                    "post",
                    return_value=upload_response,
                ) as mock_post,
                patch.object(
                    hifly.requests,
                    "put",
                    return_value=_FakeResponse(status_code=200),
                ) as mock_put,
            ):
                self.assertEqual(hifly._upload_file(audio_path), "file_123")
            self.assertIn("create_upload_url", mock_post.call_args.args[0])
            self.assertEqual(
                mock_put.call_args.kwargs["headers"]["Content-Type"], "audio/mpeg"
            )

    def test_upload_file_rejects_http_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio_path = os.path.join(tmp, "audio.mp3")
            with open(audio_path, "wb") as f:
                f.write(b"fake")
            with (
                patch.object(hifly, "get_api_key", return_value="token"),
                patch.object(
                    hifly.requests,
                    "post",
                    return_value=_FakeResponse(
                        payload={
                            "code": 0,
                            "upload_url": "https://oss.example.com/a.mp3",
                            "content_type": "audio/mpeg",
                            "file_id": "file_1",
                        }
                    ),
                ),
                patch.object(
                    hifly.requests, "put", return_value=_FakeResponse(status_code=403)
                ),
                self.assertRaises(hifly.HiflyError),
            ):
                hifly._upload_file(audio_path)

    def test_generate_requires_token_and_avatar(self):
        with (
            patch.object(hifly, "get_api_key", return_value=""),
            self.assertRaises(hifly.HiflyError),
        ):
            hifly.generate_digital_human_video("t1", _params(), "audio.mp3")

        with (
            patch.object(hifly, "get_api_key", return_value="token"),
            patch.object(hifly, "_get_audio_duration_seconds", return_value=60),
            self.assertRaises(hifly.HiflyError) as ctx,
        ):
            hifly.generate_digital_human_video(
                "t1", _params(avatar=""), "audio.mp3"
            )
        self.assertIn("avatar", str(ctx.exception))

    def test_generate_rejects_audio_duration_out_of_range(self):
        for duration, expected_fragment in ((3, "至少 5 秒"), (31 * 60, "不超过 30 分钟")):
            with (
                self.subTest(duration=duration),
                tempfile.TemporaryDirectory() as tmp,
            ):
                    audio_path = os.path.join(tmp, "audio.mp3")
                    with open(audio_path, "wb") as f:
                        f.write(b"fake")
                    with (
                        patch.object(hifly, "get_api_key", return_value="token"),
                        patch.object(
                            hifly,
                            "_get_audio_duration_seconds",
                            return_value=duration,
                        ),
                    ):
                        with self.assertRaises(hifly.HiflyError) as ctx:
                            hifly.generate_digital_human_video(
                                "t1", _params(), audio_path
                            )
                        self.assertIn(expected_fragment, str(ctx.exception))

    def test_generate_full_flow_downloads_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio_path = os.path.join(tmp, "audio.mp3")
            with open(audio_path, "wb") as f:
                f.write(b"fake-mp3")

            upload_url_response = _FakeResponse(
                payload={
                    "code": 0,
                    "upload_url": "https://oss.example.com/audio.mp3?sig=abc",
                    "content_type": "audio/mpeg",
                    "file_id": "file_123",
                }
            )
            create_task_response = _FakeResponse(
                payload={"code": 0, "task_id": "hifly_task_1", "request_id": "r1"}
            )
            # 第一次轮询仍在处理中，第二次返回完成。
            poll_responses = [
                _FakeResponse(payload={"code": 0, "status": 2, "message": ""}),
                _FakeResponse(
                    payload={
                        "code": 0,
                        "status": 3,
                        "video_Url": "https://video.example.com/out.mp4?token=xyz",
                        "duration": 60,
                    }
                ),
            ]

            def fake_get(url, **kwargs):
                if "video/task" in url:
                    return poll_responses.pop(0)
                # 视频下载地址是带签名 query 的临时 URL，直接返回流式响应。
                return _FakeDownloadResponse(video_chunks)

            video_chunks = [b"mp4-part-1", b"mp4-part-2"]
            create_by_audio_kwargs = {}

            def fake_post(url, **kwargs):
                if "create_upload_url" in url:
                    return upload_url_response
                if "create_by_audio" in url:
                    create_by_audio_kwargs.update(kwargs)
                    return create_task_response
                raise AssertionError(f"unexpected POST url: {url}")

            with (
                patch.object(hifly, "get_api_key", return_value="token"),
                patch.object(hifly.utils, "task_dir", return_value=tmp),
                patch.object(
                    hifly, "_get_audio_duration_seconds", return_value=60
                ),
                patch.object(
                    hifly.requests,
                    "get",
                    side_effect=fake_get,
                ),
                patch.object(
                    hifly.requests,
                    "post",
                    side_effect=fake_post,
                ),
                patch.object(
                    hifly.requests,
                    "put",
                    return_value=_FakeResponse(status_code=200),
                ) as mock_put,
                patch.object(
                    hifly,
                    "_poll_interval",
                    return_value=0.01,
                ),
            ):
                progress_values = []
                output = hifly.generate_digital_human_video(
                    "local_task_1",
                    _params(),
                    audio_path,
                    progress=progress_values.append,
                )

            self.assertEqual(
                output, os.path.join(tmp, "digital-human-1.mp4")
            )
            self.assertTrue(os.path.isfile(output))
            with open(output, "rb") as f:
                self.assertEqual(f.read(), b"mp4-part-1mp4-part-2")
            self.assertEqual(progress_values[-1], 100)
            # 上传使用二进制流
            self.assertIsNotNone(mock_put.call_args.kwargs.get("data"))
            # 提交任务时携带 file_id 与 avatar
            self.assertEqual(
                create_by_audio_kwargs["json"]["file_id"], "file_123"
            )
            self.assertEqual(
                create_by_audio_kwargs["json"]["avatar"], "av_test_123"
            )

    def test_poll_failed_status_raises(self):
        with patch.object(
            hifly,
            "_get_video_task",
            return_value={"code": 1002, "status": 4, "message": ""},
        ):
            with self.assertRaises(hifly.HiflyError) as ctx:
                hifly._poll_video_task("hifly_task_1")
            self.assertEqual(ctx.exception.code, 1002)

    def test_poll_timeout_raises(self):
        with (
            patch.object(
                hifly,
                "_get_video_task",
                return_value={"code": 0, "status": 1, "message": ""},
            ),
            patch.object(hifly, "_poll_interval", return_value=0.01),
            patch.object(hifly, "_max_wait_seconds", return_value=0.05),
        ):
            with self.assertRaises(hifly.HiflyError) as ctx:
                hifly._poll_video_task("hifly_task_1")
            self.assertIn("timed out", str(ctx.exception))

    def test_download_video_writes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_path = os.path.join(tmp, "out.mp4")
            with patch.object(
                hifly.requests,
                "get",
                return_value=_FakeDownloadResponse([b"data-1", b"data-2"]),
            ):
                hifly._download_video("https://video.example.com/out.mp4?sig=1", output_path)
            with open(output_path, "rb") as f:
                self.assertEqual(f.read(), b"data-1data-2")


class TestHiflyVoices(unittest.TestCase):
    def _voice_payload(self):
        return {
            "code": 0,
            "data": [
                {"voice": "voice_own", "type": 8, "title": "我的声音", "rate": "1.0", "volume": "1.0", "pitch": "1.0"},
                {"voice": "voice_public", "type": 10, "title": "公共声音", "rate": "1.0", "volume": "1.0", "pitch": "1.0"},
            ],
        }

    def test_list_voices_merges_own_and_public(self):
        with (
            patch.object(hifly, "get_api_key", return_value="token"),
            patch.object(
                hifly.requests,
                "get",
                return_value=_FakeResponse(payload=self._voice_payload()),
            ) as mock_get,
        ):
            voices = hifly.list_voices()
        self.assertEqual(len(voices), 4)
        self.assertEqual(voices[0]["kind"], 1)
        self.assertEqual(voices[2]["kind"], 2)
        kinds = [call.kwargs["params"]["kind"] for call in mock_get.call_args_list]
        self.assertIn(1, kinds)
        self.assertIn(2, kinds)

    def test_create_voice_full_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio_path = os.path.join(tmp, "train.mp3")
            with open(audio_path, "wb") as f:
                f.write(b"fake-train-audio")

            upload_response = _FakeResponse(
                payload={
                    "code": 0,
                    "upload_url": "https://oss.example.com/t.mp3",
                    "content_type": "audio/mpeg",
                    "file_id": "file_train",
                }
            )
            create_response = _FakeResponse(
                payload={"code": 0, "task_id": "voice_task_1"}
            )
            poll_responses = [
                _FakeResponse(payload={"code": 0, "status": 2, "message": ""}),
                _FakeResponse(
                    payload={
                        "code": 0,
                        "status": 3,
                        "voice": "voice_cloned",
                        "demo_url": "https://demo.example.com/v.mp3",
                    }
                ),
            ]

            def fake_get(url, **kwargs):
                if "voice/task" in url:
                    return poll_responses.pop(0)
                raise AssertionError(f"unexpected GET url: {url}")

            def fake_post(url, **kwargs):
                if "create_upload_url" in url:
                    return upload_response
                if "voice/create" in url:
                    self.assertEqual(kwargs["json"]["voice_type"], 8)
                    self.assertEqual(kwargs["json"]["title"], "我的声音")
                    self.assertEqual(kwargs["json"]["file_id"], "file_train")
                    return create_response
                raise AssertionError(f"unexpected POST url: {url}")

            with (
                patch.object(hifly, "get_api_key", return_value="token"),
                patch.object(hifly, "_get_audio_duration_seconds", return_value=60),
                patch.object(
                    hifly.requests, "get", side_effect=fake_get
                ),
                patch.object(
                    hifly.requests, "post", side_effect=fake_post
                ),
                patch.object(
                    hifly.requests,
                    "put",
                    return_value=_FakeResponse(status_code=200),
                ),
                patch.object(hifly, "_poll_interval", return_value=0.01),
            ):
                result = hifly.create_voice(title="我的声音", audio_file=audio_path)

            self.assertEqual(result["voice"], "voice_cloned")
            self.assertEqual(result["demo_url"], "https://demo.example.com/v.mp3")

    def test_create_voice_rejects_short_training_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio_path = os.path.join(tmp, "train.mp3")
            with open(audio_path, "wb") as f:
                f.write(b"fake")
            with (
                patch.object(hifly, "get_api_key", return_value="token"),
                patch.object(hifly, "_get_audio_duration_seconds", return_value=2),
            ):
                with self.assertRaises(hifly.HiflyError) as ctx:
                    hifly.create_voice(title="声音", audio_file=audio_path)
                self.assertIn("至少 5 秒", str(ctx.exception))

    def test_edit_voice_sends_clamped_params(self):
        with (
            patch.object(hifly, "get_api_key", return_value="token"),
            patch.object(
                hifly.requests,
                "post",
                return_value=_FakeResponse(payload={"code": 0, "message": ""}),
            ) as mock_post,
        ):
            hifly.edit_voice("voice_x", rate=3.0, volume=0.05, pitch=1.2)
        payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(payload["voice"], "voice_x")
        self.assertEqual(payload["rate"], "2.00")
        self.assertEqual(payload["volume"], "0.10")
        self.assertEqual(payload["pitch"], "1.20")


class TestHiflyAvatarClone(unittest.TestCase):
    def _clone_responses(self):
        return {
            "upload": _FakeResponse(
                payload={
                    "code": 0,
                    "upload_url": "https://oss.example.com/c.mp4",
                    "content_type": "video/mp4",
                    "file_id": "file_clone",
                }
            ),
            "create": _FakeResponse(payload={"code": 0, "task_id": "avatar_task_1"}),
        }

    def test_create_avatar_by_video_full_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            video_path = os.path.join(tmp, "me.mp4")
            with open(video_path, "wb") as f:
                f.write(b"fake-video")

            responses = self._clone_responses()
            poll_responses = [
                _FakeResponse(payload={"code": 0, "status": 2, "message": ""}),
                _FakeResponse(
                    payload={"code": 0, "status": 3, "avatar": "av_cloned"}
                ),
            ]

            def fake_get(url, **kwargs):
                if "avatar/task" in url:
                    return poll_responses.pop(0)
                raise AssertionError(f"unexpected GET url: {url}")

            def fake_post(url, **kwargs):
                if "create_upload_url" in url:
                    return responses["upload"]
                if "avatar/create_by_video" in url:
                    self.assertEqual(kwargs["json"]["file_id"], "file_clone")
                    return responses["create"]
                raise AssertionError(f"unexpected POST url: {url}")

            with (
                patch.object(hifly, "get_api_key", return_value="token"),
                patch.object(hifly.requests, "get", side_effect=fake_get),
                patch.object(hifly.requests, "post", side_effect=fake_post),
                patch.object(
                    hifly.requests,
                    "put",
                    return_value=_FakeResponse(status_code=200),
                ),
                patch.object(hifly, "_poll_interval", return_value=0.01),
            ):
                result = hifly.create_avatar_by_video(video_file=video_path, title="我")

            self.assertEqual(result["avatar"], "av_cloned")

    def test_create_avatar_by_image_sends_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            image_path = os.path.join(tmp, "me.jpg")
            with open(image_path, "wb") as f:
                f.write(b"fake-image")

            responses = self._clone_responses()
            responses["upload"] = _FakeResponse(
                payload={
                    "code": 0,
                    "upload_url": "https://oss.example.com/c.jpg",
                    "content_type": "image/jpeg",
                    "file_id": "file_img",
                }
            )

            def fake_get(url, **kwargs):
                if "avatar/task" in url:
                    return _FakeResponse(
                        payload={"code": 0, "status": 3, "avatar": "av_img"}
                    )
                raise AssertionError(f"unexpected GET url: {url}")

            def fake_post(url, **kwargs):
                if "create_upload_url" in url:
                    return responses["upload"]
                if "avatar/create_by_image" in url:
                    self.assertEqual(kwargs["json"]["model"], 1)
                    self.assertEqual(kwargs["json"]["file_id"], "file_img")
                    return responses["create"]
                raise AssertionError(f"unexpected POST url: {url}")

            with (
                patch.object(hifly, "get_api_key", return_value="token"),
                patch.object(hifly.requests, "get", side_effect=fake_get),
                patch.object(hifly.requests, "post", side_effect=fake_post),
                patch.object(
                    hifly.requests,
                    "put",
                    return_value=_FakeResponse(status_code=200),
                ),
                patch.object(hifly, "_poll_interval", return_value=0.01),
            ):
                result = hifly.create_avatar_by_image(
                    image_file=image_path, title="我", model=1
                )

            self.assertEqual(result["avatar"], "av_img")


class TestHiflyTtsDrive(unittest.TestCase):
    def test_create_video_by_tts_sends_subtitle_params(self):
        with (
            patch.object(hifly, "get_api_key", return_value="token"),
            patch.object(
                hifly.requests,
                "post",
                return_value=_FakeResponse(
                    payload={"code": 0, "task_id": "tts_task_1"}
                ),
            ) as mock_post,
        ):
            task_id = hifly.create_video_by_tts(
                voice="voice_a",
                text="你好世界",
                avatar="av_a",
                title="标题",
                subtitle_show=True,
                subtitle_font_size=80,
                subtitle_primary_color="#FF0000",
                subtitle_outline_color="#00FF00",
            )
        self.assertEqual(task_id, "tts_task_1")
        payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(payload["voice"], "voice_a")
        self.assertEqual(payload["st_show"], 1)
        self.assertEqual(payload["st_font_size"], 80)
        self.assertEqual(payload["st_primary_color"], "#FF0000")
        self.assertIn("create_by_tts", mock_post.call_args.args[0])

    def test_create_video_by_tts_omits_subtitle_style_when_hidden(self):
        with (
            patch.object(hifly, "get_api_key", return_value="token"),
            patch.object(
                hifly.requests,
                "post",
                return_value=_FakeResponse(
                    payload={"code": 0, "task_id": "tts_task_2"}
                ),
            ) as mock_post,
        ):
            hifly.create_video_by_tts(
                voice="voice_a", text="文案", avatar="av_a", subtitle_show=False
            )
        payload = mock_post.call_args.kwargs["json"]
        self.assertEqual(payload["st_show"], 0)
        self.assertNotIn("st_font_size", payload)

    def test_create_video_by_tts_rejects_long_text(self):
        with (
            patch.object(hifly, "get_api_key", return_value="token"),
            patch.object(
                hifly.requests,
                "post",
                return_value=_FakeResponse(payload={"code": 0, "task_id": "x"}),
            ) as mock_post,
        ):
            with self.assertRaises(hifly.HiflyError) as ctx:
                hifly.create_video_by_tts(
                    voice="v", text="长" * 10001, avatar="a"
                )
            self.assertIn("10000", str(ctx.exception))
            mock_post.assert_not_called()

    def test_generate_tts_requires_voice_and_avatar(self):
        with patch.object(hifly, "get_api_key", return_value="token"):
            with self.assertRaises(hifly.HiflyError) as ctx:
                hifly.generate_digital_human_video_tts("t1", _params(avatar=""))
            self.assertIn("avatar", str(ctx.exception))
            with self.assertRaises(hifly.HiflyError) as ctx:
                hifly.generate_digital_human_video_tts(
                    "t1", _params(digital_human_voice="")
                )
            self.assertIn("音色", str(ctx.exception))

    def test_generate_digital_human_video_tts_full_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            params = _params(
                digital_human_voice="voice_a",
                video_script="这是文本驱动文案",
                digital_human_subtitle_show=False,
            )
            poll_responses = [
                _FakeResponse(payload={"code": 0, "status": 2, "message": ""}),
                _FakeResponse(
                    payload={
                        "code": 0,
                        "status": 3,
                        "video_Url": "https://video.example.com/tts.mp4?token=z",
                        "duration": 30,
                    }
                ),
            ]

            def fake_get(url, **kwargs):
                if "video/task" in url:
                    return poll_responses.pop(0)
                return _FakeDownloadResponse([b"tts-video-data"])

            with (
                patch.object(hifly, "get_api_key", return_value="token"),
                patch.object(hifly.utils, "task_dir", return_value=tmp),
                patch.object(
                    hifly,
                    "create_video_by_tts",
                    return_value="hifly_tts_task_1",
                ) as mock_create,
                patch.object(hifly.requests, "get", side_effect=fake_get),
                patch.object(hifly, "_poll_interval", return_value=0.01),
            ):
                progress_values = []
                output = hifly.generate_digital_human_video_tts(
                    "local_tts_task", params, progress=progress_values.append
                )

            self.assertEqual(output, os.path.join(tmp, "digital-human-1.mp4"))
            self.assertTrue(os.path.isfile(output))
            self.assertEqual(progress_values[-1], 100)
            self.assertEqual(
                mock_create.call_args.kwargs["voice"], "voice_a"
            )
            self.assertEqual(
                mock_create.call_args.kwargs["subtitle_show"], False
            )

    def test_extract_audio_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            video_path = os.path.join(tmp, "in.mp4")
            output_path = os.path.join(tmp, "out.mp3")
            with open(video_path, "wb") as f:
                f.write(b"fake")

            result = type("Result", (), {"returncode": 0, "stderr": "", "stdout": ""})()
            with open(output_path, "wb") as f:
                f.write(b"fake-audio")
            with patch.object(
                hifly.subprocess, "run", return_value=result
            ) as mock_run:
                returned = hifly.extract_audio(video_path, output_path)
            self.assertEqual(returned, output_path)
            self.assertIn("-vn", mock_run.call_args.args[0])

    def test_extract_audio_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            video_path = os.path.join(tmp, "in.mp4")
            output_path = os.path.join(tmp, "out.mp3")
            with open(video_path, "wb") as f:
                f.write(b"fake")

            result = type(
                "Result", (), {"returncode": 1, "stderr": "boom", "stdout": ""}
            )()
            with (
                patch.object(hifly.subprocess, "run", return_value=result),
                self.assertRaises(hifly.HiflyError),
            ):
                hifly.extract_audio(video_path, output_path)


    def test_poll_video_task_protects_progress_callback_exceptions(self):
        """进度回调抛异常时轮询不应中断，仍应正常完成。"""
        with (
            patch.object(
                hifly,
                "_get_video_task",
                side_effect=[
                    {"code": 0, "status": 1, "message": ""},
                    {
                        "code": 0,
                        "status": 3,
                        "video_Url": "https://v.example.com/a.mp4",
                        "duration": 10,
                    },
                ],
            ),
            patch.object(hifly, "_poll_interval", return_value=0.01),
        ):
            def _boom(_percent):
                raise RuntimeError("callback failed")

            result = hifly._poll_video_task("t1", progress=_boom)
        self.assertEqual(result["status"], 3)

if __name__ == "__main__":
    unittest.main()
