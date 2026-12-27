"""Canary token generation.

Tokens are formatted, not cryptographically attested: a fixed ``canary_``
prefix followed by eight lowercase hex characters, e.g. ``canary_a1b2c3d4``.
Without a seed the bodies come from :mod:`secrets`; with a seed the output is
fully deterministic so tests and demos can reproduce the same tokens.
"""

from __future__ import annotations

import re
import secrets
import string
from random import Random

TOKEN_PREFIX = "canary_"
TOKEN_HEX_LENGTH = 8

TOKEN_PATTERN = re.compile(rf"^{re.escape(TOKEN_PREFIX)}[a-f0-9]{{{TOKEN_HEX_LENGTH}}}$")

__all__ = [
    "TOKEN_PREFIX",
    "TOKEN_HEX_LENGTH",
    "TOKEN_PATTERN",
    "generate_token",
    "generate_tokens",
    "is_canary_token",
]


def _random_body(rng: Random | None) -> str:
    """Generate an 8‑character hexadecimal string.

    If *rng* is provided, use it for deterministic output; otherwise use
    :func:`secrets.token_hex` for cryptographically strong randomness.
    """
    if rng is None:
        # ``secrets.token_hex`` returns twice as many hex digits as the byte count,
        # so we request half the needed length.
        return secrets.token_hex(TOKEN_HEX_LENGTH // 2)
    # Build the string manually to avoid a hard‑coded alphabet constant.
    hex_digits = string.digits + "abcdef"
    return "".join(rng.choice(hex_digits) for _ in range(TOKEN_HEX_LENGTH))


def generate_token(seed: object | None = None, rng: Random | None = None) -> str:
    """Return a single ``canary_<hex>`` token."""
    return TOKEN_PREFIX + _random_body(rng if rng is not None else (Random(seed) if seed is not None else None))


def generate_tokens(count: int, seed: object | None = None) -> list[str]:
    """Return *count* distinct tokens in insertion order.

    ``seed`` may be any value :class:`random.Random` accepts (int, str, ...);
    passing it makes the result reproducible.  Omitting it uses the operating
    system CSPRNG.
    """
    if count < 0:
        raise ValueError("count must be zero or greater")
    if count == 0:
        return []

    rng = Random(seed) if seed is not None else None
    tokens: list[str] = []
    seen: set[str] = set()
    while len(tokens) < count:
        token = TOKEN_PREFIX + _random_body(rng)
        if token in seen:
            continue
        seen.add(token)
        tokens.append(token)
    return tokens


def is_canary_token(token: object) -> bool:
    """Return ``True`` when *token* looks like ``canary_<8 hex chars>``."""
    if not isinstance(token, str):
        return False
    return TOKEN_PATTERN.match(token) is not None
