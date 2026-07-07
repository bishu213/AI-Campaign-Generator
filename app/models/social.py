import enum
from uuid import uuid4
from sqlalchemy import String, ForeignKey, DateTime, Enum, Boolean, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.database import Base

class SocialPlatform(str, enum.Enum):
    INSTAGRAM = "instagram"
    FACEBOOK = "facebook"
    TWITTER_X = "x"
    LINKEDIN = "linkedin"

class SocialConnection(Base):
    __tablename__ = "social_connections"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    
    platform: Mapped[SocialPlatform] = mapped_column(Enum(SocialPlatform), nullable=False)
    platform_account_id: Mapped[str] = mapped_column(String(255), nullable=False) 
    platform_account_name: Mapped[str] = mapped_column(String(255), nullable=False)
    
    # Store these as encrypted strings!
    encrypted_access_token: Mapped[str] = mapped_column(String, nullable=False)
    encrypted_refresh_token: Mapped[str | None] = mapped_column(String, nullable=True)
    
    expires_at: Mapped[DateTime | None] = mapped_column(DateTime, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    
    created_at: Mapped[DateTime] = mapped_column(DateTime, default=func.now(), nullable=False)
    updated_at: Mapped[DateTime] = mapped_column(DateTime, default=func.now(), onupdate=func.now(), nullable=False)

    # An organization can only have one active connection per platform type
    __table_args__ = (
        UniqueConstraint('organization_id', 'platform', name='uq_org_platform_connection'),
    )