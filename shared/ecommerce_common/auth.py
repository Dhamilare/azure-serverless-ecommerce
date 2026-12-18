from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
import azure.functions as func

from .config import get_settings
from .models import AuthenticatedUser


class AuthError(Exception):
    def __init__(self, message: str, status_code: int = 401, code: str = "unauthorized"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


def verify_google_bearer_token(req: func.HttpRequest) -> AuthenticatedUser:
    """
    Statelessly verifies a Google OIDC ID Token (Digital Pass) passed in
    Authorization: Bearer <token>. Enforces audience, issuer, and verified email.
    """
    settings = get_settings()
    auth_header = req.headers.get("Authorization") or req.headers.get("authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        raise AuthError("Missing or malformed Authorization Bearer token.", 401, "missing_token")

    token = auth_header.split(" ", 1)[1].strip()
    if not token:
        raise AuthError("Empty Bearer token.", 401, "empty_token")

    if not settings.google_client_id:
        raise AuthError("Server GOOGLE_CLIENT_ID is not configured.", 500, "auth_misconfigured")

    try:
        claims = id_token.verify_oauth2_token(
            token,
            google_requests.Request(),
            audience=settings.google_client_id,
        )
    except Exception as exc:
        raise AuthError(f"Invalid or expired Google Digital Pass: {exc}", 401, "invalid_token") from exc

    issuer = claims.get("iss")
    if issuer not in ("accounts.google.com", "https://accounts.google.com"):
        raise AuthError("Untrusted token issuer.", 401, "invalid_issuer")

    if not claims.get("email_verified", False):
        raise AuthError("Google account email is not verified.", 403, "email_unverified")

    email = str(claims.get("email", "")).lower()
    is_admin = email in settings.admin_emails
    role = "admin" if is_admin else "customer"
    permissions = (
        ["orders:read:all", "orders:write:all", "products:write", "notifications:admin"]
        if is_admin
        else ["orders:read:own", "orders:write:own", "payments:write:own"]
    )

    return AuthenticatedUser(
        sub=str(claims["sub"]),
        email=email,
        name=str(claims.get("name", email)),
        picture=claims.get("picture"),
        role=role,
        permissions=permissions,
    )


def require_admin(user: AuthenticatedUser) -> None:
    if user.role != "admin":
        raise AuthError("Administrator privileges required for this operation.", 403, "forbidden")