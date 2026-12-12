# coding=utf-8
"""外部推送(扩信源)路由

两类鉴权,不要混用:
- POST /ingest/news           外部系统调用,请求头 X-Ingest-Token
- /ingest/token、GET /ingest/news  控制台调用,用户 JWT

推送条目先入库(pending),下次流水线运行时并入"外部推送"分组,
参与事件聚合、AI 总结与多渠道投递。
"""

from fastapi import APIRouter, HTTPException, Query, status

from app.deps import CurrentUser, DbSession, IngestUser
from app.schemas.inbound import (
    InboundNewsList,
    InboundNewsOut,
    InboundPushIn,
    InboundPushOut,
    InboundTokenCreated,
    InboundTokenOut,
)
from app.services import inbound_service

router = APIRouter(prefix="/ingest", tags=["ingest"])


@router.post("/news", response_model=InboundPushOut)
async def push_news(payload: InboundPushIn, user: IngestUser, db: DbSession):
    """外部来源推送新闻(批量,单次最多 50 条;重复标题+链接会被忽略)"""
    items = [item.model_dump() for item in payload.items]
    result = await inbound_service.push_news(db, user.id, items)
    return InboundPushOut(**result)


@router.get("/news", response_model=InboundNewsList)
async def list_news(
    user: CurrentUser,
    db: DbSession,
    limit: int = Query(20, ge=1, le=200),
):
    """查看最近推送进来的条目及其消费状态"""
    rows = await inbound_service.list_news(db, user.id, limit=limit)
    return InboundNewsList(
        total=len(rows),
        items=[InboundNewsOut.model_validate(row, from_attributes=True) for row in rows],
    )


@router.get("/token", response_model=InboundTokenOut)
async def token_status(user: CurrentUser, db: DbSession):
    """查询推送令牌状态(只返回前缀,明文不可再查看)"""
    token = await inbound_service.get_token(db, user.id)
    if token is None:
        return InboundTokenOut()
    return InboundTokenOut(
        enabled=True, prefix=token.prefix, created_at=token.created_at
    )


@router.post("/token", response_model=InboundTokenCreated)
async def create_token(user: CurrentUser, db: DbSession):
    """生成或轮换推送令牌:旧令牌立即失效,新令牌明文仅本次返回"""
    raw, token = await inbound_service.issue_token(db, user.id)
    return InboundTokenCreated(
        token=raw, prefix=token.prefix, created_at=token.created_at
    )


@router.delete("/token", status_code=status.HTTP_204_NO_CONTENT)
async def delete_token(user: CurrentUser, db: DbSession):
    """撤销推送令牌(外部系统随后会收到 401)"""
    if not await inbound_service.revoke_token(db, user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="推送令牌不存在")
