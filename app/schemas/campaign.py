from pydantic import BaseModel, Field
from uuid import UUID
from datetime import datetime
from typing import List, Optional
from app.models.campaign import CampaignType, CampaignStatus
from app.models.social import SocialPlatform

# --- CREATION ---
class CampaignCreate(BaseModel):
    business_dna_id: UUID
    title: Optional[str] = None
    campaign_type: CampaignType  
    aspect_ratio: str            
    tone: str                    
    prompt: str                  
    video_timeframe: Optional[str] = None 
    create_image_also: Optional[bool] = False
    number_of_posts: Optional[int] = None 
    reference_image_url: Optional[list] = None

# --- RETRIEVAL ---
class CampaignResponse(BaseModel):
    id: UUID
    organization_id: UUID
    business_dna_id: UUID
    title: str | None  
    campaign_type: CampaignType
    aspect_ratio: str | None
    caption: str | None
    status: CampaignStatus    
    output_artifact_url: str | None
    credits_used: int | None   
    created_at: datetime

    model_config = {"from_attributes": True, "protected_namespaces": ()}

class CampaignUpdateRequest(BaseModel):
    title: Optional[str] = None
    custom_caption: Optional[str] = None 

class CampaignScheduleRequest(BaseModel):
    platform: SocialPlatform
    scheduled_for: datetime
    timezone: str = "Asia/Kolkata"

class PromptEnhanceRequest(BaseModel):
    business_dna_id: UUID
    raw_prompt: str
    campaign_type: str
    tone: str
    aspect_ratio: str
    video_timeframe: Optional[str] = None

class CampaignPublishRequest(BaseModel):
    platform: SocialPlatform
