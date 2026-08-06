"""视频号（微信视频号）引擎 —— 浏览器扫码登录 + 视频发布。"""
from datetime import datetime

from sau_cli import (
    TencentVideoUploadRequest,
    check_tencent_account,
    upload_tencent_video,
)
from uploader.tencent_uploader.main import TENCENT_PUBLISH_STRATEGY_IMMEDIATE, TENCENT_PUBLISH_STRATEGY_SCHEDULED

from app.services.publish.engines.base import PlatformEngine, PublishRequest


class TencentEngine(PlatformEngine):
    platform = "tencent"
    display_name = "视频号"
    icon = "💬"
    supports_note = False

    async def login(self, account_name: str, qrcode_callback=None) -> dict:
        from sau_cli import resolve_account_file
        from uploader.tencent_uploader.main import tencent_setup

        account_file = resolve_account_file("tencent", account_name)
        return await tencent_setup(
            str(account_file), handle=True, return_detail=True,
            qrcode_callback=qrcode_callback, headless=True,
        )

    async def check(self, account_name: str) -> bool:
        return await check_tencent_account(account_name)

    async def upload_video(self, req: PublishRequest) -> dict:
        strategy = TENCENT_PUBLISH_STRATEGY_SCHEDULED if isinstance(req.publish_date, datetime) else TENCENT_PUBLISH_STRATEGY_IMMEDIATE
        request = TencentVideoUploadRequest(
            account_name=req.account,
            video_file=req.material_path,
            title=req.title,
            description=req.description,
            tags=req.tags,
            publish_date=req.publish_date,
            publish_strategy=strategy,
            headless=req.headless,
            thumbnail_file=req.thumbnail,
            # 视频号横封面位是 4:3（视频号动态封面）——用专用 4:3 适配图，缺省时
            # 引擎会回退到 portrait 文件；这里优先传 4:3 原生图
            thumbnail_landscape_file=req.thumbnail_43 or req.thumbnail_landscape,
            thumbnail_portrait_file=req.thumbnail_portrait,
            short_title=req.short_title,
            category=req.category,
            is_draft=req.is_draft,
        )
        await upload_tencent_video(request)
        return {"ok": True, "platform": "tencent", "account": req.account}
