# The receipt fields an ERP shows, from a signed sale or credit note (API section 5.2). Port of core/src/Receipt.php.
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import re
from urllib.parse import urlsplit


def _s(a, k, mx):
    v = a.get(k) if isinstance(a, dict) else None
    if v is None or isinstance(v, (bool, dict, list)):
        return ''
    return str(v)[:mx]


def from_document(doc):
    r = doc.get('receipt') if isinstance(doc.get('receipt'), dict) else {}
    qr = r.get('qr_url') if isinstance(r.get('qr_url'), str) else ''
    inv = doc.get('kra_invoice_no')
    inv_s = str(inv) if (isinstance(inv, int) and not isinstance(inv, bool)) or (isinstance(inv, str) and inv.isdigit()) else ''
    totals = doc.get('totals') if isinstance(doc.get('totals'), dict) else {}
    out = {
        'id': _s(doc, 'id', 64), 'object': _s(doc, 'object', 20), 'status': _s(doc, 'status', 20),
        'mode': _s(doc, 'mode', 8), 'reference': _s(doc, 'reference', 50), 'branch': _s(doc, 'branch', 4),
        'invoice_no': inv_s, 'receipt_no': _s(r, 'receipt_no', 20), 'total_receipt_no': _s(r, 'total_receipt_no', 20),
        'internal_data': _s(r, 'internal_data', 200), 'signature': _s(r, 'signature', 200),
        'signed_at': _s(r, 'signed_at', 40), 'sdc_id': _s(r, 'sdc_id', 40), 'mrc_no': _s(r, 'mrc_no', 40),
        'qr_url': safe_url(qr), 'test': bool(r.get('test')) or doc.get('mode') == 'test',
        'total': totals.get('total')[:20] if isinstance(totals.get('total'), str) else '',
    }
    if out['signed_at'] == '':
        out['signed_at'] = _s(doc, 'signed_at', 40)
    return out


def safe_url(u):
    """Only an https link to KRA (kra.go.ke) or Beep (beepafrica.com: test receipts), no credentials or port."""
    if not isinstance(u, str) or len(u) > 600 or re.search(r'[\s<>"\'\\]', u):
        return ''
    try:
        p = urlsplit(u)
        port = p.port
    except ValueError:
        return ''
    if p.scheme.lower() != 'https' or not p.hostname or p.username or p.password or port is not None or '@' in p.netloc:
        return ''
    host = p.hostname.lower()
    for d in ('kra.go.ke', 'beepafrica.com'):
        if host == d or host.endswith('.' + d):
            return u
    return ''
