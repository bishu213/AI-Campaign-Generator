import enum
from uuid import uuid4
from sqlalchemy import String, ForeignKey, Boolean, Enum, DateTime, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.database import Base
from sqlalchemy import Integer

class CreditAllocationType(str, enum.Enum):
    UNLIMITED = "unlimited"
    CUSTOM = "custom"

class UserRole(str, enum.Enum):
    OWNER = "owner"
    ADMIN = "admin"
    MEMBER = "member"

class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[DateTime] = mapped_column(DateTime, default=func.now(), nullable=False)
    industry: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Relationships
    users: Mapped[list["User"]] = relationship("User", back_populates="organization", cascade="all, delete-orphan")

class User(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(Enum(UserRole), default=UserRole.MEMBER, nullable=False)
    credit_allocation_type: Mapped[CreditAllocationType] = mapped_column(Enum(CreditAllocationType), default=CreditAllocationType.UNLIMITED, nullable=False)
    monthly_credit_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    warning_threshold_percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    block_campaign_generation: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    avatar_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    
    # Notification Preferences
    notify_email_updates: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notify_credit_alerts: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notify_marketing: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    
    # State Machine Flags for Password Enforcement
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    requires_password_change: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    
    created_at: Mapped[DateTime] = mapped_column(DateTime, default=func.now(), nullable=False)

    # Relationships
    organization: Mapped["Organization"] = relationship("Organization", back_populates="users")


class TeamInvite(Base):
    __tablename__ = "team_invites"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    organization_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False)
    
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    role: Mapped[UserRole] = mapped_column(Enum(UserRole), default=UserRole.MEMBER, nullable=False)
    
    # Secure token sent via email to verify the invite link
    invite_token: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    
    expires_at: Mapped[DateTime] = mapped_column(DateTime, nullable=False)
    is_accepted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[DateTime] = mapped_column(DateTime, default=func.now(), nullable=False)