"""Account activation, from the admin page (POST /admin/users/{id}/activate)
and, for a deployment's first admin, ``lib.bin.bootstrap_admin``.

A sign-up (POST /auth/register) creates an inactive account with a random
password nobody knows. Activating it sets a new temporary password, marks it
active and emails the password to the account's address. The password is
never returned or logged: the email is the only place it appears, so the
admin who activates an account never sees it.
"""

import html
import secrets

from lib.core.email import send_email
from lib.core.environment import env
from lib.core.security import hash_password
from lib.models import UserDB

SIGN_IN_URL = 'https://gene-curation-ai.app'


class ActivationError(Exception):
    """The account could not be activated; nothing was changed."""


def activate_account(user: UserDB) -> None:
    """Activate ``user`` and email them a temporary password.

    Raises ActivationError, without touching the row, when the account is
    already active or email is not configured: send_email only logs when
    SMTP_HOST is unset, which here would activate an account whose password
    no one can learn. The email is sent before the row changes, so a failed
    send (an SMTP or socket error, which propagates) leaves the account
    pending and untouched, to be activated again.
    """
    if user.is_active:
        raise ActivationError(f'{user.email} is already active')
    if not env.SMTP_HOST:
        raise ActivationError(
            'Email is not configured (SMTP_HOST), so the temporary password '
            'could not be sent'
        )

    password = secrets.token_urlsafe(16)

    plain = (
        f'Hi {user.first_name},\n\n'
        'Your CAA account has been activated. You can now sign in with:\n\n'
        f'  Email:    {user.email}\n'
        f'  Password: {password}\n\n'
        'Please change your password in Settings after your first login.\n\n'
        f'Sign in at {SIGN_IN_URL}\n'
    )
    # The name and email come from the sign-up form.
    name, email = html.escape(user.first_name), html.escape(user.email)
    html_body = (
        f'<p>Hi {name},</p>'
        '<p>Your CAA account has been activated. You can now sign in with:</p>'
        '<table>'
        f'<tr><td><b>Email</b></td><td>{email}</td></tr>'
        f'<tr><td><b>Password</b></td><td>{password}</td></tr>'
        '</table>'
        '<p>Please change your password in Settings after your first login.</p>'
        f'<p><a href="{SIGN_IN_URL}">Sign in to CAA</a></p>'
    )
    send_email(
        to=user.email,
        subject='Your CAA account has been activated',
        body=plain,
        html=html_body,
    )
    user.hashed_password = hash_password(password)
    user.is_active = True
