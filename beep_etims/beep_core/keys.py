# Stable names: Idempotency-Keys and references. The same invoice always gives the same key, so a second submit
# event, a crash between sending and saving, or two workers, never sign twice (beep-etims-api section 3).
# Port of core/src/Keys.php.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import hashlib
import re


def _clean(s):
    s = re.sub(r'[^A-Za-z0-9._:\-]', '_', s)
    return s[:170] + '-' + hashlib.sha256(s.encode()).hexdigest() if len(s) > 240 else s


def _ref_chars(s):
    return re.sub(r'[^A-Za-z0-9._/\-]', '-', s)


def sale(platform, store, order_id):
    return _clean('%s-%s-%s-paid' % (platform, store, order_id))


def credit(platform, store, refund_id):
    return _clean('%s-%s-refund-%s' % (platform, store, refund_id))


def sms(platform, store, invoice_id, event):
    return _clean('%s-%s-sms-%s-%s' % (platform, store, invoice_id, event))


def with_generation(key, gen):
    return key[:240] + ':' + str(gen) if gen > 1 else key


def reference(prefix, number):
    r = _ref_chars(str(prefix) + str(number))
    return r[:41] + '-' + hashlib.sha256(r.encode()).hexdigest()[:8] if len(r.encode()) > 50 else r


def credit_reference(sale_ref, refund_number):
    tail = '-R' + _ref_chars(str(refund_number))
    if len(sale_ref + tail) <= 50:
        return sale_ref + tail
    h = hashlib.sha256((sale_ref + tail).encode()).hexdigest()[:8]
    return sale_ref[:max(1, 50 - len(tail) - 9)] + '-' + h + tail[:50]
