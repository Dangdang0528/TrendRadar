# coding=utf-8
"""投递渠道业务服务"""

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.delivery_channel import DeliveryChannel
from app.services.crypto import decrypt_credential, encrypt_credential


async def list_channels(db: AsyncSession, user_id: int) -> list[DeliveryChannel]:
    stmt = (
        select(DeliveryChannel)
        .where(DeliveryChannel.user_id == user_id)
        .order_by(DeliveryChannel.priority.desc(), DeliveryChannel.created_at.asc())
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def create_channel(
    db: AsyncSession, user_id: int,
    channel: str, label: str | None, credential: dict[str, Any],
    priority: int = 0,
) -> DeliveryChannel:
    enc = encrypt_credential(credential)
    ch = DeliveryChannel(
        user_id=user_id, channel=channel, label=label,
        credential_encrypted=enc, priority=priority, enabled=True,
    )
    db.add(ch)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise ValueError("渠道创建失败")
    await db.refresh(ch)
    return ch


async def update_channel(
    db: AsyncSession, user_id: int, channel_id: int,
    label: str | None = None, credential: dict[str, Any] | None = None,
    priority: int | None = None, enabled: bool | None = None,
) -> DeliveryChannel:
    ch = await db.get(DeliveryChannel, channel_id)
    if not ch or ch.user_id != user_id:
        raise ValueError("渠道不存在")
    if label is not None:
        ch.label = label
    if credential is not None:
        ch.credential_encrypted = encrypt_credential(credential)
    if priority is not None:
        ch.priority = priority
    if enabled is not None:
        ch.enabled = enabled
    await db.flush()
    await db.refresh(ch)
    return ch


async def delete_channel(db: AsyncSession, user_id: int, channel_id: int) -> bool:
    stmt = (
        delete(DeliveryChannel)
        .where(DeliveryChannel.id == channel_id, DeliveryChannel.user_id == user_id)
    )
    result = await db.execute(stmt)
    return result.rowcount > 0


async def get_decrypted_channel(
    db: AsyncSession, user_id: int, channel_id: int,
) -> tuple[DeliveryChannel, dict[str, Any]] | None:
    """取渠道并解密凭证(给投递用)"""
    ch = await db.get(DeliveryChannel, channel_id)
    if not ch or ch.user_id != user_id:
        return None
    return ch, decrypt_credential(ch.credential_encrypted)


# 各渠道凭证必填项(缺失时给出明确提示,避免下游 KeyError)
_REQUIRED_CRED = {
    "feishu": ("webhook_url",),
    "telegram": ("bot_token", "chat_id"),
    "webhook": ("url",),
    "email": ("to_email",),
}


def _missing_cred(channel: str, cred: dict[str, Any]) -> list[str]:
    return [k for k in _REQUIRED_CRED.get(channel, ()) if not cred.get(k)]


async def test_channel(
    db: AsyncSession, user_id: int, channel_id: int,
) -> dict[str, Any]:
    """按渠道设置执行一次真实投递

    与正式推送走同一条链路(render → dispatcher),但只发这一个渠道、
    并绕开 channel_filter。数据取最近一次已抓取的热榜,不重新抓取。
    """
    from dataclasses import replace

    from app.adapters import pipeline_runner as pr
    from app.adapters.delivery import deliver_report_for_user, record_delivery
    from app.adapters.config_provider import UserChannelSpec

    test_at = datetime.now(timezone.utc)
    pair = await get_decrypted_channel(db, user_id, channel_id)
    if not pair:
        return {"success": False, "message": "渠道不存在", "sent_at": test_at}
    ch, cred = pair

    missing = _missing_cred(ch.channel, cred)
    if missing:
        msg = f"凭证不完整,缺少 {', '.join(missing)}"
        await record_delivery(
            db, user_id=user_id, channel=ch.channel, channel_id=ch.id,
            trigger="test", status="failed", detail=msg,
        )
        return {"success": False, "message": msg, "sent_at": test_at}

    user = await pr._load_user_ctx(user_id, db)
    if not user:
        return {"success": False, "message": "用户不存在", "sent_at": test_at}

    # 只保留目标渠道,并绕开 channel_filter(测试就要测这一个);
    # report_mode 强制 current:incremental 只报"相比上批次新增"的条目,
    # 刚抓完再读会得到空集,测试会误报"无匹配内容"。
    spec = next((c for c in user.channels if c.id == ch.id), None) or UserChannelSpec(
        channel=ch.channel, label=ch.label, credential=cred, id=ch.id,
    )
    target = replace(
        user,
        channels=[spec],
        schedule=replace(
            user.schedule, channel_filter=None, report_mode="current",
        ),
    )

    outcome = await pr.load_latest_stats_for_user(target)
    if not outcome.stats:
        msg = "暂无已抓取的热榜数据,请先在「订阅」页点「立即抓取」"
        await record_delivery(
            db, user_id=user_id, channel=ch.channel, channel_id=ch.id,
            trigger="test", status="skipped", detail=msg,
        )
        return {"success": False, "message": msg, "sent_at": test_at}

    try:
        result = await deliver_report_for_user(
            target, outcome.stats, outcome.rss_stats, db=db, trigger="test",
        )
    except Exception as e:
        msg = f"{type(e).__name__}: {e}"
        await record_delivery(
            db, user_id=user_id, channel=ch.channel, channel_id=ch.id,
            trigger="test", status="failed", detail=msg, error=str(e),
        )
        return {"success": False, "message": f"投递异常: {msg}", "sent_at": test_at}

    if result.get("skipped"):
        reason = result.get("reason") or "已跳过"
        await record_delivery(
            db, user_id=user_id, channel=ch.channel, channel_id=ch.id,
            trigger="test", status="skipped", detail=reason,
        )
        return {"success": False, "message": f"未发送:{reason}", "sent_at": test_at}

    results = result.get("results") or {}
    ok = bool(results) and all(results.values())
    items = int(result.get("items") or 0)
    if ok:
        msg = f"已投递 {items} 条到 {ch.channel}"
    else:
        msg = f"{ch.channel} 投递失败(已记录到投递记录)"
    return {
        "success": ok,
        "message": msg,
        "sent_at": test_at,
        "items": items,
        "report_type": result.get("report_type"),
    }


async def list_deliveries(
    db: AsyncSession, user_id: int, limit: int = 50, channel: str | None = None,
) -> list[Any]:
    """投递记录(按时间倒序)"""
    from app.models.notification_log import NotificationLog

    stmt = (
        select(NotificationLog)
        .where(NotificationLog.user_id == user_id)
        .order_by(NotificationLog.sent_at.desc(), NotificationLog.id.desc())
        .limit(limit)
    )
    if channel:
        stmt = stmt.where(NotificationLog.channel == channel)
    return list((await db.execute(stmt)).scalars().all())
