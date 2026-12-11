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


async def main() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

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
