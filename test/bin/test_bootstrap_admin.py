"""lib.bin.bootstrap_admin: the first admin of a deployment with none."""

from unittest.mock import patch

import pytest

from lib.bin.bootstrap_admin import BootstrapError, bootstrap_admin
from lib.models import UserDB


def _user(db_session, email, **kw) -> UserDB:
    user = UserDB(
        email=email,
        hashed_password='random-at-sign-up',
        first_name='First',
        last_name='Admin',
        **kw,
    )
    db_session.add(user)
    db_session.flush()
    return user


@pytest.fixture
def smtp(monkeypatch):
    from lib.core import accounts

    monkeypatch.setattr(accounts.env, 'SMTP_HOST', 'smtp.example.com')
    with patch.object(accounts, 'send_email') as send:
        yield send


def test_a_pending_sign_up_is_activated_and_made_admin(db_session, smtp):
    user = _user(db_session, 'first@example.com', is_active=False)

    message = bootstrap_admin(db_session, ' First@Example.com ')

    assert user.is_active and user.is_admin
    assert user.hashed_password != 'random-at-sign-up'
    smtp.assert_called_once()
    assert smtp.call_args.kwargs['to'] == 'first@example.com'
    assert 'emailed a temporary password' in message


def test_an_active_account_is_made_admin_without_an_email(db_session, smtp):
    user = _user(db_session, 'first@example.com', is_active=True)

    bootstrap_admin(db_session, 'first@example.com')

    assert user.is_admin
    assert user.hashed_password == 'random-at-sign-up'
    smtp.assert_not_called()


def test_it_refuses_once_an_admin_exists(db_session, smtp):
    _user(db_session, 'admin@example.com', is_active=True, is_admin=True)
    user = _user(db_session, 'second@example.com', is_active=False)

    with pytest.raises(BootstrapError, match='already has 1 admin'):
        bootstrap_admin(db_session, 'second@example.com')

    assert not user.is_active and not user.is_admin
    smtp.assert_not_called()


def test_an_unknown_email_is_refused(db_session):
    with pytest.raises(BootstrapError, match='sign up first'):
        bootstrap_admin(db_session, 'nobody@example.com')


def test_without_email_configured_nothing_changes(db_session, monkeypatch):
    from lib.core import accounts

    monkeypatch.setattr(accounts.env, 'SMTP_HOST', None)
    user = _user(db_session, 'first@example.com', is_active=False)

    with pytest.raises(BootstrapError, match='not configured'):
        bootstrap_admin(db_session, 'first@example.com')

    assert not user.is_active and not user.is_admin
