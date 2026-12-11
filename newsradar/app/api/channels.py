# coding=utf-8
"""渠道路由"""

from fastapi import APIRouter, HTTPException, Query, status

from app.deps import CurrentUser, DbSession
from app.schemas.channel import (
    ChannelCreate,
    ChannelOut,
    ChannelTestResult,
    ChannelUpdate,
    DeliveryLogOut,
)
from app.services import channel_service

router = APIRouter(prefix="/channels", tags=["channels"])


@router.get("", response_model=list[ChannelOut])
async def list_channels(user: CurrentUser, db: DbSession):
    chs = await channel_service.list_channels(db, user.id)
    return [ChannelOut.model_validate(ch) for ch in chs]


# 注意:必须声明在 /{channel_id} 之前,否则 "deliveries" 会被当成路径参数
@router.get("/deliveries", response_model=list[DeliveryLogOut])
async def list_deliveries(
    user: CurrentUser,
    db: DbSession,
    limit: int = Query(default=50, ge=1, le=200),
    channel: str | None = Query(default=None, description="按渠道类型过滤"),
):
    """投递记录(含定时投递与渠道测试)"""
    rows = await channel_service.list_deliveries(db, user.id, limit=limit, channel=channel)
    return [DeliveryLogOut.model_validate(r) for r in rows]


@router.post("", response_model=ChannelOut, status_code=status.HTTP_201_CREATED)
async def create_channel(payload: ChannelCreate, user: CurrentUser, db: DbSession):
    try:
        ch = await channel_service.create_channel(
            db, user.id,
            channel=payload.channel, label=payload.label,
            credential=payload.credential, priority=payload.priority,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return ChannelOut.model_validate(ch)


@router.patch("/{channel_id}", response_model=ChannelOut)
async def update_channel(
    channel_id: int, payload: ChannelUpdate, user: CurrentUser, db: DbSession,
):
    try:
        ch = await channel_service.update_channel(
            db, user.id, channel_id,
            label=payload.label, credential=payload.credential,
            priority=payload.priority, enabled=payload.enabled,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e))
    return ChannelOut.model_validate(ch)


@router.delete("/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_channel(channel_id: int, user: CurrentUser, db: DbSession):
    ok = await channel_service.delete_channel(db, user.id, channel_id)
    if not ok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="渠道不存在")


@router.post("/{channel_id}/test", response_model=ChannelTestResult)
async def test_channel(channel_id: int, user: CurrentUser, db: DbSession):
    """按该渠道设置执行一次真实投递(只发这一个渠道)"""
    result = await channel_service.test_channel(db, user.id, channel_id)
    return ChannelTestResult(
        success=result["success"],
        message=result["message"],
        channel="tested",
        sent_at=result["sent_at"],
        items=int(result.get("items") or 0),
        report_type=result.get("report_type"),
    )
