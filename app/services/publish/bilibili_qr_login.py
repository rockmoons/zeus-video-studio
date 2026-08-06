# -*- coding: utf-8 -*-
"""B站 TV 端扫码登录协议（biliup 同款）：qrcode/auth_code + qrcode/poll。

为什么不用 Web 端扫码：Web poll 只给 refresh_token（无 access_token），
biliup 投稿前用 oauth2/info 校验 access_key → 空 access_key 报 -400。
TV 流返回完整 token_info（access_token + refresh_token），且 cookie 标记
platform=BiliTV —— 之后 `biliup renew` 也能正常续期，一次扫码长期有效。

签名算法与 biliup-rs AppKeyStore::BiliTV 完全一致：
md5(按 key 排序的 urlencoded 参数 + appsec)。
"""
import base64
import hashlib
import io
import json
import time
from pathlib import Path

import requests

APPKEY = "4409e2ce8ffd12b8"  # BiliTV
APPSEC = "59b43e04ad6965f34319062b478f83dd"

_AUTH_CODE_URL = "https://passport.bilibili.com/x/passport-tv-login/qrcode/auth_code"
_POLL_URL = "https://passport.bilibili.com/x/passport-tv-login/qrcode/poll"

# poll 状态码：0 成功 / 86039 已扫码未确认 / 86101 未扫码 / 86038 二维码失效
_CODE_EXPIRED = 86038

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
_HEADERS = {"User-Agent": _UA, "Referer": "https://www.bilibili.com/"}


def sign(form: dict) -> str:
    """B站 app 签名：按 key 排序拼接 + appsec 后 md5。"""
    qs = "&".join(f"{k}={v}" for k, v in sorted(form.items()))
    return hashlib.md5((qs + APPSEC).encode()).hexdigest()


def build_form(extra: dict | None = None) -> dict:
    form = {"appkey": APPKEY, "local_id": "0", "ts": int(time.time())}
    if extra:
        form.update(extra)
    form["sign"] = sign(form)
    return form


def generate_qrcode() -> tuple[str, str]:
    """获取 TV 端扫码凭据。返回 (auth_code, 二维码内容 URL)。"""
    r = requests.post(_AUTH_CODE_URL, data=build_form(), headers=_HEADERS, timeout=15)
    j = r.json()
    if j.get("code") != 0:
        raise RuntimeError(f"获取B站二维码失败: code={j.get('code')} {j.get('message')}")
    data = j["data"]
    return data["auth_code"], data["url"]


def render_qrcode_data_url(url: str) -> str:
    """把二维码内容渲染为 PNG data-url（前端 img 直接显示）。"""
    import qrcode

    buf = io.BytesIO()
    qrcode.make(url).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def poll_once(auth_code: str) -> tuple:
    """轮询一次扫码结果。

    返回 (status, payload)：
      (True, data)      登录成功，data 为 poll 响应 data（含 token_info / cookie_info）
      (None, None)      未扫码 / 已扫码未确认，继续等
      ("expired", None) 二维码失效，需重新生成
      (False, message)  失败
    """
    try:
        r = requests.post(
            _POLL_URL, data=build_form({"auth_code": auth_code}),
            headers=_HEADERS, timeout=15)
        j = r.json()
    except requests.RequestException as e:
        return False, f"轮询B站扫码状态失败: {e}"
    code = j.get("code")
    if code == 0:
        return True, j.get("data") or {}
    if code in (86039, 86101):  # 未确认 / 未扫码
        return None, None
    if code == _CODE_EXPIRED:
        return "expired", None
    return False, f"B站扫码失败: code={code} {j.get('message', '')}"


def _cookies_to_dict(raw) -> dict:
    """cookie 目录两种格式兼容：dict {name: value} 或 biliup 标准数组 [{name, value}]。"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, list):
        return {c.get("name", ""): c.get("value", "") for c in raw if isinstance(c, dict) and c.get("name")}
    return {}


def save_cookie_file(account_file: Path, data: dict) -> None:
    """按 biliup 可解析的 LoginInfo 结构写 cookie（platform=BiliTV）。

    保留旧文件已有的 web cookies（bili_jct 等）补缺，TV 返回的 cookies 优先。
    旧文件可能是 dict 或 biliup 重写后的数组格式，均需兼容。
    """
    old: dict = {}
    if Path(account_file).exists():
        try:
            old = json.loads(Path(account_file).read_text(encoding="utf-8"))
        except Exception:
            pass
    web_cookies = _cookies_to_dict(old.get("cookie_info", {}).get("cookies", {}) or {})
    tv_cookies = {c["name"]: c["value"] for c in data.get("cookie_info", {}).get("cookies", [])}
    merged = {**web_cookies, **tv_cookies}  # TV 优先，web 补缺

    tok = data.get("token_info") or {}
    uid = str(tok.get("mid") or merged.get("DedeUserID") or "0")
    payload = {
        "user_info": {"uid": int(uid) if str(uid).isdigit() else 0, "uname": ""},
        "cookie_info": {
            "cookies": {
                "SESSDATA": merged.get("SESSDATA", ""),
                "bili_jct": merged.get("bili_jct", ""),
                "DedeUserID": uid,
                "DedeUserID__ckMd5": merged.get("DedeUserID__ckMd5", ""),
                "sid": merged.get("sid", ""),
                "buvid3": merged.get("buvid3", ""),
                "b_nut": merged.get("b_nut", ""),
            },
            "refresh_token": tok.get("refresh_token", ""),
        },
        "login_info": {"userid": "", "password": ""},
        "sso": data.get("sso") or [],
        "token_info": {
            "access_token": tok.get("access_token", ""),
            "expires_in": tok.get("expires_in", 0),
            "mid": int(tok.get("mid") or 0),
            "refresh_token": tok.get("refresh_token", ""),
        },
        "platform": "BiliTV",
    }
    Path(account_file).parent.mkdir(parents=True, exist_ok=True)
    Path(account_file).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
