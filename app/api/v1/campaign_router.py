import os
import shutil
import uuid
import pytz
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, desc
from typing import Optional
from uuid import UUID
from typing import List
from app.core.config import settings
from app.models.identity import CreditAllocationType
from app.core.notifications import create_credit_alert

from google import genai
from app.tasks.campaign_tasks import build_campaign_brief
from app.core.database import get_async_db
from app.core.config import settings
from app.models.campaign import Campaign, CampaignType, CampaignStatus, SocialPost, PostStatus
from app.models.business import BusinessDNA
from app.models.identity import User, UserRole, Organization
from app.models.ledger import CreditLedger
from app.models.social import SocialConnection
from app.schemas.campaign import CampaignCreate, CampaignResponse, CampaignUpdateRequest, CampaignScheduleRequest, PromptEnhanceRequest, CampaignPublishRequest
from app.api.dependencies.auth_guard import get_current_active_verified_user

from app.tasks.campaign_tasks import generate_campaign_asset
from app.tasks.campaign_tasks import publish_to_social_media_task

router = APIRouter(prefix="/campaigns", tags=["AI Campaign Generation & Management"])

# Cost mapping matrix
COST_MATRIX = {
    CampaignType.IMAGE: 12,
    CampaignType.VIDEO: 40,
    CampaignType.CAROUSEL: 20
}

@router.post("/enhance-prompt", status_code=status.HTTP_200_OK)
async def enhance_campaign_prompt(
    payload: PromptEnhanceRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    """
    Takes a short user prompt and uses the Business DNA to expand it 
    into a highly detailed generation prompt for the frontend text area.
    """
    # 1. Fetch the Business DNA to get the brand context
    dna_stmt = select(BusinessDNA).where(
        BusinessDNA.id == payload.business_dna_id,
        BusinessDNA.organization_id == current_user.organization_id
    )
    if current_user.role == UserRole.MEMBER:
        dna_stmt = dna_stmt.where(BusinessDNA.user_id == current_user.id)
        
    dna = (await db.execute(dna_stmt)).scalar_one_or_none()
    
    if not dna:
        raise HTTPException(status_code=404, detail="Business DNA not found.")

    # 2. Build the exact same brief you use in the Celery worker
    brief = build_campaign_brief(
        business_dna=dna,
        user_prompt=payload.raw_prompt,
        tone=payload.tone,
        aspect_ratio=payload.aspect_ratio,
        campaign_type=payload.campaign_type,
        video_timeframe=payload.video_timeframe,
    )

    # 3. Call Gemini synchronously to get the expanded text instantly
    ai_client = genai.Client(api_key=settings.GEMINI_API_KEY)
    
    try:
        prompt_response = ai_client.models.generate_content(
            model=settings.TEXT_GENERATION_MODEL,
            contents=brief,
        )
        
        enhanced_prompt = prompt_response.text.strip()
        
        return {"enhanced_prompt": enhanced_prompt}
        
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to enhance prompt: {str(e)}")

@router.post("", response_model=CampaignResponse, status_code=status.HTTP_202_ACCEPTED)
async def dispatch_generative_campaign(
    payload: CampaignCreate,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    # 1. Validate Business DNA boundaries First
    dna_stmt = select(BusinessDNA).where(
        BusinessDNA.id == payload.business_dna_id,
        BusinessDNA.organization_id == current_user.organization_id
    )
    if current_user.role == UserRole.MEMBER:
        dna_stmt = dna_stmt.where(BusinessDNA.user_id == current_user.id)
        
    dna = (await db.execute(dna_stmt)).scalar_one_or_none()
    
    if not dna:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Business DNA context or access restricted."
        )

    # 2. Determine Cost
    cost = COST_MATRIX.get(payload.campaign_type, 0)

    # 3. Apply The Atomic Lock
    org_stmt = select(Organization).where(Organization.id == current_user.organization_id).with_for_update()
    await db.execute(org_stmt)

    # 4. Check Credit Balance
    balance_stmt = select(func.coalesce(func.sum(CreditLedger.amount), 0)).where(
        CreditLedger.organization_id == current_user.organization_id
    )
    current_balance = await db.scalar(balance_stmt)
    
    if current_balance < cost:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=f"Insufficient credits. This action requires {cost} credits, but you only have {current_balance}."
        )
    
    if current_user.credit_allocation_type == CreditAllocationType.CUSTOM and current_user.monthly_credit_limit:
        
        # Get start of the current month
        now = datetime.utcnow()
        start_of_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

        # Sum ONLY the negative amounts (deductions) for THIS user in THIS month
        user_usage_stmt = select(func.coalesce(func.sum(CreditLedger.amount), 0)).where(
            CreditLedger.user_id == current_user.id,
            CreditLedger.amount < 0,  # Look only at spent credits
            CreditLedger.created_at >= start_of_month
        )
        current_usage_negative = await db.scalar(user_usage_stmt)
        
        # Convert the negative ledger sum to a positive number for easy math
        current_usage = abs(current_usage_negative) 
        projected_usage = current_usage + cost

        # Enforcement: Does this breach the limit?
        if projected_usage > current_user.monthly_credit_limit:
            if current_user.block_campaign_generation:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Personal monthly limit exceeded. You have used {current_usage}/{current_user.monthly_credit_limit} credits."
                )
            else:
                # If block is False, we allow it but log/flag it for the Admin
                print(f"[AUDIT] User {current_user.email} exceeded soft limit of {current_user.monthly_credit_limit}")

        # Warning Threshold Alert
        threshold_credits = current_user.monthly_credit_limit * (current_user.warning_threshold_percent / 100.0)
        
        # If this specific generation pushes them over the threshold for the first time
        if projected_usage >= threshold_credits and current_usage < threshold_credits:

            await create_credit_alert(
                db=db, 
                user=current_user, 
                current_usage=projected_usage, 
                limit=current_user.monthly_credit_limit
            )
            print(f"[ALERT] Triggered notifications for {current_user.email}")

            if current_user.notify_credit_alerts:
                # TODO: Trigger your email worker here!
                # email_worker.delay(type="CREDIT_WARNING", email=current_user.email)
                print(f"[ALERT] User {current_user.email} has reached {current_user.warning_threshold_percent}% of their credit limit.")

    # 5. Create the deduction ledger entry
    deduction = CreditLedger(
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        amount=-cost,
        description=f"Generated {payload.campaign_type.value.capitalize()} Campaign"
    )
    db.add(deduction)
    
    # 6. Select targeted deployment routing rules
    target_model = settings.IMAGE_GENERATION_MODEL if payload.campaign_type == CampaignType.IMAGE else settings.VIDEO_GENERATION_MODEL

    # 7. Create Campaign entry
    db_campaign = Campaign(
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        business_dna_id=payload.business_dna_id,
        campaign_type=payload.campaign_type,
        aspect_ratio=payload.aspect_ratio,
        credits_used=cost,
        title=payload.title or f"{payload.campaign_type.value.capitalize()} Campaign",
        prompt_modifier=payload.prompt,
        model_used=target_model,
        status=CampaignStatus.PENDING
    )
    db.add(db_campaign)
    
    # 8. COMMIT EVERYTHING AT ONCE
    await db.commit()
    await db.refresh(db_campaign)
    
    # 9. Offload processing with the CORRECT signature
    generate_campaign_asset.delay(
        campaign_id=str(db_campaign.id),
        business_dna_id=str(payload.business_dna_id),
        prompt=payload.prompt,
        tone=payload.tone,
        aspect_ratio=payload.aspect_ratio,
        campaign_type=payload.campaign_type.value,
        video_timeframe=payload.video_timeframe,
        number_of_posts=payload.number_of_posts,
        reference_image_url=payload.reference_image_url
    )
    
    print(payload)
    
    return db_campaign


@router.post("/upload-reference", status_code=status.HTTP_201_CREATED)
async def upload_campaign_reference(
    files: list[UploadFile] = File(...),
    current_user: User = Depends(get_current_active_verified_user)
):
    allowed_types = ["image/png", "image/jpeg", "image/webp"]

    reference_dir = os.path.join(settings.LOCAL_UPLOAD_DIR, "reference")
    os.makedirs(reference_dir, exist_ok=True)

    uploaded_files = []

    for file in files:
        if file.content_type not in allowed_types:
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file type: {file.filename}"
            )

        file_id = uuid.uuid4().hex[:8]
        safe_name = f"ref_{file_id}_{file.filename}"

        target_path = os.path.join(reference_dir, safe_name)

        with open(target_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        uploaded_files.append(
            f"/uploads/reference/{safe_name}"
        )

    return {
        "files": uploaded_files
    }


@router.get("", response_model=list[CampaignResponse])
async def list_campaign_execution_history(
    campaign_type: Optional[CampaignType] = None,
    aspect_ratio: Optional[str] = None,
    business_dna_id: Optional[UUID] = None,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    """
    Powers the 'Previous Campaigns' screen and Advanced Filters modal.
    """
    stmt = select(Campaign).where(Campaign.organization_id == current_user.organization_id)
    # if current_user.role == UserRole.MEMBER:
    #     stmt = stmt.where(Campaign.user_id == current_user.id)
    
    # Apply filters if the user selected them in the UI
    if campaign_type:
        stmt = stmt.where(Campaign.campaign_type == campaign_type)
    if aspect_ratio:
        stmt = stmt.where(Campaign.aspect_ratio == aspect_ratio)
    if business_dna_id:
        stmt = stmt.where(Campaign.business_dna_id == business_dna_id)
        
    # Order by newest first
    stmt = stmt.order_by(desc(Campaign.created_at))
    
    result = await db.execute(stmt)
    return result.scalars().all()

@router.get("/{campaign_id}", response_model=CampaignResponse)
async def get_single_campaign(
    campaign_id: UUID,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    stmt = select(Campaign).where(Campaign.id == campaign_id, Campaign.organization_id == current_user.organization_id)
    if current_user.role == UserRole.MEMBER:
        stmt = stmt.where(Campaign.user_id == current_user.id)
        
    campaign = (await db.execute(stmt)).scalar_one_or_none()
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found.")
        
    return campaign


@router.patch("/{campaign_id}", response_model=CampaignResponse)
async def update_campaign_details(
    campaign_id: UUID,
    payload: CampaignUpdateRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    stmt = select(Campaign).where(Campaign.id == campaign_id, Campaign.organization_id == current_user.organization_id)
    if current_user.role == UserRole.MEMBER:
        stmt = stmt.where(Campaign.user_id == current_user.id)
        
    campaign = (await db.execute(stmt)).scalar_one_or_none()
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found.")
        
    if payload.title:
        campaign.title = payload.title
    if payload.custom_caption and hasattr(campaign, 'caption'):
        campaign.caption = payload.custom_caption
        
    db.add(campaign)
    await db.commit()
    await db.refresh(campaign)
    return campaign


@router.delete("/{campaign_id}", status_code=status.HTTP_200_OK)
async def delete_campaign(
    campaign_id: UUID,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    stmt = select(Campaign).where(Campaign.id == campaign_id, Campaign.organization_id == current_user.organization_id)
    if current_user.role == UserRole.MEMBER:
        stmt = stmt.where(Campaign.user_id == current_user.id)
        
    campaign = (await db.execute(stmt)).scalar_one_or_none()
    if not campaign:
        raise HTTPException(status_code=404, detail="Campaign not found.")
        
    await db.delete(campaign)
    await db.commit()
    return {"status": "success", "message": "Campaign deleted successfully."}

@router.post("/{campaign_id}/publish", status_code=status.HTTP_200_OK)
async def publish_social_post(
    campaign_id: UUID,
    payload: CampaignPublishRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    # 1. Verify Campaign Status
    camp_stmt = select(Campaign).where(
        Campaign.id == campaign_id,
        Campaign.organization_id == current_user.organization_id
    )
    campaign = (await db.execute(camp_stmt)).scalar_one_or_none()

    if not campaign or campaign.status != CampaignStatus.COMPLETED:
        raise HTTPException(
            status_code=400,
            detail="Campaign must be successfully generated before publishing."
        )

    # 2. Verify OAuth Connection
    soc_stmt = select(SocialConnection).where(
        SocialConnection.organization_id == current_user.organization_id,
        SocialConnection.platform == payload.platform,
        SocialConnection.is_active == True
    )
    social_conn = (await db.execute(soc_stmt)).scalar_one_or_none()

    if not social_conn:
        raise HTTPException(
            status_code=403,
            detail=f"Your organization has not connected a {payload.platform.value} account."
        )

    # 3. Create SocialPost record
    new_post = SocialPost(
        campaign_id=campaign.id,
        organization_id=current_user.organization_id,
        platform=payload.platform,
        scheduled_for=datetime.utcnow(),
        status=PostStatus.SCHEDULED
    )

    db.add(new_post)
    await db.commit()
    await db.refresh(new_post)

    # 4. Dispatch immediately
    publish_to_social_media_task.delay(str(new_post.id))

    return {
        "status": "success",
        "message": "Post has been queued for publishing."
    }

@router.post("/{campaign_id}/schedule", status_code=status.HTTP_201_CREATED)
async def schedule_social_post(
    campaign_id: UUID,
    payload: CampaignScheduleRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    # 1. Verify Campaign Status
    camp_stmt = select(Campaign).where(Campaign.id == campaign_id, Campaign.organization_id == current_user.organization_id)
    campaign = (await db.execute(camp_stmt)).scalar_one_or_none()
    
    if not campaign or campaign.status != CampaignStatus.COMPLETED:
        raise HTTPException(status_code=400, detail="Campaign must be successfully generated before scheduling.")

    # 2. Verify OAuth Connection
    soc_stmt = select(SocialConnection).where(
        SocialConnection.organization_id == current_user.organization_id,
        SocialConnection.platform == payload.platform,
        SocialConnection.is_active == True
    )
    social_conn = (await db.execute(soc_stmt)).scalar_one_or_none()
    
    if not social_conn:
        raise HTTPException(status_code=403, detail=f"Your organization has not connected a {payload.platform.value} account.")

    # 3. TIMEZONE HANDLING
    try:
        user_timezone = pytz.timezone(payload.timezone)
    except pytz.UnknownTimeZoneError:
        raise HTTPException(status_code=400, detail="Invalid timezone provided.")

    # Convert incoming time to a guaranteed aware UTC datetime
    if payload.scheduled_for.tzinfo is None:
        localized_time = user_timezone.localize(payload.scheduled_for)
        utc_eta = localized_time.astimezone(pytz.UTC)
    else:
        # Frontend sent aware time
        utc_eta = payload.scheduled_for.astimezone(pytz.UTC)

    # Ensure it is not in the past
    if utc_eta < datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Scheduled time must be in the future.")

    db_safe_utc_time = utc_eta.replace(tzinfo=None)

    # 4. Create the Database Record
    new_schedule = SocialPost(
        campaign_id=campaign.id,
        organization_id=current_user.organization_id,
        platform=payload.platform,
        scheduled_for=db_safe_utc_time,
        status=PostStatus.SCHEDULED
    )
    db.add(new_schedule)
    await db.commit()
    
    # 5. Offload to Celery
    publish_to_social_media_task.apply_async(
        args=[str(new_schedule.id)], 
        eta=utc_eta 
    )
    
    print(f"[API] Task dispatched. Will execute at UTC: {utc_eta}")

    return {
        "status": "success", 
        "message": f"Post scheduled successfully for {utc_eta.astimezone(user_timezone).strftime('%Y-%m-%d %I:%M %p')}."
    }