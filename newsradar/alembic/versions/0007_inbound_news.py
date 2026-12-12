"""外部推送(扩信源):推送条目与推送令牌

Revision ID: 0007_inbound_news
Revises: 0006_content_quality
Create Date: 2026-12-12 20:10:00

背景:
    内置平台与 RSS 之外,还需要一个通用的"外部推送"入口:自建爬虫/自动化工具
    通过 HTTP 把新闻推给指定用户,补齐长尾信源。

    - inbound_news:推送条目,status=pending 时会在下次流水线并入"外部推送"分组,
      投递成功后置为 consumed;(user_id, fingerprint) 唯一,避免重复入库。
    - inbound_tokens:每用户一个推送令牌,只存 SHA-256 摘要,明文仅创建时返回一次。
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

from app.db_types import bigint_pk

revision: str = "0007_inbound_news"
down_revision: str | None = "0006_content_quality"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "inbound_news",
        sa.Column("id", bigint_pk(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(length=64), server_default="", nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), server_default="", nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("fingerprint", sa.String(length=40), nullable=False),
        sa.Column(
            "status", sa.String(length=16), server_default="pending", nullable=False
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id", "fingerprint", name="uq_inbound_news_user_fingerprint"
        ),
    )
    op.create_index("ix_inbound_news_user_id", "inbound_news", ["user_id"])
    op.create_index(
        "ix_inbound_news_user_created", "inbound_news", ["user_id", "created_at"]
    )

    op.create_table(
        "inbound_tokens",
        sa.Column("id", bigint_pk(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("prefix", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
    )
    op.create_index(
        "ix_inbound_tokens_token_hash", "inbound_tokens", ["token_hash"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ix_inbound_tokens_token_hash", table_name="inbound_tokens")
    op.drop_table("inbound_tokens")
    op.drop_index("ix_inbound_news_user_created", table_name="inbound_news")
    op.drop_index("ix_inbound_news_user_id", table_name="inbound_news")
    op.drop_table("inbound_news")
