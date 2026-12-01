#!/usr/bin/env python3
"""Make the first admin of a deployment that has none.

Admins activate sign-ups and grant uploads from the Admin page, so a new
deployment needs one admin before anyone can be let in. Run this once, on the
VM, for an account that has signed up: a pending account is activated and
emailed a temporary password (lib.core.accounts.activate_account, the same as
the Admin page's Activate), and the account is made an admin. It refuses once
any admin exists; after that, admins are made by setting users.is_admin.

Usage:
    uv run python -m lib.bin.bootstrap_admin <email>
"""

import sys

from sqlalchemy.orm import Session

from lib.api.db import session_scope
from lib.core.accounts import ActivationError, activate_account
from lib.models import UserDB


class BootstrapError(Exception):
    """Nothing was changed."""


def bootstrap_admin(session: Session, email: str) -> str:
    """Make ``email``'s account the deployment's first admin, activating it
    first if it is pending. Returns what was done; raises BootstrapError,
    changing nothing, when an admin already exists, there is no such account,
    or activation fails (an SMTP error propagates, also changing nothing)."""
    admins = session.query(UserDB).filter(UserDB.is_admin.is_(True)).count()
    if admins:
        raise BootstrapError(
            f'This deployment already has {admins} admin(s); one of them can '
            'activate accounts on the Admin page'
        )
    user = (
        session.query(UserDB)
        .filter(UserDB.email == email.strip().lower())
        .one_or_none()
    )
    if user is None:
        raise BootstrapError(f'No account for {email}; sign up first')

    activated = not user.is_active
    if activated:
        try:
            activate_account(user)
        except ActivationError as exc:
            raise BootstrapError(str(exc)) from exc
    user.is_admin = True
    session.flush()
    if activated:
        return f'Activated {email}, emailed a temporary password, and made it an admin.'
    return f'Made {email} an admin.'


def main() -> None:
    if len(sys.argv) != 2:
        print(f'Usage: {sys.argv[0]} <email>', file=sys.stderr)
        sys.exit(1)
    try:
        with session_scope() as session:
            print(bootstrap_admin(session, sys.argv[1]))
    except BootstrapError as exc:
        print(f'Error: {exc}', file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
