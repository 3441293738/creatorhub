"""官方公告与注意事项查询、远程刷新与已读确认接口。"""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.announcements import (
    build_announcements_response,
    mark_announcements_read,
    refresh_remote_announcements,
)

router = APIRouter()


class AnnouncementReadIn(BaseModel):
    seq: int | None = None
    revision: str = Field(default="", max_length=64)
    read_ids: list[str] = Field(default_factory=list, max_length=200)


@router.get("/api/announcements")
async def get_announcements(refresh: bool = False):
    """获取当前公告列表与未读状态；默认立即返回本地/缓存结果，不阻塞首屏。"""
    if refresh:
        return await refresh_remote_announcements(force=True)
    return build_announcements_response()


@router.post("/api/announcements/refresh")
async def post_refresh_announcements(force: bool = False):
    """检查远程公告更新；网络不可用时平滑回退内置公告。"""
    return await refresh_remote_announcements(force=force)


@router.post("/api/announcements/read")
async def post_mark_announcements_read(body: AnnouncementReadIn):
    """持久化用户的公告已读状态（跨重启与端口切换不重复弹窗）。"""
    mark_announcements_read(
        seq=body.seq,
        revision=body.revision,
        read_ids=body.read_ids,
    )
    return build_announcements_response()
