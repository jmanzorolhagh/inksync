import secrets
import sys

import pytest

from inksync.pairing import PairingError, PairingStore, normalize_key


def test_pairing_key_normalization():
    assert normalize_key(" -\n".join(["ABCD0123"] * 4)) == "abcd0123" * 4
    for malformed in ("", "a" * 31, "z" * 32):
        with pytest.raises(PairingError, match="32 hexadecimal"):
            normalize_key(malformed)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Data Protection API")
def test_protected_pairing_migrates_and_can_be_removed(tmp_path):
    first, second = secrets.token_hex(16), secrets.token_hex(16)
    pairing = PairingStore(tmp_path)
    pairing.legacy.write_text(first, encoding="ascii")
    assert pairing.load() == first
    assert not pairing.legacy.exists()
    assert first.encode("ascii") not in pairing.path.read_bytes()
    assert PairingStore(tmp_path).load() == first

    pairing.save(second)
    assert PairingStore(tmp_path).load() == second
    assert second.encode("ascii") not in pairing.path.read_bytes()
    pairing.forget()
    with pytest.raises(PairingError, match="Pair the phone first"):
        pairing.load()
