"""Output checkers. Each returns (accepted, message)."""
from __future__ import annotations

import math


def _short(tok: bytes) -> str:
    s = tok.decode("utf-8", "replace")
    return s if len(s) <= 32 else s[:29] + "..."


def token_compare(output: bytes, answer: bytes) -> tuple[bool, str]:
    """Compare whitespace-separated tokens (ignores spacing and line endings)."""
    out, ans = output.split(), answer.split()
    for i, (o, a) in enumerate(zip(out, ans), start=1):
        if o != a:
            return False, f"token {i}: expected '{_short(a)}', found '{_short(o)}'"
    if len(out) != len(ans):
        return False, f"expected {len(ans)} tokens, found {len(out)}"
    return True, f"ok, {len(ans)} tokens"


def float_compare(output: bytes, answer: bytes, eps: float = 1e-6) -> tuple[bool, str]:
    """Tokens that parse as numbers match within absolute OR relative error eps."""
    out, ans = output.split(), answer.split()
    if len(out) != len(ans):
        return False, f"expected {len(ans)} tokens, found {len(out)}"
    for i, (o, a) in enumerate(zip(out, ans), start=1):
        try:
            fo, fa = float(o), float(a)
        except ValueError:
            if o != a:
                return False, f"token {i}: expected '{_short(a)}', found '{_short(o)}'"
            continue
        if not math.isfinite(fo):
            return False, f"token {i}: found non-finite value '{_short(o)}'"
        if abs(fo - fa) > eps * max(1.0, abs(fa)):
            return False, f"token {i}: expected {fa!r}, found {fo!r}"
    return True, f"ok, {len(ans)} tokens"


CHECKERS = {"token": token_compare, "float": float_compare}
