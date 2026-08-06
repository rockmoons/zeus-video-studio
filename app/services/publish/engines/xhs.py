"""小红书引擎（浏览器扫码登录 + 视频发布）。

与上游差异（修复 128 自身 bug）：128 的 platform="xhs" 但 login/check 实际
使用 ``xiaohongshu_`` 前缀的 cookie 文件，导致 ``account_file()`` 指向错误的
文件（账号扫描会漏）。此处统一为 "xiaohongshu"。
"""
from datetime import datetime

from sau_cli import (
    XiaohongshuVideoUploadRequest,
    check_xiaohongshu_account,
    upload_xiaohongshu_video,
)
from uploader.xiaohongshu_uploader.main import XIAOHONGSHU_PUBLISH_STRATEGY_IMMEDIATE, XIAOHONGSHU_PUBLISH_STRATEGY_SCHEDULED

from app.services.publish.engines.base import PlatformEngine, PublishRequest


class XiaohongshuEngine(PlatformEngine):
    platform = "xiaohongshu"
    display_name = "小红书"
    icon = "📕"
    supports_note = True

    async def login(self, account_name: str, qrcode_callback=None) -> dict:
        from sau_cli import resolve_account_file
        from uploader.xiaohongshu_uploader.main import xiaohongshu_setup

        account_file = resolve_account_file("xiaohongshu", account_name)
        return await xiaohongshu_setup(
            str(account_file), handle=True, return_detail=True,
            qrcode_callback=qrcode_callback, headless=True,
        )

    async def check(self, account_name: str) -> bool:
        return await check_xiaohongshu_account(account_name)

    async def upload_video(self, req: PublishRequest) -> dict:
        strategy = XIAOHONGSHU_PUBLISH_STRATEGY_SCHEDULED if isinstance(req.publish_date, datetime) else XIAOHONGSHU_PUBLISH_STRATEGY_IMMEDIATE
        request = XiaohongshuVideoUploadRequest(
            account_name=req.account,
            video_file=req.material_path,
            title=req.title,
            description=req.description,
            tags=req.tags,
            publish_date=req.publish_date,
            publish_strategy=strategy,
            headless=req.headless,
            thumbnail_file=req.thumbnail,
        )
        await upload_xiaohongshu_video(request)
        return {"ok": True, "platform": "xiaohongshu", "account": req.account}
