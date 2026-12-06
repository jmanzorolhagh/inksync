import re

MODIFIERS = {"alt": 1, "ctrl": 2, "shift": 4, "win": 8}


def parse_hotkey(value):
    components = [part.strip().lower() for part in value.split("+")]
    *modifiers, key = components
    flags = 0
    for modifier in modifiers:
        if modifier not in MODIFIERS or flags & MODIFIERS[modifier]:
            raise ValueError(f"Invalid modifier in {value!r}")
        flags |= MODIFIERS[modifier]
    if re.fullmatch(r"f(?:[1-9]|1[0-9]|2[0-4])", key):
        code = 0x6F + int(key[1:])
    elif re.fullmatch("[a-z0-9]", key) and flags:
        code = ord(key.upper())
    else:
        raise ValueError(f"Use F1–F24 or a modified letter or digit in {value!r}")
    return flags, code
