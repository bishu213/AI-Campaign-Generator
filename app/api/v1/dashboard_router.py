import asyncio
from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc
from typing import List

from app.core.database import get_async_db
from app.models.identity import User
from app.models.campaign import Campaign
from app.models.ledger import CreditLedger
from app.models.notification import Notification
from app.schemas.dashboard import OverviewStatsResponse, NotificationResponse
from app.api.dependencies.auth_guard import get_current_active_verified_user

router = APIRouter(prefix="/dashboard", tags=["User Dashboard & Analytics"])

@router.get("/overview", response_model=OverviewStatsResponse, status_code=status.HTTP_200_OK)
async def get_overview_statistics(
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    org_id = current_user.organization_id

    # 1. Define all our queries
    campaigns_query = select(func.count()).select_from(Campaign).where(Campaign.organization_id == org_id)
    
    # Assets created (Completed campaigns)
    assets_query = select(func.count()).select_from(Campaign).where(
        Campaign.organization_id == org_id, 
        Campaign.status == "completed"
    )
    
    # Credits Used (Sum of all negative transactions)
    credits_query = select(func.coalesce(func.sum(CreditLedger.amount), 0)).where(
        CreditLedger.organization_id == org_id,
        CreditLedger.amount < 0
    )
    
    # Team Members count
    team_query = select(func.count()).select_from(User).where(User.organization_id == org_id)
    
    # Fetch the most recent campaigns
    activity_query = select(Campaign).where(
        Campaign.organization_id == org_id
    ).order_by(desc(Campaign.created_at))

    # 2. Execute all database queries SIMULTANEOUSLY for maximum speed
    (
        campaigns_result,
        assets_result,
        credits_result,
        team_result,
        activity_result
    ) = await asyncio.gather(
        db.scalar(campaigns_query),
        db.scalar(assets_query),
        db.scalar(credits_query),
        db.scalar(team_query),
        db.execute(activity_query)
    )

    # 3. Format the Recent Activity List
    recent_activities = []
    for campaign in activity_result.scalars().all():
        recent_activities.append({
            "id": campaign.id,
            "title": campaign.title,                 
            "campaign_type": campaign.campaign_type,   
            "credits_cost": -(campaign.credits_used or 0), 
            "created_at": campaign.created_at          
        })

    return {
        "campaigns_generated": campaigns_result or 0,
        "assets_created": assets_result or 0,
        "credits_used": abs(credits_result or 0), 
        "team_members": team_result or 0,
        "recent_activity": recent_activities
    }

@router.get("/notifications", response_model=List[NotificationResponse])
async def get_user_notifications(
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    stmt = select(Notification).where(Notification.user_id == current_user.id).order_by(desc(Notification.created_at))
    result = await db.execute(stmt)
    return result.scalars().all()

@router.patch("/notifications/{notification_id}/read", status_code=status.HTTP_200_OK)
async def mark_notification_as_read(
    notification_id: str,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    stmt = select(Notification).where(
        Notification.id == notification_id,
        Notification.user_id == current_user.id
    )
    notification = (await db.execute(stmt)).scalar_one_or_none()
    
    if notification:
        notification.is_read = True
        db.add(notification)
        await db.commit()
        
    return {"status": "success"}