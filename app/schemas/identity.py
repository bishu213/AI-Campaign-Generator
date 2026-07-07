from pydantic import BaseModel, EmailStr, Field
from uuid import UUID
from datetime import datetime
from app.models.identity import UserRole
from typing import Optional
from app.models.identity import CreditAllocationType

class OrganizationResponse(BaseModel):
    id: UUID
    name: str
    domain: str | None
    industry: str | None
    is_active: bool
    
    model_config = {"from_attributes": True}

class UserResponse(BaseModel):
    id: UUID
    organization_id: UUID
    email: EmailStr
    full_name: str
    role: UserRole
    avatar_url: Optional[str] = None
    is_active: bool
    requires_password_change: bool
    created_at: datetime
    credit_allocation_type: CreditAllocationType
    monthly_credit_limit: Optional[int] = None
    warning_threshold_percent: Optional[int] = None
    credits_used_this_month: int = 0
    notify_email_updates: bool
    notify_credit_alerts: bool
    notify_marketing: bool
    current_balance: Optional[int] = None
    used_this_month: Optional[int] = None
    total_purchased: Optional[int] = None
    organization: OrganizationResponse

    model_config = {"from_attributes": True}

class UserLoginRequest(BaseModel):
    username: EmailStr
    password: str

class TokenResponse(BaseModel):
    access_token: str
    token_type: str
    role: UserRole
    requires_password_change: bool

class FirstTimePasswordUpdateRequest(BaseModel):
    temporary_password: str = Field(..., min_length=8)
    new_password: str = Field(..., min_length=8)

class UserRoleUpdate(BaseModel):
    role: UserRole = Field(..., description="The new role to assign to the user")