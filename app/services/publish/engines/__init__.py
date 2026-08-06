"""引擎注册表（不含公众号 —— 仅视频发布，与上游 128 的 5 引擎取舍）。"""
from app.services.publish.engines.base import PlatformEngine
from app.services.publish.engines.bilibili import BilibiliEngine
from app.services.publish.engines.douyin import DouyinEngine
from app.services.publish.engines.tencent import TencentEngine
from app.services.publish.engines.xhs import XiaohongshuEngine


def build_registry() -> dict[str, PlatformEngine]:
    return {
        "douyin": DouyinEngine(),
        "xiaohongshu": XiaohongshuEngine(),
        "tencent": TencentEngine(),
        "bilibili": BilibiliEngine(),
    }


REGISTRY: dict[str, PlatformEngine] = build_registry()

# B站分区（常用）
BILIBILI_TIDS = [
    {"id": 249, "name": "野生动物"},
    {"id": 1, "name": "动画"},
    {"id": 4, "name": "游戏"},
    {"id": 36, "name": "科技"},
    {"id": 17, "name": "生活"},
    {"id": 27, "name": "综合"},
    {"id": 129, "name": "知识"},
    {"id": 188, "name": "美食"},
    {"id": 95, "name": "数码"},
    {"id": 122, "name": "鬼畜"},
    {"id": 155, "name": "时尚"},
    {"id": 160, "name": "娱乐"},
    {"id": 130, "name": "影视"},
]
