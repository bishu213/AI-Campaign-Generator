import smtplib
from email.message import EmailMessage
import asyncio
from app.core.config import settings

def _send_email_sync(msg: EmailMessage):
    """
    Synchronous function that handles the actual SMTP connection to Gmail.
    """
    try:
        # Connect to Gmail's SMTP server on port 587 (TLS encryption)
        with smtplib.SMTP("smtp.gmail.com", 587) as server:
            server.starttls() # Secure the connection
            server.login(settings.DEFAULT_SENDER_EMAIL, settings.GMAIL_APP_PASSWORD)
            server.send_message(msg)
    except Exception as e:
        print(f"[EMAIL ERROR] Failed to send email via Gmail: {e}")


async def send_transactional_email(to_email: str, subject: str, html_body: str):
    """
    Asynchronously builds the email and offloads the sending to a background thread.
    """
    if not settings.GMAIL_APP_PASSWORD:
        print(f"\n[DEV MOCK EMAIL] To: {to_email}")
        print(f"[DEV MOCK EMAIL] Subject: {subject}")
        print(f"[DEV MOCK EMAIL] Body: {html_body}\n")
        return None

    # 1. Construct the email packet
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = f"Campaign Generator <{settings.DEFAULT_SENDER_EMAIL}>"
    msg['To'] = to_email
    
    # Set the content as HTML
    msg.set_content(html_body, subtype='html')

    # 2. Push the synchronous SMTP request to a background thread
    await asyncio.to_thread(_send_email_sync, msg)