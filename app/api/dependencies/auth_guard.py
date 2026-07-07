from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from uuid import UUID

from app.core.database import get_async_db
from app.core.config import settings
from app.core.security import ALGORITHM
from app.models.identity import User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl=f"/auth/login")

async def get_current_user(
    db: AsyncSession = Depends(get_async_db), 
    token: str = Depends(oauth2_scheme)
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate authorization signatures.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[ALGORITHM])
        user_id: str = payload.get("sub")
        if user_id is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception
        
    result = await db.execute(select(User).where(User.id == UUID(user_id)))
    user = result.scalar_one_or_none()
    
    if user is None:
        raise credentials_exception
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Inactive user account profile context.")
        
    return user

async def get_current_active_verified_user(
    current_user: User = Depends(get_current_user)
) -> User:
    """
    Enforce first-time password change only for users with role='user'.
    Admins and owners bypass this check.
    """

    if (
        current_user.role == "user"
        and current_user.requires_password_change
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "TEMPORARY_PASSWORD_CHALLENGE",
                "message": "Platform execution restricted. Temporary password update operation required."
            }
        )

    return current_user