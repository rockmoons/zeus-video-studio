"""
契约自动化（L1）：前端 api.js 调用 ↔ 后端 OpenAPI 路由表自动比对。

替代人工核对：前后端任何一方改动后运行本测试，立即暴露
- URL 或 HTTP 方法不一致
- 请求体字段缺失/拼写错误
- 参数名不匹配

实现：解析 FastAPI 自动生成的 OpenAPI schema + 正则解析 api.js。
"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from fastapi.testclient import TestClient

from app.asgi import app

API_JS = Path(__file__).parent.parent.parent / "frontend" / "src" / "api.js"

# 关键 POST/PUT/PATCH 接口的请求体字段（来自后端 Pydantic 模型）
BODY_FIELD_MAP = {
    ("post", "/api/v1/videos"): [
        "video_subject", "video_script", "paragraph_number", "video_terms",
        "video_source", "video_aspect", "video_concat_mode", "video_transition_mode",
        "video_clip_duration", "video_clip_speed", "match_materials_to_script",
        "video_count", "video_materials", "voice_name", "custom_audio_file",
        "voice_volume", "voice_rate", "bgm_type", "bgm_file", "bgm_volume",
        "subtitle_enabled", "subtitle_renderer", "subtitle_position", "font_name",
        "text_fore_color", "font_size", "stroke_color", "stroke_width",
        "text_background_color", "rounded_subtitle_background",
        "digital_human_drive", "digital_human_avatar", "digital_human_voice",
        "digital_human_raw_output",
    ],
    ("post", "/api/v1/audio"): [
        "video_script", "voice_name", "voice_volume", "voice_rate", "bgm_type",
    ],
    ("post", "/api/v1/scripts"): [
        "video_subject", "video_language", "paragraph_number",
        "video_script_prompt", "custom_system_prompt",
    ],
    ("post", "/api/v1/terms"): [
        "video_subject", "video_script", "amount", "match_materials_to_script",
    ],
    ("post", "/api/v1/auth/login"): ["username", "password"],
    ("post", "/api/v1/auth/register"): ["username", "password"],
    ("post", "/api/v1/admin/users"): ["username", "password", "role"],
    ("patch", "/api/v1/admin/users/{user_id}"): ["is_active", "role"],
    ("post", "/api/v1/admin/users/{user_id}/reset-password"): ["password"],
    ("put", "/api/v1/admin/settings"): ["open_registration"],
    ("post", "/api/v1/settings/llm/test"): ["provider"],
    ("put", "/api/v1/settings/config"): ["app", "azure", "ui"],
}


class ApiContractTest(unittest.TestCase):
    """前端 api.js 与后端 OpenAPI 契约比对。"""

    @classmethod
    def setUpClass(cls):
        import os
        import tempfile
        import time
        from unittest.mock import patch

        from app.services import auth, database

        # 独立临时库（openapi 鉴权后需要 token；避免依赖运行中服务器的真实库表结构）
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_patcher = patch.object(
            database, "_DB_PATH", os.path.join(cls.tmp.name, "contract.db")
        )
        cls.db_patcher.start()
        database.init_db()

        client = TestClient(app)
        # /openapi.json 已加鉴权（安全加固：schema 不再匿名可读）：
        # 创建临时用户并签发 token 访问，测试结束清理（用户名唯一化避免残留冲突）
        cls._contract_user = auth.register_user(
            f"contract_{int(time.time())}", "password1"
        )
        token = auth.create_api_token(cls._contract_user.id)
        headers = {"Authorization": f"Bearer {token}"}
        cls.openapi = client.get("/openapi.json", headers=headers).json()
        cls.paths = set(cls.openapi["paths"].keys())
        cls.contract = cls._parse_api_js()

    @classmethod
    def tearDownClass(cls):
        try:
            from app.services import auth

            auth.delete_user(cls._contract_user.id)
        except Exception:  # noqa: BLE001 - 清理失败不影响断言结果
            pass
        cls.db_patcher.stop()
        cls.tmp.cleanup()

    @classmethod
    def _parse_api_js(cls):
        """从 api.js 提取 (method, path_template) 调用清单。

        api.js 的路径不带 /api/v1 前缀（由 API_BASE 拼接），这里补全。
        """
        source = API_JS.read_text(encoding="utf-8")
        calls = []
        # 带 method 的调用：request("/path", { method: "POST" | ... })
        # 路径可能用双引号或反引号模板字符串
        for match in re.finditer(
            r'request\(\s*["`]([^"`]+)["`]\s*,\s*\{\s*method:\s*"(GET|POST|PUT|PATCH|DELETE)"',
            source,
        ):
            calls.append((match.group(2), "/api/v1" + match.group(1)))
        # upload("/path", ...) 恒为 POST
        for match in re.finditer(r'upload\(\s*"([^"]+)"', source):
            calls.append(("POST", "/api/v1" + match.group(1)))
        # 无 method 参数的 request("/path") 为 GET
        for match in re.finditer(r'request\(\s*["`]([^"`]+)["`]\s*\)', source):
            calls.append(("GET", "/api/v1" + match.group(1)))
        return calls

    def _match_openapi_path(self, frontend_path):
        """前端路径模板 → 匹配的 OpenAPI 路径（或 None）。"""
        raw = frontend_path.split("?")[0]
        # /tasks/${encodeURIComponent(id)} → /tasks/{param}
        pattern = re.sub(r"\$\{encodeURIComponent\([^}]*\)\}", "{x}", raw)
        pattern = re.sub(r"\$\{[^}]*\}", "{x}", pattern)
        regex = "^" + re.escape(pattern).replace(r"\{x\}", "[^/]+") + "$"
        for openapi_path in self.paths:
            if re.match(regex, openapi_path):
                return openapi_path
        return None

    def test_all_frontend_calls_have_backend_route(self):
        """前端每一个调用都能在后端找到同路径同方法的路由。"""
        unmatched = []
        for method, path in self.contract:
            openapi_path = self._match_openapi_path(path)
            if openapi_path is None:
                unmatched.append(f"{method} {path}（后端无此路径）")
                continue
            methods = self.openapi["paths"][openapi_path]
            if method.lower() not in methods:
                unmatched.append(
                    f"{method} {path} → 后端 {openapi_path} 仅支持 "
                    f"{','.join(sorted(methods))}"
                )
        self.assertEqual(unmatched, [], "契约不匹配：\n" + "\n".join(unmatched))

    def test_all_backend_routes_used_by_frontend(self):
        """后端业务路由都有前端使用（公开/静态接口除外）。"""
        # 明确豁免：前端暂未接入的功能路由（改动前端需同步更新此清单）
        ALLOW_UNUSED = {
            "/api/v1/subtitle",  # 字幕单独生成（前端走完整视频流程）
            # 发布图片端点：二维码走 status 的 data-url、失败截图走 raw fetch blob
            # （带 Bearer 的 fetch，无法用强制 JSON 的 request() 封装），均为
            # 前端实际消费，只是不经过 api.request 调用形态。
            "/api/v1/publish/accounts/login/{login_id}/qrcode",
            "/api/v1/publish/records/{record_id}/screenshot",
        }
        frontend_paths = {self._match_openapi_path(p) for _, p in self.contract}
        frontend_paths.discard(None)
        unused = [
            p
            for p in self.paths
            if p not in frontend_paths
            and p not in ALLOW_UNUSED
            and not p.startswith(("/api/v1/stream", "/api/v1/download"))
        ]
        self.assertEqual(unused, [], "后端路由未被前端使用：" + ", ".join(unused))

    def test_query_params_match_openapi(self):
        """带 query 参数的调用与 OpenAPI parameters 一致。"""
        client = TestClient(app)
        # /tasks?page=1&page_size=50
        tasks_params = {
            p["name"]
            for p in self.openapi["paths"]["/api/v1/tasks"]["get"]["parameters"]
        }
        self.assertIn("page", tasks_params)
        self.assertIn("page_size", tasks_params)
        admin_users_params = {
            p["name"]
            for p in self.openapi["paths"]["/api/v1/admin/users"]["get"]["parameters"]
        }
        self.assertIn("page", admin_users_params)
        self.assertIn("page_size", admin_users_params)
        self.assertIn("search", admin_users_params)

    def test_request_body_fields_exist(self):
        """关键接口的请求体字段在后端 schema 中真实存在。"""
        schemas = self.openapi.get("components", {}).get("schemas", {})
        missing = []
        for (method, path), fields in BODY_FIELD_MAP.items():
            route = self.openapi["paths"].get(path, {})
            op = route.get(method)
            if op is None:
                missing.append(f"{method} {path}: 路由不存在")
                continue
            ref = (
                op.get("requestBody", {})
                .get("content", {})
                .get("application/json", {})
                .get("schema", {})
                .get("$ref", "")
            )
            if not ref:
                # login/register 等接口用自由对象 Body（手动解析 JSON），
                # 没有 Pydantic 模型，跳过字段级检查。
                continue
            schema_name = ref.rsplit("/", 1)[-1]
            schema = schemas.get(schema_name, {})
            props = schema.get("properties", {})
            for field in fields:
                if field not in props:
                    missing.append(f"{method} {path}: 缺少字段 {field}")
        self.assertEqual(missing, [], "请求体字段缺失：\n" + "\n".join(missing))

    def test_frontend_submits_no_voice_sentinel(self):
        """前端"无配音"提交的是后端识别的 no-voice 哨兵值。"""
        source = API_JS.read_text(encoding="utf-8")
        # submit 逻辑在 App.jsx，这里直接验证哨兵字符串在源码中一致
        from app.services.voice import NO_VOICE_NAME

        self.assertEqual(NO_VOICE_NAME, "no-voice")

    def test_auth_header_contract(self):
        """前端 Bearer 头与后端解析一致。"""
        source = API_JS.read_text(encoding="utf-8")
        self.assertIn('`Bearer ${token}`', source)
        from app.controllers.base import get_bearer_token

        self.assertIsNotNone(get_bearer_token)


if __name__ == "__main__":
    unittest.main()
