import pytest

from app.security.passwords import (
    MAX_LENGTH,
    MIN_LENGTH,
    hash_password,
    needs_rehash,
    validate_password_policy,
    verify_dummy,
    verify_password,
)


def test_hash_is_argon2id_and_not_the_plain_password():
    hashed = hash_password("una-clave-larga-123")
    assert hashed.startswith("$argon2id$")
    assert "una-clave-larga-123" not in hashed


def test_same_password_gives_different_hashes():
    assert hash_password("una-clave-larga-123") != hash_password("una-clave-larga-123")


def test_verify_accepts_the_right_password_and_rejects_others():
    hashed = hash_password("una-clave-larga-123")
    assert verify_password(hashed, "una-clave-larga-123")
    assert not verify_password(hashed, "otra-clave-larga-123")


def test_verify_returns_false_for_a_broken_hash():
    assert not verify_password("esto-no-es-un-hash", "cualquiera")


def test_fresh_hash_does_not_need_rehash():
    assert not needs_rehash(hash_password("una-clave-larga-123"))


def test_weak_hash_needs_rehash():
    from argon2 import PasswordHasher

    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash("una-clave-larga-123")
    assert needs_rehash(weak)


def test_policy_length_limits():
    validate_password_policy("a" * MIN_LENGTH)
    validate_password_policy("a" * MAX_LENGTH)
    with pytest.raises(ValueError, match="al menos"):
        validate_password_policy("a" * (MIN_LENGTH - 1))
    with pytest.raises(ValueError, match="superar"):
        validate_password_policy("a" * (MAX_LENGTH + 1))


def test_dummy_verification_never_raises():
    verify_dummy("lo-que-sea")
