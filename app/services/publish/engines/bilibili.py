"""B站引擎 —— 基于 biliup 二进制（subprocess 上传），登录需本地终端。

与上游差异：BV 号提取正则内联（不依赖 128 的 stats_fetcher 模块）。
所有 biliup 子进程调用均经 asyncio.to_thread 放入线程池 ——
subprocess.run 会阻塞事件循环，B站上传期间会导致整个 API 无响应。
"""
import asyncio
import re
import time
from datetime import datetime

from uploader.bilibili_uploader.runtime import run_biliup_command

from app.services.publish import bilibili_qr_login
from app.services.publish.engines.base import PlatformEngine, PublishRequest

_BVID_PATTERN = re.compile(r"BV[0-9A-Za-z]{10}")

# 扫码登录最长等待（二维码 3 分钟失效会自动刷新重试）
LOGIN_TIMEOUT_SECONDS = 180


def extract_bvid(text: str) -> str:
    """从 biliup 输出文本中提取 BV 号。"""
    m = _BVID_PATTERN.search(text or "")
    return m.group(0) if m else ""


class BilibiliEngine(PlatformEngine):
    platform = "bilibili"
    display_name = "B站"
    icon = "📺"
    supports_note = False
    login_mode = "qrcode"  # TV 端扫码协议（bilibili_qr_login），无需本地终端

    async def login(self, account_name: str, qrcode_callback=None) -> dict:
        """TV 端扫码登录：生成二维码 → qrcode_callback 供前端弹窗显示 → 轮询
        扫码结果 → 成功后写 biliup 格式 cookie（platform=BiliTV，token 可续期）。

        网络请求均走 to_thread，不阻塞事件循环（B站上传同理）。
        """
        account_file = self.account_file(account_name)
        try:
            auth_code, url = await asyncio.to_thread(bilibili_qr_login.generate_qrcode)
        except Exception as e:
            return {"success": False, "message": str(e)}
        if qrcode_callback:
            await qrcode_callback(
                {"image_data_url": bilibili_qr_login.render_qrcode_data_url(url)})

        deadline = time.time() + LOGIN_TIMEOUT_SECONDS
        while time.time() < deadline:
            status, payload = await asyncio.to_thread(
                bilibili_qr_login.poll_once, auth_code)
            if status is True:
                bilibili_qr_login.save_cookie_file(account_file, payload)
                return {"success": True, "message": "B站登录成功"}
            if status == "expired":
                # 二维码失效：重新生成并刷新前端显示的码
                try:
                    auth_code, url = await asyncio.to_thread(
                        bilibili_qr_login.generate_qrcode)
                except Exception as e:
                    return {"success": False, "message": str(e)}
                if qrcode_callback:
                    await qrcode_callback(
                        {"image_data_url": bilibili_qr_login.render_qrcode_data_url(url)})
            elif status is False:
                return {"success": False, "message": payload}
            await asyncio.sleep(2)
        return {"success": False, "message": "扫码超时（3分钟），请重新登录"}

    async def check(self, account_name: str) -> bool:
        from sau_cli import check_bilibili_account

        return await asyncio.to_thread(
            asyncio.run, check_bilibili_account(account_name))

    async def upload_video(self, req: PublishRequest) -> dict:
        if req.tid is None:
            raise ValueError("B站发布必须选择分区（tid）")
        account_file = self.account_file(req.account)
        if not account_file.exists():
            raise RuntimeError(
                f"Bilibili account file is missing: {account_file}. Run `sau bilibili login --account {req.account}` first.")

        arguments = [
            "-u", str(account_file), "upload", str(req.material_path),
            "--title", req.title, "--desc", req.description, "--tid", str(req.tid),
        ]
        if req.tags:
            arguments.extend(["--tag", ",".join(req.tags)])
        if req.thumbnail:
            arguments.extend(["--cover", str(req.thumbnail)])
        if isinstance(req.publish_date, datetime):
            arguments.extend(["--dtime", str(int(req.publish_date.timestamp()))])

        result = await asyncio.to_thread(run_biliup_command, arguments)
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout or "").strip() or "Bilibili upload failed")
        bvid = extract_bvid(result.stdout + (result.stderr or ""))
        return {"ok": True, "platform": "bilibili", "account": req.account, "bvid": bvid}
