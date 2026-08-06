"""管理后台接口：用户管理、全局任务、统计与平台设置（仅管理员可调用）。"""

import shutil
from typing import Optional

from fastapi import Depends, Query, Request
from loguru import logger
from pydantic import BaseModel

from app.controllers import base
from app.controllers.v1.base import new_router
from app.models.exception import HttpException
from app.services import auth, database, state as sm
from app.utils import utils

router = new_router(dependencies=[Depends(base.verify_token)])


def _require_admin(request: Request) -> None:
    """管理员权限依赖：verify_token 之后执行，检查 request.state.user。"""
    user = getattr(request.state, "user", None)
    if user is None or user.role != "admin":
        raise HttpException(
            "", status_code=403, message="admin permission required"
        )


router.dependencies.append(Depends(_require_admin))


class AdminCreateUserRequest(BaseModel):
    username: str = ""
    password: str = ""
    role: str = "user"


class AdminUpdateUserRequest(BaseModel):
    is_active: Optional[bool] = None
    role: Optional[str] = None


class AdminResetPasswordRequest(BaseModel):
    password: str = ""


class AdminSettingsRequest(BaseModel):
    open_registration: bool = True


def _user_payload(user: auth.User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "role": user.role,
        "is_active": user.is_active,
        "created_at": user.created_at,
        "last_login_at": user.last_login_at,
    }


@router.get(
    "/admin/users",
    summary="List users (admin)",
)
def admin_list_users(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: str = "",
):
    users, total = auth.list_users(page, page_size, search)
    return utils.get_response(
        200, {"users": [_user_payload(u) for u in users], "total": total}
    )


@router.post(
    "/admin/users",
    summary="Create user (admin)",
)
def admin_create_user(request: Request, body: AdminCreateUserRequest):
    username = body.username.strip()
    if not username or not body.password:
        raise HttpException(
            "", status_code=400, message="username and password are required"
        )
    try:
        user = auth.register_user(username, body.password)
        if body.role and body.role != "user":
            auth.set_user_role(user.id, body.role)
    except auth.AuthError as exc:
        raise HttpException("", status_code=400, message=str(exc))
    return utils.get_response(200, {"user": _user_payload(user)})


@router.patch(
    "/admin/users/{user_id}",
    summary="Update user (admin)",
)
def admin_update_user(
    request: Request, user_id: int, body: AdminUpdateUserRequest
):
    # 管理员不能自我降级/禁用：一旦降级或禁用，将失去管理入口无法恢复。
    current = getattr(request.state, "user", None)
    if current is not None and current.id == user_id:
        if body.role == "user" or body.is_active is False:
            raise HttpException(
                "", status_code=400, message="cannot demote or disable yourself"
            )
    try:
        if body.is_active is not None:
            auth.set_user_active(user_id, body.is_active)
        if body.role is not None:
            auth.set_user_role(user_id, body.role)
    except auth.AuthError as exc:
        raise HttpException("", status_code=400, message=str(exc))
    return utils.get_response(200)


@router.delete(
    "/admin/users/{user_id}",
    summary="Delete user (admin)",
)
def admin_delete_user(request: Request, user_id: int):
    # 防止管理员删除自己导致系统失去管理入口。
    current = getattr(request.state, "user", None)
    if current is not None and current.id == user_id:
        raise HttpException(
            "", status_code=400, message="cannot delete yourself"
        )
    auth.delete_user(user_id)
    # 删除该用户的全部任务记录与磁盘产物（成片/封面/脚本），
    # 避免删除账号后遗留可被猜测路径访问的敏感文件。
    try:
        user_tasks, _ = sm.state.get_all_tasks(page=1, page_size=100000)
        for task in user_tasks:
            if task.get("user_id") != user_id:
                continue
            task_id = task.get("task_id") or task.get("id")
            if not task_id:
                continue
            sm.state.delete_task(task_id)
            try:
                shutil.rmtree(utils.task_dir(task_id), ignore_errors=True)
            except OSError:
                pass
    except Exception as exc:  # noqa: BLE001 - 清理失败不阻断用户删除
        logger.warning(
            f"failed to clean tasks of user {user_id}: {exc}"
        )
    # 清理发布记录与定时任务（发布是外发行为，记录随用户删除）。
    try:
        from app.services.publish import store as publish_store
        from app.services.publish.scheduler import scheduler_manager

        for s in publish_store.list_schedules(user_id=user_id):
            if s["status"] == "pending":
                scheduler_manager.cancel(s["id"])
        publish_store.delete_schedules_of_user(user_id)
        publish_store.delete_records_of_user(user_id)
    except Exception as exc:  # noqa: BLE001 - 清理失败不阻断用户删除
        logger.warning(f"failed to clean publish data of user {user_id}: {exc}")
    # 清理 AI 封面素材（cover_assets 记录 + 封面/参考图目录文件）。
    try:
        from app.services import cover as cover_service

        with database.db_session() as conn:
            conn.execute("DELETE FROM cover_assets WHERE user_id=?", (user_id,))
        cover_service.cleanup_user_covers(user_id)
    except Exception as exc:  # noqa: BLE001 - 清理失败不阻断用户删除
        logger.warning(f"failed to clean cover data of user {user_id}: {exc}")
    return utils.get_response(200)


@router.post(
    "/admin/users/{user_id}/reset-password",
    summary="Reset user password (admin)",
)
def admin_reset_password(
    request: Request, user_id: int, body: AdminResetPasswordRequest
):
    if not body.password:
        raise HttpException(
            "", status_code=400, message="password is required"
        )
    try:
        auth.reset_password(user_id, body.password)
    except auth.AuthError as exc:
        raise HttpException("", status_code=400, message=str(exc))
    return utils.get_response(200)


@router.get(
    "/admin/tasks",
    summary="List all tasks (admin)",
)
def admin_list_tasks(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    tasks, total = sm.state.get_all_tasks(page, page_size)
    return utils.get_response(200, {"tasks": tasks, "total": total})


@router.get(
    "/admin/stats",
    summary="Platform statistics (admin)",
)
def admin_stats(request: Request):
    _, total_users = auth.list_users(1, 1)
    tasks, total_tasks = sm.state.get_all_tasks(1, 1000)
    completed = sum(
        1
        for t in tasks
        if t.get("state") == 1 or t.get("progress", 0) >= 100
    )
    failed = sum(1 for t in tasks if t.get("state") == -1)
    processing = sum(
        1
        for t in tasks
        if t.get("state") == 4
        or (t.get("state") not in (-1, 1) and t.get("progress", 0) < 100)
    )
    success_rate = round(completed / max(completed + failed, 1) * 100)
    return utils.get_response(
        200,
        {
            "total_users": total_users,
            "total_tasks": total_tasks,
            "completed": completed,
            "failed": failed,
            "processing": processing,
            "success_rate": success_rate,
        },
    )


@router.get(
    "/admin/settings",
    summary="Get platform settings (admin)",
)
def admin_get_settings(request: Request):
    return utils.get_response(
        200,
        {"open_registration": database.is_open_registration()},
    )


@router.put(
    "/admin/settings",
    summary="Save platform settings (admin)",
)
def admin_put_settings(request: Request, body: AdminSettingsRequest):
    database.set_setting(
        database.OPEN_REGISTRATION_KEY,
        "1" if body.open_registration else "0",
    )
    return utils.get_response(200)
