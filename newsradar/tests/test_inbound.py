# coding=utf-8
"""外部推送(扩信源)测试:令牌、去重入库、流水线消费与控制台接口"""

import asyncio
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import app.adapters.pipeline_runner as pr
import trendradar.crawler.fetcher as fetcher_mod
from app.db import AsyncSessionLocal, Base, engine
from app.main import app
from app.models.inbound import InboundNews
from app.services import auth_service, inbound_service

FAKE_CRAWL_EMPTY = ({}, {}, [])


def _fake_crawl_empty(self, ids_list, request_interval=100, domain_rules=None):
    return FAKE_CRAWL_EMPTY


@pytest.fixture(autouse=True)
def _prepare():
    async def _create():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_create())
    yield


async def _create_user() -> int:
    from app.models.user import User
    from app.models.user_schedule import UserSchedule

    async with AsyncSessionLocal() as s:
        user = User(email=f"in{uuid.uuid4().hex[:8]}@t.local", password_hash="x")
        s.add(user)
        await s.flush()
        uid = user.id
        s.add(
            UserSchedule(
                user_id=uid, report_mode="daily", enable_ai_summary=False, ai_max_news=10
            )
        )
        await s.commit()
    return uid


def _push(uid: int, items: list[dict]) -> dict:
    async def _run():
        async with AsyncSessionLocal() as s:
            result = await inbound_service.push_news(s, uid, items)
            await s.commit()
            return result

    return asyncio.run(_run())


def test_token_issue_lookup_rotate_revoke():
    uid = asyncio.run(_create_user())

    raw, token = asyncio.run(_issue(uid))
    assert raw.startswith("nr_")
    assert token.prefix == raw[:10]

    async def _find_and_revoke():
        async with AsyncSessionLocal() as s:
            found = await inbound_service.find_user_by_token(s, raw)
            assert found is not None and found.user_id == uid
            # 轮换:旧令牌立即失效
            raw2, _ = await inbound_service.issue_token(s, uid)
            assert await inbound_service.find_user_by_token(s, raw) is None
            assert await inbound_service.find_user_by_token(s, raw2) is not None
            # 撤销
            assert await inbound_service.revoke_token(s, uid) is True
            assert await inbound_service.find_user_by_token(s, raw2) is None
            await s.commit()

    asyncio.run(_find_and_revoke())


async def _issue(uid: int):
    async with AsyncSessionLocal() as s:
        result = await inbound_service.issue_token(s, uid)
        await s.commit()
        return result


def test_push_dedupes_same_news():
    uid = asyncio.run(_create_user())
    item = {"title": "某地发布寒潮预警", "url": "https://ext.example/a", "source": "我的爬虫"}

    first = _push(uid, [item])
    assert first == {"accepted": 1, "duplicates": 0}

    # 同一条再推(URL 相同、标题带空格)应识别为重复
    second = _push(uid, [{**item, "title": " 某地发布寒潮预警 "}])
    assert second == {"accepted": 0, "duplicates": 1}

    # 同一批里重复也去重
    same_batch = _push(
        uid,
        [
            {"title": "另一条外部新闻", "url": "https://ext.example/b"},
            {"title": "另一条外部新闻", "url": "https://ext.example/b"},
        ],
    )
    assert same_batch == {"accepted": 1, "duplicates": 1}


def test_pending_group_shape_and_consumed():
    uid = asyncio.run(_create_user())
    _push(uid, [{"title": "外部独家:某公司发布新品", "url": "https://ext.example/c", "source": "合作方"}])

    async def _run():
        async with AsyncSessionLocal() as s:
            group, ids = await inbound_service.load_pending_group(s, uid, "Asia/Shanghai")
            assert group is not None
            assert group["word"] == inbound_service.INBOUND_GROUP
            assert len(ids) == 1
            title = group["titles"][0]
            assert title["source_name"] == "合作方"
            assert title["url"] == "https://ext.example/c"
            assert title["first_time"], "聚合时间窗需要 ISO 时间"

            await inbound_service.mark_consumed(s, ids)
            await s.commit()

            group2, ids2 = await inbound_service.load_pending_group(s, uid, "Asia/Shanghai")
            assert group2 is None and ids2 == []
            row = (
                await s.execute(select(InboundNews).where(InboundNews.user_id == uid))
            ).scalar_one()
            assert row.status == "consumed" and row.consumed_at is not None

    asyncio.run(_run())


def test_pipeline_consumes_pending_inbound(monkeypatch):
    monkeypatch.setattr(fetcher_mod.DataFetcher, "crawl_websites", _fake_crawl_empty)
    uid = asyncio.run(_create_user())
    _push(uid, [{"title": "外部推送的独家新闻", "url": "https://ext.example/d", "source": "合作方"}])

    out = asyncio.run(pr.run_pipeline_for_user(uid))

    assert out["ok"], out
    assert out["steps"]["inbound"]["pending"] == 1
    # 外部条目进入了聚合与报告(只有这一条时事件数 >= 1)
    assert out["steps"]["events"]["hotlist"]["titles"] >= 1

    async def _status() -> str:
        async with AsyncSessionLocal() as s:
            row = (
                await s.execute(select(InboundNews).where(InboundNews.user_id == uid))
            ).scalar_one()
            return row.status

    assert asyncio.run(_status()) == "consumed"


def test_ingest_rate_limit(monkeypatch):
    """每人每分钟的推送次数上限:超限返回 429 + Retry-After"""
    from types import SimpleNamespace

    import app.api.ingest as ingest_mod

    monkeypatch.setattr(
        ingest_mod,
        "get_settings",
        lambda: SimpleNamespace(INGEST_RATE_LIMIT_PER_MINUTE=2),
    )
    ingest_mod.reset_rate_limit()

    uid = asyncio.run(_create_user())
    jwt_token, _ = auth_service.create_access_token(uid)
    auth_headers = {"Authorization": f"Bearer {jwt_token}"}

    with TestClient(app) as client:
        raw = client.post("/api/v1/ingest/token", headers=auth_headers).json()["token"]
        headers = {"X-Ingest-Token": raw}
        payload = {
            "items": [{"title": "限流测试", "url": "https://ext.example/r", "source": "压测"}]
        }

        assert client.post("/api/v1/ingest/news", headers=headers, json=payload).status_code == 200
        assert client.post("/api/v1/ingest/news", headers=headers, json=payload).status_code == 200

        blocked = client.post("/api/v1/ingest/news", headers=headers, json=payload)
        assert blocked.status_code == 429, blocked.text
        assert blocked.headers.get("Retry-After"), "超限要告诉调用方多久后重试"

    # 换一个用户不受影响(限流按用户维度)
    ingest_mod.reset_rate_limit()
    other = asyncio.run(_create_user())
    other_jwt, _ = auth_service.create_access_token(other)
    with TestClient(app) as client:
        raw2 = client.post(
            "/api/v1/ingest/token", headers={"Authorization": f"Bearer {other_jwt}"}
        ).json()["token"]
        ok = client.post(
            "/api/v1/ingest/news",
            headers={"X-Ingest-Token": raw2},
            json={"items": [{"title": "另一个用户的推送"}]},
        )
        assert ok.status_code == 200


def test_ingest_api_flow():
    uid = asyncio.run(_create_user())
    jwt_token, _ = auth_service.create_access_token(uid)
    auth_headers = {"Authorization": f"Bearer {jwt_token}"}

    with TestClient(app) as client:
        # 生成令牌
        created = client.post("/api/v1/ingest/token", headers=auth_headers)
        assert created.status_code == 200, created.text
        raw = created.json()["token"]
        assert raw.startswith("nr_")

        status_resp = client.get("/api/v1/ingest/token", headers=auth_headers)
        assert status_resp.json()["enabled"] is True
        assert status_resp.json()["prefix"] == raw[:10]

        ingest_headers = {"X-Ingest-Token": raw}
        payload = {
            "items": [
                {"title": "外部接口推送新闻", "url": "https://ext.example/e", "source": "接口测试"}
            ]
        }
        pushed = client.post("/api/v1/ingest/news", headers=ingest_headers, json=payload)
        assert pushed.status_code == 200, pushed.text
        assert pushed.json() == {"accepted": 1, "duplicates": 0}

        again = client.post("/api/v1/ingest/news", headers=ingest_headers, json=payload)
        assert again.json() == {"accepted": 0, "duplicates": 1}

        listed = client.get("/api/v1/ingest/news", headers=auth_headers)
        body = listed.json()
        assert body["total"] == 1
        assert body["items"][0]["status"] == "pending"
        assert body["items"][0]["source"] == "接口测试"

        # 无令牌 / 错误令牌 → 401
        assert client.post("/api/v1/ingest/news", json=payload).status_code == 401
        bad = client.post(
            "/api/v1/ingest/news", headers={"X-Ingest-Token": "nr_bad"}, json=payload
        )
        assert bad.status_code == 401

        # 轮换后旧令牌失效
        rotated = client.post("/api/v1/ingest/token", headers=auth_headers).json()["token"]
        assert rotated != raw
        stale = client.post("/api/v1/ingest/news", headers=ingest_headers, json=payload)
        assert stale.status_code == 401

        # 撤销
        assert client.delete("/api/v1/ingest/token", headers=auth_headers).status_code == 204
        assert client.delete("/api/v1/ingest/token", headers=auth_headers).status_code == 404
        gone = client.post(
            "/api/v1/ingest/news", headers={"X-Ingest-Token": rotated}, json=payload
        )
        assert gone.status_code == 401
