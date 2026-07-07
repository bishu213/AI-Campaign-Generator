from uuid import uuid4
from sqlalchemy import String, Text, ForeignKey, DateTime, func, JSON, Boolean
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.database import Base

class BusinessDNA(Base):
    __tablename__ = "business_dna"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    industry: Mapped[str | None] = mapped_column(String(100), nullable=True)
    brand_voice: Mapped[str] = mapped_column(Text, nullable=False)
    target_audience: Mapped[str] = mapped_column(Text, nullable=False)
    
    # Store dynamic data extracted from local files, descriptions, or URLs
    scraped_data: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    is_public: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    share_token: Mapped[UUID | None] = mapped_column(UUID(as_uuid=True), unique=True, nullable=True, index=True)
    brand_book_pdf_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    
    created_at: Mapped[DateTime] = mapped_column(DateTime, default=func.now(), nullable=False)
    updated_at: Mapped[DateTime] = mapped_column(DateTime, default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    campaigns: Mapped[list["Campaign"]] = relationship("Campaign", back_populates="business_dna", cascade="all, delete-orphan")