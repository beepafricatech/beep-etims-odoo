# Money without floats: amounts as integer cents, decimal strings for the API ("1400.00"), quantities as integer
# thousandths. A line-for-line port of core/src/Money.php (the PHP connectors' core); tests/erp/test_parity.py runs
# both on the same inputs.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import math
import re
from decimal import Decimal

_CENTS_RE = re.compile(r'^(-)?(\d+)(?:\.(\d+))?$')
_MILLI_RE = re.compile(r'^(\d{1,9})(?:\.(\d+))?$')


def _float_str(v):
    if not math.isfinite(v):
        return None
    return '%.6f' % v


def cents(v):
    """Cents from an ERP amount ("1400", "1400.5", 1400.50, "1,400.00", Decimal). Half away from zero at the cent."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v * 100
    if isinstance(v, float):
        v = _float_str(v)
        if v is None:
            return None
    if isinstance(v, Decimal):
        if not v.is_finite():
            return None
        v = format(v, 'f')
    if not isinstance(v, str):
        return None
    s = v.strip().replace(',', '').replace(' ', '').replace(' ', '')
    m = _CENTS_RE.match(s)
    if not m:
        return None
    neg = m.group(1) == '-'
    whole = m.group(2).lstrip('0')
    frac = m.group(3) or ''
    if len(whole) > 13:
        return None
    c = int(whole or '0') * 100 + int((frac[:2]).ljust(2, '0'))
    rest = frac[2:]
    if rest != '' and int(rest[0]) >= 5:
        c += 1
    return -c if neg else c


def decimal(c):
    """"1400.00" """
    neg = c < 0
    a = abs(int(c))
    return ('-' if neg else '') + str(a // 100) + '.' + str(a % 100).rjust(2, '0')


def kes(c):
    """"KES 1,400.00" for people."""
    neg = c < 0
    a = abs(int(c))
    return ('-' if neg else '') + 'KES ' + '{:,}'.format(a // 100) + '.' + str(a % 100).rjust(2, '0')


def milli(v):
    """Quantity in thousandths from "2", "1.5", 0.25; None unless a non-negative number."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v * 1000
    if isinstance(v, float):
        v = _float_str(v)
        if v is None:
            return None
    if isinstance(v, Decimal):
        if not v.is_finite():
            return None
        v = format(v, 'f')
    if not isinstance(v, str):
        return None
    m = _MILLI_RE.match(v.strip())
    if not m:
        return None
    frac = m.group(2) or ''
    q = int(m.group(1)) * 1000 + int(frac[:3].ljust(3, '0'))
    rest = frac[3:]
    if rest != '' and int(rest[0]) >= 5:
        q += 1
    return q


def quantity(ml):
    """"2" or "1.5" or "0.25" (no trailing zeros)."""
    s = str(ml // 1000) + '.' + str(ml % 1000).rjust(3, '0')
    return s.rstrip('0').rstrip('.')


def allocate(total, weights):
    """Split total cents over weights (dict or list) by the largest remainder: the parts always add up exactly."""
    keys = list(weights.keys()) if isinstance(weights, dict) else list(range(len(weights)))
    w = weights if isinstance(weights, dict) else dict(enumerate(weights))
    s = sum(w[k] for k in keys)
    out = {}
    if s <= 0:
        out = {k: 0 for k in keys}
        return out if isinstance(weights, dict) else [out[k] for k in keys]
    given = 0
    rems = {}
    for k in keys:
        exact = total * w[k]
        out[k] = exact // s
        rems[k] = exact % s
        given += out[k]
    left = total - given
    for k in sorted(keys, key=lambda k: -rems[k]):  # stable, like PHP 8's arsort
        if left <= 0:
            break
        out[k] += 1
        left -= 1
    return out if isinstance(weights, dict) else [out[k] for k in keys]


def round_half_up(num, den):
    """round(num / den) half away from zero for num >= 0, den > 0, in integers (PHP's round() on the same ratio)."""
    return (2 * num + den) // (2 * den)
