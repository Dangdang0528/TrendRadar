# coding=utf-8
"""Arq worker:按用户 cron 自动执行「抓取 → AI 深度总结 → 投递」

启动:arq app.worker.WorkerSettings

与 API 同一镜像、同一份配置,只是入口不同。自动推送分两层:
- ``tick``:每分钟扫描 user_schedules,把到期的调度入队,并回写 next_run_at
- ``run_user_pipeline``:真正执行单个用户的流水线(复用 pipeline_runner)

状态全部落在 PostgreSQL(下次运行时间)与 Redis(队列/去重/互斥锁),
因此 API 进程与 worker 进程可以各自独立重启。
"""

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from arq import cron
from arq.connections import RedisSettings
from arq.worker import func
from sqlalchemy import select

from app.adapters.pipeline_runner import run_pipeline_for_user
from app.config import get_settings
from app.db import db_session, engine
from app.models.user import User
from app.models.user_schedule import UserSchedule
from app.services.scheduler import is_valid_cron, plan_for

logger = logging.getLogger(__name__)

settings = get_settings()

# 任务名(入队与函数注册必须一致)
JOB_RUN_USER = "run_user_pipeline"
# per-user 互斥锁:同一用户不会并发跑两次(抓取很重,且会重复推送)
LOCK_PREFIX = "newsradar:lock:run"


async def tick(ctx: dict[str, Any]) -> dict[str, int]:
    """扫描到期调度:入队待执行任务,并把 next_run_at 推到下一次

    幂等性由两层保证:
    - next_run_at 与本轮入队同批提交,正常情况下不会重复入队
    - 即使提交失败,下一轮会用同一个 job_id 入队,arq 按 job_id 去重
    """
    now = datetime.now(timezone.utc)
    catchup = settings.SCHEDULE_CATCHUP_SECONDS
    redis = ctx["redis"]
    summary = {"armed": 0, "due": 0, "queued": 0, "duplicate": 0, "skipped": 0}

    async with db_session() as db:
        rows = (
            await db.execute(
                select(UserSchedule, User.timezone)
                .join(User, User.id == UserSchedule.user_id)
                .where(UserSchedule.enabled.is_(True))
            )
        ).all()

        for sched, tz_name in rows:
            if not is_valid_cron(sched.cron_expr):
                logger.warning(
                    "用户 %s 的 cron 表达式非法,跳过:%r", sched.user_id, sched.cron_expr
                )
                continue

            plan = plan_for(
                sched.next_run_at, sched.cron_expr, tz_name,
                now=now, catchup_seconds=catchup,
            )
            if plan.action == "idle":
                continue
            if plan.next_run_at:
                sched.next_run_at = plan.next_run_at
            if plan.action == "arm":
                summary["armed"] += 1
                continue
            if plan.action == "skip":
                summary["skipped"] += 1
                logger.info("用户 %s:%s", sched.user_id, plan.reason)
                continue

            summary["due"] += 1
            job_id = f"{JOB_RUN_USER}:{sched.user_id}:{plan.fire_at:%Y%m%dT%H%M}"
            job = await redis.enqueue_job(JOB_RUN_USER, sched.user_id, _job_id=job_id)
            if job is None:
                summary["duplicate"] += 1
            else:
                summary["queued"] += 1
                logger.info("用户 %s 到点,已入队(%s)", sched.user_id, job_id)

    if summary["queued"] or summary["skipped"]:
        logger.info("调度扫描:%s", summary)
    return summary


async def _release_lock(redis, key: str, token: str) -> None:
    """只释放自己持有的锁(避免误删别的进程刚拿到的锁)"""
    current = await redis.get(key)
    if isinstance(current, bytes):
        current = current.decode()
    if current == token:
        await redis.delete(key)


async def run_user_pipeline(ctx: dict[str, Any], user_id: int) -> dict[str, Any]:
    """执行单个用户的完整流水线(抓取 → AI → 渲染 → 投递)"""
    redis = ctx["redis"]
    lock_key = f"{LOCK_PREFIX}:{user_id}"
    token = uuid.uuid4().hex
    ttl = settings.ARQ_TIMEOUT_SECONDS + 60

    if not await redis.set(lock_key, token, nx=True, ex=ttl):
        logger.warning("用户 %s 上一次任务仍在执行,跳过本次", user_id)
        return {"user_id": user_id, "ok": False, "reason": "上一次任务仍在执行"}

    started = datetime.now(timezone.utc)
    try:
        result = await run_pipeline_for_user(user_id)
        elapsed = round((datetime.now(timezone.utc) - started).total_seconds(), 1)
        result["elapsed_seconds"] = elapsed
        logger.info(
            "用户 %s 自动推送完成:ok=%s 耗时=%ss 步骤=%s",
            user_id, result.get("ok"), elapsed, result.get("steps"),
        )
        return result
    except Exception as e:  # noqa: BLE001 - 任务本身要落日志并返回摘要,不能把 worker 打挂
        logger.exception("用户 %s 自动推送失败", user_id)
        return {"user_id": user_id, "ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        await _release_lock(redis, lock_key, token)


async def on_startup(ctx: dict[str, Any]) -> None:
    logger.info(
        "worker 就绪:队列=%s 并发=%s 补跑窗口=%ss",
        settings.REDIS_URL, settings.WORKER_CONCURRENCY,
        settings.SCHEDULE_CATCHUP_SECONDS,
    )


async def on_shutdown(ctx: dict[str, Any]) -> None:
    await engine.dispose()


class WorkerSettings:
    """arq 入口配置"""

    # tick 放进 functions 便于手动触发一次扫描(arq 也允许按名字入队)
    functions = [
        tick,
        func(
            run_user_pipeline,
            timeout=settings.ARQ_TIMEOUT_SECONDS,
            max_tries=settings.ARQ_MAX_TRIES,
        ),
    ]
    # 每分钟整点触发一次扫描;run_at_startup 让 worker 重启后立刻补跑错过的调度
    cron_jobs = [cron(tick, minute=set(range(60)), run_at_startup=True)]
    redis_settings = RedisSettings.from_dsn(settings.REDIS_URL)
    max_jobs = settings.WORKER_CONCURRENCY
    job_timeout = settings.ARQ_TIMEOUT_SECONDS
    keep_result = 3600
    on_startup = on_startup
    on_shutdown = on_shutdown
