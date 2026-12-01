"""The admin endpoints: the account list, paper upload grants and activation."""

import smtplib
from unittest.mock import patch

import pytest

from lib.models import UserDB
from lib.models.user import MAX_PAPER_GRANT


@pytest.fixture
def curator(db_session):
    user = UserDB(
        email='curator@example.com',
        hashed_password='not-a-real-hash',
        first_name='Cura',
        last_name='Tor',
        max_papers=2,
    )
    db_session.add(user)
    db_session.flush()
    return user


@pytest.fixture
def admin_client(client, test_user, db_session):
    test_user.is_admin = True
    db_session.flush()
    return client


@pytest.mark.parametrize(
    ('method', 'path', 'body'),
    [
        ('get', '/admin/users', None),
        ('post', '/admin/users/{id}/paper-grant', {'papers': 5}),
        ('post', '/admin/users/{id}/activate', None),
    ],
)
def test_admin_endpoints_refuse_a_curator(client, curator, method, path, body):
    kwargs = {'json': body} if body is not None else {}
    response = client.request(method, path.format(id=curator.id), **kwargs)
    assert response.status_code == 403
    assert curator.max_papers == 2


def test_admin_lists_every_user_with_their_allowance(admin_client, curator, db_session):
    pending = UserDB(
        email='pending@example.com',
        hashed_password='x',
        first_name='Pen',
        last_name='Ding',
        is_active=False,
    )
    db_session.add(pending)
    db_session.flush()

    users = {u['email']: u for u in admin_client.get('/admin/users').json()}

    assert users['curator@example.com']['max_papers'] == 2
    assert users['pending@example.com']['is_active'] is False
    assert users['tester@example.com']['is_admin'] is True
    assert 'hashed_password' not in users['curator@example.com']


def test_a_grant_adds_to_what_is_left(admin_client, curator, db_session):
    response = admin_client.post(
        f'/admin/users/{curator.id}/paper-grant', json={'papers': 10}
    )

    assert response.status_code == 200
    assert response.json()['max_papers'] == 12
    db_session.refresh(curator)
    assert curator.max_papers == 12


@pytest.mark.parametrize(
    'body',
    [
        {'papers': 0},
        {'papers': -3},
        {'papers': MAX_PAPER_GRANT + 1},
        {'papers': 5, 'x': 1},
    ],
)
def test_a_grant_must_be_a_bounded_positive_count(admin_client, curator, body):
    response = admin_client.post(f'/admin/users/{curator.id}/paper-grant', json=body)
    assert response.status_code == 422


def test_a_grant_to_a_missing_user_is_404(admin_client):
    response = admin_client.post('/admin/users/9999/paper-grant', json={'papers': 1})
    assert response.status_code == 404


@pytest.fixture
def pending(db_session):
    user = UserDB(
        email='new@example.com',
        hashed_password='random-at-sign-up',
        first_name='<b>New</b>',
        last_name='Comer',
        description_of_use_case='Curating MASP1',
        is_active=False,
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


def test_the_list_shows_what_a_pending_account_wants(admin_client, pending):
    users = {u['email']: u for u in admin_client.get('/admin/users').json()}
    assert users['new@example.com']['description_of_use_case'] == 'Curating MASP1'


def test_activation_emails_a_password_the_admin_never_sees(admin_client, pending, smtp):
    response = admin_client.post(f'/admin/users/{pending.id}/activate')

    assert response.status_code == 200
    assert response.json()['is_active'] is True
    assert pending.is_active
    assert pending.hashed_password != 'random-at-sign-up'
    smtp.assert_called_once()
    email = smtp.call_args.kwargs
    assert email['to'] == 'new@example.com'
    password = email['body'].split('Password: ')[1].split()[0]
    assert password not in response.text
    # The sign-up name is escaped in the HTML part.
    assert '&lt;b&gt;New&lt;/b&gt;' in email['html']


def test_an_active_account_is_not_activated_again(admin_client, curator, smtp):
    before = curator.hashed_password
    response = admin_client.post(f'/admin/users/{curator.id}/activate')

    assert response.status_code == 409
    smtp.assert_not_called()
    assert curator.hashed_password == before


def test_activation_without_email_configured_leaves_the_account_pending(
    admin_client, pending, monkeypatch
):
    from lib.core import accounts

    monkeypatch.setattr(accounts.env, 'SMTP_HOST', None)
    response = admin_client.post(f'/admin/users/{pending.id}/activate')

    assert response.status_code == 409
    assert 'not configured' in response.json()['detail']
    assert not pending.is_active


def test_a_failed_send_leaves_the_account_pending(admin_client, pending, smtp):
    smtp.side_effect = smtplib.SMTPException('relay refused')
    response = admin_client.post(f'/admin/users/{pending.id}/activate')

    assert response.status_code == 502
    assert not pending.is_active
    assert pending.hashed_password == 'random-at-sign-up'
