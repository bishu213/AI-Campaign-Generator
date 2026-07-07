# app/schemas/ledger.py
from pydantic import BaseModel
from uuid import UUID
from datetime import datetime
from typing import List
from typing import List, Optional
from app.models.identity import CreditAllocationType

class CreditLogItem(BaseModel):
    id: UUID
    amount: int
    description: str
    user_id: UUID
    user_name: str
    created_at: datetime
    
    model_config = {"from_attributes": True}

class CreditDashboardResponse(BaseModel):
    # --- Organization Stats ---
    current_balance: Optional[int] = None
    used_this_month: Optional[int] = None 
    total_purchased: Optional[int] = None

    # --- Personal User Limits ---
    credit_allocation_type: CreditAllocationType
    monthly_credit_limit: Optional[int] = None
    warning_threshold_percent: Optional[int] = None
    credits_used_this_month: int

    logs: List[CreditLogItem]

class PurchasePackageRequest(BaseModel):
    package_id: str
    payment_method_token: str