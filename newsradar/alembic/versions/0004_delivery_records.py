"""投递记录:notification_logs 改为逐次记录(新增渠道/来源/条目数等字段)

Revision ID: 0004_delivery_records
Revises: 0003_article_content_cache
Create Date: 2026-12-11 12:00:00

"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004_delivery_records"
down_revision: str | None = "0003_article_content_cache"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 原来按 (user_id, channel, report_date) 去重,一天只留一行,无法留痕;
    # 改为每次投递一行。
    with op.batch_alter_table("notification_logs") as batch:
        batch.add_column(sa.Column("channel_id", sa.BigInteger(), nullable=True))
        batch.add_column(
            sa.Column("trigger", sa.String(length=16), nullable=False, server_default="schedule")
        )
        batch.add_column(
            sa.Column("items", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(sa.Column("detail", sa.Text(), nullable=True))
        batch.create_foreign_key(
            "fk_notification_logs_channel_id",
            "delivery_channels",
            ["channel_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("ix_notification_logs_user_sent", ["user_id", "sent_at"])

    # unique 约束名在各数据库不一致,统一用 batch 模式按名字删除
    with op.batch_alter_table("notification_logs") as batch:
        batch.drop_constraint("uq_notification_logs_user_channel_date", type_="unique")


def downgrade() -> None:
    with op.batch_alter_table("notification_logs") as batch:
        batch.create_unique_constraint(
            "uq_notification_logs_user_channel_date", ["user_id", "channel", "report_date"]
        )
        batch.drop_index("ix_notification_logs_user_sent")
        batch.drop_constraint("fk_notification_logs_channel_id", type_="foreignkey")
        batch.drop_column("detail")
        batch.drop_column("items")
        batch.drop_column("trigger")
        batch.drop_column("channel_id")
