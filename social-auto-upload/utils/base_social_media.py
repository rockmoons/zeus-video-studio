import os
from pathlib import Path
from typing import List

from conf import BASE_DIR

SOCIAL_MEDIA_DOUYIN = "douyin"
SOCIAL_MEDIA_TENCENT = "tencent"
SOCIAL_MEDIA_TIKTOK = "tiktok"
SOCIAL_MEDIA_BILIBILI = "bilibili"
SOCIAL_MEDIA_KUAISHOU = "kuaishou"


def get_supported_social_media() -> List[str]:
    return [SOCIAL_MEDIA_DOUYIN, SOCIAL_MEDIA_TENCENT, SOCIAL_MEDIA_TIKTOK, SOCIAL_MEDIA_KUAISHOU]


def get_cli_action() -> List[str]:
    return ["upload", "login", "watch"]


async def set_init_script(context):
    # 集成修复：2024-06 版 stealth.min.js 已被抖音反爬识别——注入后导航必然
    # net::ERR_CONNECTION_CLOSED（连接层被拒）。默认不再注入（内置 chromium
    # 无 stealth 可正常访问创作者中心）；如需恢复旧 stealth 行为，设置
    # 环境变量 SAU_STEALTH_ENABLED=1。
    if os.environ.get("SAU_STEALTH_ENABLED", "0") == "1":
        stealth_js_path = Path(BASE_DIR / "utils/stealth.min.js")
        await context.add_init_script(path=stealth_js_path)
    return context
