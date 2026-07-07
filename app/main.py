import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.config import settings
from app.api.v1 import auth_router, campaign_router, credits_router, dna_router, settings_router, social_router, team_router, dashboard_router
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="AI Campaign Generator", version="1.0.0")


# Create the uploads directory if it doesn't exist
os.makedirs(settings.LOCAL_UPLOAD_DIR, exist_ok=True)

# Mount the /uploads URL path directly to the physical /uploads folder
app.mount("/uploads", StaticFiles(directory=settings.LOCAL_UPLOAD_DIR), name="uploads")

# CORS Configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Router Inclusions
app.include_router(auth_router.router)
app.include_router(dashboard_router.router)
app.include_router(dna_router.router)
app.include_router(campaign_router.router)
app.include_router(social_router.router)
app.include_router(credits_router.router)
app.include_router(team_router.router)
app.include_router(settings_router.router)

@app.get("/health")
def health_check():
    return {"status": "healthy"}