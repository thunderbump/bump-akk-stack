"""Pure assertions for the Qeynos2 journey. No clock, no processes, no sockets."""

from __future__ import annotations



class CheckFailed(AssertionError):
    """A journey expectation did not hold."""


def require(condition, message: str) -> None:
    if not condition:
        raise CheckFailed(message)


def secret_forms(value: str):
    """A secret's raw, JSON-escaped (as serde_json writes it, and ASCII-only) and percent-encoded forms."""
    import json as _json
    import urllib.parse as _parse
    seen = []
    every = "".join(f"%{b:02X}" for b in value.encode())
    unicode = "".join(f"\\u{ord(c):04x}" for c in value)
    for form, needle in (("raw", value), ("json_escaped", _json.dumps(value, ensure_ascii=False)[1:-1]),
                         ("json_ascii_escaped", _json.dumps(value, ensure_ascii=True)[1:-1]),
                         ("percent_encoded", _parse.quote(value, safe="")),
                         ("percent_encoded_lower", _parse.quote(value, safe="").lower()),
                         ("form_encoded", _parse.quote_plus(value, safe="")),
                         ("percent_every_byte", every), ("percent_every_byte_lower", every.lower()),
                         ("unicode_escaped", unicode), ("unicode_escaped_upper", unicode.upper().replace("\\U", "\\u"))):
        if needle and needle not in [n for _, n in seen]:
            seen.append((form, needle))
    return seen
