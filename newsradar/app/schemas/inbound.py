# coding=utf-8
"""Pydantic schemas:外部推送(扩信源)"""

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

# 单次推送的条目上限(防止外部一次性灌入过多)
MAX_BATCH = 50


class InboundItemIn(BaseModel):
    """一条外部推送新闻"""

    title: str = Field(min_length=1, max_length=300)
    url: str = Field(default="", max_length=2048)
    source: str = Field(default="", max_length=64, description="来源标识,如 '我的爬虫'")
    summary: str | None = Field(default=None, max_length=5000)
    published_at: datetime | None = Field(default=None, description="发布时间,缺省视为刚推送")

    @field_validator("title")
    @classmethod
    def _strip_title(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("title 不能为空")
        return text

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        text = value.strip()
        if text and not text.startswith(("http://", "https://")):
            raise ValueError("url 必须是 http(s) 链接")
        return text


class InboundPushIn(BaseModel):
    """批量推送请求体"""

    items: list[InboundItemIn] = Field(min_length=1, max_length=MAX_BATCH)


class InboundPushOut(BaseModel):
    """推送结果"""

    accepted: int = 0
    duplicates: int = 0


class InboundTokenOut(BaseModel):
    """令牌状态(不返回明文)"""

    enabled: bool = False
    prefix: str | None = None
    created_at: datetime | None = None


class InboundTokenCreated(BaseModel):
    """新建/轮换令牌:明文仅在此返回一次"""

    token: str
    prefix: str
    created_at: datetime


class InboundNewsOut(BaseModel):
    """已推送条目(供控制台查看)"""

    id: int
    source: str = ""
    title: str
    url: str = ""
    summary: str | None = None
    status: str = "pending"
    published_at: datetime | None = None
    consumed_at: datetime | None = None
    created_at: datetime | None = None


class InboundNewsList(BaseModel):
    total: int = 0
    items: list[InboundNewsOut] = Field(default_factory=list)
