# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).
import re


def mask(raw):
    """Phones keep only their last 3 digits: "*** *** 012"."""
    d = re.sub(r'\D', '', str(raw))
    return '***' if len(d) < 3 else '*** *** ' + d[-3:]
