"""Application configuration - root APIRouter.

Defines all FastAPI application endpoints.

Resources:
    1. https://fastapi.tiangolo.com/tutorial/bigger-applications

"""

from fastapi import APIRouter

from app.controllers.v1 import admin, auth, settings, hifly, llm, video, douyin, publish, cover

root_api_router = APIRouter()
# v1
root_api_router.include_router(video.router)
root_api_router.include_router(llm.router)
root_api_router.include_router(hifly.router)
root_api_router.include_router(auth.router)
root_api_router.include_router(admin.router)
root_api_router.include_router(settings.router)
root_api_router.include_router(douyin.router)
root_api_router.include_router(publish.router)
root_api_router.include_router(cover.router)
