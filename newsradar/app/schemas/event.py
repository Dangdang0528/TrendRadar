# coding=utf-8
"""Pydantic schemas:事件聚合"""

from datetime import datetime

from pydantic import BaseModel, Field


class EventMemberOut(BaseModel):
    """事件下的一篇报道"""

    title: str
    url: str = ""
    source_name: str = ""


class EventOut(BaseModel):
    """一条聚合后的事件(同一事件的多篇报道合成一条)"""

    event_id: str
    title: str
    url: str = ""
    source_name: str = ""
    sources: list[str] = Field(default_factory=list, description="独立来源名称")
    source_count: int = Field(1, description="独立来源数")
    heat: float = Field(0.0, description="热度:独立来源数按 24h 半衰期衰减后的和")
    first_time: datetime | None = None
    last_time: datetime | None = None
    group: str = Field("", description="命中的关键词组")
    kind: str = Field("hotlist", description="hotlist=热榜 / rss=RSS / inbound=外部推送")
    members: list[EventMemberOut] = Field(default_factory=list)


class EventListOut(BaseModel):
    """事件列表(按热度倒序)"""

    total_titles: int = 0
    total_events: int = 0
    merged_events: int = 0
    events: list[EventOut] = Field(default_factory=list)
