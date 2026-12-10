"""Every route requires authentication unless it is deliberately public.

This exists because the 26 routes fixed alongside it were not forgotten all at
once -- they were each added, individually, without the dependency. Adding it to
26 more functions does not stop a 27th from being missed; asserting it here
does, and makes every exemption something a reviewer has to agree to in writing.
"""

from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from starlette.routing import Mount

from lib.api import app as app_module
from lib.api.app import app
from lib.api.auth import AUTH_COOKIE
from lib.core.security import create_access_token, hash_password
from lib.models import UserDB

# Public by necessity, not by oversight:
#   login / register     -- you cannot hold a token before you have an account
#   status               -- health check, polled by infrastructure with no identity
#   auth/logout          -- clears the session cookie; signing out after a 401
#                            has no valid session to show
PUBLIC_ROUTES = {
    ('POST', '/auth/login'),
    ('POST', '/auth/logout'),
    ('POST', '/auth/register'),
    ('GET', '/status'),
}


def _routes():
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in route.methods - {'HEAD', 'OPTIONS'}:
            yield method, route.path, route


def _callable_name(call) -> str:
    """Security schemes like HTTPBearer are callable instances, not functions,
    so __name__ is not always there."""
    return getattr(call, '__name__', type(call).__name__)


def _requires_auth(route: APIRoute) -> bool:
    names: set[str] = set()

    # Walk nested dependencies too: get_current_admin implies get_current_user,
    # and a route may reach either through a chain rather than directly.
    def walk(dependant) -> None:
        for sub in dependant.dependencies:
            if sub.call is not None:
                names.add(_callable_name(sub.call))
            walk(sub)

    walk(route.dependant)
    return bool(names & {'get_current_user', 'get_current_admin'})


def test_every_route_requires_auth_or_is_listed_public():
    unprotected = {
        (method, path)
        for method, path, route in _routes()
        if not _requires_auth(route) and (method, path) not in PUBLIC_ROUTES
    }

    assert not unprotected, (
        'These routes accept unauthenticated requests. Add '
        'Depends(get_current_user), or add them to PUBLIC_ROUTES with a reason:'
        f'\n  ' + '\n  '.join(f'{m} {p}' for m, p in sorted(unprotected))
    )


def test_public_routes_all_still_exist():
    """Keeps the allow-list honest: a renamed or deleted route silently stops
    being an exemption and starts being a stale entry nobody notices."""
    live = {(method, path) for method, path, _ in _routes()}

    assert PUBLIC_ROUTES <= live, PUBLIC_ROUTES - live


def test_previously_open_routes_now_reject_anonymous_requests(unauth_client):
    """The guard above proves the dependency is declared. This proves it bites.

    A sample across the shapes that were open: a plain read, a destructive
    delete, and a task enqueue that costs real API spend once the worker
    picks it up.
    """
    for method, path in [
        ('get', '/papers'),
        ('get', '/stats'),
        ('get', '/papers/collaborators'),
        ('get', '/papers/1/tasks'),
        ('delete', '/papers/1'),
        ('post', '/papers/1/tasks'),
    ]:
        response = getattr(unauth_client, method)(path)
        assert response.status_code == 401, f'{method.upper()} {path}'


def test_public_routes_stay_reachable_without_a_token(unauth_client):
    """Locking these would make the app impossible to sign in to, and would
    take the health check down with it."""
    # Wrong credentials, but reached the handler rather than being turned away.
    assert (
        unauth_client.post(
            '/auth/login', json={'email': 'nobody@example.com', 'password': 'x'}
        ).status_code
        == 401
    )

    assert unauth_client.get('/status').status_code == 200


# ---------------------------------------------------------------------------
# Files under CAA_ROOT: only paper files and avatars, only to a signed-in user
# ---------------------------------------------------------------------------


def test_nothing_is_mounted_as_static_files():
    """CAA_ROOT also holds the SQLite database, its backups and the logs. A
    static mount of the root served them to anyone until 2026-12-10, and a
    mount takes no dependencies, so files are served by routes instead."""
    mounted = [
        route.path
        for route in app.routes
        if isinstance(route, Mount) and isinstance(route.app, StaticFiles)
    ]
    assert mounted == []


@pytest.fixture
def files_root():
    """The CAA_ROOT the file routes were built with at import, with one PDF in
    documents/, one avatar, and a stand-in database in sqllite/."""
    root = Path(app_module._document_files.directory).parent
    written = {
        root / 'documents' / 'file-auth-probe' / 'raw.pdf': b'%PDF-1.4 probe',
        root / 'avatars' / 'file-auth-probe.png': b'png probe',
        root / 'sqllite' / 'file-auth-probe.db': b'secret',
    }
    for path, content in written.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    yield root
    for path in written:
        path.unlink()
    (root / 'documents' / 'file-auth-probe').rmdir()


@pytest.fixture
def signed_in_user(db_session):
    user = UserDB(
        email='files@example.com',
        hashed_password=hash_password('a long password'),
        first_name='File',
        last_name='Reader',
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    return user


def _paths(root):
    return {
        'pdf': f'{root}/documents/file-auth-probe/raw.pdf',
        'avatar': f'{root}/avatars/file-auth-probe.png',
        'database': f'{root}/sqllite/file-auth-probe.db',
    }


def test_files_need_a_signed_in_user(unauth_client, files_root):
    paths = _paths(files_root)
    assert unauth_client.get(paths['pdf']).status_code == 401
    assert unauth_client.get(paths['avatar']).status_code == 401
    assert unauth_client.get('/users/1/avatar').status_code == 401
    assert unauth_client.get(paths['database']).status_code == 404


def test_login_sets_a_cookie_that_opens_files(
    unauth_client, files_root, signed_in_user
):
    response = unauth_client.post(
        '/auth/login',
        json={'email': 'files@example.com', 'password': 'a long password'},
    )
    assert response.status_code == 200
    cookie = response.headers['set-cookie']
    assert cookie.startswith(f'{AUTH_COOKIE}=')
    assert 'HttpOnly' in cookie and 'SameSite=lax' in cookie and 'Path=/' in cookie
    assert 'Secure' not in cookie  # plain HTTP here; behind nginx it is Secure

    paths = _paths(files_root)
    pdf = unauth_client.get(paths['pdf'])
    assert pdf.status_code == 200
    assert pdf.content == b'%PDF-1.4 probe'
    assert pdf.headers['cache-control'] == 'private, max-age=86400'
    assert unauth_client.get(paths['avatar']).status_code == 200
    # The PDF viewer reads in byte ranges.
    part = unauth_client.get(paths['pdf'], headers={'Range': 'bytes=0-3'})
    assert part.status_code == 206 and part.content == b'%PDF'
    # Leaving the folder is refused even when signed in.
    assert unauth_client.get(paths['database']).status_code == 404
    escape = f'{files_root}/documents/..%2Fsqllite/file-auth-probe.db'
    assert unauth_client.get(escape).status_code == 404


def test_cookie_is_secure_behind_https(unauth_client, signed_in_user):
    response = unauth_client.post(
        '/auth/login',
        json={'email': 'files@example.com', 'password': 'a long password'},
        headers={'X-Forwarded-Proto': 'https'},
    )
    assert 'Secure' in response.headers['set-cookie']


def test_logout_clears_the_cookie(unauth_client, files_root, signed_in_user):
    unauth_client.post(
        '/auth/login',
        json={'email': 'files@example.com', 'password': 'a long password'},
    )
    assert unauth_client.post('/auth/logout').status_code == 204
    assert unauth_client.get(_paths(files_root)['pdf']).status_code == 401


def test_cookie_of_a_deactivated_user_opens_nothing(
    unauth_client, files_root, signed_in_user, db_session
):
    unauth_client.cookies.set(AUTH_COOKIE, create_access_token(signed_in_user.id))
    signed_in_user.is_active = False
    db_session.flush()
    assert unauth_client.get(_paths(files_root)['pdf']).status_code == 401
