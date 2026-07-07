from pydantic import BaseModel
from uuid import UUID
from datetime import datetime
from typing import List

class RecentActivityItem(BaseModel):
    id: UUID
    title: str
    campaign_type: str
    credits_cost: int
    created_at: datetime
    
class OverviewStatsResponse(BaseModel):
    campaigns_generated: int
    credits_used: int
    assets_created: int
    team_members: int
    recent_activity: List[RecentActivityItem]

class NotificationResponse(BaseModel):
    id: UUID
    title: str
    message: str
    is_read: bool
    created_at: datetime
    
    model_config = {"from_attributes": True}