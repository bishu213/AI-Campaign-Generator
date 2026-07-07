import asyncio
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from datetime import datetime

from app.core.database import get_async_db
from app.core.security import verify_password, get_password_hash, create_access_token
from app.models.identity import User, Organization, UserRole
from app.models.ledger import CreditLedger
from app.schemas.identity import TokenResponse, FirstTimePasswordUpdateRequest, UserResponse
from app.api.dependencies.auth_guard import get_current_user

import secrets
import redis.asyncio as aioredis
from app.core.redis import get_redis_client
from app.core.email import send_transactional_email
from app.schemas.auth import ForgotPasswordRequest, VerifyOTPRequest, ResetPasswordRequest

router = APIRouter(prefix="/auth", tags=["Identity System & Authentication"])

@router.post("/login", response_model=TokenResponse)
async def login_for_access_token(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_async_db)
):
    # Lookup target user asynchronously
    result = await db.execute(select(User).where(User.email == form_data.username))
    user = result.scalar_one_or_none()
    
    if not user or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect transactional authentication mapping credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    access_token = create_access_token(subject=user.id)
    
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "role": user.role,
        "requires_password_change": user.requires_password_change
    }

@router.post("/force-password-update", status_code=status.HTTP_200_OK)
async def execute_first_time_password_rotation(
    payload: FirstTimePasswordUpdateRequest,
    db: AsyncSession = Depends(get_async_db),
    # Uses the primary dependency to allow blocked users access to this mutation loop
    current_user: User = Depends(get_current_user)
):
    if not current_user.requires_password_change:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Account security password update has already been executed."
        )
        
    if not verify_password(payload.temporary_password, current_user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, 
            detail="Provided temporary verification baseline does not match records."
        )
        
    if payload.temporary_password == payload.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must differ from temporary credential profile."
        )
        
    # Apply new password hash and clear state tracking restriction flags
    current_user.hashed_password = get_password_hash(payload.new_password)
    current_user.requires_password_change = False
    
    db.add(current_user)
    await db.commit()
    
    return {
        "status": "success",
        "detail": "Password configuration initialized successfully."
    }

@router.get("/me", response_model=UserResponse)
async def read_current_user_profile(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_async_db)
):
    """
    Returns the current user's profile along with active credit limits.
    Conditionally appends global organization stats if the user is an Admin or Owner.
    """
    org_id = current_user.organization_id

    # 1. Fetch Organization Details explicitly 
    org_stmt = select(Organization).where(Organization.id == org_id)
    organization = await db.scalar(org_stmt)
    current_user.organization = organization
    
    # 2. Determine the start of the current month
    now = datetime.utcnow()
    start_of_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    # 3. Calculate Personal Usage (Always required for every user type)
    personal_usage_stmt = select(func.coalesce(func.sum(CreditLedger.amount), 0)).where(
        CreditLedger.user_id == current_user.id,
        CreditLedger.amount < 0, 
        CreditLedger.created_at >= start_of_month
    )
    credits_used_negative = await db.scalar(personal_usage_stmt)
    current_user.credits_used_this_month = abs(credits_used_negative)
    
    # 4. Check for Administrative Privileges
    is_admin = current_user.role in [UserRole.ADMIN, UserRole.OWNER]

    if is_admin:
        # Define organization aggregate queries
        balance_stmt = select(func.coalesce(func.sum(CreditLedger.amount), 0)).where(
            CreditLedger.organization_id == org_id
        )
        org_used_stmt = select(func.coalesce(func.sum(CreditLedger.amount), 0)).where(
            CreditLedger.organization_id == org_id,
            CreditLedger.amount < 0,
            CreditLedger.created_at >= start_of_month
        )
        purchased_stmt = select(func.coalesce(func.sum(CreditLedger.amount), 0)).where(
            CreditLedger.organization_id == org_id,
            CreditLedger.amount > 0
        )

        # Run organization lookups concurrently
        org_balance, org_used, org_purchased = await asyncio.gather(
            db.scalar(balance_stmt),
            db.scalar(org_used_stmt),
            db.scalar(purchased_stmt)
        )

        current_user.current_balance = org_balance
        current_user.used_this_month = abs(org_used)
        current_user.total_purchased = org_purchased
    else:
        current_user.current_balance = None
        current_user.used_this_month = None
        current_user.total_purchased = None
    
    return current_user

OTP_TTL_SECONDS = 300  # 5 minutes expiration

@router.post("/forgot-password", status_code=status.HTTP_200_OK)
async def forgot_password(
    payload: ForgotPasswordRequest,
    db: AsyncSession = Depends(get_async_db),
    redis: aioredis.Redis = Depends(get_redis_client)
):
    """
    Step 1: Initiate password recovery.
    Generates a secure 4-digit OTP, stores it in Redis, and dispatches an email task.
    """
    # 1. Verify user existence
    stmt = select(User).where(User.email == payload.email, User.is_active == True)
    user = (await db.execute(stmt)).scalar_one_or_none()
    
    # If user doesn't exist, do not leak this info. Return 200 anyway.
    if not user:
        return {"status": "success", "message": "If the account exists, a verification code has been sent."}

    # 2. Generate a cryptographically secure 4-digit numeric string
    otp_code = f"{secrets.randbelow(9000) + 1000}"
    
    # 3. Save OTP to Redis with a strict 5-minute TTL
    redis_key = f"otp:forgot_password:{payload.email}"
    await redis.setex(redis_key, OTP_TTL_SECONDS, otp_code)
    
    # 4. Dispatch the email
    html_content = f"""
    <div style="font-family: Arial, sans-serif; text-align: center; padding: 20px;">
        <h2>Campaign Password Reset</h2>
        <p>You requested a password reset. Here is your 4-digit verification code:</p>
        <h1 style="color: #4F46E5; letter-spacing: 5px;">{otp_code}</h1>
        <p>This code expires in 5 minutes.</p>
    </div>
    """
    
    await send_transactional_email(
        to_email=payload.email,
        subject="Your Campaign Recovery Code",
        html_body=html_content
    )
    
    return {
        "status": "success", 
        "message": "If the account exists, a verification code has been sent."
    }


@router.post("/verify-otp", status_code=status.HTTP_200_OK)
async def verify_otp(
    payload: VerifyOTPRequest,
    redis: aioredis.Redis = Depends(get_redis_client)
):
    """
    Step 2: Validate the 4-digit OTP code entered by the user.
    """
    redis_key = f"otp:forgot_password:{payload.email}"
    stored_otp = await redis.get(redis_key)
    
    if not stored_otp:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The verification code has expired or does not exist."
        )
        
    if stored_otp != payload.otp:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid verification code."
        )
        
    return {"status": "success", "message": "Code verified successfully. You may now reset your password."}


@router.post("/reset-password", status_code=status.HTTP_200_OK)
async def reset_password(
    payload: ResetPasswordRequest,
    db: AsyncSession = Depends(get_async_db),
    redis: aioredis.Redis = Depends(get_redis_client)
):
    """
    Step 3: Finalize password change. 
    Verifies OTP validation state one final time before executing the commit.
    """
    redis_key = f"otp:forgot_password:{payload.email}"
    stored_otp = await redis.get(redis_key)
    
    if not stored_otp or stored_otp != payload.otp:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Session expired or invalid token verification context."
        )
        
    # Find user record
    stmt = select(User).where(User.email == payload.email, User.is_active == True)
    user = (await db.execute(stmt)).scalar_one_or_none()
    
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Account optimization failure: user record untraceable."
        )
        
    # Update password fields and clear force-change constraints
    user.hashed_password = get_password_hash(payload.new_password)
    user.requires_password_change = False
    
    db.add(user)
    
    # Clear the OTP out of Redis immediately so it cannot be reused
    await redis.delete(redis_key)
    
    await db.commit()
    return {"status": "success", "message": "Password updated successfully. You can now log in."}