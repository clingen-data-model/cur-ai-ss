from lib.api.auth import AUTH_COOKIE
from lib.core.security import create_access_token, hash_password
from lib.models import UserDB

_REGISTER_PAYLOAD = {
    'email': 'newuser@example.com',
    'first_name': 'New',
    'last_name': 'User',
    'description_of_use_case': 'Testing the registration flow.',
}

_KNOWN_PASSWORD = 'supersecret'


def _seed_active_user(db_session, email: str = 'newuser@example.com') -> UserDB:
    """Create an active user with a known password directly in the DB."""
    user = UserDB(
        email=email,
        hashed_password=hash_password(_KNOWN_PASSWORD),
        first_name='New',
        last_name='User',
        description_of_use_case='Test user.',
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    return user


def _register_and_login(unauth_client, db_session) -> None:
    """Seed an active user with a known password and sign in; the client keeps
    the session cookie for the requests that follow."""
    _seed_active_user(db_session)
    resp = unauth_client.post(
        '/auth/login',
        json={'email': 'newuser@example.com', 'password': _KNOWN_PASSWORD},
    )
    assert resp.status_code == 200


def test_register_creates_inactive_user(unauth_client):
    resp = unauth_client.post('/auth/register', json=_REGISTER_PAYLOAD)
    assert resp.status_code == 201
    body = resp.json()
    assert body['email'] == 'newuser@example.com'
    assert body['is_active'] is False
    assert (
        body['description_of_use_case'] == _REGISTER_PAYLOAD['description_of_use_case']
    )
    assert 'hashed_password' not in body


def test_inactive_user_cannot_login(db_session, unauth_client):
    user = UserDB(
        email='inactive@example.com',
        hashed_password=hash_password(_KNOWN_PASSWORD),
        first_name='Inactive',
        last_name='User',
        description_of_use_case='',
        is_active=False,
    )
    db_session.add(user)
    db_session.flush()
    resp = unauth_client.post(
        '/auth/login',
        json={'email': 'inactive@example.com', 'password': _KNOWN_PASSWORD},
    )
    assert resp.status_code == 401


def test_active_user_can_login_and_access_me(unauth_client, db_session):
    _seed_active_user(db_session)
    resp = unauth_client.post(
        '/auth/login',
        json={'email': 'newuser@example.com', 'password': _KNOWN_PASSWORD},
    )
    assert resp.status_code == 200
    # The body is the user; the token travels only in the HttpOnly cookie.
    assert resp.json()['email'] == 'newuser@example.com'
    assert 'access_token' not in resp.json()
    assert AUTH_COOKIE in unauth_client.cookies

    resp = unauth_client.get('/auth/me')
    assert resp.status_code == 200
    assert resp.json()['email'] == 'newuser@example.com'


def test_register_duplicate_email_conflicts(unauth_client):
    first = unauth_client.post('/auth/register', json=_REGISTER_PAYLOAD)
    assert first.status_code == 201
    dup = unauth_client.post('/auth/register', json=_REGISTER_PAYLOAD)
    assert dup.status_code == 409


def test_login_wrong_password_unauthorized(unauth_client, db_session):
    _seed_active_user(db_session)
    resp = unauth_client.post(
        '/auth/login',
        json={'email': 'newuser@example.com', 'password': 'wrong-password'},
    )
    assert resp.status_code == 401


def test_change_password_flow(unauth_client, db_session):
    _register_and_login(unauth_client, db_session)

    resp = unauth_client.post(
        '/auth/change-password',
        json={'current_password': _KNOWN_PASSWORD, 'new_password': 'brand-new-pw'},
    )
    assert resp.status_code == 200

    # Old password no longer works; new one does.
    old = unauth_client.post(
        '/auth/login',
        json={'email': 'newuser@example.com', 'password': _KNOWN_PASSWORD},
    )
    assert old.status_code == 401
    new = unauth_client.post(
        '/auth/login',
        json={'email': 'newuser@example.com', 'password': 'brand-new-pw'},
    )
    assert new.status_code == 200


def test_change_password_wrong_current_unauthorized(unauth_client, db_session):
    _register_and_login(unauth_client, db_session)
    resp = unauth_client.post(
        '/auth/change-password',
        json={'current_password': 'not-it', 'new_password': 'brand-new-pw'},
    )
    assert resp.status_code == 401


def test_change_password_rejects_short_new(unauth_client, db_session):
    _register_and_login(unauth_client, db_session)
    resp = unauth_client.post(
        '/auth/change-password',
        json={'current_password': _KNOWN_PASSWORD, 'new_password': 'short'},
    )
    assert resp.status_code == 422


def test_change_password_requires_authentication(unauth_client):
    resp = unauth_client.post(
        '/auth/change-password',
        json={'current_password': _KNOWN_PASSWORD, 'new_password': 'brand-new-pw'},
    )
    assert resp.status_code == 401


def test_me_requires_authentication(unauth_client):
    assert unauth_client.get('/auth/me').status_code == 401
    unauth_client.cookies.set(AUTH_COOKIE, 'not-a-real-token')
    assert unauth_client.get('/auth/me').status_code == 401


def test_a_bearer_token_is_not_accepted(unauth_client, db_session):
    """The session cookie is the only credential: a valid token sent any other
    way opens nothing."""
    user = _seed_active_user(db_session)
    token = create_access_token(user.id)
    resp = unauth_client.get('/auth/me', headers={'Authorization': f'Bearer {token}'})
    assert resp.status_code == 401


def test_a_change_without_x_requested_with_is_refused(unauth_client, db_session):
    """Cross-site request forgery: a form on another site cannot set the header."""
    _register_and_login(unauth_client, db_session)
    resp = unauth_client.post(
        '/auth/change-password',
        json={'current_password': _KNOWN_PASSWORD, 'new_password': 'brand-new-pw'},
        headers={'X-Requested-With': ''},
    )
    assert resp.status_code == 200  # present, even empty, is enough
    del unauth_client.headers['X-Requested-With']
    resp = unauth_client.post(
        '/auth/change-password',
        json={'current_password': 'brand-new-pw', 'new_password': 'another-new-pw'},
    )
    assert resp.status_code == 403
    assert unauth_client.get('/auth/me').status_code == 200  # reads need no header


def test_logout_ends_the_session(unauth_client, db_session):
    _register_and_login(unauth_client, db_session)
    assert unauth_client.post('/auth/logout').status_code == 204
    assert unauth_client.get('/auth/me').status_code == 401
