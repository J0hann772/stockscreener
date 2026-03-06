from fastapi import HTTPException, status, Request
import jwt
from typing import Optional
import os

KEYS_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'keys')
try:
    with open(os.path.join(KEYS_DIR, 'public.pem'), 'rb') as f:
        PUBLIC_KEY = f.read()
except FileNotFoundError:
    PUBLIC_KEY = b""

def verify_jwt_token(token):
    try:
        return jwt.decode(token, PUBLIC_KEY, algorithms=["RS256"])

    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token expired")
    
    except jwt.InvalidTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token")

def get_user(request: Request):
    # Ищем токен только в куках (для фронтенда Django)
    token = request.cookies.get("access_token")
        
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authentication token")
    
    return verify_jwt_token(token)

def verify_internal_key(request: Request):
    """
    Проверяет, что запрос пришел от доверенного внутреннего микросервиса (Django),
    у которого есть секретный X-Internal-Key.
    """
    internal_key = request.headers.get("X-Internal-Key")
    expected_key = os.getenv("INTERNAL_API_KEY", "default-internal-key-for-dev") # В проде брать из .env
    
    if not internal_key or internal_key != expected_key:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Invalid or missing internal key"
        )
    return True

def check_permission(payload, required_permissions):
    user_permissions = payload.get("permissions", [])
    if any(permission in user_permissions for permission in required_permissions):
        return True
    
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="You don't have enough rights")