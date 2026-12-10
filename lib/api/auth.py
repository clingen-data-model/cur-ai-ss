"""FastAPI authentication dependencies.

The session is a JWT in an HttpOnly cookie, set by /auth/login and cleared by
/auth/logout, and it is the only credential any route accepts. Page scripts
cannot read it, so a script injected into the app cannot take the session
elsewhere; and the browser sends it with every request, so paper files and
avatars, which load as an ``<img src>`` or through the PDF viewer, authenticate
like everything else.

A cookie the browser sends by itself is what cross-site request forgery
abuses, so two checks stand in front of it. The cookie is ``SameSite=Lax``:
a browser leaves it off any request another site starts, except a top-level
GET navigation, and no GET changes anything. And every request that can change
something must carry ``X-Requested-With`` (``require_requested_with``), a
header a form on another site cannot set and a script on another origin can
send only after a CORS preflight that ``CORS_ALLOWED_ORIGINS`` refuses.
"""

import jwt
from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyCookie
from sqlalchemy.orm import Session
from starlette.middleware.base import RequestResponseEndpoint

from lib.api.db import get_session
from lib.core.environment import env
from lib.core.security import decode_access_token
from lib.models import UserDB

AUTH_COOKIE = 'caa_session'

# auto_error=False so we can return our own 401 and support the optional variant.
# APIKeyCookie, rather than reading the cookie by hand, documents the scheme in
# the OpenAPI spec.
_cookie_scheme = APIKeyCookie(name=AUTH_COOKIE, auto_error=False)

_CREDENTIALS_EXCEPTION = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail='Could not validate credentials',
)

_FORBIDDEN_EXCEPTION = HTTPException(
    status_code=status.HTTP_403_FORBIDDEN,
    detail='Admin privileges required',
)


def _user_for_token(token: str | None, session: Session) -> UserDB | None:
    if not token:
        return None
    try:
        user_id = decode_access_token(token)
    except jwt.InvalidTokenError:
        return None
    user = session.get(UserDB, user_id)
    if user is None or not user.is_active:
        return None
    return user


def get_current_user(
    token: str | None = Depends(_cookie_scheme),
    session: Session = Depends(get_session),
) -> UserDB:
    """Resolve the signed-in user from the session cookie, or raise 401."""
    user = _user_for_token(token, session)
    if user is None:
        raise _CREDENTIALS_EXCEPTION
    return user


def get_current_admin(current_user: UserDB = Depends(get_current_user)) -> UserDB:
    """Like ``get_current_user`` but also requires ``is_admin``, or raises 403."""
    if not current_user.is_admin:
        raise _FORBIDDEN_EXCEPTION
    return current_user


def get_current_user_optional(
    token: str | None = Depends(_cookie_scheme),
    session: Session = Depends(get_session),
) -> UserDB | None:
    """Like ``get_current_user`` but returns None instead of raising when no
    valid session is present. Used by endpoints that record ``updated_by``
    when a user is present but do not strictly require authentication."""
    return _user_for_token(token, session)


def set_auth_cookie(response: Response, request: Request, token: str) -> None:
    """Store ``token`` as the session cookie. Secure whenever the browser is on
    HTTPS: nginx passes X-Forwarded-Proto; a local API on plain HTTP sees none."""
    https = request.headers.get('x-forwarded-proto', request.url.scheme) == 'https'
    response.set_cookie(
        AUTH_COOKIE,
        token,
        max_age=env.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        path='/',
        httponly=True,
        secure=https,
        samesite='lax',
    )


def clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(AUTH_COOKIE, path='/', httponly=True, samesite='lax')


# Methods that never change anything; everything else needs the header.
SAFE_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS'})
REQUESTED_WITH = 'X-Requested-With'


async def require_requested_with(
    request: Request, call_next: RequestResponseEndpoint
) -> Response:
    """Refuse a request that can change something unless it carries
    X-Requested-With (see the module docstring). Any value will do: what
    matters is that another site cannot make a browser send it."""
    if request.method not in SAFE_METHODS and REQUESTED_WITH not in request.headers:
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={'detail': f'Missing {REQUESTED_WITH} header'},
        )
    return await call_next(request)
