"""Unit tests for authentication and password hashing."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from auth import authenticate_user, hash_password, register_user, verify_password
from database import get_user_by_email, init_db


def test_password_hashing_uses_unique_salts_and_verifies() -> None:
    hash1, salt1 = hash_password("StrongPass123!")
    hash2, salt2 = hash_password("StrongPass123!")

    assert salt1 != salt2
    assert hash1 != hash2
    assert hash1 != "StrongPass123!"
    assert verify_password("StrongPass123!", hash1, salt1) is True
    assert verify_password("WrongPassword", hash1, salt1) is False


def test_register_and_duplicate_rejection(tmp_path: Path) -> None:
    db_file = tmp_path / "test_auth.db"
    init_db(db_file)

    ok, msg, user_id = register_user(
        "Alice Tester",
        "Alice@Example.com",
        "SecurePass123!",
        "SecurePass123!",
        db_path=db_file,
    )
    assert ok is True
    assert user_id is not None

    # Stored password must not be plain text
    stored = get_user_by_email("alice@example.com", db_path=db_file)
    assert stored is not None
    assert stored["password_hash"] != "SecurePass123!"
    assert stored["email"] == "alice@example.com"

    # Duplicate email must fail
    ok_dup, msg_dup, dup_id = register_user(
        "Alice Clone",
        "alice@example.com",
        "AnotherPass123!",
        "AnotherPass123!",
        db_path=db_file,
    )
    assert ok_dup is False
    assert dup_id is None
    assert "already exists" in msg_dup.lower()


def test_registration_validation(tmp_path: Path) -> None:
    db_file = tmp_path / "test_validation.db"
    init_db(db_file)

    # Invalid email
    ok, _, _ = register_user("Bob", "not-an-email", "Password123!", "Password123!", db_path=db_file)
    assert ok is False

    # Mismatched passwords
    ok, _, _ = register_user("Bob", "bob@example.com", "Password123!", "Different123!", db_path=db_file)
    assert ok is False

    # Short password
    ok, _, _ = register_user("Bob", "bob@example.com", "short", "short", db_path=db_file)
    assert ok is False


def test_login_success_and_failure(tmp_path: Path) -> None:
    db_file = tmp_path / "test_login.db"
    init_db(db_file)

    register_user("Charlie", "charlie@example.com", "MySecret99!", "MySecret99!", db_path=db_file)

    ok, _, user = authenticate_user("charlie@example.com", "MySecret99!", db_path=db_file)
    assert ok is True
    assert user is not None
    assert user["email"] == "charlie@example.com"
    assert "password_hash" not in user

    ok_bad, msg_bad, user_bad = authenticate_user("charlie@example.com", "WrongPass!", db_path=db_file)
    assert ok_bad is False
    assert user_bad is None
    assert "invalid" in msg_bad.lower()
