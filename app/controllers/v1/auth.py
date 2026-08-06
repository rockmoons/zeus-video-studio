"""用户认证接口：注册、登录、登出、当前用户信息。"""

from fastapi import Depends, Request

from app.controllers import base
from app.controllers.base import get_bearer_token
from app.controllers.v1.base import new_router
from app.models.schema import BaseResponse
from app.services import auth, database
from app.utils import utils

router = new_router()

# IP 限流计数 key 前缀（阈值判定在 asgi.py 的 rate_limit_auth 中间件）
_IP_FAIL_PREFIX = "ip_fail:"


def _record_ip_result(request: Request, ok: bool) -> None:
    """登录/注册成功后清零该 IP 失败计数；失败则累加（配合中间件拦截）。"""
    ip = request.client.host if request.client else ""
    if not ip:
        return
    key = _IP_FAIL_PREFIX + ip
    if ok:
        database.set_setting(key, 0)
        return
    try:
        count = int(database.get_setting(key, 0) or 0) + 1
    except (TypeError, ValueError):
        count = 1
    database.set_setting(key, count)


def _user_payload(user: auth.User, token: str = "") -> dict:
    payload = {
        "id": user.id,
        "username": user.username,
        "role": user.role,
        "is_active": user.is_active,
        "must_change_password": user.must_change_password,
    }
    if token:
        payload["token"] = token
    return payload


@router.post(
    "/auth/register",
    response_model=BaseResponse,
    summary="Register a new user",
)
def register(request: Request, body: dict):
    if not database.is_open_registration():
        _record_ip_result(request, ok=False)
        return utils.get_response(400, {"error": "registration is disabled"})
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    try:
        user = auth.register_user(username, password)
    except auth.AuthError as exc:
        _record_ip_result(request, ok=False)
        return utils.get_response(400, {"error": str(exc)})
    _record_ip_result(request, ok=True)
    token = auth.create_api_token(user.id)
    return utils.get_response(200, _user_payload(user, token))


@router.post(
    "/auth/login",
    response_model=BaseResponse,
    summary="Login and obtain an API token",
)
def login(request: Request, body: dict):
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    try:
        user = auth.authenticate(username, password)
    except auth.AuthError as exc:
        _record_ip_result(request, ok=False)
        return utils.get_response(401, {"error": str(exc)})
    _record_ip_result(request, ok=True)
    token = auth.create_api_token(user.id)
    payload = _user_payload(user, token)
    # 引导管理员（admin/admin123）首次登录强制改密：由库字段驱动
    if user.must_change_password:
        payload["notice"] = (
            "当前仍在使用默认管理员密码（admin123），请立即修改密码。"
        )
    return utils.get_response(200, payload)


@router.post(
    "/auth/change-password",
    response_model=BaseResponse,
    summary="Change the current user's password (self-service)",
    dependencies=[Depends(base.verify_token)],
)
def change_password(request: Request, body: dict):
    user = getattr(request.state, "user", None)
    if user is None:
        return utils.get_response(401, {"error": "unauthorized"})
    old_password = str(body.get("old_password") or "")
    new_password = str(body.get("new_password") or "")
    try:
        auth.change_password(user.id, old_password, new_password)
    except auth.AuthError as exc:
        return utils.get_response(400, {"error": str(exc)})
    # 改密成功：旧 token 已吊销，签发新 token 继续当前会话
    new_token = auth.create_api_token(user.id)
    fresh = auth.get_user(user.id)
    payload = _user_payload(fresh, new_token)
    return utils.get_response(200, payload)


@router.post(
    "/auth/logout",
    response_model=BaseResponse,
    summary="Revoke the current API token",
    dependencies=[Depends(base.verify_token)],
)
def logout(request: Request):
    auth.revoke_api_token(get_bearer_token(request))
    return utils.get_response(200)


@router.get(
    "/auth/me",
    response_model=BaseResponse,
    summary="Get the current user",
    dependencies=[Depends(base.verify_token)],
)
def me(request: Request):
    user = getattr(request.state, "user", None)
    if user is None:
        return utils.get_response(401, {"error": "unauthorized"})
    return utils.get_response(200, _user_payload(user))
