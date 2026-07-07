import redis.asyncio as aioredis
from typing import AsyncGenerator
from app.core.config import settings

# Initialize a global connection pool attached to your Docker Redis URL
redis_pool = aioredis.ConnectionPool.from_url(
    settings.REDIS_URL,
    decode_responses=True  # Automatically decodes byte responses into Python strings
)

async def get_redis_client() -> AsyncGenerator[aioredis.Redis, None]:
    """
    FastAPI dependency injection provider for Redis.
    Yields an active connection from the pool for the duration of the request.
    """
    client = aioredis.Redis(connection_pool=redis_pool)
    try:
        yield client
    finally:
        # Ensures the connection is returned to the pool after the route finishes
        await client.close()