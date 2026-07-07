from fastapi import Depends, HTTPException, status
from app.models.identity import User, UserRole
from app.api.dependencies.auth_guard import get_current_active_verified_user

class RequireRole:
    """
    Dependency generator that checks if the current user possesses one of the allowed roles.
    """
    def __init__(self, allowed_roles: list[UserRole]):
        self.allowed_roles = allowed_roles

    async def __call__(self, current_user: User = Depends(get_current_active_verified_user)) -> User:
        if current_user.role not in self.allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Privilege Escalation Blocked: This action requires one of the following roles: {[r.value for r in self.allowed_roles]}."
            )
        return current_user