from pydantic import BaseModel, EmailStr, Field
from uuid import UUID
from datetime import datetime
from typing import Optional, List
from app.models.identity import UserRole, CreditAllocationType

class TeamInviteRequest(BaseModel):
    email: EmailStr
    
class CreditLimitUpdateRequest(BaseModel):
    credit_allocation_type: CreditAllocationType
    monthly_credit_limit: Optional[int] = None
    warning_threshold_percent: int | None = Field(default=None, ge=1, le=500)
    block_campaign_generation: bool

class TeamMemberResponse(BaseModel):
    id: UUID
    full_name: str
    email: EmailStr
    role: UserRole
    credits_used: int
    is_active: bool
    credit_allocation_type: CreditAllocationType
    monthly_credit_limit: Optional[int]
    warning_threshold_percent: Optional[int]
    block_campaign_generation: bool
    campaigns_generated: int
    joined_at: datetime

    model_config = {"from_attributes": True}

class TeamRosterResponse(BaseModel):
    team_members: List[TeamMemberResponse]
    total_count: int