# seed.py
import asyncio
from app.core.database import AsyncSessionLocal
from app.models.identity import Organization, User, UserRole
from app.core.security import get_password_hash

async def seed_admin():
    async with AsyncSessionLocal() as db:
        # 1. Create Mock Organization
        org = Organization(name="Acme Corp Test", domain="acme.com", industry="Technology")
        db.add(org)
        await db.flush()

        # 2. Create the First Admin User
        admin = User(
            organization_id=org.id,
            email="admin@gmail.com",
            full_name="System Admin",
            hashed_password=get_password_hash("admin"),
            role=UserRole.ADMIN,
            requires_password_change=False
        )
        db.add(admin)
        await db.commit()
        print(f"Admin generated! Login with: admin@gmail.com | Password: admin")

if __name__ == "__main__":
    asyncio.run(seed_admin())