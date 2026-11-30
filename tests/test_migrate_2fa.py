"""
The 2FA migration must keep existing accounts and be safe to run twice.

Run from the project root:   python -m pytest tests -v
"""
from sqlalchemy import create_engine, inspect, text

import migrate_2fa


def make_old_database(tmp_path):
    """A users table as it looked BEFORE the 2FA change, with one real-looking account."""
    engine = create_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    with engine.begin() as connection:
        connection.execute(text(
            "CREATE TABLE users ("
            "id INTEGER PRIMARY KEY, username VARCHAR(80) NOT NULL, "
            "password_hash VARCHAR(128) NOT NULL, employment_status VARCHAR(20), "
            "is_admin BOOLEAN NOT NULL DEFAULT 0, role VARCHAR(20) NOT NULL DEFAULT 'viewer')"
        ))
        connection.execute(text(
            "INSERT INTO users (username, password_hash, employment_status, role) "
            "VALUES ('jchen', 'existing-hash', 'employed', 'operator')"
        ))
    return engine


def test_migration_keeps_existing_accounts(tmp_path):
    engine = make_old_database(tmp_path)

    migrate_2fa.migrate(engine)

    columns = {c["name"] for c in inspect(engine).get_columns("users")}
    assert {"totp_secret", "is_2fa_enabled"} <= columns

    with engine.connect() as connection:
        row = connection.execute(text(
            "SELECT username, password_hash, role, totp_secret, is_2fa_enabled FROM users"
        )).one()
    assert row.username == "jchen"
    assert row.password_hash == "existing-hash"      # untouched
    assert row.role == "operator"                    # untouched
    assert row.totp_secret is None                   # no secret yet
    assert not row.is_2fa_enabled                    # will be asked to enroll at next login


def test_migration_is_safe_to_run_twice(tmp_path):
    engine = make_old_database(tmp_path)
    first = migrate_2fa.migrate(engine)
    second = migrate_2fa.migrate(engine)
    assert len(first) == 2
    assert second == []