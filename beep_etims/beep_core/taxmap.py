# ERP tax -> eTIMS tax type (A exempt, B VAT 16 %, C zero-rated, D non-VAT, E 8 %): the letters the settings keep. The
# API takes a word for each (WORDS).
# Settings (same keys as the PHP connectors): vat_registered, zero_rate (A|B|C|D; none: such sales wait), map (tax template / tax id -> letter,
# wins over the rate), shipping (A-E or '' = by the rate). Port of core/src/TaxMap.php.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import math
import re

from .errors import BuildError

LETTERS = ('A', 'B', 'C', 'D', 'E')
WORDS = {'A': 'exempt', 'B': 'standard', 'C': 'zero', 'D': 'outside', 'E': 'reduced'}
_RATE_RE = re.compile(r'^\s*(\d{1,3})(?:\.(\d+))?\s*%?\s*$')


def _bp(rate):
    if isinstance(rate, bool):
        return None
    if isinstance(rate, int):
        return rate * 100
    if isinstance(rate, float):
        if not math.isfinite(rate) or rate < 0:
            return None
        return int(math.floor(rate * 100 + 0.5))
    m = _RATE_RE.match(str(rate)) if rate is not None else None
    if not m:
        return None
    frac = m.group(2) or ''
    bp = int(m.group(1)) * 100 + int(frac[:2].ljust(2, '0'))
    if len(frac) > 2 and int(frac[2]) >= 5:
        bp += 1
    return bp


def letter(rate, class_key, settings):
    if 'vat_registered' in settings and not settings['vat_registered']:
        return 'D'
    mp = settings.get('map') if isinstance(settings.get('map'), dict) else {}
    if class_key != '' and mp.get(class_key) in LETTERS:
        return mp[class_key]
    bp = _bp(rate)
    if bp is None:
        raise BuildError('err.tax_rate', (str(rate),))
    if bp == 0:
        # No tax on the line: only the business knows why (zero-rated, exempt, outside VAT, or the VAT is inside the price).
        # Nothing is declared for it until the business has said so.
        z = str(settings.get('zero_rate') or '')
        if z not in ('A', 'B', 'C', 'D'):
            raise BuildError('err.zero_rate')
        return z
    if abs(bp - 1600) <= 5:
        return 'B'
    if abs(bp - 800) <= 5:
        return 'E'
    shown = ('%.2f' % (bp / 100)).rstrip('0').rstrip('.')
    raise BuildError('err.tax_rate', (shown,))


def rate_from_amounts(gross_cents, tax_cents):
    net = gross_cents - tax_cents
    if net <= 0 or tax_cents <= 0:
        return '0'
    return '%.2f' % (tax_cents * 100 / net)
