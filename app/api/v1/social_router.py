import httpx
import secrets
from uuid import UUID
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, status, Query
from fastapi.responses import RedirectResponse
from urllib.parse import quote
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from redis.asyncio import Redis

from app.core.redis import get_redis_client 
from app.core.database import get_async_db
from app.core.config import settings
from app.core.encryption import encrypt_token

from app.models.social import SocialConnection, SocialPlatform
from app.schemas.social import SocialConnectionsResponse, SocialConnectionStatus
from app.models.identity import User, UserRole
from app.models.campaign import SocialPost, PostStatus
from app.api.dependencies.auth_guard import get_current_active_verified_user

router = APIRouter(prefix="/social", tags=["Social Media Integrations & Management"])

# Meta Graph API Global URL Version
META_GRAPH_VERSION = "v19.0"


@router.get("/connections", response_model=SocialConnectionsResponse, status_code=status.HTTP_200_OK)
async def get_social_connections(
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    org_id = current_user.organization_id

    conn_stmt = select(SocialConnection).where(
        SocialConnection.organization_id == org_id,
        SocialConnection.is_active == True
    )
    result = await db.execute(conn_stmt)
    active_connections = result.scalars().all()

    connection_map = {conn.platform: conn for conn in active_connections}
    response_list = []
    
    for platform in SocialPlatform:
        conn = connection_map.get(platform)
        if conn:
            response_list.append(SocialConnectionStatus(
                platform=platform,
                is_connected=True,
                account_name=conn.platform_account_name,
                expires_at=conn.expires_at
            ))
        else:
            response_list.append(SocialConnectionStatus(
                platform=platform,
                is_connected=False,
                account_name=None,
                expires_at=None
            ))

    first_day_of_month = datetime.utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    published_stmt = select(func.count()).select_from(SocialPost).where(
        SocialPost.organization_id == org_id,
        SocialPost.status == PostStatus.PUBLISHED,
        SocialPost.scheduled_for >= first_day_of_month
    )
    published_count = await db.scalar(published_stmt)

    return {
        "analytics": {
            "connected_platforms": len(active_connections),
            "published_this_month": published_count or 0
        },
        "connections": response_list
    }


@router.get("/connect/{platform}")
async def connect_social_platform(
    platform: SocialPlatform,
    current_user: User = Depends(get_current_active_verified_user),
    redis: Redis = Depends(get_redis_client)
):
    """
    Step 1: Generate secure state, store in Redis, and return the authorization URL.
    """
    if current_user.role not in [UserRole.ADMIN, UserRole.OWNER]:
        raise HTTPException(status_code=403, detail="Only Admins can connect social channels.")

    # Secure random state generation for state validation
    oauth_state = secrets.token_urlsafe(32)
    await redis.set(
        f"oauth_state:{oauth_state}",
        str(current_user.organization_id),
        ex=600 
    )

    # ------------------------------------------
    # LINKEDIN OAUTH INITIATION
    # ------------------------------------------
    if platform == SocialPlatform.LINKEDIN:
        if not settings.LINKEDIN_CLIENT_ID:
            raise HTTPException(status_code=500, detail="LinkedIn integration is not configured.")
        
        scope = quote("w_member_social openid profile email", safe="")
        redirect_uri = quote(settings.LINKEDIN_REDIRECT_URI, safe="")

        auth_url = (
            f"https://www.linkedin.com/oauth/v2/authorization"
            f"?response_type=code"
            f"&client_id={settings.LINKEDIN_CLIENT_ID}"
            f"&redirect_uri={redirect_uri}"
            f"&state={oauth_state}"
            f"&scope={scope}"
        )
        return {"authorization_url": auth_url}


    # FACEBOOK & INSTAGRAM OAUTH INITIATION
    elif platform in [SocialPlatform.FACEBOOK, SocialPlatform.INSTAGRAM]:
        # Both channels use the exact same base Facebook App configuration settings
        if not settings.FACEBOOK_CLIENT_ID:
            raise HTTPException(status_code=500, detail="Facebook/Meta integration is not configured.")

        # Request user scopes for page posts and managing connected instagram accounts
        scope_list = ["pages_show_list", "pages_read_engagement", "pages_manage_posts"]
        if platform == SocialPlatform.INSTAGRAM:
            scope_list.extend(["instagram_basic", "instagram_content_publish"])
            
        scope = quote(" ".join(scope_list), safe="")
        redirect_uri = quote(settings.FACEBOOK_REDIRECT_URI, safe="")

        auth_url = (
            f"https://www.facebook.com/{META_GRAPH_VERSION}/dialog/oauth"
            f"?client_id={settings.FACEBOOK_CLIENT_ID}"
            f"&redirect_uri={redirect_uri}"
            f"&state={oauth_state}"
            f"&scope={scope}"
        )
        return {"authorization_url": auth_url}
    
    raise HTTPException(status_code=400, detail="Platform routing not implemented yet.")


@router.get("/callback/{platform}")
async def oauth_callback_receiver(
    platform: SocialPlatform,
    code: str | None = Query(None),
    state: str | None = Query(None),
    error: str | None = Query(None),
    error_description: str | None = Query(None),
    db: AsyncSession = Depends(get_async_db),
    redis: Redis = Depends(get_redis_client)
):
    """
    Step 2: Validate state against Redis, exchange code for Access Token, fetch target profile, and save.
    """
    if error:
        reason = quote(error_description or error)
        return RedirectResponse(url=f"{settings.FRONTEND_URL}/admin/social-connectors?status=error&reason={reason}")

    if not code or not state:
        return RedirectResponse(url=f"{settings.FRONTEND_URL}/admin/social-connectors?status=error&reason=missing_parameters")

    # Validate State Engine against Redis
    org_id_str = await redis.get(f"oauth_state:{state}")
    if not org_id_str:
        return RedirectResponse(url=f"{settings.FRONTEND_URL}/admin/social-connectors?status=error&reason=invalid_or_expired_state")
    
    organization_id = UUID(org_id_str)
    await redis.delete(f"oauth_state:{state}")

    real_access_token = None
    expires_in_seconds = 5184000  # Roughly 60 days
    platform_account_id = "unknown"
    platform_account_name = "Connected Channel"


    # PROCESSING LINKEDIN CALLBACK
    if platform == SocialPlatform.LINKEDIN:
        token_url = "https://www.linkedin.com/oauth/v2/accessToken"
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": settings.LINKEDIN_CLIENT_ID,
            "client_secret": settings.LINKEDIN_CLIENT_SECRET,
            "redirect_uri": settings.LINKEDIN_REDIRECT_URI,
        }

        async with httpx.AsyncClient() as client:
            token_response = await client.post(token_url, data=data)
            if token_response.status_code != 200:
                return RedirectResponse(url=f"{settings.FRONTEND_URL}/admin/social-connectors?status=error&reason=token_exchange_failed")
                
            token_data = token_response.json()
            real_access_token = token_data.get("access_token")
            expires_in_seconds = token_data.get("expires_in", 5184000)

            # Extract Profile Details
            userinfo_url = "https://api.linkedin.com/v2/userinfo"
            profile_response = await client.get(userinfo_url, headers={"Authorization": f"Bearer {real_access_token}"})
            if profile_response.status_code == 200:
                profile_data = profile_response.json()
                platform_account_id = profile_data.get("sub", "unknown_id")
                platform_account_name = profile_data.get("name", "LinkedIn User")


    # PROCESSING FACEBOOK / INSTAGRAM CALLBACK
    elif platform in [SocialPlatform.FACEBOOK, SocialPlatform.INSTAGRAM]:
        fb_token_url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/oauth/access_token"
        params = {
            "client_id": settings.FACEBOOK_CLIENT_ID,
            "redirect_uri": settings.FACEBOOK_REDIRECT_URI,
            "client_secret": settings.FACEBOOK_CLIENT_SECRET,
            "code": code
        }

        async with httpx.AsyncClient() as client:
            # 1. Exchange callback code for User Access Token
            token_resp = await client.get(fb_token_url, params=params)
            if token_resp.status_code != 200:
                return RedirectResponse(url=f"{settings.FRONTEND_URL}/admin/social-connectors?status=error&reason=meta_token_exchange_failed")
            
            user_access_token = token_resp.json().get("access_token")

            # 2. Convert User Access Token to a Long-Lived Page Access Token
            accounts_url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/me/accounts"
            accounts_resp = await client.get(accounts_url, params={"access_token": user_access_token})
            if accounts_resp.status_code != 200:
                return RedirectResponse(url=f"{settings.FRONTEND_URL}/admin/social-connectors?status=error&reason=meta_page_fetch_failed")
            
            accounts_data = accounts_resp.json().get("data", [])
            if not accounts_data:
                return RedirectResponse(url=f"{settings.FRONTEND_URL}/admin/social-connectors?status=error&reason=no_facebook_pages_found")
            
            # Select first available managed Facebook page
            target_page = accounts_data[0]
            page_access_token = target_page.get("access_token")
            fb_page_id = target_page.get("id")
            fb_page_name = target_page.get("name", "Facebook Page")

            if platform == SocialPlatform.FACEBOOK:
                real_access_token = page_access_token
                platform_account_id = fb_page_id
                platform_account_name = fb_page_name
                
            elif platform == SocialPlatform.INSTAGRAM:
                # 3. Query the Facebook Page to isolate the connected Instagram Business account node
                ig_node_url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{fb_page_id}"
                ig_node_resp = await client.get(
                    ig_node_url, 
                    params={"fields": "instagram_business_account", "access_token": page_access_token}
                )
                
                ig_data = ig_node_resp.json().get("instagram_business_account")
                if not ig_data:
                    return RedirectResponse(url=f"{settings.FRONTEND_URL}/admin/social-connectors?status=error&reason=no_instagram_business_account_linked")
                
                ig_user_id = ig_data.get("id")
                
                # Fetch profile structural identifier metrics for display name
                ig_profile_url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{ig_user_id}"
                ig_profile_resp = await client.get(ig_profile_url, params={"fields": "username", "access_token": page_access_token})
                
                real_access_token = page_access_token
                platform_account_id = ig_user_id
                platform_account_name = ig_profile_resp.json().get("username", "Instagram Business Account")


    # SAVE & COMMIT PERSISTENCE ENGINE
    stmt = select(SocialConnection).where(
        SocialConnection.organization_id == organization_id,
        SocialConnection.platform == platform
    )
    result = await db.execute(stmt)
    connection = result.scalar_one_or_none()

    expires_at = datetime.utcnow() + timedelta(seconds=expires_in_seconds)

    if connection:
        connection.encrypted_access_token = encrypt_token(real_access_token)
        connection.expires_at = expires_at
        connection.is_active = True
        connection.platform_account_id = platform_account_id
        connection.platform_account_name = platform_account_name
    else:
        connection = SocialConnection(
            organization_id=organization_id,
            platform=platform,
            platform_account_id=platform_account_id,
            platform_account_name=platform_account_name,
            encrypted_access_token=encrypt_token(real_access_token),
            expires_at=expires_at
        )
        db.add(connection)

    await db.commit()
    return RedirectResponse(url=f"{settings.FRONTEND_URL}/admin/social-connectors?status=success&platform={platform.value}")


@router.delete("/disconnect/{platform}")
async def disconnect_social_platform(
    platform: SocialPlatform,
    db: AsyncSession = Depends(get_async_db),
    current_user: User = Depends(get_current_active_verified_user)
):
    if current_user.role not in [UserRole.ADMIN, UserRole.OWNER]:
        raise HTTPException(status_code=403, detail="Only Admins can disconnect social channels.")
        
    stmt = select(SocialConnection).where(
        SocialConnection.organization_id == current_user.organization_id,
        SocialConnection.platform == platform
    )
    result = await db.execute(stmt)
    connection = result.scalar_one_or_none()
    
    if not connection:
        return {"status": "success", "message": f"{platform.value} is already disconnected."}
    
    await db.delete(connection)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to disconnect platform due to a database error."
        )
        
    return {"status": "success", "message": f"{platform.value} disconnected successfully."}