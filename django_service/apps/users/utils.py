import jwt
import datetime
from django.conf import settings

def encode_jwt(user):
    """
    Генерирует JWT токен для пользователя.
    Токен подписывается RSA приватным ключом (RS256).
    """
    payload = {
        'user_id': user.id,
        'username': user.username,
        'exp': datetime.datetime.utcnow() + datetime.timedelta(minutes=getattr(settings, 'JWT_TTL_MINUTES', 60 * 24)),
        'iat': datetime.datetime.utcnow()
    }
    
    # Для RS256 нужен приватный ключ
    token = jwt.encode(
        payload,
        settings.JWT_PRIVATE_KEY,
        algorithm='RS256'
    )
    return token
