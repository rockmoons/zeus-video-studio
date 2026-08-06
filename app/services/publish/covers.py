"""发布封面解析：三封面（竖 3:4 / 横 16:9 / 横 4:3）按平台规格适配 + 兜底链。

controller（立即发布）与 scheduler（定时发布）共用，避免两处逻辑漂移。
"""

from pathlib import Path

from app.services import cover as cover_service


def _cover_cache_key(rel: str) -> str:
    """适配缓存 key：原图相对路径（去扩展名）。"""
    return rel.rsplit(".", 1)[0].replace("/", "_") if rel else "none"


def resolve_publish_covers(
    user_id: int,
    cover_rel: str = "",
    landscape_rel: str = "",
    c43_rel: str = "",
    video_aspect: str = "9:16",
) -> dict:
    """解析发布封面：校验归属 → 按平台规格适配（带缓存）。

    返回 {"default": Path|None, "portrait": Path|None, "landscape": Path|None,
          "landscape_43": Path|None}：
    - portrait：3:4 竖封面（抖音/视频号竖封面 + 小红书/B站 主规格）
    - landscape：16:9（抖音横封面）
    - landscape_43：4:3（视频号横封面）
    - default：按视频比例选主规格（9:16 视频 → 3:4；横版视频 → 16:9）
    横封面缺省时按兜底链降级：4:3 ← 16:9 ← 竖版。
    路径不合法/不存在时抛 ValueError（调用方转 HTTP 错误或任务失败）。
    """
    if not (cover_rel or landscape_rel or c43_rel):
        return {"default": None, "portrait": None, "landscape": None, "landscape_43": None}

    def resolve(rel: str) -> Path | None:
        if not rel:
            return None
        src = cover_service.resolve_cover_path(user_id, rel)  # ValueError: 越权
        if not src.exists():
            raise ValueError("封面不存在，可能已被清理，请重新选择")
        return src

    portrait_src = resolve(cover_rel)
    landscape_src = resolve(landscape_rel) or portrait_src
    c43_src = resolve(c43_rel) or landscape_src or portrait_src

    portrait = cover_service.adapt_cover(
        portrait_src, "3:4", user_id, _cover_cache_key(cover_rel)) if portrait_src else None
    landscape = cover_service.adapt_cover(
        landscape_src, "16:9", user_id,
        _cover_cache_key(landscape_rel or cover_rel)) if landscape_src else None
    landscape_43 = cover_service.adapt_cover(
        c43_src, "4:3", user_id,
        _cover_cache_key(c43_rel or landscape_rel or cover_rel)) if c43_src else None

    default = portrait if str(video_aspect or "").startswith("9:16") else (landscape or portrait)
    return {
        "default": default,
        "portrait": portrait,
        "landscape": landscape,
        "landscape_43": landscape_43,
    }
