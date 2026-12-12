"""正文抽取质量闸门:结果分类、失败原因与重试计数

Revision ID: 0006_content_quality
Revises: 0005_sqlite_pk_autoincrement
Create Date: 2026-12-12 10:00:00

背景:
    旧表只有 success 布尔值,失败原因丢失,且失败即永久跳过——超时、反爬页
    这类可恢复失败也再没机会重试。新增四列支撑质量闸门:
    - status:ok / empty / too_short / blocked / http_error / timeout / network_error
    - error:失败原因(便于排查)
    - attempts:已尝试次数(达上限即放弃)
    - last_attempt_at:最近尝试时间(可重试失败按窗口退避)

    历史行按 success 回填:成功 → ok,失败 → failed,attempts 记为 1。
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0006_content_quality"
down_revision: str | None = "0005_sqlite_pk_autoincrement"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "article_contents",
        sa.Column("status", sa.String(length=16), nullable=False, server_default="unknown"),
    )
    op.add_column("article_contents", sa.Column("error", sa.Text(), nullable=True))
    op.add_column(
        "article_contents",
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "article_contents",
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
    )

    # 历史行回填:有正文才算成功;尝试次数至少记 1,避免被当成"从未抓过"再打一遍
    op.execute(
        "UPDATE article_contents SET status = CASE WHEN success THEN 'ok' ELSE 'failed' END,"
        " attempts = 1"
    )


def downgrade() -> None:
    with op.batch_alter_table("article_contents") as batch:
        batch.drop_column("last_attempt_at")
        batch.drop_column("attempts")
        batch.drop_column("error")
        batch.drop_column("status")
