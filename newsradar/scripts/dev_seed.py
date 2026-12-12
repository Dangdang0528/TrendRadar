"""开发环境种子数据:建表 + demo 账号 + 全平台 + 一条关键词订阅

幂等:已存在则跳过。用于环境重置后快速恢复可测试状态。
用法:cd newsradar && .venv/bin/python scripts/dev_seed.py
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

import app.models  # noqa: F401,E402  注册全部 ORM 模型
from app.config import get_settings  # noqa: E402
from app.db import AsyncSessionLocal, Base, engine  # noqa: E402
from app.models.subscription import Subscription  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services.auth_service import hash_password  # noqa: E402
from app.services.subscription_service import (  # noqa: E402
    create_subscription,
    load_platform_catalog,
    replace_platforms,
)

DEMO_EMAIL = "demo@example.com"
DEMO_PASSWORD = "demo12345"


async def _ensure_dev_columns(conn) -> None:
    """开发库兼容:create_all 不会给已存在的表补新列(生产由 alembic 负责)。

    run-dev.sh 的契约是「幂等」,所以对正文质量闸门新增的列做一次轻量 ALTER,
    避免每次加字段都要删库重来。
    """
    if not get_settings().DATABASE_URL.startswith("sqlite"):
        return
    cursor = await conn.exec_driver_sql("PRAGMA table_info(article_contents)")
    existing = {row[1] for row in cursor.all()}
    additions = {
        "status": "VARCHAR(16) NOT NULL DEFAULT 'unknown'",
        "error": "TEXT",
        "attempts": "INTEGER NOT NULL DEFAULT 0",
        "last_attempt_at": "DATETIME",
    }
    for name, ddl in additions.items():
        if name not in existing:
            await conn.exec_driver_sql(
                f"ALTER TABLE article_contents ADD COLUMN {name} {ddl}"
            )
            print(f"  为 article_contents 补列 {name}")

    # 历史行回填:有正文才算成功;其它标记为失败
    await conn.exec_driver_sql(
        "UPDATE article_contents SET status = CASE WHEN success THEN 'ok' ELSE 'failed' END,"
        " attempts = 1 WHERE status = 'unknown'"
    )


async def main() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await _ensure_dev_columns(conn)

    async with AsyncSessionLocal() as db:
        user = (
            await db.execute(select(User).where(User.email == DEMO_EMAIL))
        ).scalar_one_or_none()
        if user is None:
            user = User(email=DEMO_EMAIL, password_hash=hash_password(DEMO_PASSWORD))
            db.add(user)
            await db.commit()
            await db.refresh(user)
            print(f"  创建账号 {DEMO_EMAIL} / {DEMO_PASSWORD}")
        else:
            print(f"  账号已存在 {DEMO_EMAIL}")

        user_id = user.id

    async with AsyncSessionLocal() as db:
        existing = (
            await db.execute(
                select(Subscription).where(
                    Subscription.user_id == user_id, Subscription.type == "platform"
                )
            )
        ).scalars().all()
        if not existing:
            ids = [p["id"] for p in load_platform_catalog()]
            await replace_platforms(db, user_id, ids)
            # service 层只 flush,commit 由 API 层负责;脚本需自行提交
            await db.commit()
            print(f"  选中全部 {len(ids)} 个平台")
        else:
            print(f"  平台选择已存在({len(existing)} 个)")

    async with AsyncSessionLocal() as db:
        has_keyword = (
            await db.execute(
                select(Subscription).where(
                    Subscription.user_id == user_id, Subscription.type == "keyword"
                )
            )
        ).scalars().first()
        if not has_keyword:
            await create_subscription(
                db,
                user_id,
                type="keyword",
                target="",
                name="科技财经",
                config={"alias": "科技", "words": ["AI", "芯片", "人工智能"]},
            )
            await db.commit()
            print("  创建关键词订阅「科技财经」")
        else:
            print("  关键词订阅已存在")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
