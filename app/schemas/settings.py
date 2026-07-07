from pydantic import BaseModel, EmailStr, Field
from typing import Optional

class ProfileUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(None, max_length=150)
    email: Optional[EmailStr] = None
    

class OrganizationUpdateRequest(BaseModel):
    name: Optional[str] = Field(None, max_length=100)
    domain: Optional[str] = Field(None, max_length=255)
    industry: Optional[str] = Field(None, max_length=100)

class NotificationPreferencesRequest(BaseModel):
    notify_email_updates: bool
    notify_credit_alerts: bool
    notify_marketing: bool