"""抖音引擎（浏览器扫码登录 + 视频发布）。"""
from datetime import datetime

from sau_cli import (
    DouyinVideoUploadRequest,
    check_douyin_account,
    upload_video,
)
from uploader.douyin_uploader.main import DOUYIN_PUBLISH_STRATEGY_IMMEDIATE, DOUYIN_PUBLISH_STRATEGY_SCHEDULED

from app.services.publish.engines.base import PlatformEngine, PublishRequest


class DouyinEngine(PlatformEngine):
    platform = "douyin"
    display_name = "抖音"
    icon = "🎵"
    supports_note = True

    async def login(self, account_name: str, qrcode_callback=None) -> dict:
        # 复刻 sau_cli.login_douyin_account 但透传 qrcode_callback。
        # 弹窗实验结论（2026-08-06）：headless=True 时二维码可正常提取显示，
        # 但扫码确认后页面不跳转、登录超时（"等待抖音扫码登录超时"）——
        # 抖音对无头浏览器有风控。因此登录保持真实窗口（headless=False）。
        # 发布上传仍走无头（配置 [publish] headless）。
        from sau_cli import resolve_account_file
        from uploader.douyin_uploader.main import douyin_setup

        account_file = resolve_account_file("douyin", account_name)
        return await douyin_setup(
            str(account_file), handle=True, return_detail=True,
            qrcode_callback=qrcode_callback, headless=False,
        )

    async def check(self, account_name: str) -> bool:
        return await check_douyin_account(account_name)

    async def upload_video(self, req: PublishRequest) -> dict:
        strategy = DOUYIN_PUBLISH_STRATEGY_SCHEDULED if isinstance(req.publish_date, datetime) else DOUYIN_PUBLISH_STRATEGY_IMMEDIATE
        request = DouyinVideoUploadRequest(
            account_name=req.account,
            video_file=req.material_path,
            title=req.title,
            description=req.description,
            tags=req.tags,
            publish_date=req.publish_date,
            publish_strategy=strategy,
            headless=req.headless,
            thumbnail_file=req.thumbnail,
            thumbnail_landscape_file=req.thumbnail_landscape,
            thumbnail_portrait_file=req.thumbnail_portrait,
            verify_code_file=req.verify_code_file,
        )
        await upload_video(request)
        return {"ok": True, "platform": "douyin", "account": req.account}
