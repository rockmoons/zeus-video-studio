import warnings
from enum import Enum
from typing import Any, List, Literal, Optional, Union

import pydantic
from pydantic import BaseModel, ConfigDict, Field

from app.config import config

# 忽略 Pydantic 的特定警告
warnings.filterwarnings(
    "ignore",
    category=UserWarning,
    message="Field name.*shadows an attribute in parent.*",
)


class VideoConcatMode(str, Enum):
    random = "random"
    sequential = "sequential"


class VideoTransitionMode(str, Enum):
    none = None
    shuffle = "Shuffle"
    fade_in = "FadeIn"
    fade_out = "FadeOut"
    slide_in = "SlideIn"
    slide_out = "SlideOut"
    zoom_in = "ZoomIn"
    zoom_out = "ZoomOut"


class VideoAspect(str, Enum):
    landscape = "16:9"
    portrait = "9:16"
    square = "1:1"

    def to_resolution(self):
        if self == VideoAspect.landscape:
            return 1920, 1080
        elif self == VideoAspect.portrait:
            return 1080, 1920
        elif self == VideoAspect.square:
            return 1080, 1080
        raise ValueError(f"unsupported video aspect: {self}")


class _Config:
    arbitrary_types_allowed = True


@pydantic.dataclasses.dataclass(config=_Config)
class MaterialInfo:
    provider: str = "pexels"
    url: str = ""
    duration: int = 0
    # 在线素材搜索会附带经过筛选的公开来源信息，供搜索缓存和任务记录复用。
    # 本地上传素材不需要填写；写入任务文件前仍会按字段白名单重新构造，
    # 避免外部请求传入的签名 URL、凭据或无关字段进入持久化数据。
    source_info: Optional[dict[str, Any]] = None


class VideoParams(BaseModel):
    """
    {
      "video_subject": "",
      "video_aspect": "横屏 16:9（西瓜视频）",
      "voice_name": "女生-晓晓",
      "bgm_name": "random",
      "font_name": "STHeitiMedium 黑体-中",
      "text_color": "#FFFFFF",
      "font_size": 60,
      "stroke_color": "#000000",
      "stroke_width": 1.5
    }
    """

    video_subject: str = Field(..., max_length=200)  # 主题超长输入会放大后续 LLM/素材开销
    video_script: str = Field(default="", max_length=20000)  # 文案（hifly tts 限制 10000 字）
    video_terms: Optional[str | list] = None  # Keywords used to generate the video
    video_aspect: Optional[VideoAspect] = VideoAspect.portrait.value
    video_concat_mode: Optional[VideoConcatMode] = VideoConcatMode.random.value
    video_transition_mode: Optional[VideoTransitionMode] = None
    video_clip_duration: int = Field(default=5, ge=1, le=60)
    video_clip_speed: Optional[float] = 1.0
    match_materials_to_script: bool = False
    video_count: int = Field(default=1, ge=1, le=20)

    video_source: Optional[str] = "pexels"
    video_materials: Optional[List[MaterialInfo]] = Field(
        default=None, max_length=50  # 单任务素材数量上限，防超大列表内存 DoS
    )

    # Hifly 数字人模式（video_source = "hifly"）参数。
    # audio 驱动复用现有 TTS 音频（create_by_audio）；tts 驱动使用 hifly 音色
    # 直接由文案驱动（create_by_tts）。
    digital_human_avatar: Optional[str] = Field(default="", max_length=200)  # 数字人标识，hifly 模式必填
    digital_human_title: Optional[str] = Field(default="", max_length=50)  # 作品名称，默认取 video_subject，≤20 字
    digital_human_aigc_flag: Optional[int] = Field(default=0, ge=0, le=2)  # 0 跟随个人中心 / 1 开启 / 2 关闭
    digital_human_video_start_msec: Optional[int] = Field(default=0, ge=0)  # 从指定毫秒开始驱动
    digital_human_raw_output: Optional[bool] = False  # True 原样输出，False 叠加字幕+BGM
    digital_human_drive: Optional[Literal["audio", "tts"]] = "audio"  # "audio" 音频驱动 | "tts" 文本驱动
    digital_human_voice: Optional[str] = Field(default="", max_length=200)  # hifly 音色 ID，tts 驱动必填
    digital_human_template: Optional[str] = Field(default="", max_length=200)  # 网感模板 ID（个人中心查看），填写则走 create_by_template
    digital_human_subtitle_show: Optional[bool] = True  # tts 驱动是否用 hifly 内置字幕
    digital_human_subtitle_font_name: Optional[str] = Field(default="", max_length=100)  # 内置字幕字体名称，如"抖音美好体"
    digital_human_subtitle_font_size: Optional[int] = Field(default=100, ge=20, le=200)  # 内置字幕字号
    digital_human_subtitle_primary_color: Optional[str] = Field(default="#FFFFFF", max_length=20)  # 内置字幕文字颜色
    digital_human_subtitle_outline_color: Optional[str] = Field(default="#000000", max_length=20)  # 内置字幕描边颜色
    digital_human_subtitle_width: Optional[int] = Field(default=600, ge=0, le=2000)  # 内置字幕区域宽度
    digital_human_subtitle_height: Optional[int] = Field(default=100, ge=0, le=1000)  # 内置字幕区域高度
    digital_human_subtitle_pos_x: Optional[int] = Field(default=60, ge=0, le=4000)  # 内置字幕区域左上角 X
    digital_human_subtitle_pos_y: Optional[int] = Field(default=900, ge=0, le=4000)  # 内置字幕区域左上角 Y

    custom_audio_file: Optional[str] = Field(default=None, max_length=500)  # Custom audio file path, will ignore TTS and can still use Whisper subtitles
    video_language: Optional[str] = Field(default="", max_length=50)  # auto detect

    voice_name: Optional[str] = Field(default="", max_length=200)
    voice_volume: Optional[float] = 1.0
    voice_rate: Optional[float] = 1.0
    bgm_type: Optional[str] = Field(default="random", max_length=50)
    bgm_file: Optional[str] = Field(default="", max_length=500)
    bgm_volume: Optional[float] = 0.2
    # 视频配乐供应商共用提示词，WebUI 新任务统一写入该字段。保留下面的
    # Sonilo 专用字段以兼容旧任务记录和现有 CLI 参数。
    video_music_prompt: str = Field(default="", max_length=2000)
    sonilo_bgm_prompt: str = Field(default="", max_length=2000)

    subtitle_enabled: Optional[bool] = True
    subtitle_renderer: Optional[str] = "moviepy"  # "moviepy" 经典渲染 | "vox" 纸艺风
    subtitle_position: Optional[str] = config.ui.get("subtitle_position", "bottom")  # top, bottom, center, custom
    custom_position: float = config.ui.get("custom_position", 70.0)
    font_name: Optional[str] = "STHeitiMedium.ttc"
    text_fore_color: Optional[str] = "#FFFFFF"
    text_background_color: Union[bool, str] = False
    rounded_subtitle_background: bool = False

    font_size: int = Field(default=60, ge=10, le=200)
    stroke_color: Optional[str] = "#000000"
    stroke_width: float = Field(default=1.5, ge=0, le=20)
    n_threads: Optional[int] = Field(default=2, ge=1, le=16)
    paragraph_number: int = Field(default=1, ge=1, le=10)
    video_script_prompt: str = Field(default="", max_length=2000)
    custom_system_prompt: str = Field(default="", max_length=8000)


class SubtitleRequest(BaseModel):
    video_script: str = Field(min_length=1)
    video_language: Optional[str] = ""
    voice_name: Optional[str] = "zh-CN-XiaoxiaoNeural-Female"
    voice_volume: Optional[float] = 1.0
    voice_rate: Optional[float] = 1.2
    bgm_type: Optional[str] = "random"
    bgm_file: Optional[str] = ""
    bgm_volume: Optional[float] = 0.2
    subtitle_position: Optional[str] = config.ui.get("subtitle_position", "bottom")
    subtitle_renderer: Optional[str] = "moviepy"
    font_name: Optional[str] = "STHeitiMedium.ttc"
    text_fore_color: Optional[str] = "#FFFFFF"
    text_background_color: Union[bool, str] = False
    rounded_subtitle_background: bool = False
    font_size: int = 60
    stroke_color: Optional[str] = "#000000"
    stroke_width: float = 1.5
    video_source: Optional[str] = "local"
    subtitle_enabled: Optional[bool] = True


class AudioRequest(BaseModel):
    video_script: str = Field(min_length=1)
    video_language: Optional[str] = ""
    voice_name: Optional[str] = "zh-CN-XiaoxiaoNeural-Female"
    voice_volume: Optional[float] = 1.0
    voice_rate: Optional[float] = 1.2
    bgm_type: Optional[str] = "random"
    bgm_file: Optional[str] = ""
    bgm_volume: Optional[float] = 0.2
    video_source: Optional[str] = "local"


class VideoScriptParams:
    """
    {
      "video_subject": "春天的花海",
      "video_language": "",
      "paragraph_number": 1,
      "video_script_prompt": "",
      "custom_system_prompt": ""
    }
    """

    video_subject: Optional[str] = "春天的花海"
    video_language: Optional[str] = ""
    paragraph_number: int = Field(default=1, ge=1, le=10)
    video_script_prompt: str = Field(default="", max_length=2000)
    custom_system_prompt: str = Field(default="", max_length=8000)


class VideoTermsParams:
    """
    {
      "video_subject": "",
      "video_script": "",
      "amount": 5,
      "match_materials_to_script": false
    }
    """

    video_subject: Optional[str] = "春天的花海"
    video_script: Optional[str] = (
        "春天的花海，如诗如画般展现在眼前。万物复苏的季节里，大地披上了一袭绚丽多彩的盛装。金黄的迎春、粉嫩的樱花、洁白的梨花、艳丽的郁金香……"
    )
    amount: Optional[int] = 5
    match_materials_to_script: bool = False


class VideoSocialMetadataParams:
    """
    {
      "video_subject": "A day in Shanghai",
      "video_script": "",
      "language": "auto",
      "platform": "tiktok"
    }
    """

    video_subject: Optional[str] = Field(default="A day in Shanghai", max_length=500)
    video_script: Optional[str] = Field(default="", max_length=8000)
    language: Optional[str] = Field(default="auto", max_length=64)
    platform: Optional[str] = Field(default="tiktok", max_length=64)


class BaseResponse(BaseModel):
    status: int = 200
    message: Optional[str] = "success"
    data: Any = None


class TaskVideoRequest(VideoParams, BaseModel):
    pass


class TaskQueryRequest(BaseModel):
    pass


class VideoScriptRequest(VideoScriptParams, BaseModel):
    pass


class VideoTermsRequest(VideoTermsParams, BaseModel):
    pass


class VideoSocialMetadataRequest(VideoSocialMetadataParams, BaseModel):
    pass


######################################################################################################
######################################################################################################
######################################################################################################
######################################################################################################
class TaskResponse(BaseResponse):
    class TaskResponseData(BaseModel):
        task_id: str

    data: TaskResponseData

    class Config:
        json_schema_extra = {
            "example": {
                "status": 200,
                "message": "success",
                "data": {"task_id": "6c85c8cc-a77a-42b9-bc30-947815aa0558"},
            },
        }


class TaskStatusData(BaseModel):
    """任务查询对外保证的稳定字段；历史和扩展字段继续原样透传。"""

    model_config = ConfigDict(extra="allow")

    task_id: str
    state: int
    progress: int = 0
    videos: Optional[List[str]] = None
    combined_videos: Optional[List[str]] = None
    failed_stage: Optional[str] = None
    error: Optional[str] = None
    cross_post_state: Optional[
        Literal["pending", "processing", "complete", "failed"]
    ] = None
    cross_post_results: Optional[List[dict[str, Any]]] = None
    cross_post_error: Optional[str] = None


class TaskListData(BaseModel):
    """分页任务列表结构。"""

    tasks: List[TaskStatusData]
    total: int
    page: int
    page_size: int


class TaskQueryResponse(BaseResponse):
    """
    任务查询会返回生成状态和可选的跨平台发布状态。

    生成失败时包含 `failed_stage` 和 `error`；生成完成后如果启用了自动发布，
    `cross_post_state` 会依次进入 pending、processing、complete 或 failed。
    """

    data: TaskStatusData

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "status": 200,
                    "message": "success",
                    "data": {
                        "task_id": "6c85c8cc-a77a-42b9-bc30-947815aa0558",
                        "state": 1,
                        "progress": 100,
                        "videos": ["/tasks/example/final-1.mp4"],
                        "cross_post_state": "complete",
                        "cross_post_results": [{"success": True}],
                    },
                },
                {
                    "status": 200,
                    "message": "success",
                    "data": {
                        "task_id": "6c85c8cc-a77a-42b9-bc30-947815aa0558",
                        "state": -1,
                        "progress": 30,
                        "failed_stage": "audio",
                        "error": "TTS request timed out",
                    },
                },
            ],
        }
    )


class TaskListResponse(BaseResponse):
    """任务列表使用独立响应模型，避免与单任务查询混用文档结构。"""

    data: TaskListData

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "status": 200,
                "message": "success",
                "data": {
                    "tasks": [
                        {
                            "task_id": "6c85c8cc-a77a-42b9-bc30-947815aa0558",
                            "state": 4,
                            "progress": 50,
                        }
                    ],
                    "total": 1,
                    "page": 1,
                    "page_size": 10,
                },
            }
        }
    )


class TaskDeletionResponse(BaseResponse):
    class Config:
        json_schema_extra = {
            "example": {
                "status": 200,
                "message": "success",
                "data": {
                    "state": 1,
                    "progress": 100,
                    "videos": [
                        "http://127.0.0.1:8080/tasks/6c85c8cc-a77a-42b9-bc30-947815aa0558/final-1.mp4"
                    ],
                    "combined_videos": [
                        "http://127.0.0.1:8080/tasks/6c85c8cc-a77a-42b9-bc30-947815aa0558/combined-1.mp4"
                    ],
                },
            },
        }


class DouyinExtractRequest(BaseModel):
    """通过抖音链接/作品 ID 异步提取视频文案（返回 task_id，轮询任务状态）。"""

    url: str = Field(min_length=1, max_length=1000)


class DouyinRewriteRequest(BaseModel):
    """对抖音提取的文案做 AI 改写二创。"""

    text: str = Field(min_length=1, max_length=20000)
    mode: str = Field(default="dedup", max_length=20)
    target_duration: int = Field(default=60, ge=5, le=600)
    style: str = Field(default="", max_length=50)
    split_count: int = Field(default=3, ge=2, le=10)


class DouyinExtractResponse(BaseResponse):
    class Config:
        json_schema_extra = {
            "example": {
                "status": 200,
                "message": "success",
                "data": {
                    "title": "作品标题",
                    "author": "作者昵称",
                    "duration_ms": 731267,
                    "cover_url": "https://...",
                    "share_url": "https://v.douyin.com/...",
                    "text": "从抖音提取的文案原文",
                    "rewritten": "去重改写后的口播文案",
                },
            },
        }


class DouyinRewriteResponse(BaseResponse):
    class Config:
        json_schema_extra = {
            "example": {
                "status": 200,
                "message": "success",
                "data": {"rewritten": "改写后的文案"},
            },
        }


class PublishLoginRequest(BaseModel):
    """发起平台账号扫码登录（B站为 TV 端扫码，弹窗展示二维码）。"""

    platform: str = Field(min_length=1, max_length=32)
    account: str = Field(min_length=1, max_length=24)


class PublishAccountRequest(BaseModel):
    """账号校验 / 删除。"""

    platform: str = Field(min_length=1, max_length=32)
    account: str = Field(min_length=1, max_length=24)


class PublishPlatformItem(BaseModel):
    """单个发布平台（账号 + 平台专属参数）。"""

    platform: str = Field(min_length=1, max_length=32)
    account: str = Field(min_length=1, max_length=24)
    tid: int | None = Field(default=None, ge=1)
    is_draft: bool = False


class PublishCreateRequest(BaseModel):
    """一键发布：把任务的某个成片发布到多个平台（立即或定时）。"""

    task_id: str = Field(min_length=1, max_length=64)
    video_index: int = Field(default=0, ge=0)
    platforms: list[PublishPlatformItem] = Field(min_length=1, max_length=10)
    title: str = Field(default="", max_length=200)
    description: str = Field(default="", max_length=5000)
    tags: list[str] = Field(default_factory=list, max_length=20)
    schedule_at: str | None = Field(default=None, max_length=32)
    # AI 封面（covers/{user_id}/ 内相对路径，空则用视频抽帧封面）：
    # cover=竖版主封面 3:4；cover_landscape=16:9（抖音横封面）；
    # cover_landscape_43=4:3（视频号横封面）。横版缺省时按兜底链降级。
    cover: str = Field(default="", max_length=200)
    cover_landscape: str = Field(default="", max_length=200)
    cover_landscape_43: str = Field(default="", max_length=200)


class PublishVerifyCodeRequest(BaseModel):
    """抖音短信验证码（发布中被短信校验拦截时提交）。"""

    code: str = Field(min_length=1, max_length=20)


class CoverPromptRequest(BaseModel):
    """AI 封面提示词生成。"""

    subject: str = Field(min_length=1, max_length=200)
    script: str = Field(default="", max_length=5000)
    style: str = Field(default="", max_length=20)


class CoverGenerateRequest(BaseModel):
    """发起 AI 封面生成任务（异步，轮询任务状态）。

    aspects 为空时用默认 2+1+1（3:4×2 + 16:9 + 4:3）；补生成/换一张时
    传需要重试的方向列表（每个方向一张）。
    """

    mode: str = Field(default="t2i", pattern="^(t2i|i2i)$")
    prompt: str = Field(min_length=1, max_length=1000)
    aspect: str = Field(default="", max_length=10)
    aspects: list[str] = Field(default_factory=list, max_length=8)
    gen_task_id: str = Field(default="", max_length=64)
    source_title: str = Field(default="", max_length=200)
    ref_images: list[str] = Field(default_factory=list, max_length=3)



class VideoScriptResponse(BaseResponse):
    class Config:
        json_schema_extra = {
            "example": {
                "status": 200,
                "message": "success",
                "data": {
                    "video_script": "春天的花海，是大自然的一幅美丽画卷。在这个季节里，大地复苏，万物生长，花朵争相绽放，形成了一片五彩斑斓的花海..."
                },
            },
        }


class VideoTermsResponse(BaseResponse):
    class Config:
        json_schema_extra = {
            "example": {
                "status": 200,
                "message": "success",
                "data": {"video_terms": ["sky", "tree"]},
            },
        }


class VideoSocialMetadataResponse(BaseResponse):
    class Config:
        json_schema_extra = {
            "example": {
                "status": 200,
                "message": "success",
                "data": {
                    "title": "A Day in Shanghai You Should Not Miss",
                    "caption": "Save this quick Shanghai inspiration and follow for more short travel ideas.",
                    "hashtags": ["#shorts", "#travel", "#shanghai", "#viral", "#fyp"],
                },
            },
        }


class BgmRetrieveResponse(BaseResponse):
    class Config:
        json_schema_extra = {
            "example": {
                "status": 200,
                "message": "success",
                "data": {
                    "files": [
                        {
                            "name": "4fca18fce7344f3aa824777a40d45c8c.mp3",
                            "size": 1891269,
                            "file": "4fca18fce7344f3aa824777a40d45c8c.mp3",
                        }
                    ]
                },
            },
        }


class BgmUploadResponse(BaseResponse):
    class Config:
        json_schema_extra = {
            "example": {
                "status": 200,
                "message": "success",
                "data": {"file": "4fca18fce7344f3aa824777a40d45c8c.mp3"},
            },
        }

class VideoMaterialRetrieveResponse(BaseResponse):
    class Config:
        json_schema_extra = {
            "example": {
                "status": 200,
                "message": "success",
                "data": {
                    "files": [
                        {
                            "name": "example.mp4",
                            "size": 12345678,
                            "file": "/Zeus/resource/videos/example.mp4",
                        }
                    ]
                },
            },
        }

class VideoMaterialUploadResponse(BaseResponse):
    class Config:
        json_schema_extra = {
            "example": {
                "status": 200,
                "message": "success",
                "data": {
                    "file": "/Zeus/resource/videos/example.mp4",
                },
            },
        }
