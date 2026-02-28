from fastapi import HTTPException, status
import jwt
from typing import Optional

PUBLIC_KEY = ""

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

def get_user(request):
    auth_header: Optional[str] = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header")
    
    token = auth_header.split(" ")[1]
    return verify_jwt_token(token)

def check_permission(payload, required_permissions):
    user_permissions = payload.get("permissions", [])
    if any(permission in user_permissions for permission in required_permissions):
        return True
    
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="You don't have enough rights")