# coding=utf-8
"""抓取 + 流水线编排测试(mock 网络抓取与 AI,SQLite 落库)"""

import asyncio
import json
import uuid

import pytest

import app.adapters.content_extractor as ce_mod
import app.adapters.pipeline_runner as pr
import trendradar.ai.client as client_mod
import trendradar.crawler.fetcher as fetcher_mod
from app.config import get_settings
from app.db import AsyncSessionLocal, Base, engine

FAKE_AI = {
    "executive_summary": "主线:AI 应用加速。",
    "item_analyses": [{"title": "标题A:AI 应用加速", "summary": "概要", "key_points": "1. 点", "significance": "重要"}],
    "cross_insights": "共振",
    "outlook": "关注监管",
}


def _fake_crawl(self, ids_list, request_interval=100, domain_rules=None):
    """模拟热榜抓取:3 条,其中 1 条不含关键词,应被过滤"""
    results = {
        "weibo": {
            "标题A:AI 应用加速": {"ranks": [1], "url": "https://a.ex/1", "mobileUrl": ""},
            "标题B:行业观察": {"ranks": [2], "url": "https://a.ex/2", "mobileUrl": ""},
            "无关财经新闻": {"ranks": [3], "url": "https://a.ex/3", "mobileUrl": ""},
        }
    }
    return results, {"weibo": "微博"}, []


def _fake_crawl_duplicates(self, ids_list, request_interval=100, domain_rules=None):
    """模拟同一事件被两个平台同时收录(标题措辞不同)"""
    results = {
        "weibo": {
            "郑钦文首进中网决赛": {"ranks": [1], "url": "https://a.ex/zq1", "mobileUrl": ""},
        },
        "baidu": {
            "郑钦文首次晋级中网女单决赛": {"ranks": [3], "url": "https://b.ex/zq2", "mobileUrl": ""},
        },
    }
    return results, {"weibo": "微博", "baidu": "百度"}, []


class FakeAIClient:
    def __init__(self, config):
        pass

    def chat(self, messages, **kwargs):
        return "```json\n" + json.dumps(FAKE_AI, ensure_ascii=False) + "\n```"


@pytest.fixture(autouse=True)
def _prepare():
    async def _create():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_create())
    yield


async def _create_user(*, enable_ai: bool, keyword: str | None = "标题") -> int:
    from app.models.subscription import Subscription
    from app.models.user import User
    from app.models.user_schedule import UserSchedule

    async with AsyncSessionLocal() as s:
        u = User(email=f"u{uuid.uuid4().hex[:8]}@t.local", password_hash="x")
        s.add(u)
        await s.flush()
        uid = u.id
        s.add(
            UserSchedule(
                user_id=uid,
                report_mode="daily",
                enable_ai_summary=enable_ai,
                ai_max_news=10,
            )
        )
        s.add(Subscription(user_id=uid, type="platform", target="weibo", name="微博"))
        if keyword:
            s.add(Subscription(user_id=uid, type="keyword", target=keyword))
        await s.commit()
    return uid


def test_crawl_and_filter_applies_keyword(monkeypatch):
    monkeypatch.setattr(fetcher_mod.DataFetcher, "crawl_websites", _fake_crawl)
    uid = asyncio.run(_create_user(enable_ai=False))

    async def _run():
        async with AsyncSessionLocal() as s:
            user = await pr._load_user_ctx(uid, s)
        return await pr.crawl_and_filter_for_user(user)

    outcome = asyncio.run(_run())
    stats = outcome.stats
    titles = [t["title"] for g in stats for t in g["titles"]]
    assert stats, "stats 不应为空"
    assert "无关财经新闻" not in titles, f"关键词过滤失效: {titles}"
    assert any("标题A" in t for t in titles)
    # 每条都带 url(供正文抓取使用)
    assert all(t.get("url") for g in stats for t in g["titles"])
    # 抓取摘要可用于前端展示
    assert outcome.platforms == ["weibo"]
    assert not outcome.failed


def test_pipeline_aggregates_same_event(monkeypatch):
    """同一事件的多平台报道在进入 AI 总结/投递前应合并为一条"""
    monkeypatch.setattr(fetcher_mod.DataFetcher, "crawl_websites", _fake_crawl_duplicates)
    monkeypatch.setattr(get_settings(), "AI_API_KEY", "", raising=False)

    uid = asyncio.run(_create_user(enable_ai=False, keyword="郑钦文"))

    async def _add_baidu() -> None:
        from app.models.subscription import Subscription

        async with AsyncSessionLocal() as s:
            s.add(Subscription(user_id=uid, type="platform", target="baidu", name="百度"))
            await s.commit()

    # 两个平台各收录一次同一事件
    asyncio.run(_add_baidu())
    out = asyncio.run(pr.run_pipeline_for_user(uid))

    assert out["ok"], out
    events = out["steps"]["events"]["hotlist"]
    assert events["titles"] == 2
    assert events["events"] == 1
    assert events["merged"] == 1
    assert events["removed"] == 1


def test_full_pipeline_end_to_end(monkeypatch):
    monkeypatch.setattr(fetcher_mod.DataFetcher, "crawl_websites", _fake_crawl)
    monkeypatch.setattr(client_mod, "AIClient", FakeAIClient)

    async def _fake_get_many(self, urls, concurrency=None):
        return {u: f"正文:{u}" for u in urls if u.startswith("https://a.ex/")}

    monkeypatch.setattr(ce_mod.ContentExtractor, "get_many", _fake_get_many)
    monkeypatch.setattr(get_settings(), "AI_API_KEY", "test-key", raising=False)

    uid = asyncio.run(_create_user(enable_ai=True))
    out = asyncio.run(pr.run_pipeline_for_user(uid))

    assert out["ok"], out
    assert out["steps"]["crawl"]["hotlist"] >= 1
    ai = out["steps"]["ai_deep_summary"]
    assert ai["enabled"] and ai["success"] and ai["analyzed"] >= 1
    assert out["ai_deep_summary"].executive_summary == FAKE_AI["executive_summary"]

    async def _count_usage() -> int:
        from sqlalchemy import func, select

        from app.models.ai_usage import AIUsage

        async with AsyncSessionLocal() as s:
            return (await s.execute(select(func.count()).select_from(AIUsage))).scalar_one()

    assert asyncio.run(_count_usage()) >= 1


def test_pipeline_skips_ai_without_key(monkeypatch):
    monkeypatch.setattr(fetcher_mod.DataFetcher, "crawl_websites", _fake_crawl)
    monkeypatch.setattr(get_settings(), "AI_API_KEY", "", raising=False)

    uid = asyncio.run(_create_user(enable_ai=True))
    out = asyncio.run(pr.run_pipeline_for_user(uid))

    assert out["ok"]
    assert out["steps"]["ai_deep_summary"] == {"enabled": False}