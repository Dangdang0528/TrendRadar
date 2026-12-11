# coding=utf-8
"""跨数据库的类型约定

SQLite 只有 `INTEGER PRIMARY KEY` 才是 rowid 别名(可自增);
`BIGINT PRIMARY KEY` 不会自动分配 id,插入时不带 id 就报 NOT NULL 错误。
生产(PostgreSQL)仍用 BIGINT,SQLite 降级为 INTEGER。
"""

import sqlalchemy as sa


def bigint_pk() -> sa.types.TypeEngine:
    """自增主键类型:BIGINT(PostgreSQL)/ INTEGER(SQLite)"""
    return sa.BigInteger().with_variant(sa.Integer(), "sqlite")
