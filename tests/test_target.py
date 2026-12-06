import pytest

from inksync.hotkeys import parse_hotkey
from inksync.target import conversation


@pytest.mark.parametrize("address", ["chatgpt.com/c/some-id", "https://chatgpt.com/c/some-id?x=y",
                                    "https://chatgpt.com/g/g-p-example/c/some-id/"])
def test_recognizes_existing_chat(address):
    assert conversation(address).endswith("/c/some-id")


@pytest.mark.parametrize("address", [
    "https://chatgpt.com/", "http://chatgpt.com/c/a", "https://chatgpt.com.evil/c/a",
    "https://chatgpt.com:8443/c/a", "https://user@chatgpt.com/c/a",
    "https://evil.test/?x=https://chatgpt.com/c/a", "https://chatgpt.com/share/a",
    "https://chatgpt.com/c/a\\b", "https://chatgpt.com/c/a/settings",
])
def test_rejects_untrusted_or_non_conversation_addresses(address):
    assert conversation(address) is None


def test_hotkey_modifier_masks():
    assert parse_hotkey("F8") == (0, 0x77)
    assert parse_hotkey("Shift+F8") == (4, 0x77)
    assert parse_hotkey("Ctrl+Shift+F8") == (6, 0x77)
    with pytest.raises(ValueError):
        parse_hotkey("Shift+Shift+F8")
    with pytest.raises(ValueError):
        parse_hotkey("Q")
