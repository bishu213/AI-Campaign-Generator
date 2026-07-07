import enum
from uuid import uuid4
from sqlalchemy import String, Text, ForeignKey, DateTime, Enum, func, Integer
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.database import Base
from app.models.social import SocialPlatform
from app.models.business import BusinessDNA

class CampaignStatus(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"

class CampaignType(str, enum.Enum):
    IMAGE = "image"
    VIDEO = "video"
    CAROUSEL = "carousel"

class Campaign(Base):
    __tablename__ = "campaigns"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    business_dna_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("business_dna.id", ondelete="RESTRICT"), nullable=False)
    
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    campaign_type: Mapped[CampaignType] = mapped_column(Enum(CampaignType), nullable=False)
    
    aspect_ratio: Mapped[str | None] = mapped_column(String(50), nullable=True)
    caption: Mapped[str | None] = mapped_column(Text, nullable=True)
    credits_used: Mapped[int | None] = mapped_column(Integer, nullable=True)
    
    prompt_modifier: Mapped[str] = mapped_column(Text, nullable=False)
    
    model_used: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[CampaignStatus] = mapped_column(Enum(CampaignStatus), default=CampaignStatus.PENDING, nullable=False)
    
    output_artifact_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # reference_image_urls: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    error_log: Mapped[str | None] = mapped_column(Text, nullable=True)
    
    created_at: Mapped[DateTime] = mapped_column(DateTime, default=func.now(), nullable=False)

    business_dna: Mapped["BusinessDNA"] = relationship("BusinessDNA", back_populates="campaigns")


class PostStatus(str, enum.Enum):
    SCHEDULED = "scheduled"
    PROCESSING = "processing"
    PUBLISHED = "published"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SocialPost(Base):
    __tablename__ = "social_posts"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    campaign_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True)
    organization_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    
    platform: Mapped[SocialPlatform] = mapped_column(Enum(SocialPlatform), nullable=False)
    scheduled_for: Mapped[DateTime] = mapped_column(DateTime, nullable=False)
    status: Mapped[PostStatus] = mapped_column(Enum(PostStatus), default=PostStatus.SCHEDULED, nullable=False)
    
    platform_post_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_log: Mapped[str | None] = mapped_column(Text, nullable=True)
    
    created_at: Mapped[DateTime] = mapped_column(DateTime, default=func.now(), nullable=False)

    campaign = relationship("Campaign")