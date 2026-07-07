import os
import shutil
import uuid
import asyncio
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Form
from fastapi.responses import FileResponse
from pydantic import BaseModel, HttpUrl
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy import select
from uuid import UUID
from fpdf import FPDF
from typing import List, Dict, Any

from app.core.database import get_async_db
from app.core.config import settings
from app.models.business import BusinessDNA
from app.models.identity import User, UserRole
from app.schemas.business import BusinessDNACreate, BusinessDNAResponse, ShareStateResponse, AssetUploadResponse, BusinessDNAUpdate
from app.api.dependencies.auth_guard import get_current_active_verified_user
from app.services.scraper import scrape_brand_dna, ScrapeError

router = APIRouter(prefix="/business-dna", tags=["Business DNA & Brand Guidelines Management"])

# --- SCHEMAS ---
class DnaScrapeRequest(BaseModel):
    url: HttpUrl
    title: str | None = None

# --- ROUTES ---

@router.post("/scrape", status_code=status.HTTP_201_CREATED)
async def scrape_and_create_dna(
    payload: DnaScrapeRequest,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    """
    Automated DNA Creation: Scrapes a URL and extracts brand guidelines via background thread.
    """
    try:
        scraped_result = await asyncio.to_thread(
            scrape_brand_dna, 
            str(payload.url), 
            payload.title
        )
    except ScrapeError as e:
        raise HTTPException(status_code=422, detail=f"Failed to scrape website: {str(e)}")

    dna_meta = scraped_result.get("business_dna", {})
    website_meta = scraped_result.get("website_data", {})
    
    new_dna = BusinessDNA(
        organization_id=current_user.organization_id,
        user_id=current_user.id,
        name=website_meta.get("site_title", payload.title or "Unknown Brand"),
        industry="Technology" if "api" in dna_meta.get("visual_style", "") else "Commercial",
        target_audience=dna_meta.get("target_audience", ""),
        brand_voice=dna_meta.get("tone_of_voice", ""),
        scraped_data=scraped_result 
    )
    
    db.add(new_dna)
    await db.commit()
    await db.refresh(new_dna)
    
    return new_dna


@router.get("", response_model=List[BusinessDNAResponse])
async def list_accessible_business_dnas(
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    stmt = select(BusinessDNA).where(BusinessDNA.organization_id == current_user.organization_id)
    if current_user.role == UserRole.MEMBER:
        stmt = stmt.where(BusinessDNA.user_id == current_user.id)
        
    result = await db.execute(stmt)
    return result.scalars().all()


@router.get("/{dna_id}", response_model=BusinessDNAResponse)
async def get_specific_business_dna(
    dna_id: UUID,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    stmt = select(BusinessDNA).where(
        BusinessDNA.id == dna_id,
        BusinessDNA.organization_id == current_user.organization_id
    )
    if current_user.role == UserRole.MEMBER:
        stmt = stmt.where(BusinessDNA.user_id == current_user.id)
        
    result = await db.execute(stmt)
    dna = result.scalar_one_or_none()
    
    if not dna:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business DNA reference profile not found or access restrictions apply."
        )
    return dna

@router.patch("/{dna_id}", response_model=BusinessDNAResponse)
async def update_business_dna(
    dna_id: UUID,
    payload: BusinessDNAUpdate,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    """
    Updates the Business DNA. Synchronizes top-level relational columns 
    with the deeply nested scraped_data JSON object.
    """
    stmt = select(BusinessDNA).where(
        BusinessDNA.id == dna_id,
        BusinessDNA.organization_id == current_user.organization_id
    )
    if current_user.role == UserRole.MEMBER:
        stmt = stmt.where(BusinessDNA.user_id == current_user.id)
        
    result = await db.execute(stmt)
    dna = result.scalar_one_or_none()
    
    if not dna:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business DNA not found or access restricted."
        )

    # 1. Update the top-level searchable database columns
    if payload.name is not None:
        dna.name = payload.name
    if payload.tone_of_voice is not None:
        dna.brand_voice = payload.tone_of_voice
    if payload.target_audience is not None:
        dna.target_audience = payload.target_audience

    # 2. Update the deeply nested JSON payload
    if dna.scraped_data:
        # Create a shallow copy to safely mutate
        scraped_data = dict(dna.scraped_data)
        
        # Ensure the nested business_dna key exists
        if "business_dna" not in scraped_data:
            scraped_data["business_dna"] = {}
            
        b_dna = scraped_data["business_dna"]

        # Apply specific updates
        if payload.brand_colors is not None:
            b_dna["brand_colors"] = [color.model_dump() for color in payload.brand_colors]
            
        if payload.typography is not None:
            if "typography" not in b_dna:
                b_dna["typography"] = {}
            if payload.typography.headings is not None:
                b_dna["typography"]["headings"] = payload.typography.headings
            if payload.typography.body is not None:
                b_dna["typography"]["body"] = payload.typography.body
            if payload.typography.font_stack is not None:
                b_dna["typography"]["font_stack"] = payload.typography.font_stack
                
        if payload.tone_of_voice is not None:
            b_dna["tone_of_voice"] = payload.tone_of_voice
        if payload.brand_personality is not None:
            b_dna["brand_personality"] = payload.brand_personality
        if payload.target_audience is not None:
            b_dna["target_audience"] = payload.target_audience
        if payload.visual_style is not None:
            b_dna["visual_style"] = payload.visual_style

        # 3. Tell SQLAlchemy the JSON has mutated so it executes an UPDATE query
        dna.scraped_data = scraped_data
        flag_modified(dna, "scraped_data")

    db.add(dna)
    await db.commit()
    await db.refresh(dna)
    
    return dna


@router.post("/upload-asset", response_model=AssetUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_brand_asset(
    file: UploadFile = File(...),
    dna_id: UUID = Form(...),
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    # 1. Validate File Type
    allowed_types = ["application/pdf", "image/png", "image/jpeg", "image/svg+xml"]
    if file.content_type not in allowed_types:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported format array constraint. Options: PDF, PNG, JPG, SVG."
        )

    # 2. Fetch and Validate Business DNA Access
    stmt = select(BusinessDNA).where(
        BusinessDNA.id == dna_id,
        BusinessDNA.organization_id == current_user.organization_id
    )
    if current_user.role == UserRole.MEMBER:
        stmt = stmt.where(BusinessDNA.user_id == current_user.id)
        
    dna = (await db.execute(stmt)).scalar_one_or_none()
    
    if not dna:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Business DNA not found or access restricted."
        )

    # 3. Save the File Locally
    file_id = uuid.uuid4().hex[:12]
    safe_name = f"logo_{file_id}_{file.filename.replace(' ', '_')}"
    
    logo_dir = os.path.join(settings.LOCAL_UPLOAD_DIR, "logo")
    os.makedirs(logo_dir, exist_ok=True)

    target_path = os.path.join(logo_dir, safe_name)

    with open(target_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    file_url = f"/uploads/logo/{safe_name}"

    # 4. Append to the scraped_data JSON
    scraped_data = dict(dna.scraped_data) if dna.scraped_data else {}
    
    # Initialize the uploaded_assets list if it doesn't exist yet
    if "uploaded_assets" not in scraped_data:
        scraped_data["uploaded_assets"] = []
        
    scraped_data["uploaded_assets"].append({
        "file_id": file_id,
        "url": file_url,
        "filename": file.filename,
        "content_type": file.content_type,
        "uploaded_at": datetime.utcnow().isoformat()
    })
    
    # Tell SQLAlchemy the JSON has been mutated and save
    dna.scraped_data = scraped_data
    flag_modified(dna, "scraped_data")
    
    db.add(dna)
    await db.commit()

    # 5. Return success response
    return {
        "file_id": file_id,
        "file_path": file_url,
        "filename": file.filename,
        "content_type": file.content_type
    }


@router.post("/{dna_id}/share", response_model=ShareStateResponse)
async def modify_public_sharing_link(
    dna_id: UUID,
    enable: bool,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    stmt = select(BusinessDNA).where(BusinessDNA.id == dna_id, BusinessDNA.organization_id == current_user.organization_id)
    if current_user.role == UserRole.MEMBER:
        stmt = stmt.where(BusinessDNA.user_id == current_user.id)

    dna = (await db.execute(stmt)).scalar_one_or_none()
    if not dna:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="DNA target context reference unmapped.")

    if enable:
        dna.is_public = True
        if not dna.share_token:
            dna.share_token = uuid.uuid4()
    else:
        dna.is_public = False
        dna.share_token = None

    db.add(dna)
    await db.commit()

    share_url = f"http://34.100.214.179:8000/business-dna/public/share/{dna.share_token}" if dna.is_public else None

    return {
        "is_public": dna.is_public,
        "share_token": dna.share_token,
        "share_url": share_url
    }


@router.get("/public/share/{token}", response_model=Dict[str, Any])
async def fetch_shared_guidelines_publicly(
    token: UUID,
    db: AsyncSession = Depends(get_async_db)
):
    stmt = select(BusinessDNA).where(BusinessDNA.share_token == token, BusinessDNA.is_public == True)
    dna = (await db.execute(stmt)).scalar_one_or_none()

    if not dna:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Shared profile offline or link expired.")

    return {
        "name": dna.name,
        "industry": dna.industry,
        "brand_voice": dna.brand_voice,
        "target_audience": dna.target_audience,
        "scraped_data": getattr(dna, "scraped_data", {})
    }


@router.get("/{dna_id}/export-pdf", status_code=status.HTTP_200_OK)
async def generate_brand_book_pdf(
    dna_id: UUID,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    stmt = select(BusinessDNA).where(BusinessDNA.id == dna_id, BusinessDNA.organization_id == current_user.organization_id)
    if current_user.role == UserRole.MEMBER:
        stmt = stmt.where(BusinessDNA.user_id == current_user.id)

    dna = (await db.execute(stmt)).scalar_one_or_none()
    if not dna:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target identity matching layer missing.")

    pdf_filename = f"brand_book_{dna.id}.pdf"
    pdf_path = os.path.join(settings.LOCAL_UPLOAD_DIR, pdf_filename)

    # Use FPDF to actually compile a valid binary PDF document
    pdf = FPDF()
    pdf.add_page()
    
    # Title (Using ln=1 instead of new_x/new_y)
    pdf.set_font("helvetica", "B", 16)
    pdf.cell(0, 10, "Campaign Generator Brand Manual Framework", ln=1, align="C")
    pdf.ln(10)
    
    # Body Content
    pdf.set_font("helvetica", size=12)
    pdf.cell(0, 10, f"Profile: {dna.name}", ln=1)
    pdf.cell(0, 10, f"Industry: {dna.industry}", ln=1)
    pdf.cell(0, 10, f"Target Audience: {dna.target_audience}", ln=1)
    
    pdf.ln(5)
    pdf.set_font("helvetica", "B", 12)
    pdf.cell(0, 10, "Voice & Tone Guidelines:", ln=1)
    pdf.set_font("helvetica", size=12)
    
    # Convert brand voice to string safely to prevent FPDF from crashing on nulls
    brand_voice_text = str(dna.brand_voice) if dna.brand_voice else "No guidelines provided."
    pdf.multi_cell(0, 10, brand_voice_text)

    # Output the binary file safely to the disk
    pdf.output(pdf_path)

    return FileResponse(
        path=pdf_path,
        media_type="application/pdf",
        filename=f"{dna.name.replace(' ', '_')}_Brand_Book.pdf"
    )