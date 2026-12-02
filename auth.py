"""Authentication and input validation for SystemPulse.

Uses Python's built-in hashlib.pbkdf2_hmac with a unique random salt per user
and constant-time hmac.compare_digest verification. Never stores plain-text passwords.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from pathlib import Path
from typing import Any

from config import MIN_PASSWORD_LENGTH, PBKDF2_ALGORITHM, PBKDF2_ITERATIONS, SALT_BYTES
from database import DatabaseError, create_user, get_user_by_email

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def validate_email(email: str) -> tuple[bool, str]:
    """Validate email format."""
    cleaned = email.strip()
    if not cleaned:
        return False, "Email address is required."
    if len(cleaned) > 254 or not EMAIL_REGEX.match(cleaned):
        return False, "Please enter a valid email address."
    return True, ""


def hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
    """Hash a password with PBKDF2-HMAC-SHA256 and a random per-user salt.

    Returns:
        Tuple of (password_hash_hex, salt_hex).
    """
    if salt_hex is None:
        salt_bytes = os.urandom(SALT_BYTES)
        salt_hex = salt_bytes.hex()
    else:
        salt_bytes = bytes.fromhex(salt_hex)

    derived_key = hashlib.pbkdf2_hmac(
        PBKDF2_ALGORITHM,
        password.encode("utf-8"),
        salt_bytes,
        PBKDF2_ITERATIONS,
    )
    return derived_key.hex(), salt_hex


def verify_password(password: str, stored_hash_hex: str, stored_salt_hex: str) -> bool:
    """Verify a candidate password against the stored PBKDF2 hash and salt."""
    if not password or not stored_hash_hex or not stored_salt_hex:
        return False
    try:
        candidate_hash_hex, _ = hash_password(password, salt_hex=stored_salt_hex)
        return hmac.compare_digest(candidate_hash_hex, stored_hash_hex)
    except ValueError:
        return False


def register_user(
    full_name: str,
    email: str,
    password: str,
    confirm_password: str,
    db_path: Path | str | None = None,
) -> tuple[bool, str, int | None]:
    """Validate registration inputs, hash password, and create a new user account."""
    name_clean = full_name.strip()
    email_clean = email.strip().lower()

    if not name_clean:
        return False, "Full name is required.", None
    if len(name_clean) < 2:
        return False, "Full name must be at least 2 characters long.", None

    valid_email, email_err = validate_email(email_clean)
    if not valid_email:
        return False, email_err, None

    if not password:
        return False, "Password is required.", None
    if len(password) < MIN_PASSWORD_LENGTH:
        return False, f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.", None
    if password != confirm_password:
        return False, "Password and confirmation password do not match.", None

    try:
        existing = get_user_by_email(email_clean, db_path=db_path)
        if existing is not None:
            return False, "An account with this email address already exists.", None

        password_hash, password_salt = hash_password(password)
        user_id = create_user(
            full_name=name_clean,
            email=email_clean,
            password_hash=password_hash,
            password_salt=password_salt,
            db_path=db_path,
        )
        return True, "Account registered successfully. You can now log in.", user_id
    except DatabaseError as exc:
        return False, f"Registration failed due to a database error: {exc}", None


def authenticate_user(
    email: str,
    password: str,
    db_path: Path | str | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Authenticate an existing user by email and password."""
    email_clean = email.strip().lower()
    if not email_clean or not password:
        return False, "Email and password are required.", None

    valid_email, email_err = validate_email(email_clean)
    if not valid_email:
        return False, email_err, None

    try:
        user = get_user_by_email(email_clean, db_path=db_path)
    except DatabaseError as exc:
        return False, f"Login failed due to a database error: {exc}", None

    if user is None or not verify_password(password, user["password_hash"], user["password_salt"]):
        return False, "Invalid email or password.", None

    safe_user = {
        "id": user["id"],
        "full_name": user["full_name"],
        "email": user["email"],
        "created_at": user["created_at"],
    }
    return True, "Login successful.", safe_user
