"""Tests for username + password normalization at the auth boundary.

The T45 §3 fix:

* usernames have ALL whitespace / zero-width characters removed and
  are lower-cased before any lookup;
* passwords have those characters removed from BOTH ends only;
* the registration endpoint rejects usernames with internal
  whitespace and passwords with leading/trailing whitespace.

These tests don't talk to Mongo: they exercise the helpers directly.
"""

from __future__ import annotations

import pytest

from core.security import (
    normalize_username,
    normalize_password,
    validate_username,
    validate_password_shape,
)


def test_normalize_username_strips_whitespace_and_zwsp():
    assert normalize_username(" sales ") == "sales"
    assert normalize_username("\u00a0sales\u00a0") == "sales"
    assert normalize_username("SALES") == "sales"
    assert normalize_username("S\u200ba\u200bL\u200bE\u200bS") == "sales"
    assert normalize_username("\ufeffsales") == "sales"


def test_normalize_username_handles_empty_and_none():
    assert normalize_username("") == ""
    assert normalize_username(None) == ""


def test_normalize_password_strips_ends_only():
    # Leading + trailing whitespace + NBSP + ZWSP are removed.
    assert normalize_password("  hello  ") == "hello"
    assert normalize_password("\u00a0hello\u00a0") == "hello"
    assert normalize_password("\u200bhello\u200b") == "hello"
    # Internal whitespace is preserved.
    assert normalize_password("  hello world  ") == "hello world"
    assert normalize_password("correct horse battery staple") == "correct horse battery staple"


def test_normalize_password_handles_empty_and_none():
    assert normalize_password("") == ""
    assert normalize_password(None) == ""


def test_validate_username_rejects_whitespace():
    with pytest.raises(ValueError) as exc:
        validate_username("sa les")
    assert "username_contains_whitespace" in str(exc.value)


def test_validate_username_rejects_zero_width():
    with pytest.raises(ValueError) as exc:
        validate_username("sale\u200bs")
    assert "username_contains_whitespace" in str(exc.value)


def test_validate_username_rejects_short():
    with pytest.raises(ValueError) as exc:
        validate_username("ab")
    assert "username_length_out_of_range" in str(exc.value)


def test_validate_username_rejects_long():
    with pytest.raises(ValueError) as exc:
        validate_username("a" * 65)
    assert "username_length_out_of_range" in str(exc.value)


def test_validate_username_accepts_clean_input():
    # No raise.
    validate_username("alice")
    validate_username("alice_42")


def test_validate_password_rejects_leading_or_trailing_whitespace():
    with pytest.raises(ValueError) as exc:
        validate_password_shape("  hello1234")
    assert "password_leading_or_trailing_whitespace" in str(exc.value)

    with pytest.raises(ValueError) as exc:
        validate_password_shape("hello1234  ")
    assert "password_leading_or_trailing_whitespace" in str(exc.value)

    # NBSP counts as whitespace too.
    with pytest.raises(ValueError) as exc:
        validate_password_shape("\u00a0hello1234")
    assert "password_leading_or_trailing_whitespace" in str(exc.value)


def test_validate_password_rejects_short():
    with pytest.raises(ValueError) as exc:
        validate_password_shape("short")
    assert "password_too_short" in str(exc.value)


def test_validate_password_allows_internal_whitespace():
    # No raise — "phrase-style" passwords are fine.
    validate_password_shape("hello world 12345")