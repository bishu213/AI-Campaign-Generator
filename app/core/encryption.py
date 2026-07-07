import os
from cryptography.fernet import Fernet, InvalidToken
from app.core.config import settings

key = settings.ENCRYPTION_KEY.encode() if hasattr(settings, "ENCRYPTION_KEY") else os.environ.get("ENCRYPTION_KEY", "").encode()

if not key:
    raise ValueError("ENCRYPTION_KEY environment variable is not set!")

fernet = Fernet(key)

def encrypt_token(raw_token: str) -> str:
    """Encrypts a plain-text token."""
    if not raw_token:
        return raw_token
    return fernet.encrypt(raw_token.encode()).decode()

def decrypt_token(encrypted_token: str) -> str:
    """
    Attempts to decrypt a token. 
    Includes production fallback logic for legacy plain-text tokens.
    """
    if not encrypted_token:
        return encrypted_token
        
    try:
        return fernet.decrypt(encrypted_token.encode()).decode()
        
    except InvalidToken:
        if encrypted_token.startswith("gAAAAA"):
            raise ValueError("Token is encrypted but signature failed. Web and Celery ENCRYPTION_KEYs do not match.")
            
        print("[SECURITY WARNING] Read a plain-text (unencrypted) token from the database.")
        return encrypted_token