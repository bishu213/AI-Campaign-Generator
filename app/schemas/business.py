from pydantic import BaseModel, Field
from uuid import UUID
from datetime import datetime
from typing import Any, Dict, List, Optional

class BusinessDNABase(BaseModel):
    name: str = Field(..., max_length=150)
    industry: str | None = Field(None, max_length=100)
    brand_voice: str
    target_audience: str
    scraped_data: Dict[str, Any] | None = None

class BusinessDNACreate(BusinessDNABase):
    pass

class BusinessDNAResponse(BusinessDNABase):
    id: UUID
    organization_id: UUID
    user_id: UUID
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}

class ShareStateResponse(BaseModel):
    is_public: bool
    share_token: UUID | None
    share_url: str | None

class AssetUploadResponse(BaseModel):
    file_id: str
    file_path: str
    filename: str
    content_type: str

class BrandColorUpdate(BaseModel):
    hex: str
    usage_count: Optional[int] = 1

class TypographyUpdate(BaseModel):
    headings: Optional[str] = None
    body: Optional[str] = None
    font_stack: Optional[List[str]] = None

class BusinessDNAUpdate(BaseModel):
    name: Optional[str] = None
    brand_colors: Optional[List[BrandColorUpdate]] = None
    typography: Optional[TypographyUpdate] = None
    tone_of_voice: Optional[str] = None
    brand_personality: Optional[str] = None
    target_audience: Optional[str] = None
    visual_style: Optional[str] = None