from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
import shutil
import os
from uuid import uuid4

from app.core.database import get_async_db
from app.core.config import settings as app_settings
from app.models.identity import User, Organization, UserRole
from app.schemas.settings import ProfileUpdateRequest, OrganizationUpdateRequest, NotificationPreferencesRequest
from app.api.dependencies.auth_guard import get_current_active_verified_user
from app.api.dependencies.authorization import RequireRole

router = APIRouter(prefix="/settings", tags=["User Settings & Account Management"])

@router.patch("/profile", status_code=status.HTTP_200_OK)
async def update_personal_profile(
    payload: ProfileUpdateRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    if payload.full_name:
        current_user.full_name = payload.full_name
        
    if payload.email and payload.email != current_user.email:
        # Check if new email is already taken by someone else
        check_email_stmt = select(User).where(User.email == payload.email)
        existing_email = (await db.execute(check_email_stmt)).scalar_one_or_none()
        if existing_email:
            raise HTTPException(status_code=400, detail="Email address is already in use.")
        current_user.email = payload.email

    db.add(current_user)
    await db.commit()
    
    return {"status": "success", "message": "Profile updated successfully."}

@router.post("/profile/avatar", status_code=status.HTTP_200_OK)
async def upload_profile_avatar(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    # Security: Validate file extension
    allowed_extensions = ["jpg", "jpeg", "png", "webp"]
    file_ext = file.filename.split(".")[-1].lower()
    if file_ext not in allowed_extensions:
        raise HTTPException(status_code=400, detail="Invalid image format. Supported formats: JPG, PNG, WEBP.")

    # Save locally
    safe_filename = f"avatar_{current_user.id}_{uuid4().hex[:8]}.{file_ext}"
    file_path = os.path.join(app_settings.LOCAL_UPLOAD_DIR, safe_filename)
    
    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)
        
    # Update user record
    current_user.avatar_url = f"/uploads/{safe_filename}"
    db.add(current_user)
    await db.commit()
    
    return {"status": "success", "avatar_url": current_user.avatar_url}

@router.patch("/notifications", status_code=status.HTTP_200_OK)
async def update_notification_preferences(
    payload: NotificationPreferencesRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    current_user.notify_email_updates = payload.notify_email_updates
    current_user.notify_credit_alerts = payload.notify_credit_alerts
    current_user.notify_marketing = payload.notify_marketing
    
    db.add(current_user)
    await db.commit()
    return {"status": "success", "message": "Notification preferences saved."}

@router.patch("/organization", status_code=status.HTTP_200_OK)
async def update_organization_settings(
    payload: OrganizationUpdateRequest,
    db: AsyncSession = Depends(get_async_db),
    # RBAC GUARD: Only Admins/Owners
    current_user: User = Depends(RequireRole([UserRole.ADMIN, UserRole.OWNER]))
):
    org_stmt = select(Organization).where(Organization.id == current_user.organization_id)
    org = (await db.execute(org_stmt)).scalar_one()

    if payload.name:
        org.name = payload.name
    if payload.domain:
        org.domain = payload.domain
    if payload.industry:
        org.industry = payload.industry
        
    db.add(org)
    await db.commit()
    return {"status": "success", "message": "Organization settings updated."}

@router.delete("/account", status_code=status.HTTP_200_OK)
async def delete_personal_account(
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    """
    Handles the Danger Zone 'Delete Account' action.
    If the user is the ONLY OWNER of an organization, prevent deletion until they transfer ownership.
    """
    if current_user.role == UserRole.OWNER:
        # Check if there are other owners
        owner_stmt = select(User).where(
            User.organization_id == current_user.organization_id,
            User.role == UserRole.OWNER
        )
        owners = (await db.execute(owner_stmt)).scalars().all()
        
        if len(owners) <= 1:
            raise HTTPException(
                status_code=400, 
                detail="You are the sole Owner of this organization. You must transfer ownership or delete the entire Organization instead."
            )

    # Note: On-Delete CASCADE rules in SQLAlchemy will wipe their campaigns/DNA if configured, 
    # OR you can soft-delete by setting is_active = False. Let's do a hard delete per standard practice.
    await db.delete(current_user)
    await db.commit()
    
    return {"status": "success", "message": "Account permanently deleted. Session terminated."}