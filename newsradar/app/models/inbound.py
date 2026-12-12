# coding=utf-8
"""外部推送(扩信源)ORM 模型

内置平台/RSS 覆盖不到的站点,可以由外部系统(自建爬虫、n8n/Zapier、
RSS 转 HTTP 的小服务)通过推送接口送进 NewsRadar。

流程:推送条目先以 pending 入库 → 下次流水线运行时并入"外部推送"分组,
参与事件聚合、AI 总结与多渠道投递 → 投递成功后标记 consumed。
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

# inbound_news.status
STATUS_PENDING = "pending"
STATUS_CONSUMED = "consumed"


class InboundNews(Base):
    """一条外部推送进来的新闻"""

    __tablename__ = "inbound_news"
    # fingerprint 由"归一化标题 + URL"生成:同一用户重复推送同一条只保留一份
    __table_args__ = (
        UniqueConstraint("user_id", "fingerprint", name="uq_inbound_news_user_fingerprint"),
        Index("ix_inbound_news_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 来源标识(外部系统自报,如 "我的爬虫" / "36氪")
    source: Mapped[str] = mapped_column(String(64), default="", server_default="", nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(40), nullable=False)
    # pending=待并入下一次推送;consumed=已被某次流水线消费
    status: Mapped[str] = mapped_column(
        String(16), default=STATUS_PENDING, server_default=STATUS_PENDING, nullable=False
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class InboundToken(Base):
    """用户的推送令牌(每个用户最多一个,可轮换)

    只存 SHA-256 摘要:数据库泄露也无法反推明文令牌;令牌明文仅在创建时返回一次。
    """

    __tablename__ = "inbound_tokens"

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    # 令牌前缀(如 nr_ab12cd),用于界面展示"当前是哪一个",不泄露完整令牌
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
