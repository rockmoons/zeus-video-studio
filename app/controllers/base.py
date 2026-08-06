from uuid import uuid4

from fastapi import Request

from app.config import config
from app.models.exception import HttpException


def get_task_id(request: Request):
    task_id = request.headers.get("x-task-id")
    if not task_id:
        task_id = uuid4()
    return str(task_id)


def get_bearer_token(request: Request) -> str | None:
    """从 Authorization: Bearer <token> 头提取 token。"""
    authorization = request.headers.get("authorization", "")
    if not authorization.lower().startswith("bearer "):
        return None
    return authorization[7:].strip() or None


def verify_token(request: Request):
    """API 鉴权依赖：Bearer Token → SQLite 用户；未认证请求抛出 401。

    校验成功后把用户对象挂到 ``request.state.user``，供接口做归属判断。
    登录/注册接口不挂此依赖。
    """
    # 兼容测试与其它调用方传入的无 state 对象。
    if not hasattr(request, "state"):
        import types

        request.state = types.SimpleNamespace()

    user = None
    token = get_bearer_token(request)

    from app.services import auth

    if token:
        user = auth.verify_api_token(token)

    if user is not None:
        request.state.user = user

    if user is None:
        request_id = get_task_id(request)
        request_url = request.url
        user_agent = request.headers.get("user-agent")
        raise HttpException(
            task_id=request_id,
            status_code=401,
            message=f"invalid token: {request_url}, {user_agent}",
        )


def user_config_scope(request: Request):
    """为已认证请求设置用户配置覆盖层，请求结束自动清理。

    作为全局依赖注册在 app 层，未认证请求（登录/注册等）不设置覆盖层。
    """
    user = getattr(request.state, "user", None)
    if user is None:
        # app 级依赖先于路由级 verify_token 执行，这里自行解析 Bearer
        # token，保证配置读写类接口（/settings/config 等）能拿到当前用户。
        token = get_bearer_token(request)
        if token:
            from app.services import auth

            user = auth.verify_api_token(token)
    if user is not None:
        from app.config import config
        from app.services import database

        user_config = database.load_user_config(user.id)
        if user_config is None:
            if user.role == "admin":
                user_config = config.get_platform_config_copy()
            else:
                user_config = config.get_default_user_config()
            # 无已保存快照的用户（新用户 / 从未保存过的管理员）：抖音 apikey
            # 与 Hifly API Token 视为未配置——纯用户级配置，不继承平台
            # config.toml 的占位值，每个用户必须保存自己的 key 才可使用。
            douyin_section = user_config.get("douyin")
            if isinstance(douyin_section, dict):
                douyin_section["apikey"] = ""
            app_section = user_config.get("app")
            if isinstance(app_section, dict):
                app_section["hifly_api_key"] = ""
        # 无论用户是否有保存过的快照，都要与平台全局配置做键级合并：
        # 平台级密钥（hifly_api_key 等）在 config.toml 中配置后，对所有用户
        # 始终可用，不能被新用户默认模板里的空值遮蔽。
        user_config = _merge_with_platform(user_config)
        config.set_user_config_override(user_config, user_id=user.id)
    try:
        yield
    finally:
        from app.config import config

        config.clear_user_config_override()


def _merge_with_platform(user_config: dict) -> dict:
    """用户配置快照与平台全局配置（config.toml）按 section 键级合并。

    用户快照中已有的键优先；空字符串/None 视为"未填写"，不遮蔽平台值
    （否则用户保存过一次设置后，平台级密钥会被空值顶掉）。快照缺失的
    section/键回退到平台全局值。

    例外（纯用户级配置，不继承平台值——谁的 key 谁计费，互不串用）：
    - ``douyin.apikey``：每个用户必须填写自己的 key，config.toml 里的值
      只作占位，不会带给任何用户。
    - ``app.hifly_api_key``：同上——Hifly 数字人 API Token 只使用用户
      自己保存的值，平台 config.toml 中配置的 key 不会下发给任何用户
      （含 admin），避免平台 key 被所有注册用户共享消耗。
    """
    import copy

    from app.config import config

    merged = copy.deepcopy(config.get_platform_config_copy())
    # 记录用户快照里自己保存的抖音 key（可能为空字符串）
    user_douyin_key = ""
    user_douyin = user_config.get("douyin")
    if isinstance(user_douyin, dict):
        raw = user_douyin.get("apikey")
        if isinstance(raw, str) and raw.strip():
            user_douyin_key = raw
    # 记录用户快照里自己保存的 Hifly key（可能为空字符串）
    user_hifly_key = ""
    user_app = user_config.get("app")
    if isinstance(user_app, dict):
        raw = user_app.get("hifly_api_key")
        if isinstance(raw, str) and raw.strip():
            user_hifly_key = raw
    for section, values in user_config.items():
        if isinstance(values, dict) and isinstance(merged.get(section), dict):
            for key, value in values.items():
                if value is None or (
                    isinstance(value, str) and not value.strip()
                ):
                    # 空值不遮蔽平台配置（如 hifly_api_key）。
                    continue
                merged[section][key] = value
        else:
            merged[section] = values
    # 强制：抖音 apikey 只保留用户自己保存的值（admin 从平台快照继承的
    # 也要清除，否则配置了平台 key 时所有用户都会偷偷使用）。
    merged.setdefault("douyin", {})["apikey"] = user_douyin_key
    # 强制：Hifly API Token 同样只保留用户自己保存的值——平台 config.toml
    # 中的 hifly_api_key 不下发给任何用户，每个用户（含 admin）必须填写
    # 自己的 key，避免平台 key 被所有注册用户共享消耗（谁填谁的、谁用谁的）。
    merged.setdefault("app", {})["hifly_api_key"] = user_hifly_key
    return merged
