# coding=utf-8
"""外部推送(扩信源)服务

职责:
- 推送令牌的签发/轮换/撤销(只存 SHA-256,明文仅返回一次)
- 推送条目去重入库(fingerprint = 归一化标题 + URL)
- 把 pending 条目翻译成 trendradar 的 stats 分组,供流水线/事件页消费

分组名固定为"外部推送",进入报告后自成一节,也会参与事件聚合与 AI 总结。
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.inbound import (
    STATUS_CONSUMED,
    STATUS_PENDING,
    InboundNews,
    InboundToken,
)
from app.services.event_cluster import normalize_title

# 推送条目在报告里的分组名
INBOUND_GROUP = "外部推送"
# 单次流水线最多并入的推送条数(避免外部灌入拖垮一次推送)
MAX_PENDING_PER_RUN = 200
# 事件页展示的时间窗(小时)
RECENT_HOURS = 24


def hash_token(raw: str) -> str:
    """令牌摘要(库里不保存明文)"""
    return hashlib.sha256(raw.strip().encode("utf-8")).hexdigest()


def _fingerprint(title: str, url: str) -> str:
    """同一用户下的去重键:归一化标题 + URL"""
    seed = f"{normalize_title(title)}\x00{(url or '').strip()}"
    return hashlib.sha1(seed.encode("utf-8")).hexdigest()


def _as_utc(moment: datetime | None) -> datetime | None:
    """SQLite 的 CURRENT_TIMESTAMP 是 naive UTC,统一补上时区再换算"""
    if moment is None:
        return None
    return moment.replace(tzinfo=timezone.utc) if moment.tzinfo is None else moment


# ══════════════════════════════════════════════════════════════
# 令牌
# ══════════════════════════════════════════════════════════════


async def get_token(db: AsyncSession, user_id: int) -> InboundToken | None:
    return (
        await db.execute(select(InboundToken).where(InboundToken.user_id == user_id))
    ).scalar_one_or_none()


async def find_user_by_token(db: AsyncSession, raw: str) -> InboundToken | None:
    if not raw or not raw.strip():
        return None
    return (
        await db.execute(
            select(InboundToken).where(InboundToken.token_hash == hash_token(raw))
        )
    ).scalar_one_or_none()


async def issue_token(db: AsyncSession, user_id: int) -> tuple[str, InboundToken]:
    """签发或轮换令牌,返回(明文, 记录)。明文不入库,只此一次可见。"""
    raw = f"nr_{secrets.token_urlsafe(24)}"
    now = datetime.now(timezone.utc)
    token = await get_token(db, user_id)
    if token is None:
        token = InboundToken(
            user_id=user_id, token_hash=hash_token(raw), prefix=raw[:10], created_at=now
        )
        db.add(token)
    else:
        token.token_hash = hash_token(raw)
        token.prefix = raw[:10]
        token.created_at = now
    await db.flush()
    return raw, token


async def revoke_token(db: AsyncSession, user_id: int) -> bool:
    result = await db.execute(delete(InboundToken).where(InboundToken.user_id == user_id))
    return bool(result.rowcount)


# ══════════════════════════════════════════════════════════════
# 推送入库
# ══════════════════════════════════════════════════════════════


async def push_news(
    db: AsyncSession,
    user_id: int,
    items: list[dict],
) -> dict[str, int]:
    """批量入库,按 (user_id, fingerprint) 去重

    Args:
        items: [{"title", "url", "source", "summary", "published_at"}]

    Returns:
        {"accepted": 新增条数, "duplicates": 重复条数}
    """
    prepared: list[InboundNews] = []
    seen: set[str] = set()
    duplicates = 0

    for item in items:
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        url = str(item.get("url") or "").strip()
        fingerprint = _fingerprint(title, url)
        if fingerprint in seen:
            duplicates += 1
            continue
        seen.add(fingerprint)
        prepared.append(
            InboundNews(
                user_id=user_id,
                source=str(item.get("source") or "").strip(),
                title=title,
                url=url,
                summary=(str(item["summary"]).strip() if item.get("summary") else None),
                fingerprint=fingerprint,
                published_at=item.get("published_at"),
            )
        )

    if not prepared:
        return {"accepted": 0, "duplicates": duplicates}

    # 已入库的同一条(不论 pending/consumed)都算重复,避免重复进推送
    existing = set(
        (
            await db.execute(
                select(InboundNews.fingerprint).where(
                    InboundNews.user_id == user_id,
                    InboundNews.fingerprint.in_([row.fingerprint for row in prepared]),
                )
            )
        ).scalars()
    )
    fresh = [row for row in prepared if row.fingerprint not in existing]
    duplicates += len(prepared) - len(fresh)

    db.add_all(fresh)
    await db.flush()
    return {"accepted": len(fresh), "duplicates": duplicates}


async def list_news(
    db: AsyncSession, user_id: int, limit: int = 20
) -> list[InboundNews]:
    return list(
        (
            await db.execute(
                select(InboundNews)
                .where(InboundNews.user_id == user_id)
                .order_by(InboundNews.created_at.desc(), InboundNews.id.desc())
                .limit(max(1, min(limit, 200)))
            )
        ).scalars()
    )


# ══════════════════════════════════════════════════════════════
# 翻译为 trendradar stats
# ══════════════════════════════════════════════════════════════


def _to_group(rows: list[InboundNews], tz_name: str) -> dict | None:
    if not rows:
        return None
    tz = ZoneInfo(tz_name or "Asia/Shanghai")
    titles = []
    for row in rows:
        happened = _as_utc(row.published_at) or _as_utc(row.created_at)
        local = happened.astimezone(tz) if happened else None
        titles.append(
            {
                "title": row.title,
                "source_name": row.source or INBOUND_GROUP,
                "url": row.url or "",
                "mobile_url": "",
                # 聚合的时间窗/热度衰减都用 ISO 时间
                "first_time": local.strftime("%Y-%m-%d %H:%M:%S") if local else "",
                "last_time": local.strftime("%Y-%m-%d %H:%M:%S") if local else "",
                "time_display": local.strftime("%H:%M") if local else "",
                "count": 1,
                "ranks": [1],
                "rank_threshold": 1,
                "is_new": True,
                "inbound_id": row.id,
            }
        )
    return {
        "word": INBOUND_GROUP,
        "count": len(titles),
        "position": 0,
        "percentage": 0.0,
        "titles": titles,
    }


async def load_pending_group(
    db: AsyncSession, user_id: int, tz_name: str
) -> tuple[dict | None, list[int]]:
    """取待消费的推送条目,返回(分组, 条目 id 列表)"""
    rows = list(
        (
            await db.execute(
                select(InboundNews)
                .where(
                    InboundNews.user_id == user_id,
                    InboundNews.status == STATUS_PENDING,
                )
                .order_by(InboundNews.created_at.asc(), InboundNews.id.asc())
                .limit(MAX_PENDING_PER_RUN)
            )
        ).scalars()
    )
    return _to_group(rows, tz_name), [row.id for row in rows]


async def load_recent_group(
    db: AsyncSession, user_id: int, tz_name: str, hours: int = RECENT_HOURS
) -> dict | None:
    """取最近 N 小时内推送的条目(含已消费),供事件页展示"""
    rows = await list_news(db, user_id, limit=MAX_PENDING_PER_RUN)
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    recent = [row for row in rows if (_as_utc(row.created_at) or cutoff) >= cutoff]
    return _to_group(recent, tz_name)


async def mark_consumed(db: AsyncSession, ids: list[int]) -> None:
    if not ids:
        return
    await db.execute(
        update(InboundNews)
        .where(InboundNews.id.in_(ids), InboundNews.status == STATUS_PENDING)
        .values(status=STATUS_CONSUMED, consumed_at=datetime.now(timezone.utc))
    )
