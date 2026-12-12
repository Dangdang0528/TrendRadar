# coding=utf-8
"""FastAPI 依赖注入"""

from typing import Annotated

from fastapi import Depends, Header, HTTPException, status
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
from app.models.user import User

settings = get_settings()

BEARER_HEADER = "Authorization"
INGEST_TOKEN_HEADER = "X-Ingest-Token"


async def get_current_user(
    authorization: Annotated[str | None, Header()] = None,
    db: Annotated[AsyncSession, Depends(get_db)] = None,
) -> User:
    """从 Bearer token 解析当前用户"""

    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header",
        )

    token = authorization.removeprefix("Bearer ").strip()
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=["HS256"])
        user_id = int(payload.get("sub"))
    except (JWTError, ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token invalid or expired",
        )

    user = await db.get(User, user_id)
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
        )
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[AsyncSession, Depends(get_db)]


async def get_ingest_user(
    x_ingest_token: Annotated[str | None, Header(alias=INGEST_TOKEN_HEADER)] = None,
    db: Annotated[AsyncSession, Depends(get_db)] = None,
) -> User:
    """推送接口鉴权:外部系统用 X-Ingest-Token(不是用户 JWT)"""
    from app.services.inbound_service import find_user_by_token

    if not x_ingest_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"缺少 {INGEST_TOKEN_HEADER} 请求头",
        )
    token = await find_user_by_token(db, x_ingest_token)
    if token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="推送令牌无效或已撤销",
        )
    user = await db.get(User, token.user_id)
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
        )
    return user


IngestUser = Annotated[User, Depends(get_ingest_user)]
