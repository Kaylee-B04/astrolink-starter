"""
Reset 2FA for ONE account so it shows the QR setup page at its next login.

    python reset_2fa.py mkowalski

For demos and admin use. This clears the account's 2FA secret, so that person
has to set 2FA up again. It does not touch any other account.
"""
import sys

from app import create_app
from app.models import db, User

if len(sys.argv) != 2:
    sys.exit("Usage: python reset_2fa.py <username>")

app = create_app()
with app.app_context():
    user = User.query.filter_by(username=sys.argv[1]).first()
    if not user:
        sys.exit(f"No such user: {sys.argv[1]}")
    user.totp_secret = None
    user.is_2fa_enabled = False
    db.session.commit()
    print(f"2FA reset for {user.username}. They will see the QR setup page at their next login.")
