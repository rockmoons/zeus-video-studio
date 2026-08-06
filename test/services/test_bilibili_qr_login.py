"""B站 TV 扫码登录协议单测（mock requests，不触网）。

覆盖：签名/表单构造、auth_code 获取、poll 各状态码分支、
cookie 写入格式（platform=BiliTV + 旧 cookie 合并）、引擎 login 全流程
（二维码回调 / 失效重生成 / 超时）。
"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from app.services.publish import bilibili_qr_login as qr
from app.services.publish.engines.bilibili import BilibiliEngine


def _mock_response(code: int, data=None, message: str = "") -> MagicMock:
    m = MagicMock()
    m.json.return_value = {"code": code, "data": data, "message": message}
    return m


class TestSignAndForm(unittest.TestCase):
    def test_sign_known_vector(self):
        form = {"appkey": qr.APPKEY, "local_id": "0", "ts": 1}
        s = qr.sign(form)
        self.assertEqual(len(s), 32)
        qs = "appkey=4409e2ce8ffd12b8&local_id=0&ts=1"
        self.assertEqual(s, hashlib.md5((qs + qr.APPSEC).encode()).hexdigest())

    def test_sign_sorts_keys(self):
        # 顺序无关：字典顺序不同结果相同
        a = qr.sign({"ts": 5, "appkey": qr.APPKEY, "local_id": "0"})
        b = qr.sign({"appkey": qr.APPKEY, "local_id": "0", "ts": 5})
        self.assertEqual(a, b)

    def test_build_form(self):
        form = qr.build_form({"auth_code": "abc"})
        self.assertEqual(form["appkey"], qr.APPKEY)
        self.assertEqual(form["local_id"], "0")
        self.assertEqual(form["auth_code"], "abc")
        self.assertIsInstance(form["ts"], int)
        self.assertEqual(len(form["sign"]), 32)


class TestQrcodeGenerate(unittest.TestCase):
    @patch.object(qr.requests, "post")
    def test_generate_qrcode_ok(self, mock_post):
        mock_post.return_value = _mock_response(
            0, {"auth_code": "AC1", "url": "https://passport.bilibili.com/x/passport-tv-login/h5/qrcode/auth?auth_code=AC1"})
        code, url = qr.generate_qrcode()
        self.assertEqual(code, "AC1")
        self.assertIn("AC1", url)
        data = mock_post.call_args.kwargs["data"]
        self.assertEqual(data["appkey"], qr.APPKEY)
        self.assertEqual(len(data["sign"]), 32)

    @patch.object(qr.requests, "post")
    def test_generate_qrcode_fail(self, mock_post):
        mock_post.return_value = _mock_response(-400, message="请求错误")
        with self.assertRaises(RuntimeError):
            qr.generate_qrcode()

    def test_render_qrcode_data_url(self):
        out = qr.render_qrcode_data_url("https://example.com/login")
        self.assertTrue(out.startswith("data:image/png;base64,"))


class TestPoll(unittest.TestCase):
    @patch.object(qr.requests, "post")
    def test_poll_success(self, mock_post):
        data = {"token_info": {"access_token": "at"}}
        mock_post.return_value = _mock_response(0, data)
        status, payload = qr.poll_once("AC1")
        self.assertIs(status, True)
        self.assertEqual(payload["token_info"]["access_token"], "at")

    @patch.object(qr.requests, "post")
    def test_poll_waiting(self, mock_post):
        mock_post.return_value = _mock_response(86039)  # 已扫码未确认
        self.assertEqual(qr.poll_once("AC1"), (None, None))
        mock_post.return_value = _mock_response(86101)  # 未扫码
        self.assertEqual(qr.poll_once("AC1"), (None, None))

    @patch.object(qr.requests, "post")
    def test_poll_expired(self, mock_post):
        mock_post.return_value = _mock_response(86038)
        self.assertEqual(qr.poll_once("AC1"), ("expired", None))

    @patch.object(qr.requests, "post")
    def test_poll_fail(self, mock_post):
        mock_post.return_value = _mock_response(-400, message="请求错误")
        status, payload = qr.poll_once("AC1")
        self.assertIs(status, False)
        self.assertIn("请求错误", payload)

    @patch.object(qr.requests, "post")
    def test_poll_network_error(self, mock_post):
        mock_post.side_effect = qr.requests.RequestException("boom")
        status, payload = qr.poll_once("AC1")
        self.assertIs(status, False)
        self.assertIn("boom", payload)


class TestSaveCookie(unittest.TestCase):
    def test_save_merges_old_cookies_and_marks_tv(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "bilibili_1__test.json"
            f.write_text(json.dumps({
                "cookie_info": {"cookies": {"bili_jct": "OLD_JCT", "sid": "S"}},
            }), encoding="utf-8")
            data = {
                "cookie_info": {"cookies": [
                    {"name": "SESSDATA", "value": "NEW_SS"},
                    {"name": "DedeUserID", "value": "6769"},
                ]},
                "token_info": {
                    "access_token": "AT", "refresh_token": "RT",
                    "expires_in": 15552000, "mid": 6769,
                },
                "sso": ["https://passport.bilibili.com/sso/login"],
            }
            qr.save_cookie_file(f, data)
            saved = json.loads(f.read_text(encoding="utf-8"))
            self.assertEqual(saved["platform"], "BiliTV")
            ck = saved["cookie_info"]["cookies"]
            self.assertEqual(ck["SESSDATA"], "NEW_SS")   # TV 优先
            self.assertEqual(ck["bili_jct"], "OLD_JCT")  # 旧 web 补缺
            self.assertEqual(ck["DedeUserID"], "6769")
            tok = saved["token_info"]
            self.assertEqual(tok["access_token"], "AT")
            self.assertEqual(tok["refresh_token"], "RT")
            self.assertEqual(tok["mid"], 6769)

    def test_save_from_scratch(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "fresh.json"
            qr.save_cookie_file(f, {"token_info": {"access_token": "AT", "mid": 5},
                                    "cookie_info": {"cookies": []}})
            saved = json.loads(f.read_text(encoding="utf-8"))
            self.assertEqual(saved["token_info"]["access_token"], "AT")
            self.assertEqual(saved["platform"], "BiliTV")

    def test_save_merges_biliup_array_format_old_file(self):
        # biliup 上传后会重写 cookie 为数组格式（[{name, value}]）——必须兼容
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "bilibili_1__test.json"
            f.write_text(json.dumps({
                "cookie_info": {
                    "cookies": [
                        {"name": "SESSDATA", "value": "OLD_SS"},
                        {"name": "bili_jct", "value": "OLD_JCT"},
                    ],
                    "domains": [],
                },
            }), encoding="utf-8")
            data = {
                "cookie_info": {"cookies": [
                    {"name": "SESSDATA", "value": "NEW_SS"},
                    {"name": "DedeUserID", "value": "6769"},
                ]},
                "token_info": {"access_token": "AT", "refresh_token": "RT",
                               "expires_in": 15552000, "mid": 6769},
                "sso": [],
            }
            qr.save_cookie_file(f, data)
            saved = json.loads(f.read_text(encoding="utf-8"))
            self.assertEqual(saved["platform"], "BiliTV")
            ck = saved["cookie_info"]["cookies"]
            self.assertEqual(ck["SESSDATA"], "NEW_SS")   # TV 优先
            self.assertEqual(ck["bili_jct"], "OLD_JCT")  # 数组格式旧文件补缺
            self.assertEqual(ck["DedeUserID"], "6769")


# 引擎 login 全流程：patch 协议模块函数（引擎内 `import bilibili_qr_login` 后走属性调用）
def _patch_qr(**kwargs):
    return (
        patch("app.services.publish.engines.bilibili.bilibili_qr_login.generate_qrcode",
              **kwargs.get("generate_qrcode", {})),
        patch("app.services.publish.engines.bilibili.bilibili_qr_login.render_qrcode_data_url",
              **kwargs.get("render_qrcode_data_url", {})),
        patch("app.services.publish.engines.bilibili.bilibili_qr_login.poll_once",
              **kwargs.get("poll_once", {})),
        patch("app.services.publish.engines.bilibili.bilibili_qr_login.save_cookie_file",
              **kwargs.get("save_cookie_file", {})),
    )


class TestEngineLogin(unittest.IsolatedAsyncioTestCase):
    async def test_login_success_with_callback(self):
        gen = patch("app.services.publish.engines.bilibili.bilibili_qr_login.generate_qrcode",
                    return_value=("AC1", "https://qr"))
        render = patch("app.services.publish.engines.bilibili.bilibili_qr_login.render_qrcode_data_url",
                       return_value="data:image/png;base64,xx")
        poll = patch("app.services.publish.engines.bilibili.bilibili_qr_login.poll_once",
                     side_effect=[(None, None), (True, {"token_info": {"access_token": "AT"}})])
        save = patch("app.services.publish.engines.bilibili.bilibili_qr_login.save_cookie_file")
        with gen, render, poll, save as mock_save:
            calls = []

            async def cb(payload):
                calls.append(payload)

            result = await BilibiliEngine().login("1__老王", qrcode_callback=cb)
        self.assertTrue(result["success"])
        # 回调收到二维码 data-url（前端弹窗显示）
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["image_data_url"], "data:image/png;base64,xx")
        # cookie 写入账号文件（用户级隔离路径）
        mock_save.assert_called_once()
        self.assertIn("1__老王", str(mock_save.call_args.args[0]))
        self.assertEqual(mock_save.call_args.args[1]["token_info"]["access_token"], "AT")

    async def test_login_refresh_expired_qrcode(self):
        gen = patch("app.services.publish.engines.bilibili.bilibili_qr_login.generate_qrcode",
                    side_effect=[("AC1", "u1"), ("AC2", "u2")])
        render = patch("app.services.publish.engines.bilibili.bilibili_qr_login.render_qrcode_data_url",
                       side_effect=["data:1", "data:2"])
        poll = patch("app.services.publish.engines.bilibili.bilibili_qr_login.poll_once",
                     side_effect=[("expired", None), (True, {"token_info": {}})])
        save = patch("app.services.publish.engines.bilibili.bilibili_qr_login.save_cookie_file")
        with gen, render, poll, save:
            calls = []

            async def cb(payload):
                calls.append(payload)

            result = await BilibiliEngine().login("1__老王", qrcode_callback=cb)
        self.assertTrue(result["success"])
        # 二维码失效 → 重新生成并再次回调刷新前端
        self.assertEqual([c["image_data_url"] for c in calls], ["data:1", "data:2"])

    async def test_login_timeout(self):
        gen = patch("app.services.publish.engines.bilibili.bilibili_qr_login.generate_qrcode",
                    return_value=("AC1", "https://qr"))
        render = patch("app.services.publish.engines.bilibili.bilibili_qr_login.render_qrcode_data_url",
                       return_value="data:image/png;base64,xx")
        poll = patch("app.services.publish.engines.bilibili.bilibili_qr_login.poll_once",
                     return_value=(None, None))
        save = patch("app.services.publish.engines.bilibili.bilibili_qr_login.save_cookie_file")
        with gen, render, poll, save:
            with patch("app.services.publish.engines.bilibili.time.time",
                       side_effect=[0, 999]):  # 第1次算 deadline，第2次立即超时
                result = await BilibiliEngine().login("1__老王")
        self.assertFalse(result["success"])
        self.assertIn("超时", result["message"])
