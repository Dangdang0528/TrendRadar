"""修复 SQLite 下 BIGINT 主键不能自增的问题

Revision ID: 0005_sqlite_pk_autoincrement
Revises: 0004_delivery_records
Create Date: 2026-12-11 13:00:00

背景:
    0001~0003 用 `BIGINT PRIMARY KEY` 建表。SQLite 里只有 `INTEGER PRIMARY KEY`
    才是 rowid 别名,`BIGINT PRIMARY KEY` 不会自动分配 id,插入时不显式给 id
    就报 `NOT NULL constraint failed: <table>.id`。
    生产 PostgreSQL 不受影响(BIGINT + identity 正常自增)。

处理:
    - 0001~0003 已改为 `bigint_pk()`(SQLite 生成 INTEGER),新库直接正确;
    - 本迁移负责把**已按旧方式建好**的 SQLite 库重建为 INTEGER 主键。
    - PostgreSQL 分支为空操作。
"""
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005_sqlite_pk_autoincrement"
down_revision: str | None = "0004_delivery_records"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 以 BIGINT 自增主键建表的表(user_schedules 主键是 user_id,不涉及)
_TABLES = (
    "users",
    "subscriptions",
    "delivery_channels",
    "notification_logs",
    "ai_usage",
    "article_contents",
)


def _sqlite_id_is_bigint(bind: sa.engine.Connection, table: str) -> bool:
    insp = sa.inspect(bind)
    cols = insp.get_columns(table)
    for c in cols:
        if c["name"] == "id":
            return "BIGINT" in str(c["type"]).upper()
    return False


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return

    existing = set(sa.inspect(bind).get_table_names())
    for table in _TABLES:
        if table not in existing:
            continue
        if not _sqlite_id_is_bigint(bind, table):
            continue
        with op.batch_alter_table(table, recreate="always") as batch:
            batch.alter_column(
                "id",
                existing_type=sa.BigInteger(),
                type_=sa.Integer(),
                existing_nullable=False,
                autoincrement=True,
            )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return

    existing = set(sa.inspect(bind).get_table_names())
    for table in _TABLES:
        if table not in existing:
            continue
        if _sqlite_id_is_bigint(bind, table):
            continue
        with op.batch_alter_table(table, recreate="always") as batch:
            batch.alter_column(
                "id",
                existing_type=sa.Integer(),
                type_=sa.BigInteger(),
                existing_nullable=False,
                autoincrement=True,
            )
