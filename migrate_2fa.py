"""
Add the 2FA columns to an EXISTING database without wiping anything.

    python migrate_2fa.py

Safe to run more than once: it only adds columns that are missing. Existing
users keep all their data. They get is_2fa_enabled = false and no secret, so
each one is asked to set up 2FA the next time they log in.

For the AWS Postgres database you can skip this script and run the same two
statements by hand in psql (see the printed SQL below).
"""
from sqlalchemy import inspect, text


def statements_for(dialect, existing_columns):
    """The ALTER TABLE statements still needed for this database."""
    false_value = "FALSE" if dialect == "postgresql" else "0"
    statements = []
    if "totp_secret" not in existing_columns:
        statements.append("ALTER TABLE users ADD COLUMN totp_secret VARCHAR(32)")
    if "is_2fa_enabled" not in existing_columns:
        statements.append(
            f"ALTER TABLE users ADD COLUMN is_2fa_enabled BOOLEAN NOT NULL DEFAULT {false_value}"
        )
    return statements


def migrate(engine):
    """Add whatever is missing. Returns the statements that were run."""
    inspector = inspect(engine)
    if "users" not in inspector.get_table_names():
        print("No users table yet, nothing to migrate.")
        return []

    existing = {column["name"] for column in inspector.get_columns("users")}
    statements = statements_for(engine.dialect.name, existing)

    with engine.begin() as connection:
        for statement in statements:
            connection.execute(text(statement))

    if statements:
        print("Applied:")
        for statement in statements:
            print(f"  {statement};")
    else:
        print("Database already has the 2FA columns. Nothing to do.")
    return statements


def main():
    from app import create_app
    from app.models import db

    app = create_app()
    with app.app_context():
        migrate(db.engine)


if __name__ == "__main__":
    main()
