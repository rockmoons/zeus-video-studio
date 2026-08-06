"""短视频平台发布服务（本地浏览器引擎 social-auto-upload）。

引擎目录必须在模块导入期注入 ``sys.path``（引擎内部使用相对包名 import，
如 ``from sau_cli import ...`` / ``from uploader.xxx import ...``），因此本包
必须在任何触发引擎 import 的模块之前被加载；这也是本包不对外暴露懒加载
入口的原因——`app/services/publish/` 被 import 即完成注入。

用户级隔离约定：
- 账号逻辑名 = ``{user_id[:8]}__{display}``，直接拼进 cookie 文件名
  （引擎 ``resolve_account_file`` 无感，零源码改动实现隔离）；
- 发布记录 / 定时任务 / 登录会话全部带 user_id，API 层按归属过滤；
- 抖音短信验证码文件按发布记录 id 隔离（``storage/publish/verify_{id}.txt``）。
"""

import os
import sys
from pathlib import Path

# 项目根（MoneyPrinterTurbo/）
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent

# 引擎目录：优先 [publish] sau_dir（相对项目根），可用环境变量覆盖。
SAU_DIR = os.environ.get(
    "SAU_ENGINE_DIR",
    str(PROJECT_ROOT / "social-auto-upload"),
)
if os.path.isdir(SAU_DIR) and SAU_DIR not in sys.path:
    sys.path.insert(0, SAU_DIR)

ENGINE_READY = os.path.isdir(SAU_DIR)

# 平台登录会话 / 发布任务模块（避免循环导入，按需在函数内 import）
