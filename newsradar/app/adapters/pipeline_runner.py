"""Pipeline Runner — 阶段 2 流水线编排

职责:把"用户上下文 → 抓取筛选 → 正文级 AI 深度总结 → 投递"串成一条流水线。

当前实现进度:
- ✅ 加载用户上下文(_load_user_ctx)
- ✅ 抓取+筛选(crawl_and_filter_for_user,复用 trendradar)
- ✅ 正文级 AI 深度总结(run_ai_deep_summary_for_user,接入 ContentExtractor)
- ✅ 报告渲染与多渠道投递(deliver_report_for_user,复用 trendradar 通知层)
"""

import asyncio
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.config_provider import (
    UserChannelSpec,
    UserCtx,
    UserScheduleSpec,
    UserSubscriptionSpec,
    build_config_for_user,
    render_frequency_words,
)
from app.adapters.content_extractor import ContentExtractor
from app.adapters.deep_summary import DeepSummaryResult, run_content_deep_summary
from app.adapters.delivery import deliver_report_for_user
from app.config import get_settings
from app.db import AsyncSessionLocal, db_session
from app.services import inbound_service
from app.services.event_cluster import aggregate_stats
from app.services.report_planner import plan_stats

# 抓取阶段需要临时切换进程级工作目录(trendradar 用相对路径读 config/、写 output/),
# 而 worker 会并发处理多个用户,必须串行化"切目录 + 抓取"这段临界区。
_CWD_LOCK = asyncio.Lock()

logger = logging.getLogger(__name__)

# ══════════════════════════════════════════════════════════════
# 阶段 0 验证用(保留)
# ══════════════════════════════════════════════════════════════


def run_pipeline_once_for_test() -> dict[str, Any]:
    """阶段 0 验证用:硬编码一个 UserCtx,调用 trendradar 跑一次

    用法:
      docker compose run --rm api python -c \\
        "from app.adapters.pipeline_runner import run_pipeline_once_for_test; \\
         run_pipeline_once_for_test()"

    Returns:
        运行结果摘要
    """

    # 构造测试用户(暂不查 DB)
    user = UserCtx(
        user_id=0,
        email="test@local",
        timezone="Asia/Shanghai",
        language="zh",
        subscriptions=[],  # 空 → trendradar 不抓平台
        channels=[],
        schedule=type("S", (), {
            "cron_expr": "0 9 * * *",
            "report_mode": "incremental",
            "enable_ai_summary": False,
            "ai_language": "zh",
            "ai_max_news": 30,
        })(),
    )

    # 切换工作目录到 trendradar 期望的位置(config/、output/ 在这里)
    settings = get_settings()
    os.chdir(settings.TRENDRADAR_WORK_DIR)

    # 构造 trendradar config
    config = build_config_for_user(user)

    try:
        # 仅验证 import 与 config 组装能跑通,不真正调抓取(防止外部网络问题)
        from trendradar.context import AppContext

        ctx = AppContext(config)
        return {
            "ok": True,
            "config_keys": sorted(config.keys()),
            "ctx_class": ctx.__class__.__name__,
            "user_email": user.email,
        }
    except Exception as e:  # noqa: BLE001 - 验证辅助函数,任何异常都转摘要返回
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


# ══════════════════════════════════════════════════════════════
# 阶段 2:加载用户上下文
# ══════════════════════════════════════════════════════════════


async def _load_user_ctx(user_id: int, db: AsyncSession) -> UserCtx | None:
    """从 DB 加载用户的订阅/渠道/调度,组装为 UserCtx(渠道凭证解密)"""
    from app.models.delivery_channel import DeliveryChannel
    from app.models.subscription import Subscription
    from app.models.user import User
    from app.models.user_schedule import UserSchedule
    from app.services.crypto import decrypt_credential

    user = await db.get(User, user_id)
    if not user:
        return None

    subs = (
        await db.execute(
            select(Subscription).where(
                Subscription.user_id == user_id, Subscription.enabled.is_(True)
            )
        )
    ).scalars().all()
    subs_spec = [
        UserSubscriptionSpec(type=s.type, target=s.target, name=s.name, config=s.config or {})
        for s in subs
    ]

    chans = (
        await db.execute(
            select(DeliveryChannel).where(
                DeliveryChannel.user_id == user_id, DeliveryChannel.enabled.is_(True)
            )
        )
    ).scalars().all()
    chan_spec = [
        UserChannelSpec(
            channel=c.channel,
            label=c.label,
            credential=decrypt_credential(c.credential_encrypted),
            id=c.id,
        )
        for c in chans
    ]

    sched_row = await db.get(UserSchedule, user_id)
    if sched_row:
        schedule = UserScheduleSpec(
            cron_expr=sched_row.cron_expr,
            report_mode=sched_row.report_mode,
            enable_ai_summary=sched_row.enable_ai_summary,
            ai_language=sched_row.ai_language,
            ai_max_news=sched_row.ai_max_news,
            channel_filter=sched_row.channel_filter,
        )
    else:
        schedule = UserScheduleSpec()

    return UserCtx(
        user_id=user.id,
        email=getattr(user, "email", "") or "",
        timezone=getattr(user, "timezone", "Asia/Shanghai") or "Asia/Shanghai",
        language=getattr(user, "language", "zh") or "zh",
        subscriptions=subs_spec,
        channels=chan_spec,
        schedule=schedule,
    )


# ══════════════════════════════════════════════════════════════
# 阶段 2:正文级 AI 深度总结(ContentExtractor 接入点)
# ══════════════════════════════════════════════════════════════


async def _record_ai_usage(
    db: AsyncSession,
    *,
    user_id: int,
    model: str,
    purpose: str,
    success: bool,
    error: str = "",
) -> None:
    """写入一条 AI 用量记录(阶段 3 起用于计费)"""
    from app.models.ai_usage import AIUsage

    db.add(
        AIUsage(
            user_id=user_id,
            model=model,
            prompt_tokens=None,
            completion_tokens=None,
            cost_cents=0,
            purpose=purpose,
            success=success,
            error=error or None,
        )
    )
    await db.flush()


async def run_ai_deep_summary_for_user(
    user: UserCtx,
    stats: list[dict],
    rss_stats: list[dict] | None = None,
    *,
    db: AsyncSession | None = None,
) -> DeepSummaryResult | None:
    """正文级 AI 深度总结:抓取 Top-N 正文 → 交给 AI 深度解读 → 记录用量。

    仅当用户开启 AI 总结且配置了全局 AI Key 时执行;否则返回 None(跳过该阶段)。

    Args:
        user: 用户上下文(含 AI 开关与 Top-N 上限)
        stats: 热榜统计(来自 trendradar,含 url)
        rss_stats: RSS 统计(可选)
        db: 可选会话;缺省自建会话
    """
    settings = get_settings()
    if not (user.schedule.enable_ai_summary and settings.AI_API_KEY):
        return None

    async def _run(session: AsyncSession) -> DeepSummaryResult:
        extractor = ContentExtractor(AsyncSessionLocal)
        ai_config = {
            "MODEL": settings.AI_MODEL,
            "API_KEY": settings.AI_API_KEY or "",
            "API_BASE": settings.AI_API_BASE,
            "TIMEOUT": settings.AI_TIMEOUT,
            "MAX_TOKENS": settings.AI_MAX_TOKENS,
        }
        result = await run_content_deep_summary(
            stats=stats,
            rss_stats=rss_stats,
            extractor=extractor,
            max_news=user.schedule.ai_max_news,
            language=user.schedule.ai_language,
            get_time_func=lambda: datetime.now(
                ZoneInfo(user.timezone or "Asia/Shanghai")
            ).strftime("%Y-%m-%d %H:%M:%S"),
            ai_config=ai_config,
        )
        await _record_ai_usage(
            session,
            user_id=user.user_id,
            model=settings.AI_MODEL,
            purpose="deep_summary",
            success=result.success,
            error=result.error,
        )
        return result

    if db is not None:
        return await _run(db)
    async with db_session() as session:
        return await _run(session)


# ══════════════════════════════════════════════════════════════
# 阶段 2:抓取 + 关键词筛选
# ══════════════════════════════════════════════════════════════


def _merge_crawl_config(base: dict, user: UserCtx) -> dict:
    """把 per-user 偏好叠加到 trendradar 的完整默认配置上(抓取阶段用)

    base 来自 trendradar.load_config():提供 REQUEST_INTERVAL / USE_PROXY /
    WEIGHT_CONFIG / RANK_THRESHOLD 等抓取与统计所需的默认键;
    per-user 覆盖平台、RSS、AI、报告模式、时区等。
    """
    per = build_config_for_user(user)

    cfg = dict(base)
    for key in ("PLATFORMS", "REPORT_MODE", "TIMEZONE", "LANGUAGE", "DEBUG"):
        cfg[key] = per[key]

    # 存储:用绝对路径 + 仅 SQLite(OR 引擎侧不需要 txt/html 快照)
    cfg["STORAGE"] = per["STORAGE"]

    # RSS:保留 base 的抓取参数(超时/间隔/新鲜度),仅覆盖开关与源列表
    cfg["RSS"] = {
        **base.get("RSS", {}),
        "ENABLED": per["RSS"]["ENABLED"],
        "FEEDS": per["RSS"]["FEEDS"],
    }

    # 筛选策略:统一走关键词(MVP 不启用 AI 筛选)
    cfg["FILTER"] = {"METHOD": "keyword", "PRIORITY_SORT_ENABLED": False}

    # AI:模型配置用全局 key;关闭 trendradar 内置 AI 分析(深度总结由我们自己做)
    cfg["AI"] = per["AI"]
    cfg["AI_ANALYSIS"] = {**base.get("AI_ANALYSIS", {}), "ENABLED": False}

    return cfg


def _write_user_frequency_file(user: UserCtx) -> str:
    """把用户的关键词组 + 全局过滤词写成一个 trendradar 频率词文件

    词组结构由 render_frequency_words 渲染为 frequency_words.txt 语法
    ([组别名] / 普通词 / +必须词 / !排除词 / @条数)。
    两者都为空时 → 无词组 → 统计层退化为"全部新闻",避免无谓过滤。
    """
    work_dir = get_settings().TRENDRADAR_WORK_DIR
    out_dir = os.path.join(work_dir, "output")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f".user_freq_{user.user_id}.txt")

    groups: list[dict] = []
    for s in user.subscriptions:
        if s.type != "keyword":
            continue
        cfg = dict(s.config or {})
        # 早期版本每个关键词独占一行(target 存词本身),这里补成单词语组,
        # 否则老数据的词会被静默丢弃 → 用户突然收到全部新闻
        if not cfg.get("words") and not cfg.get("required") and s.target.strip():
            cfg["words"] = [s.target.strip()]
        groups.append(cfg)

    global_filters: list[str] = []
    for s in user.subscriptions:
        if s.type == "global_filter":
            global_filters.extend(str(w) for w in (s.config or {}).get("words", []) or [])

    with open(path, "w", encoding="utf-8") as f:
        f.write(render_frequency_words(groups, global_filters))
    return path


@dataclass
class CrawlOutcome:
    """一次"抓取 + 关键词筛选"的产出"""

    stats: list[dict] = field(default_factory=list)
    rss_stats: list[dict] = field(default_factory=list)
    platforms: list[str] = field(default_factory=list)  # 抓取成功的平台 id
    failed: list[str] = field(default_factory=list)  # 抓取失败的平台 id
    fetched: int = 0  # 本次抓到的去重条目数


def _crawl_sync(user: UserCtx) -> CrawlOutcome:
    """同步抓取 + 筛选(供 asyncio.to_thread 调用)

    复用 trendradar 的 NewsAnalyzer 抓取/存储/统计方法,但不触发通知。
    """
    from trendradar.__main__ import NewsAnalyzer
    from trendradar.core import load_config

    settings = get_settings()
    config_path = os.path.join(settings.TRENDRADAR_WORK_DIR, "config", "config.yaml")
    base_cfg = load_config(config_path)
    cfg = _merge_crawl_config(base_cfg, user)

    analyzer = NewsAnalyzer(cfg)
    freq_file = _write_user_frequency_file(user)
    analyzer.frequency_file = freq_file

    try:
        # 1. 抓取热榜(写入 storage,供跨批次累积)
        results, _id_to_name, failed_ids = analyzer._crawl_data()
        # 2. 抓取 RSS(未配置时内部直接返回空)
        rss_stats, _rss_new, _raw, _urls = analyzer._crawl_rss_data()
        # 3. 读取当天累积数据 → 关键词筛选 → stats
        stats: list[dict] = []
        analysis = analyzer._load_analysis_data(quiet=True)
        if analysis:
            (
                all_results,
                id_to_name,
                title_info,
                new_titles,
                word_groups,
                filter_words,
                global_filters,
            ) = analysis
            stats, _total = analyzer.ctx.count_frequency(
                all_results,
                word_groups,
                filter_words,
                id_to_name,
                title_info,
                new_titles,
                mode=user.schedule.report_mode,
                global_filters=global_filters,
                quiet=True,
            )
        return CrawlOutcome(
            stats=stats,
            rss_stats=list(rss_stats or []),
            platforms=list(results.keys()),
            failed=list(failed_ids),
            fetched=sum(len(v) for v in results.values()),
        )
    finally:
        if os.path.exists(freq_file):
            os.remove(freq_file)
        analyzer.ctx.cleanup()


async def crawl_and_filter_for_user(user: UserCtx) -> CrawlOutcome:
    """抓取平台热榜 + RSS,并按用户关键词筛选。

    复用 trendradar 的抓取/存储/统计能力(零上游改动)。抓取为阻塞 I/O,
    放到线程池执行;过程中临时切换工作目录以兼容 trendradar 的相对路径约定。
    """
    settings = get_settings()
    work_dir = settings.TRENDRADAR_WORK_DIR
    # os.chdir 是进程级状态:worker 里多个用户的抓取会并发执行,
    # 不加锁会互相把对方切到别的工作目录,导致读错 config、写错 output。
    async with _CWD_LOCK:
        prev_cwd = os.getcwd()
        os.chdir(work_dir)
        try:
            return await asyncio.to_thread(_crawl_sync, user)
        finally:
            os.chdir(prev_cwd)


def _load_latest_sync(user: UserCtx) -> CrawlOutcome:
    """只读取当天已落库的数据并做关键词筛选,不发起任何抓取"""
    from trendradar.__main__ import NewsAnalyzer
    from trendradar.core import load_config

    settings = get_settings()
    config_path = os.path.join(settings.TRENDRADAR_WORK_DIR, "config", "config.yaml")
    cfg = _merge_crawl_config(load_config(config_path), user)

    analyzer = NewsAnalyzer(cfg)
    freq_file = _write_user_frequency_file(user)
    analyzer.frequency_file = freq_file

    try:
        stats: list[dict] = []
        analysis = analyzer._load_analysis_data(quiet=True)
        if analysis:
            (
                all_results,
                id_to_name,
                title_info,
                new_titles,
                word_groups,
                filter_words,
                global_filters,
            ) = analysis
            stats, _total = analyzer.ctx.count_frequency(
                all_results,
                word_groups,
                filter_words,
                id_to_name,
                title_info,
                new_titles,
                mode=user.schedule.report_mode,
                global_filters=global_filters,
                quiet=True,
            )
        return CrawlOutcome(stats=stats, rss_stats=[], platforms=[], failed=[], fetched=0)
    finally:
        if os.path.exists(freq_file):
            os.remove(freq_file)
        analyzer.ctx.cleanup()


async def load_latest_stats_for_user(user: UserCtx) -> CrawlOutcome:
    """读取最近一次抓取的数据并按用户关键词筛选(供渠道测试等"不重抓"场景)"""
    settings = get_settings()
    async with _CWD_LOCK:
        prev_cwd = os.getcwd()
        os.chdir(settings.TRENDRADAR_WORK_DIR)
        try:
            return await asyncio.to_thread(_load_latest_sync, user)
        finally:
            os.chdir(prev_cwd)


# ══════════════════════════════════════════════════════════════
# 阶段 2:流水线编排
# ══════════════════════════════════════════════════════════════


async def run_pipeline_for_user(
    user_id: int,
    *,
    stats: list[dict] | None = None,
    rss_stats: list[dict] | None = None,
    db: AsyncSession | None = None,
) -> dict[str, Any]:
    """按 user_id 执行流水线:加载上下文 → 抓取筛选 → AI 深度总结 → 报告投递。

    抓取/渲染/投递可通过 stats 注入已抓取数据以单独验证后续阶段(测试用)。

    Returns:
        各阶段执行摘要
    """
    if db is not None:
        return await _run_pipeline(user_id, stats, rss_stats, db)
    async with db_session() as session:
        return await _run_pipeline(user_id, stats, rss_stats, session)


async def _run_pipeline(
    user_id: int,
    stats: list[dict] | None,
    rss_stats: list[dict] | None,
    db: AsyncSession,
) -> dict[str, Any]:
    result: dict[str, Any] = {"user_id": user_id, "ok": False, "steps": {}}

    # 1. 加载用户上下文
    user = await _load_user_ctx(user_id, db)
    if not user:
        result["error"] = "用户不存在"
        return result
    result["steps"]["load_ctx"] = {
        "subscriptions": len(user.subscriptions),
        "channels": len(user.channels),
        "ai_summary": user.schedule.enable_ai_summary,
    }

    # 2. 抓取+筛选(如未注入 stats,则调用抓取阶段)
    if stats is None:
        outcome = await crawl_and_filter_for_user(user)
        stats, rss_stats = outcome.stats, outcome.rss_stats
    result["steps"]["crawl"] = {"hotlist": len(stats or []), "rss": len(rss_stats or [])}

    # 3. 外部推送信源:把待消费条目并入 stats(自建爬虫等长尾来源)
    inbound_group, inbound_ids = await inbound_service.load_pending_group(
        db, user_id, user.timezone
    )
    if inbound_group:
        stats = [inbound_group, *(stats or [])]
    result["steps"]["inbound"] = {"pending": len(inbound_ids)}

    # 4. 事件聚合:同一事件的多平台报道只保留代表条目
    # 热度在聚合里按"独立来源数 + 24h 半衰期"计算;推送与 AI 总结都消费去重后的结果
    agg = aggregate_stats(stats or [])
    stats = agg.stats
    agg_rss = aggregate_stats(rss_stats or []) if rss_stats else None
    if agg_rss is not None:
        rss_stats = agg_rss.stats
    result["steps"]["events"] = {
        "hotlist": {
            "titles": agg.total_titles,
            "events": len(agg.events),
            "merged": agg.merged_events,
            "removed": agg.removed,
        },
        "rss": {
            "titles": agg_rss.total_titles if agg_rss else 0,
            "events": len(agg_rss.events) if agg_rss else 0,
            "merged": agg_rss.merged_events if agg_rss else 0,
            "removed": agg_rss.removed if agg_rss else 0,
        },
    }

    # 5. 报告编排:组内按事件热度排序,限制单来源与单分组条数
    # 聚合只做去重,这一步决定"谁进报告、进几条",避免单一平台刷屏与报告过长
    settings = get_settings()
    plan = plan_stats(
        stats or [],
        max_per_source=settings.REPORT_MAX_PER_SOURCE,
        max_per_group=settings.REPORT_MAX_ITEMS_PER_GROUP,
    )
    stats = plan.stats
    result["steps"]["report_plan"] = {
        "before": plan.total_before,
        "after": plan.total_after,
        "dropped_per_source": plan.dropped_per_source,
        "dropped_per_group": plan.dropped_per_group,
        "max_per_source": settings.REPORT_MAX_PER_SOURCE,
        "max_per_group": settings.REPORT_MAX_ITEMS_PER_GROUP,
    }

    # 6. 正文级 AI 深度总结
    ai_result = await run_ai_deep_summary_for_user(user, stats or [], rss_stats, db=db)
    if ai_result is None:
        result["steps"]["ai_deep_summary"] = {"enabled": False}
    else:
        result["steps"]["ai_deep_summary"] = {
            "enabled": True,
            "success": ai_result.success,
            "skipped": ai_result.skipped,
            "analyzed": ai_result.analyzed,
            "total_candidates": ai_result.total_candidates,
            "error": ai_result.error,
        }
        result["ai_deep_summary"] = ai_result

    # 7. 报告渲染 + 多渠道投递
    # 投递不幂等(重跑会让用户收到重复消息),因此这里不向上抛异常触发重试,
    # 而是把失败原因收进结果:worker 记日志,单渠道失败已在 notification_logs 留痕。
    try:
        delivery = await deliver_report_for_user(user, stats or [], rss_stats, db=db)
        result["steps"]["delivery"] = {
            "enabled": delivery["enabled"],
            "skipped": delivery["skipped"],
            "reason": delivery["reason"],
            "report_type": delivery["report_type"],
            "results": delivery["results"],
        }
    except Exception as e:  # noqa: BLE001 - 投递异常需转成结果,避免任务重试造成重复推送
        logger.exception("用户 %s 投递阶段异常", user_id)
        result["steps"]["delivery"] = {
            "enabled": True,
            "skipped": False,
            "error": f"{type(e).__name__}: {e}",
        }
        result["ok"] = False
        return result

    # 本次推送涉及的外部条目标记为已消费;投递异常时保持 pending,留给下一次
    await inbound_service.mark_consumed(db, inbound_ids)
    result["ok"] = True
    return result