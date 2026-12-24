# The receipt fields an ERP shows, from a signed invoice or credit note (its "fiscal" part). The keys are the
# ones earlier versions stored, so receipts signed before an upgrade still show. Port of core/src/Receipt.php.
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import re
from urllib.parse import urlsplit


def _s(a, k, mx):
    v = a.get(k) if isinstance(a, dict) else None
    if v is None or isinstance(v, (bool, dict, list)):
        return ''
    return str(v)[:mx]


def from_document(doc):
    f = doc.get('fiscal') if isinstance(doc.get('fiscal'), dict) else {}
    totals = doc.get('totals') if isinstance(doc.get('totals'), dict) else {}
    rn = _s(f, 'receipt_no', 41).split('/', 1)
    return {
        'id': _s(doc, 'id', 64), 'type': _s(doc, 'type', 20), 'status': _s(doc, 'status', 20),
        'mode': _s(doc, 'mode', 8), 'reference': _s(doc, 'reference', 50), 'branch': _s(doc, 'branch', 20),
        'invoice_no': _s(f, 'number', 64), 'receipt_no': rn[0][:20], 'total_receipt_no': rn[1][:20] if len(rn) > 1 else '',
        'internal_data': _s(f, 'internal_data', 200), 'signature': _s(f, 'signature', 200),
        'signed_at': _s(f, 'signed_at', 40) or _s(doc, 'signed_at', 40), 'sdc_id': _s(f, 'device_id', 40), 'mrc_no': _s(f, 'mrc_no', 40),
        'qr_url': safe_url(f.get('qr_url')), 'receipt_url': safe_url(doc.get('receipt_url')),
        'test': bool(f.get('test')) or doc.get('mode') == 'test',
        'total': totals.get('total')[:20] if isinstance(totals.get('total'), str) else '',
    }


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
