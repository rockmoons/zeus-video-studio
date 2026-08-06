"""用户配置读写与连接测试接口（作用于当前认证用户的配置快照）。"""

import copy
import re
from typing import Any, Optional

from fastapi import Depends, Request
from pydantic import BaseModel

from app.config import config
from app.controllers import base
from app.controllers.v1.base import new_router
from app.services import hifly, llm
from app.utils import utils

router = new_router(dependencies=[Depends(base.verify_token)])

# 敏感字段名匹配：读取配置时打码，避免密钥明文暴露给前端。
_SENSITIVE_KEY_RE = re.compile(
    r"(api[_-]?key|secret|password|token|speech[_-]?key|account[_-]?id)", re.I
)

# 允许前端读写的配置 section（白名单，避免覆盖服务端专属字段）。
_ALLOWED_SECTIONS = (
    "app",
    "ui",
    "azure",
    "siliconflow",
    "elevenlabs",
    "chatterbox",
    "whisper",
    "proxy",
    "douyin",
    "publish",
)


def _mask_value(key: str, value: Any) -> Any:
    if _SENSITIVE_KEY_RE.search(key) and value:
        if isinstance(value, str):
            if len(value) <= 8:
                return "*" * len(value)
            return f"{value[:4]}****{value[-4:]}"
        if isinstance(value, (list, tuple)):
            return [_mask_value(key, v) for v in value]
        if isinstance(value, dict):
            return {k: _mask_value(k, v) for k, v in value.items()}
    return value


def _mask_dict(section: dict) -> dict:
    return {k: _mask_value(k, v) for k, v in section.items()}


class ConfigUpdateRequest(BaseModel):
    app: Optional[dict] = None
    ui: Optional[dict] = None
    azure: Optional[dict] = None
    siliconflow: Optional[dict] = None
    elevenlabs: Optional[dict] = None
    chatterbox: Optional[dict] = None
    whisper: Optional[dict] = None
    proxy: Optional[dict] = None
    douyin: Optional[dict] = None
    publish: Optional[dict] = None


class LlmTestRequest(BaseModel):
    provider: str = ""


@router.get(
    "/settings/config",
    summary="Get current user configuration (masked)",
    description=(
        "Returns the authenticated user's configuration snapshot with sensitive "
        "values (API keys / tokens) masked."
    ),
)
def get_user_settings(request: Request):
    override = config.get_user_config_override()
    if override is None:
        override = config.get_platform_config_copy()
    result = {}
    for section in _ALLOWED_SECTIONS:
        data = override.get(section)
        if isinstance(data, dict):
            result[section] = _mask_dict(data)
        elif data is not None:
            result[section] = data
    return utils.get_response(200, result)


@router.put(
    "/settings/config",
    summary="Update current user configuration",
    description=(
        "Merges the submitted sections/keys into the current user's config "
        "snapshot and persists to SQLite. Empty-string values are ignored so "
        "that leaving an API key blank keeps the existing value."
    ),
)
def put_user_settings(request: Request, body: ConfigUpdateRequest):
    override = config.get_user_config_override()
    if override is None:
        # 无用户覆盖层（不应出现，verify_token 之后 user_config_scope 总会
        # 建立覆盖层）时退化为平台配置快照，避免写入全局 config.toml。
        override = config.get_platform_config_copy()
        config.set_user_config_override(override, user_id=getattr(
            getattr(request, "state", None), "user", None
        ) and getattr(request.state, "user", None).id)
    for section in _ALLOWED_SECTIONS:
        updates = getattr(body, section)
        if not isinstance(updates, dict) or not updates:
            continue
        target = override.setdefault(section, {})
        if not isinstance(target, dict):
            target = {}
            override[section] = target
        for key, value in updates.items():
            # 空字符串/None 表示“保持原值”，避免误清空密钥。
            if value is None or value == "":
                continue
            # 打码回显值（如 abcd****wxyz）来自读取接口，视为未修改。
            if (
                isinstance(value, str)
                and "****" in value
                and _SENSITIVE_KEY_RE.search(key)
            ):
                continue
            target[key] = value
    config.save_config()
    # 发布设置变更后同步引擎 conf.py（chrome 路径 / 无头模式立即生效）。
    if isinstance(getattr(body, "publish", None), dict):
        publish_updates = body.publish
        if any(k in publish_updates for k in ("chrome_path", "headless")):
            try:
                from app.services.publish.config_bridge import sync_engine_conf
                sync_engine_conf(
                    chrome_path=str(publish_updates.get("chrome_path") or ""),
                    headless=bool(publish_updates.get("headless", True)),
                )
            except Exception:  # noqa: BLE001 - 引擎缺失等场景不影响设置保存
                pass
    return utils.get_response(200)


@router.post(
    "/settings/llm/test",
    summary="Test LLM provider connection",
)
def test_llm_connection(request: Request, body: LlmTestRequest):
    try:
        ok, error, elapsed = llm.test_connection(body.provider)
    except Exception as exc:  # noqa: BLE001 - 测试接口需要兜底返回错误信息
        return utils.get_response(
            400, {"ok": False, "error": str(exc), "elapsed": 0.0}
        )
    return utils.get_response(
        200,
        {"ok": ok, "error": error or "", "elapsed": elapsed},
    )


@router.post(
    "/settings/hifly/test",
    summary="Test hifly connection and return credits",
)
def test_hifly_connection(request: Request):
    try:
        credits = hifly.test_connection()
    except hifly.HiflyError as exc:
        return utils.get_response(
            400, {"ok": False, "error": str(exc), "credits": 0}
        )
    return utils.get_response(200, {"ok": True, "credits": credits})
