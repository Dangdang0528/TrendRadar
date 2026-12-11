# coding=utf-8
"""推送日志 ORM 模型

一行 = 一次投递事件(不再按天去重),用于「投递记录」页面追溯。
trigger 区分来源:schedule(定时)/test(渠道测试)/manual(手动抓取)。
"""

from datetime import date, datetime

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class NotificationLog(Base):
    """推送日志"""

    __tablename__ = "notification_logs"
    __table_args__ = (Index("ix_notification_logs_user_sent", "user_id", "sent_at"),)

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True, autoincrement=True,
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    # 渠道被删除后置空,记录仍保留(历史可追溯)
    channel_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("delivery_channels.id", ondelete="SET NULL"), nullable=True
    )
    trigger: Mapped[str] = mapped_column(String(16), nullable=False, default="schedule")
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)  # success / failed / skipped
    items: Mapped[int] = mapped_column(Integer, nullable=False, default=0)  # 本次投递条目数
    detail: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
