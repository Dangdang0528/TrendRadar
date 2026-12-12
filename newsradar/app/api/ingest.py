# coding=utf-8
"""外部推送(扩信源)路由

两类鉴权,不要混用:
- POST /ingest/news           外部系统调用,请求头 X-Ingest-Token
- /ingest/token、GET /ingest/news  控制台调用,用户 JWT

推送条目先入库(pending),下次流水线运行时并入"外部推送"分组,
参与事件聚合、AI 总结与多渠道投递。
"""

import math
import time
from threading import Lock

from fastapi import APIRouter, HTTPException, Query, status

from app.config import get_settings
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

# ── 推送限流(进程内滑动窗口) ────────────────────────────────
# 只挡"同一用户狂推",不追求多实例精确一致:限流是保护措施,不是计费依据。
_RATE_WINDOW_SECONDS = 60.0
_RATE_LOCK = Lock()
# user_id -> 窗口内每次被放行的时刻(monotonic 秒)
_RATE_HITS: dict[int, list[float]] = {}


def reset_rate_limit() -> None:
    """清空限流状态(测试用)"""
    with _RATE_LOCK:
        _RATE_HITS.clear()


def _consume_quota(user_id: int, limit: int) -> int:
    """记一次请求;返回 0 表示放行,否则返回建议的重试秒数(Retry-After)"""
    now = time.monotonic()
    with _RATE_LOCK:
        hits = _RATE_HITS.setdefault(user_id, [])
        # 丢掉滑出窗口的记录
        hits[:] = [t for t in hits if now - t < _RATE_WINDOW_SECONDS]
        if len(hits) >= limit:
            retry = _RATE_WINDOW_SECONDS - (now - hits[0])
            return max(1, math.ceil(retry))
        hits.append(now)
        return 0


@router.post("/news", response_model=InboundPushOut)
async def push_news(
    payload: InboundPushIn,
    user: IngestUser,
    db: DbSession,
):
    """外部来源推送新闻(批量,单次最多 50 条;重复标题+链接会被忽略)

    每人每分钟最多 INGEST_RATE_LIMIT_PER_MINUTE 次,超限返回 429。
    """
    limit = get_settings().INGEST_RATE_LIMIT_PER_MINUTE
    retry_after = _consume_quota(user.id, limit) if limit > 0 else 0
    if retry_after:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"推送过于频繁,每分钟最多 {limit} 次",
            headers={"Retry-After": str(retry_after)},
        )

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
