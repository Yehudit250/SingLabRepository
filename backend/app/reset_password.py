"""There is no e-mail to recover a forgotten password with, so the site owner sets a new one here:

    python -m backend.app.reset_password "user name"
"""

import getpass
import sys

from . import auth, db
from .schemas import MIN_PASSWORD


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    password = getpass.getpass("New password: ")
    if len(password) < MIN_PASSWORD:
        sys.exit(f"The password needs at least {MIN_PASSWORD} characters")
    with db.connection() as conn:
        user = conn.execute("SELECT id FROM users WHERE username_key=?",
                            (auth.username_key(sys.argv[1].strip()),)).fetchone()
        if user is None:
            sys.exit("No such user")
        conn.execute("UPDATE users SET password_hash=? WHERE id=?", (auth.hash_password(password), user["id"]))
        conn.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))  # log out everywhere
    print("Password changed")


if __name__ == "__main__":
    main()
