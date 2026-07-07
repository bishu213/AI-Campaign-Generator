from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import AnyHttpUrl, field_validator
from typing import List, Union

class Settings(BaseSettings):
    PROJECT_NAME: str
    SECRET_KEY: str
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440
    
    # Database Settings
    POSTGRES_USER: str
    POSTGRES_PASSWORD: str
    POSTGRES_SERVER: str
    POSTGRES_PORT: int = 5432
    POSTGRES_DB: str
    
    @property
    def ASYNC_DATABASE_URL(self) -> str:
        return f"postgresql+asyncpg://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@{self.POSTGRES_SERVER}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"

    # Redis Settings
    REDIS_URL: str = "redis://campaign_redis:6379/0"

    # Uploads Mapping
    STORAGE_MODE: str = "local"
    LOCAL_UPLOAD_DIR: str = "/app/uploads"

    # Email Configuration
    DEFAULT_SENDER_EMAIL: str = "sanskaragrawal.ibotix@gmail.com"
    GMAIL_APP_PASSWORD: str | None = None

    # AI Models Selection
    TEXT_GENERATION_MODEL: str = "gemini-2.5-pro"
    IMAGE_MODEL_ID: str = "gemini-3-pro-image-preview"
    IMAGE_GENERATION_MODEL: str = "imagen-4.0-generate-001"
    VIDEO_GENERATION_MODEL: str = "veo-3.1-generate-preview"
    GEMINI_API_KEY: str | None = None

    # Social Media Credentials
    LINKEDIN_CLIENT_ID: str | None = None
    LINKEDIN_CLIENT_SECRET: str | None = None
    LINKEDIN_REDIRECT_URI: str | None = None

    FACEBOOK_CLIENT_ID: str | None = None
    FACEBOOK_CLIENT_SECRET: str | None = None
    FACEBOOK_REDIRECT_URI: str | None = None

    # Frontend Routing
    FRONTEND_URL: str = "http://localhost:3000"
    
    API_BASE_URL: str = "https://pixel-automated-singh-generators.trycloudflare.com"

    ENCRYPTION_KEY: str

    model_config = SettingsConfigDict(case_sensitive=True, env_file=".env")

settings = Settings()