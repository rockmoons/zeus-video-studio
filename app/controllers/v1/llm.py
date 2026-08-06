from fastapi import Depends, Request

from app.controllers import base
from app.controllers.v1.base import new_router
from app.models.exception import HttpException
from app.models.schema import (
    VideoScriptRequest,
    VideoScriptResponse,
    VideoSocialMetadataRequest,
    VideoSocialMetadataResponse,
    VideoTermsRequest,
    VideoTermsResponse,
)
from app.services import hifly, llm
from app.utils import utils

# authentication dependency
# router = new_router(dependencies=[Depends(base.verify_token)])
router = new_router(dependencies=[Depends(base.verify_token)])


@router.get(
    "/digital-humans",
    summary="List available hifly digital humans",
    description=(
        "Returns the public digital human avatars from the hifly avatar/list API. "
        "Requires a configured hifly API token (config.toml [app] hifly_api_key)."
    ),
)
def list_digital_humans(request: Request):
    try:
        digital_humans = hifly.list_digital_humans()
    except hifly.HiflyError as exc:
        return utils.get_response(400, {"digital_humans": [], "error": str(exc)})
    return utils.get_response(200, {"digital_humans": digital_humans})


@router.get(
    "/script-prompts",
    summary="Get default script prompts",
)
def get_script_prompts(request: Request):
    from app.services.llm import DEFAULT_SCRIPT_SYSTEM_PROMPT
    response = {
        "default_system_prompt": DEFAULT_SCRIPT_SYSTEM_PROMPT,
    }
    return utils.get_response(200, response)


@router.post(
    "/scripts",
    response_model=VideoScriptResponse,
    summary="Create a script for the video",
)
def generate_video_script(request: Request, body: VideoScriptRequest):
    video_script = llm.generate_script(
        video_subject=body.video_subject,
        language=body.video_language,
        paragraph_number=body.paragraph_number,
        video_script_prompt=body.video_script_prompt,
        custom_system_prompt=body.custom_system_prompt,
    )
    # 服务层以 "Error: ..." 文本返回 LLM 失败（兼容 WebUI 历史约定），
    # API 层需要把它转成真正的错误响应，避免前端把错误文本当作文案。
    if isinstance(video_script, str) and video_script.startswith("Error:"):
        error_message = video_script.removeprefix("Error:").strip()
        raise HttpException("", status_code=400, message=error_message)
    response = {"video_script": video_script}
    return utils.get_response(200, response)


@router.post(
    "/terms",
    response_model=VideoTermsResponse,
    summary="Generate video terms based on the video script",
)
def generate_video_terms(request: Request, body: VideoTermsRequest):
    video_terms = llm.generate_terms(
        video_subject=body.video_subject,
        video_script=body.video_script,
        amount=body.amount,
        match_script_order=body.match_materials_to_script,
    )
    if not video_terms:
        raise HttpException(
            "", status_code=400, message="关键词生成失败，请检查大模型配置或稍后重试"
        )
    response = {"video_terms": video_terms}
    return utils.get_response(200, response)


@router.post(
    "/social-metadata",
    response_model=VideoSocialMetadataResponse,
    summary="Generate social publishing metadata",
)
def generate_video_social_metadata(
    request: Request, body: VideoSocialMetadataRequest
):
    metadata = llm.generate_social_metadata(
        video_subject=body.video_subject,
        video_script=body.video_script,
        language=body.language,
        platform=body.platform,
    )
    return utils.get_response(200, metadata)
