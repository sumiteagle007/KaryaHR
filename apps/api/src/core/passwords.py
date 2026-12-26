"""New-password policy: length, complexity, and a local breached-password deny list."""

from __future__ import annotations

from src.core.exceptions import ValidationError

MIN_NEW_PASSWORD_LENGTH = 12

_COMMON_PASSWORDS: frozenset[str] = frozenset(
    {
        "password1234",
        "password12345",
        "qwertyuiopas",
        "letmein12345",
        "welcome12345",
        "adminadmin12",
        "changeme1234",
        "iloveyou1234",
        "karyahr12345",
        "india1234567",
    }
)


def assert_new_password_policy(password: str) -> None:
    """Reject weak passwords on signup, reset, and first-sign-in change."""
    if len(password) < MIN_NEW_PASSWORD_LENGTH:
        raise ValidationError(
            "Password must be at least 12 characters.",
            code="PASSWORD_TOO_SHORT",
        )
    if password.lower() in _COMMON_PASSWORDS or password.lower() == password or password.upper() == password:
        raise ValidationError(
            "Choose a stronger password that is not a common phrase and mixes character types.",
            code="PASSWORD_TOO_WEAK",
        )
    has_letter = any(ch.isalpha() for ch in password)
    has_digit = any(ch.isdigit() for ch in password)
    if not has_letter or not has_digit:
        raise ValidationError(
            "Password must include at least one letter and one number.",
            code="PASSWORD_TOO_WEAK",
        )
