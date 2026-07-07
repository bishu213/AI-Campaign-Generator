from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from uuid import UUID
from datetime import datetime, timedelta

from app.core.database import get_async_db
from app.models.ledger import CreditLedger
from app.models.identity import User, UserRole
from app.schemas.ledger import CreditDashboardResponse, PurchasePackageRequest
from app.api.dependencies.auth_guard import get_current_active_verified_user

router = APIRouter(prefix="/credits", tags=["Financial Ledger & Credit Management"])

# Mock Pricing Packages
CREDIT_PACKAGES = {
    "pkg_100": {"amount": 100, "price": 199},
    "pkg_500": {"amount": 500, "price": 799},
    "pkg_1000": {"amount": 1000, "price": 1499},
    "pkg_2500": {"amount": 2500, "price": 2999},
}

@router.get("/dashboard", response_model=CreditDashboardResponse)
async def get_credit_dashboard(
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    org_id = current_user.organization_id
    is_admin = current_user.role in [UserRole.ADMIN, UserRole.OWNER]
    
    first_day_of_month = datetime.utcnow().replace(day=1, hour=0, minute=0, second=0)

    # 1. ORGANIZATION STATS (Admins Only)
    org_balance = None
    org_used = None
    org_purchased = None

    if is_admin:
        # Current Balance
        balance_stmt = select(func.coalesce(func.sum(CreditLedger.amount), 0)).where(CreditLedger.organization_id == org_id)
        org_balance = await db.scalar(balance_stmt)
        
        # Used This Month (Org)
        used_stmt = select(func.coalesce(func.sum(CreditLedger.amount), 0)).where(
            CreditLedger.organization_id == org_id,
            CreditLedger.amount < 0,
            CreditLedger.created_at >= first_day_of_month
        )
        org_used = abs(await db.scalar(used_stmt))
        
        # Total Purchased
        purchased_stmt = select(func.coalesce(func.sum(CreditLedger.amount), 0)).where(
            CreditLedger.organization_id == org_id,
            CreditLedger.amount > 0
        )
        org_purchased = await db.scalar(purchased_stmt)

    # 2. PERSONAL STATS (For Both Admins and Members)
    personal_used_stmt = select(func.coalesce(func.sum(CreditLedger.amount), 0)).where(
        CreditLedger.user_id == current_user.id,
        CreditLedger.amount < 0,
        CreditLedger.created_at >= first_day_of_month
    )
    personal_used_this_month = abs(await db.scalar(personal_used_stmt))

    # 3. SECURE LOG FETCHING
    logs_stmt = select(CreditLedger, User.full_name).join(User, CreditLedger.user_id == User.id)
    
    if is_admin:
        # Admins see ALL logs in the organization
        logs_stmt = logs_stmt.where(CreditLedger.organization_id == org_id)
    else:
        # Members ONLY see their own logs
        logs_stmt = logs_stmt.where(CreditLedger.user_id == current_user.id)
        
    logs_stmt = logs_stmt.order_by(CreditLedger.created_at.desc()).limit(20)
    
    logs_result = await db.execute(logs_stmt)
    rows = logs_result.all()
    
    formatted_logs = []
    for ledger_obj, user_name in rows:
        formatted_logs.append({
            "id": ledger_obj.id,
            "amount": ledger_obj.amount,
            "description": ledger_obj.description,
            "user_id": ledger_obj.user_id,
            "user_name": user_name,
            "created_at": ledger_obj.created_at
        })
    

    # 4. BUILD RESPONSE
    return {
        "current_balance": org_balance,
        "used_this_month": org_used,
        "total_purchased": org_purchased,
        
        "credit_allocation_type": current_user.credit_allocation_type,
        "monthly_credit_limit": current_user.monthly_credit_limit,
        "warning_threshold_percent": current_user.warning_threshold_percent,
        "credits_used_this_month": personal_used_this_month,
        
        "logs": formatted_logs
    }

@router.post("/purchase", status_code=status.HTTP_200_OK)
async def purchase_credit_package(
    payload: PurchasePackageRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    if current_user.role not in [UserRole.ADMIN, UserRole.OWNER]:
        raise HTTPException(status_code=403, detail="Only administrators can process billing transactions.")
        
    package = CREDIT_PACKAGES.get(payload.package_id)
    if not package:
        raise HTTPException(status_code=400, detail="Invalid package selection.")
        
    # [Mock Payment Gateway Processing Logic Here]
    # In production, verify the payload.payment_method_token with Stripe or Razorpay
    
    # Record the top-up in the ledger
    top_up_record = CreditLedger(
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        amount=package["amount"],
        description=f"Purchased Credits ({payload.package_id})"
    )
    db.add(top_up_record)
    await db.commit()
    
    return {"status": "success", "credits_added": package["amount"]}