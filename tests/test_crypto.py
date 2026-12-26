from pathlib import Path

import pytest

from ragitup.crypto import DecryptError, open_vault


def test_generated_key_is_kept_between_starts(tmp_path: Path) -> None:
    encrypted = open_vault(None, tmp_path).encrypt("sk-secret")
    assert b"sk-secret" not in encrypted
    assert open_vault(None, tmp_path).decrypt(encrypted) == "sk-secret"


def test_another_key_cannot_decrypt(tmp_path: Path) -> None:
    encrypted = open_vault("a" * 32, tmp_path).encrypt("sk-secret")
    with pytest.raises(DecryptError):
        open_vault("b" * 32, tmp_path).decrypt(encrypted)


def test_short_configured_key_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="at least 32"):
        open_vault("too short", tmp_path)
