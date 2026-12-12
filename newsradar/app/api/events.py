# coding=utf-8
"""事件聚合路由

只读接口:用"最近一次抓取的数据 + 当前用户的关键词"实时聚合,不落库。
同一事件的多篇报道合并成一条,热度 = 独立来源数按 24h 半衰期衰减后的和。
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, status

from app.adapters import pipeline_runner
from app.deps import CurrentUser, DbSession
from app.schemas.event import EventListOut, EventMemberOut, EventOut
from app.services import inbound_service
from app.services.event_cluster import NewsEvent, aggregate_stats

router = APIRouter(prefix="/events", tags=["events"])

# 单次最多返回的事件数
MAX_EVENTS = 200


def _to_out(event: NewsEvent, kind: str) -> EventOut:
    return EventOut(
        event_id=event.event_id,
        title=event.title,
        url=event.url,
        source_name=event.source_name,
        sources=event.sources,
        source_count=event.source_count,
        heat=event.heat,
        first_time=event.first_time,
        last_time=event.last_time,
        group=event.group,
        kind=kind,
        members=[
            EventMemberOut(title=m.title, url=m.url, source_name=m.source_name)
            for m in event.members
        ],
    )


@router.get("", response_model=EventListOut)
async def list_events(
    user: CurrentUser,
    db: DbSession,
    limit: int = 50,
    min_sources: int = 1,
):
    """列出最近一次抓取聚合出的事件

    Args:
        limit: 返回条数上限
        min_sources: 只看独立来源数 >= N 的事件(1 = 全部)
    """
    ctx = await pipeline_runner._load_user_ctx(user.id, db)
    if ctx is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

    outcome = await pipeline_runner.load_latest_stats_for_user(ctx)
    now = datetime.now(ZoneInfo(ctx.timezone or "Asia/Shanghai"))
    # 外部推送的条目也计入事件(同一事件可与热榜报道合并)
    inbound_group = await inbound_service.load_recent_group(db, user.id, ctx.timezone)
    hot_stats = ([inbound_group] if inbound_group else []) + list(outcome.stats)
    hot = aggregate_stats(hot_stats, now=now)
    rss = aggregate_stats(outcome.rss_stats, now=now)

    def _kind(event: NewsEvent) -> str:
        return "inbound" if event.group == inbound_service.INBOUND_GROUP else "hotlist"

    events = [_to_out(e, _kind(e)) for e in hot.events]
    events += [_to_out(e, "rss") for e in rss.events]

    threshold = max(1, min_sources)
    events = [e for e in events if e.source_count >= threshold]
    events.sort(key=lambda e: (e.heat, e.source_count), reverse=True)

    size = max(1, min(limit, MAX_EVENTS))
    return EventListOut(
        total_titles=hot.total_titles + rss.total_titles,
        total_events=len(hot.events) + len(rss.events),
        merged_events=hot.merged_events + rss.merged_events,
        events=events[:size],
    )
