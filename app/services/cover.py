"""AI 封面生成服务：rockmoons 生图 API 客户端 + 图片适配 + 素材库存储。

- API：https://api.rockmoons.com/blade-links/openapi/model/task（与抖音提取同平台，
  复用用户 [douyin] apikey）
- 流程：create（异步）→ poll（3s，上限 6 分钟）→ 下载 outputResult → 入库素材库
- 双通道：i2i 参考图支持 base64 data URI（已冒烟验证 create 接受）与 URL 两种
- 适配：Pillow 按平台规格中心裁剪 + 缩放；同时生成 320px 缩略图供网格加载
"""

import base64
import json
import os
import time
from pathlib import Path
from typing import Any

import requests
from loguru import logger

from app.services.publish import PROJECT_ROOT

API_BASE = "https://api.rockmoons.com/blade-links/openapi/model/task"
MODEL_ID = "317"  # GPT Image 2
TASK_TYPE = 2

# 平台封面规格（适配目标）
COVER_SPECS = {
    "3:4": (1080, 1440),
    "16:9": (1280, 720),
    "4:3": (1080, 810),
    "1:1": (1080, 1080),
}
# 生成时可用的比例（传给 API 的 aspectRatio）
GENERATABLE_ASPECTS = ("auto", "3:4", "16:9", "4:3", "1:1", "9:16")

_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


def covers_root() -> Path:
    return PROJECT_ROOT / "storage" / "publish" / "covers"


def reference_root() -> Path:
    return PROJECT_ROOT / "storage" / "publish" / "reference"


def user_covers_dir(user_id: int) -> Path:
    return covers_root() / str(user_id)


def user_reference_dir(user_id: int) -> Path:
    return reference_root() / str(user_id)


def _response_data(response: requests.Response) -> Any:
    try:
        payload = response.json()
    except ValueError:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:200]}") from None
    if not response.ok or not payload.get("success", False):
        message = payload.get("msg") or payload.get("message") or response.text[:200]
        raise RuntimeError(f"生图 API 调用失败 (HTTP {response.status_code}): {message}")
    return payload.get("data")


def create_cover_task(
    api_key: str, mode: str, prompt: str, aspect: str,
    batch_count: int = 4, ref_images: list[str] | None = None,
) -> str:
    """创建生图任务（异步），返回 task_id。ref_images 支持 data URI 或 URL。"""
    if mode not in ("t2i", "i2i"):
        raise ValueError(f"不支持的生成模式: {mode}")
    if aspect not in GENERATABLE_ASPECTS:
        raise ValueError(f"不支持的比例: {aspect}")
    input_params: dict = {
        "generation_mode": mode,
        "prompt": prompt,
        "aspectRatio": aspect,
        "batchCount": str(max(1, min(8, int(batch_count)))),
        "quality": "auto",
    }
    if mode == "i2i" and ref_images:
        input_params["image_url"] = ref_images[0]
        if len(ref_images) > 1:
            input_params["image_urls"] = ref_images
    body = {"modelId": MODEL_ID, "taskType": TASK_TYPE, "inputParams": input_params}
    resp = requests.post(
        f"{API_BASE}/create", headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
        json=body, timeout=30,
    )
    task_id = _response_data(resp)
    if not isinstance(task_id, str) or not task_id:
        raise RuntimeError("生图任务创建失败：未返回任务 ID")
    logger.info(f"封面任务创建成功: taskId={task_id}")
    return task_id


def poll_cover_task(api_key: str, task_id: str, timeout_seconds: int = 360) -> list[str]:
    """轮询生图结果，返回图片 URL 列表；超时抛 RuntimeError。"""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        resp = requests.get(
            f"{API_BASE}/result", headers={"X-API-KEY": api_key},
            params={"taskId": task_id}, timeout=30,
        )
        data = _response_data(resp)
        status = data.get("taskStatus")
        logger.info(
            f"封面任务轮询: taskId={task_id} status={status} "
            f"output={str(data.get('outputResult'))[:200]} err={data.get('errorMessage')}"
        )
        if status == 2:
            return parse_output_result(data.get("outputResult"))
        if status == 3:
            raise RuntimeError(str(data.get("errorMessage") or "生图失败"))
        time.sleep(3)
    raise RuntimeError("生图超时（6 分钟），请重试")


def parse_output_result(raw: Any) -> list[str]:
    """兼容 outputResult 三种形态：JSON 字符串（冒烟验证的形态）/ 数组 / 纯字符串 URL。"""
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(u) for u in raw if u]
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return [raw] if raw.startswith("http") else []
        return parse_output_result(parsed)
    return []


def download_images(urls: list[str], dest_dir: Path, filename: str | None = None) -> list[Path]:
    """下载图片到目录（UA/Referer + 重试 2 次；扩展名按 Content-Type 判定）。

    失败原因以 ERROR 级别记录（URL + HTTP 状态/异常），便于定位下载问题。
    filename：单张下载时指定文件名（槽位逐张生成用，避免互相覆盖）；
    多张 URL 时忽略 filename 用 cover_{n} 序号。
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    for i, url in enumerate(urls):
        if filename and len(urls) == 1:
            target = dest_dir / filename
        else:
            target = dest_dir / f"cover_{i + 1}.png"
        ok = False
        for attempt in range(3):
            try:
                resp = requests.get(
                    url, headers={**_HEADERS, "Referer": API_BASE}, timeout=30)
                if resp.ok:
                    ctype = resp.headers.get("Content-Type", "")
                    if "jpeg" in ctype or "jpg" in ctype:
                        target = target.with_suffix(".jpg")
                    elif "webp" in ctype:
                        target = target.with_suffix(".webp")
                    target.write_bytes(resp.content)
                    saved.append(target)
                    ok = True
                    break
                logger.error(f"封面下载 HTTP {resp.status_code}: {url[:150]}")
            except Exception as exc:  # noqa: BLE001 - 下载重试兜底
                if attempt == 2:
                    logger.error(f"封面下载异常: {url[:150]} {exc}")
        if not ok:
            logger.error(f"封面下载最终失败: {url[:150]}")
    return saved


def adapt_cover(src: Path, spec: str, user_id: int, cache_key: str) -> Path:
    """按规格中心裁剪 + 缩放，结果缓存到 covers/{user}/adapted/（同源同规格只裁一次）。"""
    if spec not in COVER_SPECS:
        raise ValueError(f"不支持的适配规格: {spec}")
    width, height = COVER_SPECS[spec]
    cache_dir = user_covers_dir(user_id) / "adapted"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / f"{cache_key}_{spec.replace(':', 'x')}.png"
    if cached.exists():
        return cached
    from PIL import Image

    with Image.open(src) as im:
        im = im.convert("RGB")
        tw, th = im.size
        target_ratio = width / height
        src_ratio = tw / th
        if src_ratio > target_ratio:
            # 源更宽：裁左右
            new_w = int(th * target_ratio)
            left = (tw - new_w) // 2
            im = im.crop((left, 0, left + new_w, th))
        else:
            # 源更高：裁上下
            new_h = int(tw / target_ratio)
            top = (th - new_h) // 2
            im = im.crop((0, top, tw, top + new_h))
        im = im.resize((width, height), Image.LANCZOS)
        im.save(cached, "PNG")
    return cached


def make_thumb(src: Path, user_id: int, width: int = 320) -> Path:
    """生成缩略图（网格/候选图用，避免加载原图卡顿）。

    文件名带上级目录（任务 id），避免不同任务的同名原图（cover_1.png）
    共用缓存导致缩略图串图。
    """
    thumb_dir = user_covers_dir(user_id) / "thumbs"
    thumb_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"{src.parent.name}_" if src.parent.name and src.parent.name not in ("thumbs", "adapted") else ""
    thumb = thumb_dir / f"{prefix}{src.stem}_w{width}{src.suffix}"
    if thumb.exists():
        return thumb
    from PIL import Image

    with Image.open(src) as im:
        im = im.convert("RGB")
        ratio = width / im.size[0]
        im = im.resize((width, max(1, int(im.size[1] * ratio))), Image.LANCZOS)
        im.save(thumb, "PNG")
    return thumb


def ref_images_to_data_uris(paths: list[str]) -> list[str]:
    """本地参考图 → base64 data URI（rockmoons 服务器可直接解析，无需公网 URL）。"""
    uris: list[str] = []
    for p in paths:
        path = Path(p)
        if not path.exists():
            continue
        suffix = path.suffix.lower().lstrip(".") or "png"
        if suffix == "jpg":
            suffix = "jpeg"
        if suffix not in ("png", "jpeg", "webp"):
            continue
        b64 = base64.b64encode(path.read_bytes()).decode()
        uris.append(f"data:image/{suffix};base64,{b64}")
    return uris


def relative_cover_path(user_id: int, absolute: Path) -> str:
    """把 covers 目录内绝对路径转相对（用于发布请求/素材库记录）。"""
    root = user_covers_dir(user_id).resolve()
    return str(Path(absolute).resolve().relative_to(root)).replace("\\", "/")


def resolve_cover_path(user_id: int, rel: str) -> Path:
    """相对路径 → 绝对路径（校验必须位于当前用户 covers 目录内，防越权）。"""
    root = user_covers_dir(user_id).resolve()
    resolved = (root / rel).resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError("封面路径不合法")
    return resolved


def cleanup_user_covers(user_id: int) -> None:
    """删除用户全部封面/参考图文件（admin 删用户时调用）。"""
    for directory in (user_covers_dir(user_id), user_reference_dir(user_id)):
        try:
            import shutil
            if directory.exists():
                shutil.rmtree(directory, ignore_errors=True)
        except OSError:
            pass


def remove_asset_files(user_id: int, asset_path: str, thumb_path: str = "") -> None:
    """删除素材的三类文件：原图 + 缩略图 + 适配缓存。"""
    try:
        root = user_covers_dir(user_id).resolve()
        for rel in (asset_path, thumb_path):
            if not rel:
                continue
            p = (root / rel).resolve()
            if root in p.parents and p.exists():
                p.unlink()
        # 适配缓存：按原图文件名前缀清理
        adapted_dir = root / "adapted"
        if adapted_dir.exists():
            stem = Path(asset_path).stem
            for f in adapted_dir.glob(f"{stem}_*.png"):
                f.unlink()
    except OSError:
        pass
