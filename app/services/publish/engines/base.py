"""平台引擎基类与统一发布请求结构（移植自 128 项目 backend/engines/base.py）。

与上游差异：
- 去掉模块级 sys.path 注入（由 app/services/publish/__init__ 在导入期完成）；
- 保留账号名校验与 cookie 路径防逃逸校验。
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from sau_cli import resolve_account_file  # noqa: E402


ACCOUNT_NAME_RE = re.compile(r"^[A-Za-z0-9_\-一-鿿]{1,64}$")


def validate_account_name(account_name: str) -> str:
    """校验会被用于 Cookie 文件名的账号别名。"""
    account_name = str(account_name or "").strip()
    if not ACCOUNT_NAME_RE.fullmatch(account_name):
        raise ValueError("账号名仅支持 1~64 位中文、字母、数字、下划线和短横线")
    return account_name


@dataclass
class PublishRequest:
    """统一发布请求（各引擎转换为平台自己的 Request）。"""
    platform: str
    account: str
    material_path: Path
    title: str = ""
    description: str = ""
    tags: list[str] = field(default_factory=list)
    publish_date: datetime | int = 0          # 0=立即；datetime=平台侧定时
    thumbnail: Path | None = None             # 通用封面（小红书/B站等单封面平台）
    thumbnail_landscape: Path | None = None   # 横版 16:9 封面（抖音横封面）
    thumbnail_portrait: Path | None = None    # 竖版 3:4 封面（抖音/视频号竖封面）
    thumbnail_43: Path | None = None          # 横版 4:3 封面（视频号横封面）
    cover_rel: str = ""                       # 封面素材相对路径（落库/used_at 用）
    cover_landscape_rel: str = ""             # 16:9 封面素材相对路径
    cover_43_rel: str = ""                    # 4:3 封面素材相对路径
    tid: int | None = None                    # bilibili 分区
    is_draft: bool = False                    # 视频号草稿
    short_title: str | None = None            # 视频号
    category: str | None = None               # 视频号
    headless: bool = True
    # 抖音短信验证码文件（多任务隔离，None 时引擎用默认 BASE_DIR/verify_code.txt）
    verify_code_file: Path | None = None


class PlatformEngine:
    platform: str = ""
    display_name: str = ""
    icon: str = ""
    supports_video: bool = True
    supports_note: bool = False
    supports_schedule: bool = True
    login_mode: str = "qrcode"                # qrcode / terminal / api

    # ---- 子类实现 ----
    async def login(self, account_name: str, qrcode_callback=None) -> dict:
        raise NotImplementedError

    async def check(self, account_name: str) -> bool:
        raise NotImplementedError

    async def upload_video(self, req: PublishRequest) -> dict:
        raise NotImplementedError

    async def upload_note(self, req: PublishRequest) -> dict:
        raise NotImplementedError

    # ---- 通用 ----
    def account_file(self, account_name: str) -> Path:
        account_name = validate_account_name(account_name)
        path = Path(resolve_account_file(self.platform, account_name)).resolve()
        cookie_dir = Path(resolve_account_file(self.platform, "_")).resolve().parent
        if path.parent != cookie_dir:
            raise ValueError("账号文件路径不合法")
        return path

    def account_exists(self, account_name: str) -> bool:
        return self.account_file(account_name).exists()

    def describe(self) -> dict:
        return {
            "platform": self.platform,
            "display_name": self.display_name,
            "icon": self.icon,
            "supports_video": self.supports_video,
            "supports_note": self.supports_note,
            "supports_schedule": self.supports_schedule,
            "login_mode": self.login_mode,
        }
