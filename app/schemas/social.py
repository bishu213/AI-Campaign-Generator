from pydantic import BaseModel
from typing import List, Optional
from datetime import datetime
from app.models.social import SocialPlatform

class SocialConnectionStatus(BaseModel):
    platform: SocialPlatform
    is_connected: bool
    account_name: Optional[str] = None
    expires_at: Optional[datetime] = None

class SocialAnalytics(BaseModel):
    connected_platforms: int
    published_this_month: int

class SocialConnectionsResponse(BaseModel):
    analytics: SocialAnalytics
    connections: List[SocialConnectionStatus]