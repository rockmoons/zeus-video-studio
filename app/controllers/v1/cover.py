"""AI 封面生成 API：提示词生成、生图任务、参考图上传、素材库管理。

全部端点要求 Bearer token；素材/任务按用户隔离。生图任务为异步
（POST /cover/generate 返回 task_id，轮询 GET /cover/tasks/{id}）。
"""

import copy
import time
import uuid
from pathlib import Path

from fastapi import Depends, File, Query, Request, UploadFile

from app.controllers import base
from app.controllers.v1.base import new_router
from app.models.exception import HttpException
from app.models.schema import CoverGenerateRequest, CoverPromptRequest
from app.services import cover, llm
from app.services.cover_tasks import cover_task_manager
from app.utils import utils

router = new_router(dependencies=[Depends(base.verify_token)])

_REF_IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp"}
_REF_IMAGE_MAX_MB = 10


def _request_user_id(request: Request) -> int | None:
    user = getattr(getattr(request, "state", None), "user", None)
    return getattr(user, "id", None)


def _user_config_snapshot() -> dict | None:
    """捕获当前请求线程的用户配置快照，随任务传给后台线程。

    生图依赖用户自己的 douyin apikey；后台线程不能访问请求上下文，
    提交时固化（与抖音提取/视频生成任务的配置隔离机制一致）。
    """
    from app.config import config as app_config

    current_override = app_config.get_user_config_override()
    if current_override:
        return copy.deepcopy(current_override)
    return None


def _ensure_cover_task(request: Request, task_id: str):
    task = cover_task_manager.get(task_id)
    if task is None:
        raise HttpException("", status_code=404, message="封面任务不存在或已过期")
    if task.user_id != _request_user_id(request):
        raise HttpException("", status_code=404, message="封面任务不存在或已过期")
    return task


@router.post("/cover/prompt", summary="Generate AI cover prompt (editable)")
def generate_cover_prompt(request: Request, body: CoverPromptRequest):
    prompt = llm.generate_cover_prompt(
        video_subject=body.subject, video_script=body.script or "", style=body.style or "")
    return utils.get_response(200, {"prompt": prompt})


@router.post("/cover/generate", summary="Start AI cover generation task (async)")
def start_cover_generate(request: Request, body: CoverGenerateRequest):
    user_id = _request_user_id(request)
    # 校验参考图归属：同时接受 reference 目录（上传的参考图）和
    # covers 目录（素材库里的已生成封面，可复用为图生图参考），
    # 任一目录下存在且归属当前用户即通过；文生图模式忽略参考图
    # （前端可能残留已失效的参考图队列，t2i 不受影响）
    ref_paths: list[str] = []
    if body.mode == "i2i":
        for rel in (body.ref_images or []):
            candidates: list[Path] = []
            ref_dir = cover.user_reference_dir(user_id)
            ref = (ref_dir / str(rel)).resolve()
            if ref_dir.resolve() in ref.parents:
                candidates.append(ref)
            covers_dir = cover.user_covers_dir(user_id)
            ref2 = (covers_dir / str(rel)).resolve()
            if covers_dir.resolve() in ref2.parents:
                candidates.append(ref2)
            resolved = next((p for p in candidates if p.exists()), None)
            if resolved is None:
                raise HttpException("", status_code=400, message="参考图不存在，可能已被删除")
            ref_paths.append(str(resolved))
    if body.mode == "i2i" and not ref_paths:
        raise HttpException("", status_code=400, message="图生图模式需要先上传参考图")
    try:
        task_id = cover_task_manager.start(
            user_id=user_id, gen_task_id=body.gen_task_id or "",
            mode=body.mode, prompt=body.prompt.strip()[:1000],
            aspect=body.aspect, aspects=body.aspects or None,
            ref_paths=ref_paths, source_title=body.source_title or "",
            config_snapshot=_user_config_snapshot(),
        )
    except RuntimeError as e:
        raise HttpException("", status_code=400, message=str(e))
    return utils.get_response(200, {"task_id": task_id})


@router.get("/cover/tasks/{task_id}", summary="Poll cover generation task")
def get_cover_task(request: Request, task_id: str):
    task = _ensure_cover_task(request, task_id)
    return utils.get_response(200, {
        "task_id": task.task_id,
        "status": task.status,
        "stage": task.stage,
        "progress": task.progress,
        "message": task.message,
        "error": task.error,
        "aspects": task.aspects,
        "slots": task.slots,
        "candidates": task.candidates,
    })


@router.post("/cover/reference", summary="Upload reference image for i2i")
async def upload_cover_reference(request: Request, file: UploadFile = File(...)):
    user_id = _request_user_id(request)
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in _REF_IMAGE_TYPES:
        raise HttpException("", status_code=400, message="参考图仅支持 jpg/png/webp")
    content = await file.read()
    if len(content) > _REF_IMAGE_MAX_MB * 1024 * 1024:
        raise HttpException("", status_code=400, message=f"参考图不能超过 {_REF_IMAGE_MAX_MB}MB")
    # 魔数兜底校验：扩展名可被改名绕过，文件头签名不可伪造常见图片格式
    from app.utils import file_security

    detected = file_security.detect_media_type(content[:16])
    if detected == "jpeg":
        detected = "jpg"
    if detected not in {"jpg", "png", "webp"}:
        raise HttpException("", status_code=400, message="参考图内容不是有效的 jpg/png/webp 图片")
    directory = cover.user_reference_dir(user_id)
    directory.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex[:10]}{suffix}"
    (directory / name).write_bytes(content)
    return utils.get_response(200, {
        "path": name,
        "url": f"/cover_refs/{user_id}/{name}",
    })


@router.get("/cover/assets", summary="List my cover assets (library)")
def list_cover_assets(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    kind: str | None = Query(default=None, max_length=20),
):
    user_id = _request_user_id(request)
    # 发布中引用的封面路径（竖版/16:9/4:3 三张都保护）
    with utils_db_session() as conn:
        protected = set()
        for row in conn.execute(
            """SELECT cover_path, cover_landscape_path, cover_43_path FROM publish_records
               WHERE user_id=? AND status IN ('pending','running')""",
            (user_id,),
        ):
            for col in ("cover_path", "cover_landscape_path", "cover_43_path"):
                val = row[col]
                if val:
                    protected.add(val)
        where = "user_id=?"
        args: list = [user_id]
        if kind in ("cover", "reference"):
            where += " AND kind=?"
            args.append(kind)
        total = conn.execute(f"SELECT COUNT(*) FROM cover_assets WHERE {where}", args).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM cover_assets WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            args + [page_size, (max(1, page) - 1) * page_size],
        ).fetchall()
    assets = []
    orphan_ids = []
    for r in rows:
        root = cover.user_covers_dir(user_id)
        abs_path = (root / r["path"]).resolve()
        thumb_rel = r["thumb_path"] or ""
        if not abs_path.exists():
            orphan_ids.append(r["id"])
            continue
        assets.append({
            "id": r["id"], "kind": r["kind"], "path": r["path"],
            "thumb_url": f"/cover_covers/{user_id}/{thumb_rel}" if thumb_rel else f"/cover_covers/{user_id}/{r['path']}",
            "url": f"/cover_covers/{user_id}/{r['path']}",
            "prompt": r["prompt"], "mode": r["mode"], "aspect": r["aspect"],
            "source_title": r["source_title"], "created_at": r["created_at"],
            "in_use": r["path"] in protected,
        })
    if orphan_ids:
        with utils_db_session() as conn:
            conn.executemany("DELETE FROM cover_assets WHERE id=?", [(i,) for i in orphan_ids])
    return utils.get_response(200, {"assets": assets, "total": total})


@router.delete("/cover/assets/{asset_id}", summary="Delete a cover asset")
def delete_cover_asset(request: Request, asset_id: int):
    user_id = _request_user_id(request)
    with utils_db_session() as conn:
        row = conn.execute(
            "SELECT * FROM cover_assets WHERE id=? AND user_id=?", (asset_id, user_id)).fetchone()
        if row is None:
            raise HttpException("", status_code=404, message="素材不存在")
        protected = conn.execute(
            """SELECT 1 FROM publish_records WHERE user_id=? AND status IN ('pending','running')
               AND (cover_path=? OR cover_landscape_path=? OR cover_43_path=?) LIMIT 1""",
            (user_id, row["path"], row["path"], row["path"]),
        ).fetchone()
        if protected:
            raise HttpException("", status_code=409, message="该封面正在发布中使用，无法删除")
        conn.execute("DELETE FROM cover_assets WHERE id=?", (asset_id,))
    cover.remove_asset_files(user_id, row["path"], row["thumb_path"] or "")
    return utils.get_response(200, {"deleted": True})


def utils_db_session():
    """轻量 db_session 包装（避免与 FastAPI 依赖命名混淆）。"""
    from app.services import database
    return database.db_session()
