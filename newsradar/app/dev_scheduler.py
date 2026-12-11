# coding=utf-8
"""开发用进程内调度器(无需 Redis)

生产环境由 ``arq worker`` 负责调度(见 app/worker.py)。本地开发往往没有
Redis,导致「到点自动推送」无法验证;开启 ``DEV_INLINE_SCHEDULER=true``
后,API 进程内跑同一套逻辑:

- 每 60 秒执行一次 :func:`app.worker.tick`(单一事实来源,不复制调度规则)
- ``tick`` 入队的任务放进 asyncio 队列,由本模块顺序消费
- 用内存字典实现 arq 用到的那几个原语:``job_id`` 去重、``SET NX`` 互斥锁

局限:只适合单进程开发环境。uvicorn 多 worker 会重复触发,
因此 ``APP_ENV=prod`` 时即使误开也会直接忽略。
"""

import asyncio
import logging
import time
from typing import Any

from app.config import get_settings
from app.worker import JOB_RUN_USER, run_user_pipeline, tick

logger = logging.getLogger(__name__)

settings = get_settings()

# 扫描间隔:与 arq worker 的每分钟 cron 对齐
TICK_INTERVAL_SECONDS = 60
# job_id 去重窗口:与 WorkerSettings.keep_result 一致,避免同一到点重复入队
DEDUPE_WINDOW_SECONDS = 3600

_tasks: list[asyncio.Task[None]] = []


class InMemoryRedis:
    """只实现 tick / run_user_pipeline 用到的方法

    行为对齐 Redis:
    - ``enqueue_job(_job_id=...)`` 对重复 job_id 返回 None(arq 的去重语义)
    - ``set(nx=True)`` 在键存在时返回 None
    - ``get`` 返回 bytes,便于复用 worker 里 ``_release_lock`` 的比较逻辑
    """

    def __init__(self) -> None:
        self.queue: asyncio.Queue[tuple[str, tuple[Any, ...]]] = asyncio.Queue()
        self._jobs: dict[str, float] = {}
        self._kv: dict[str, tuple[bytes, float | None]] = {}

    async def enqueue_job(
        self, name: str, *args: Any, _job_id: str | None = None, **kwargs: Any
    ) -> object | None:
        now = time.monotonic()
        self._expire(now)
        if _job_id:
            if _job_id in self._jobs:
                return None
            self._jobs[_job_id] = now + DEDUPE_WINDOW_SECONDS
        await self.queue.put((name, args))
        return object()

    async def set(
        self, key: str, value: str | bytes, nx: bool = False, ex: int | None = None
    ) -> bool | None:
        now = time.monotonic()
        self._expire(now)
        if nx and key in self._kv:
            return None
        raw = value.encode() if isinstance(value, str) else value
        self._kv[key] = (raw, now + ex if ex else None)
        return True

    async def get(self, key: str) -> bytes | None:
        self._expire(time.monotonic())
        item = self._kv.get(key)
        return item[0] if item else None

    async def delete(self, key: str) -> int:
        self._expire(time.monotonic())
        return 1 if self._kv.pop(key, None) is not None else 0

    def _expire(self, now: float) -> None:
        self._kv = {k: v for k, v in self._kv.items() if not (v[1] and v[1] <= now)}
        self._jobs = {k: v for k, v in self._jobs.items() if v > now}


async def _tick_loop(ctx: dict[str, Any]) -> None:
    """启动即扫一次(对齐 arq 的 run_at_startup),之后每分钟一次"""
    while True:
        try:
            summary = await tick(ctx)
            if any(summary.values()):
                logger.info("dev 调度扫描:%s", summary)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 单次扫描失败不应终止循环
            logger.exception("dev 调度扫描失败")
        await asyncio.sleep(TICK_INTERVAL_SECONDS)


async def _consume(ctx: dict[str, Any]) -> None:
    """顺序消费入队任务:开发环境不追求并发,避免抓取互相干扰"""
    queue: asyncio.Queue[tuple[str, tuple[Any, ...]]] = ctx["redis"].queue
    while True:
        name, args = await queue.get()
        try:
            if name != JOB_RUN_USER:
                logger.warning("dev 调度:未知任务 %s,已忽略", name)
                continue
            await run_user_pipeline(ctx, *args)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - 与 worker 一致:任务失败只记日志
            logger.exception("dev 调度:任务 %s 执行失败", name)
        finally:
            queue.task_done()


async def start_inline_scheduler() -> None:
    """在 API 进程内启动调度循环(仅 dev)"""
    if settings.APP_ENV == "prod":
        logger.warning("DEV_INLINE_SCHEDULER 在 prod 环境无效,已忽略")
        return
    if _tasks:
        return

    # uvicorn 只配置自己的 logger,根 logger 没有 handler;
    # 这里补一个,否则调度日志会被丢弃,排查「有没有跑」时看不到任何输出。
    if not logging.getLogger().handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )

    ctx = {"redis": InMemoryRedis()}
    _tasks.append(asyncio.create_task(_tick_loop(ctx), name="dev-scheduler-tick"))
    _tasks.append(asyncio.create_task(_consume(ctx), name="dev-scheduler-consume"))
    logger.info(
        "dev 调度已启用(无 Redis):扫描间隔=%ss 补跑窗口=%ss",
        TICK_INTERVAL_SECONDS, settings.SCHEDULE_CATCHUP_SECONDS,
    )


async def stop_inline_scheduler() -> None:
    for task in _tasks:
        task.cancel()
    if _tasks:
        await asyncio.gather(*_tasks, return_exceptions=True)
    _tasks.clear()
