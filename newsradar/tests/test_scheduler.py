# coding=utf-8
"""调度计算与 worker tick 测试

分两层:
- 纯函数层(cron → 下次时间、到期判定),完全脱离 DB/网络
- tick 层(fake redis + SQLite),验证入队、去重与 next_run_at 回写
"""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.services.scheduler import (
    as_utc,
    is_valid_cron,
    next_fire_at,
    plan_for,
)


# ══════════════════════════════════════════════════════════════
# 纯函数:cron 解析与下次时间
# ══════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("expr", "ok"),
    [
        ("0 9 * * *", True),
        ("*/15 * * * *", True),
        ("0 9 * * 1-5", True),
        ("0 9 * *", False),  # 段数不足
        ("0 0 9 * * *", False),  # 6 段(带秒)不接受
        ("99 99 * * *", False),  # 段数对但取值非法
        ("", False),
        ("not a cron", False),
    ],
)
def test_is_valid_cron(expr: str, ok: bool) -> None:
    assert is_valid_cron(expr) is ok


def test_next_fire_at_uses_user_timezone() -> None:
    """每天 9:00 应按用户本地时区理解,再以 UTC 返回"""
    after = datetime(2026, 12, 11, 1, 30, tzinfo=timezone.utc)  # 上海 09:30,已过 9 点
    nxt = next_fire_at("0 9 * * *", "Asia/Shanghai", after=after)

    assert nxt.tzinfo is not None
    local = nxt.astimezone(ZoneInfo("Asia/Shanghai"))
    assert (local.year, local.month, local.day, local.hour, local.minute) == (
        2026, 12, 12, 9, 0,
    )


def test_next_fire_at_respects_utc_user() -> None:
    """同一 cron 在不同时区应落在不同 UTC 时刻"""
    after = datetime(2026, 12, 11, 0, 0, tzinfo=timezone.utc)
    sh = next_fire_at("0 9 * * *", "Asia/Shanghai", after=after)
    utc = next_fire_at("0 9 * * *", "UTC", after=after)
    assert sh.hour == 1 and utc.hour == 9


def test_next_fire_at_falls_back_on_bad_timezone() -> None:
    """非法时区名不应抛错,退回默认时区"""
    after = datetime(2026, 12, 11, 0, 0, tzinfo=timezone.utc)
    nxt = next_fire_at("0 9 * * *", "Mars/Olympus", after=after)
    fallback = next_fire_at("0 9 * * *", "Asia/Shanghai", after=after)
    assert nxt == fallback


def test_as_utc_treats_naive_as_utc() -> None:
    """SQLite 读回来是 naive,必须能安全比较"""
    naive = datetime(2026, 12, 11, 9, 0)
    assert as_utc(naive) == datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc)
    assert as_utc(None) is None


# ══════════════════════════════════════════════════════════════
# 纯函数:到期判定
# ══════════════════════════════════════════════════════════════

NOW = datetime(2026, 12, 11, 1, 0, tzinfo=timezone.utc)  # 上海 09:00


def test_plan_arms_when_never_scheduled() -> None:
    """从未调度过:只算下次时间,不立刻打扰用户"""
    plan = plan_for(None, "0 9 * * *", "Asia/Shanghai", now=NOW, catchup_seconds=3600)
    assert plan.action == "arm"
    assert plan.fire_at is None
    assert plan.next_run_at is not None and plan.next_run_at > NOW


def test_plan_idle_when_not_due() -> None:
    future = NOW + timedelta(hours=2)
    plan = plan_for(future, "0 9 * * *", "Asia/Shanghai", now=NOW, catchup_seconds=3600)
    assert plan.action == "idle"
    assert plan.next_run_at is None  # 无需改动


def test_plan_runs_when_due_within_catchup() -> None:
    due = NOW - timedelta(minutes=3)
    plan = plan_for(due, "0 9 * * *", "Asia/Shanghai", now=NOW, catchup_seconds=3600)
    assert plan.should_run
    assert plan.fire_at == due
    # 下次时间必须推到未来,否则下一分钟会再次触发
    assert plan.next_run_at is not None and plan.next_run_at > NOW


def test_plan_skips_when_missed_too_long() -> None:
    """worker 停了一天:不补跑,只推下次时间"""
    due = NOW - timedelta(days=1)
    plan = plan_for(due, "0 9 * * *", "Asia/Shanghai", now=NOW, catchup_seconds=3600)
    assert plan.action == "skip"
    assert plan.fire_at is None
    assert plan.next_run_at is not None and plan.next_run_at > NOW


def test_plan_handles_naive_next_run_at() -> None:
    """SQLite 场景:naive 时间也要能正确判定为到期"""
    naive_due = datetime(2026, 12, 11, 0, 59)  # 视为 UTC,即 1 分钟前
    plan = plan_for(naive_due, "0 9 * * *", "Asia/Shanghai", now=NOW, catchup_seconds=3600)
    assert plan.should_run


def test_plan_minutely_cron_advances_one_minute() -> None:
    """高频 cron:下次时间应立刻前进,不会卡在同一分钟反复触发"""
    due = NOW - timedelta(seconds=5)
    plan = plan_for(due, "* * * * *", "Asia/Shanghai", now=NOW, catchup_seconds=3600)
    assert plan.should_run
    assert plan.next_run_at == NOW + timedelta(minutes=1)


# ══════════════════════════════════════════════════════════════
# tick:入队 / 去重 / 回写
# ══════════════════════════════════════════════════════════════


class FakeRedis:
    """只实现 worker 用到的方法,并记录入队情况"""

    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple, dict]] = []
        self._existing: set[str] = set()
        self._kv: dict[str, bytes] = {}

    async def enqueue_job(self, name: str, *args, _job_id: str | None = None, **kw):
        self.jobs.append((name, args, {"_job_id": _job_id}))
        if _job_id and _job_id in self._existing:
            return None  # 模拟 arq 按 job_id 去重
        if _job_id:
            self._existing.add(_job_id)
        return object()

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self._kv:
            return None
        self._kv[key] = value.encode() if isinstance(value, str) else value
        return True

    async def get(self, key):
        return self._kv.get(key)

    async def delete(self, key):
        self._kv.pop(key, None)
        return 1


@pytest.fixture(autouse=True)
def _prepare_db():
    """建表。必须先 import app.models:否则 Base.metadata 是空的,
    create_all 什么也不做(单独跑本文件时就会踩到)。
    """
    import app.models  # noqa: F401 - 触发所有 ORM 模型注册
    from app.db import Base, engine

    async def _create():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_create())
    yield


async def _make_user(*, cron: str, next_at: datetime | None, enabled: bool = True):
    from app.db import AsyncSessionLocal
    from app.models.user import User
    from app.models.user_schedule import UserSchedule

    async with AsyncSessionLocal() as s:
        u = User(email=f"s{uuid.uuid4().hex[:8]}@t.local", password_hash="x")
        s.add(u)
        await s.flush()
        s.add(
            UserSchedule(
                user_id=u.id, cron_expr=cron, next_run_at=next_at,
                enabled=enabled, report_mode="current",
            )
        )
        await s.commit()
        return u.id


async def _get_schedule(user_id: int):
    from app.db import AsyncSessionLocal
    from app.models.user_schedule import UserSchedule

    async with AsyncSessionLocal() as s:
        return await s.get(UserSchedule, user_id)


def _recently(minutes: int = 1) -> datetime:
    """"刚刚该跑"的时间点

    不能用绝对时间:系统时钟一旦走远,就会落到补跑窗口之外被判定为 skip。
    """
    return datetime.now(timezone.utc) - timedelta(minutes=minutes)


async def _case_tick_enqueues_due_and_reschedules() -> None:
    from app.worker import JOB_RUN_USER, tick

    due = _recently()
    uid = await _make_user(cron="0 9 * * *", next_at=due)
    redis = FakeRedis()

    summary = await tick({"redis": redis})

    assert summary["queued"] >= 1
    mine = [j for j in redis.jobs if j[1] == (uid,)]
    assert len(mine) == 1
    assert mine[0][0] == JOB_RUN_USER
    assert mine[0][2]["_job_id"] == f"{JOB_RUN_USER}:{uid}:{due:%Y%m%dT%H%M}"

    sched = await _get_schedule(uid)
    assert as_utc(sched.next_run_at) > due


async def _case_tick_is_idempotent_for_same_fire_time() -> None:
    """同一触发时刻重复扫描,不应重复入队"""
    from app.db import AsyncSessionLocal
    from app.models.user_schedule import UserSchedule
    from app.worker import tick

    due = _recently()
    uid = await _make_user(cron="0 9 * * *", next_at=due)
    redis = FakeRedis()

    await tick({"redis": redis})
    # 把 next_run_at 手动改回同一时刻,模拟"入库失败后重扫"
    async with AsyncSessionLocal() as s:
        row = await s.get(UserSchedule, uid)
        row.next_run_at = due
        await s.commit()

    summary = await tick({"redis": redis})
    assert summary["duplicate"] >= 1
    assert len([j for j in redis.jobs if j[1] == (uid,)]) == 2  # 两次都尝试入队


async def _case_tick_arms_user_without_next_run() -> None:
    """已有调度行但 next_run_at 为空:只补算,不执行"""
    from app.worker import tick

    uid = await _make_user(cron="0 9 * * *", next_at=None)
    redis = FakeRedis()

    summary = await tick({"redis": redis})

    assert summary["armed"] >= 1
    assert not [j for j in redis.jobs if j[1] == (uid,)]
    assert as_utc((await _get_schedule(uid)).next_run_at) is not None


async def _case_tick_ignores_disabled_schedule() -> None:
    from app.worker import tick

    uid = await _make_user(cron="0 9 * * *", next_at=_recently(), enabled=False)
    redis = FakeRedis()

    await tick({"redis": redis})

    assert not [j for j in redis.jobs if j[1] == (uid,)]


async def _case_tick_skips_when_missed_too_long() -> None:
    """worker 停了一天:只推下次时间,不补跑(避免集中轰炸)"""
    from app.worker import tick

    uid = await _make_user(cron="0 9 * * *", next_at=_recently(minutes=60 * 24))
    redis = FakeRedis()

    summary = await tick({"redis": redis})

    assert summary["skipped"] >= 1
    assert not [j for j in redis.jobs if j[1] == (uid,)]
    assert as_utc((await _get_schedule(uid)).next_run_at) > datetime.now(timezone.utc)


async def _case_run_task_skips_when_lock_held() -> None:
    """同一用户已有任务在跑时,直接跳过,不重复抓取/推送"""
    from app.worker import run_user_pipeline

    redis = FakeRedis()
    await redis.set("newsradar:lock:run:1", "other-token", nx=True)

    result = await run_user_pipeline({"redis": redis}, 1)

    assert result["ok"] is False
    assert "仍在执行" in result["reason"]


# ══════════════════════════════════════════════════════════════
# 调度服务:next_run_at 预计算
# ══════════════════════════════════════════════════════════════


async def _case_get_or_create_arms_next_run_at() -> None:
    """新建调度行时就应带上 next_run_at,用户打开页面即上膛"""
    from app.db import AsyncSessionLocal

    from app.models.user import User
    from app.services import schedule_service

    async with AsyncSessionLocal() as s:
        u = User(email=f"a{uuid.uuid4().hex[:8]}@t.local", password_hash="x")
        s.add(u)
        await s.flush()
        sched = await schedule_service.get_or_create_schedule(s, u.id)
        await s.commit()
        assert sched.next_run_at is not None
        assert as_utc(sched.next_run_at) > datetime.now(timezone.utc)


async def _case_update_schedule_recomputes_and_clears() -> None:
    from app.db import AsyncSessionLocal
    from app.models.user import User
    from app.services import schedule_service

    async with AsyncSessionLocal() as s:
        u = User(email=f"b{uuid.uuid4().hex[:8]}@t.local", password_hash="x")
        s.add(u)
        await s.flush()
        await schedule_service.get_or_create_schedule(s, u.id)
        await s.commit()

        before = (await schedule_service.get_schedule_dict(s, u.id))["next_run_at"]
        await schedule_service.update_schedule(s, u.id, cron_expr="30 7 * * *")
        await s.commit()
        after = (await schedule_service.get_schedule_dict(s, u.id))["next_run_at"]
        assert after and after != before

        # SQLite 读回来是 naive(时区信息丢失),统一按 UTC 解释后再比较,
        # 直接 astimezone 会把它当本地时间而错位。
        stored = as_utc(datetime.fromisoformat(after))
        expected = next_fire_at("30 7 * * *", "Asia/Shanghai")
        assert abs((stored - expected).total_seconds()) < 120

        await schedule_service.update_schedule(s, u.id, enabled=False)
        await s.commit()
        assert (await schedule_service.get_schedule_dict(s, u.id))["next_run_at"] is None


async def _case_update_schedule_tolerates_bad_cron() -> None:
    """库里存在非法 cron(历史脏数据)时,保存不应 500"""
    from app.db import AsyncSessionLocal
    from app.models.user import User
    from app.services import schedule_service

    async with AsyncSessionLocal() as s:
        u = User(email=f"c{uuid.uuid4().hex[:8]}@t.local", password_hash="x")
        s.add(u)
        await s.flush()
        await schedule_service.get_or_create_schedule(s, u.id)
        await s.commit()

        sched = await schedule_service.update_schedule(s, u.id, cron_expr="99 99 * * *")
        await s.commit()
        assert sched.next_run_at is None


# 项目未装 pytest-asyncio,沿用 test_pipeline 的 asyncio.run 风格:
# async 逻辑放在 _case_* 里(不会被 pytest 收集),再由下面同步用例驱动。


def test_tick_enqueues_due_and_reschedules() -> None:
    asyncio.run(_case_tick_enqueues_due_and_reschedules())


def test_tick_is_idempotent_for_same_fire_time() -> None:
    asyncio.run(_case_tick_is_idempotent_for_same_fire_time())


def test_tick_arms_user_without_next_run() -> None:
    asyncio.run(_case_tick_arms_user_without_next_run())


def test_tick_ignores_disabled_schedule() -> None:
    asyncio.run(_case_tick_ignores_disabled_schedule())


def test_tick_skips_when_missed_too_long() -> None:
    asyncio.run(_case_tick_skips_when_missed_too_long())


def test_run_task_skips_when_lock_held() -> None:
    asyncio.run(_case_run_task_skips_when_lock_held())


def test_get_or_create_arms_next_run_at() -> None:
    asyncio.run(_case_get_or_create_arms_next_run_at())


def test_update_schedule_recomputes_and_clears() -> None:
    asyncio.run(_case_update_schedule_recomputes_and_clears())


def test_update_schedule_tolerates_bad_cron() -> None:
    asyncio.run(_case_update_schedule_tolerates_bad_cron())
