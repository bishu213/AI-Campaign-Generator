from sqlalchemy.ext.asyncio import AsyncSession
from app.models.notification import Notification
from app.models.identity import User
from app.core.email import send_transactional_email

async def create_credit_alert(db: AsyncSession, user: User, current_usage: int, limit: int):
    """Triggered when a user hits their 80% warning threshold."""
    
    # 1. create the in-app notification
    message = f"You have used {current_usage} of your {limit} monthly credits."
    in_app_notif = Notification(
        user_id=user.id,
        title="Credit Limit Warning",
        message=message
    )
    db.add(in_app_notif)

    # 2. Check the user's toggle preference before sending an actual Email
    if user.notify_credit_alerts:
        html_content = f"""
        <div style="font-family: Arial, sans-serif; padding: 20px;">
            <h2>Credit Alert Warning</h2>
            <p>You are approaching your workspace credit limit.</p>
            <p><strong>{message}</strong></p>
        </div>
        """
        # Trigger your email worker
        await send_transactional_email(
            to_email=user.email,
            subject="Campaign: Credit Limit Warning",
            html_body=html_content
        )