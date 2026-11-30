# Retry delays: exponential with jitter, capped (core/src/Backoff.php).
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).
import secrets


def delay(attempt, base=30, cap=3600, rand=None):
    exp = base * (2 ** min(20, max(0, attempt - 1)))
    mx = int(min(cap, exp))
    half = mx // 2
    return half + (rand if rand is not None else secrets.randbelow(max(0, mx - half) + 1))
