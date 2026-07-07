import secrets
from uuid import UUID
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, delete
from app.core.security import get_password_hash
import random

from app.core.database import get_async_db
from app.core.email import send_transactional_email
from app.models.identity import User, UserRole, TeamInvite
from app.models.ledger import CreditLedger
from app.models.campaign import Campaign
from app.schemas.team import TeamInviteRequest, CreditLimitUpdateRequest, TeamRosterResponse
from app.schemas.identity import UserResponse, UserRoleUpdate
from app.api.dependencies.authorization import RequireRole, get_current_active_verified_user

router = APIRouter(prefix="/team", tags=["Team Management & Collaboration"])

# Create reusable dependency locks for Admin/Owner access
admin_only = RequireRole([UserRole.ADMIN, UserRole.OWNER])

@router.get("", response_model=TeamRosterResponse, status_code=status.HTTP_200_OK)
async def list_team_members(
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    """
    Fetches the complete team roster with credit consumption history 
    and custom limit rules in a single optimized query.
    """
    
    # Create a subquery to sum up credit deductions per user
    usage_subquery = (
        select(
            CreditLedger.user_id,
            func.abs(func.coalesce(func.sum(CreditLedger.amount), 0)).label("total_spent")
        )
        .where(
            CreditLedger.organization_id == current_user.organization_id,
            CreditLedger.amount < 0
        )
        .group_by(CreditLedger.user_id)
        .subquery()
    )

    campaign_subquery = (
        select(
            Campaign.user_id,
            func.count(Campaign.id).label("total_campaigns")
        )
        .where(
            Campaign.organization_id == current_user.organization_id
        )
        .group_by(Campaign.user_id)
        .subquery()
    )

    # Query users and outer-join the usage stats
    stmt = (
        select(
            User,
            func.coalesce(usage_subquery.c.total_spent, 0).label("credits_used"),
            func.coalesce(campaign_subquery.c.total_campaigns, 0).label("campaigns_generated")
        )
        .where(User.organization_id == current_user.organization_id)
        .outerjoin(usage_subquery, User.id == usage_subquery.c.user_id)
        .outerjoin(campaign_subquery, User.id == campaign_subquery.c.user_id)
        .order_by(User.created_at.desc())
    )
    
    result = await db.execute(stmt)
    rows = result.all()
    
    response_payload = []
    
    # payload
    for user_obj, credits_used, campaigns_generated in rows:
        response_payload.append({
            "id": user_obj.id,
            "full_name": user_obj.full_name,
            "email": user_obj.email,
            "role": user_obj.role,
            "credits_used": credits_used,
            "campaigns_generated": campaigns_generated,
            "is_active": user_obj.is_active,
            "credit_allocation_type": user_obj.credit_allocation_type,
            "monthly_credit_limit": user_obj.monthly_credit_limit,
            "warning_threshold_percent": user_obj.warning_threshold_percent,
            "block_campaign_generation": user_obj.block_campaign_generation,
            "joined_at": user_obj.created_at
        })

    return {
        "team_members": response_payload, 
        "total_count": len(response_payload)
    }

@router.post("/invite", status_code=status.HTTP_201_CREATED)
async def invite_team_member(
    payload: TeamInviteRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(admin_only) 
):
    # 1. Check if user already exists
    existing_user_stmt = select(User).where(User.email == payload.email)
    existing_user = (await db.execute(existing_user_stmt)).scalar_one_or_none()
    if existing_user:
        raise HTTPException(status_code=400, detail="User already exists in the system.")

    # 2. Generate a readable temporary password
    temp_password = f"User@{random.randint(10000, 99999)}"
    
    # 3. Create the User
    new_user = User(
        organization_id=current_user.organization_id,
        email=payload.email,
        full_name=payload.email.split("@")[0].capitalize(),
        hashed_password=get_password_hash(temp_password),
        role=UserRole.MEMBER,
        requires_password_change=True,
        is_active=True
    )
    
    db.add(new_user)
    await db.commit()
    
    # 4. Dispatch the email
    html_content = f"""
    <div style="font-family: Arial, sans-serif; padding: 20px;">
        <h2>You've been invited to Campaign Generator!</h2>
        <p>An administrator has invited you to join their workspace.</p>
        <p><strong>Your temporary password is:</strong> <span style="background: #f3f4f6; padding: 4px 8px;">{temp_password}</span></p>
        <p>Please log in to the portal. You will be asked to change this password immediately.</p>
    </div>
    """
    
    await send_transactional_email(
        to_email=payload.email,
        subject="You've been invited to Campaign Generator",
        html_body=html_content
    )

    return {
        "status": "success", 
        "message": f"User created and invited. Temporary password generated.",
        "mock_temp_password": temp_password
    }

@router.patch("/{target_user_id}/role")
async def update_team_member_role(
    target_user_id: UUID,
    payload: UserRoleUpdate,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(admin_only)
):
    """
    Update the role of a team member within the organization.
    Only Organization Admins and owner can perform this action.
    """

    # Prevent the Admin from accidentally demoting themselves
    if target_user_id == current_user.id and payload.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot demote yourself. Another admin must change your role."
        )

    # Fetch the target user AND ensure they belong to the same organization
    stmt = select(User).where(
        User.id == target_user_id,
        User.organization_id == current_user.organization_id
    )
    result = await db.execute(stmt)
    target_user = result.scalar_one_or_none()

    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found within your organization."
        )

    # Check if the role is actually changing to avoid unnecessary DB writes
    if target_user.role == payload.role:
        return {
            "success": True,
            "message": "User already has this role"
        }

    # Update and commit
    target_user.role = payload.role
    await db.commit()

    print(f"[AUDIT] Admin {current_user.email} changed role of user {target_user.email} to {payload.role.name}")
    return {
        "success": True,
        "message": "Role updated successfully"
    }
    

@router.patch("/{user_id}/limits", status_code=status.HTTP_200_OK)
async def update_member_credit_limits(
    user_id: UUID,
    payload: CreditLimitUpdateRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(admin_only)
):
    # Ensure the target user actually belongs to the same organization
    target_user_stmt = select(User).where(
        User.id == user_id, 
        User.organization_id == current_user.organization_id
    )
    target_user = (await db.execute(target_user_stmt)).scalar_one_or_none()
    
    if not target_user:
        raise HTTPException(status_code=404, detail="Team member not found in your organization.")
        
    # Apply limit mutations
    target_user.credit_allocation_type = payload.credit_allocation_type
    target_user.monthly_credit_limit = payload.monthly_credit_limit
    target_user.warning_threshold_percent = payload.warning_threshold_percent
    target_user.block_campaign_generation = payload.block_campaign_generation
    
    db.add(target_user)
    await db.commit()
    
    return {"status": "success", "message": "Member credit policies updated."}

@router.delete("/{user_id}", status_code=status.HTTP_200_OK)
async def remove_team_member(
    user_id: UUID,
    db: AsyncSession = Depends(get_async_db),
    # PROTECTED ROUTE
    current_user: User = Depends(admin_only)
):
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="You cannot delete your own active session account.")
        
    target_user_stmt = select(User).where(User.id == user_id, User.organization_id == current_user.organization_id)
    target_user = (await db.execute(target_user_stmt)).scalar_one_or_none()
    
    if not target_user:
        raise HTTPException(status_code=404, detail="Team member not found.")

    # Execute deletion. The ForeignKey 'ondelete="CASCADE"' settings will automatically 
    # clean up their Business DNAs and Campaigns if configured that way, 
    # or you can reassign their assets to the Admin before deletion.
    await db.delete(target_user)
    await db.commit()
    
    return {"status": "success", "message": "Team member permanently removed from organization workspace."}