"""发布引擎配置桥接：把 [publish] 配置同步到 social-auto-upload/conf.py。

移植自 128 backend/api/settings.py 的 conf 回写逻辑：
- 引擎 conf.py 的 LOCAL_CHROME_PATH / LOCAL_CHROME_HEADLESS 被小红书/视频号等
  uploader 在启动浏览器时读取（抖音硬编码 channel="chromium"，不受影响）；
- 保存设置时回写 conf.py 并 importlib.reload(conf) 立即生效；
- 全局锁串行化写（多用户并发保存时避免写坏文件）。
"""

import importlib
import threading
from pathlib import Path

from loguru import logger

from app.services.publish import SAU_DIR

_conf_lock = threading.Lock()

_CONF_PATH = Path(SAU_DIR) / "conf.py"


def sync_engine_conf(chrome_path: str = "", headless: bool = True) -> bool:
    """把 chrome_path / headless 写入引擎 conf.py；引擎目录缺失时返回 False。"""
    if not _CONF_PATH.exists():
        logger.warning(f"引擎配置文件不存在: {_CONF_PATH}")
        return False
    with _conf_lock:
        try:
            lines = _CONF_PATH.read_text(encoding="utf-8").splitlines()
            out: list[str] = []
            replaced_path = replaced_headless = False
            for line in lines:
                if line.startswith("LOCAL_CHROME_PATH"):
                    if chrome_path:
                        out.append(f"LOCAL_CHROME_PATH = {chrome_path!r}")
                        replaced_path = True
                    else:
                        out.append(line)
                elif line.startswith("LOCAL_CHROME_HEADLESS"):
                    out.append(f"LOCAL_CHROME_HEADLESS = {bool(headless)!r}")
                    replaced_headless = True
                else:
                    out.append(line)
            if not replaced_path and chrome_path:
                out.append(f"LOCAL_CHROME_PATH = {chrome_path!r}")
            if not replaced_headless:
                out.append(f"LOCAL_CHROME_HEADLESS = {bool(headless)!r}")
            _CONF_PATH.write_text("\n".join(out) + "\n", encoding="utf-8")
            try:
                import conf  # 引擎路径已由 publish/__init__ 注入 sys.path
                importlib.reload(conf)
            except ImportError:
                pass  # 引擎尚未加载时跳过 reload，下次生效
            return True
        except Exception as e:
            logger.error(f"同步引擎配置失败: {e}")
            return False
