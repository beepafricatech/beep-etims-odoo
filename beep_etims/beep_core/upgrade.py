# From version 1 (the retired Beep eTIMS service) to Beep Tax, when the queue first runs (Worker.run). Port of
# core/src/Upgrade.php.
#
# A document that was queued and never sent is written again for Beep Tax and waits in its place. A document the old
# service had accepted is never sent again. One whose fate is not known (it was being sent, or the answer was lost)
# waits for a person: sending it could sign the same invoice twice. Signed receipts stay as they are.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import datetime
import json
import re

from . import credit_builder, payment_type, sale_builder, strings, taxmap
from .client import dumps

# Problems after which the old service certainly had nothing, when there was only one attempt.
NOT_SENT = ('', 'auth', 'not_configured', 'waiting_for_sale', 'rate_limited', 'connection_failed')
_ID = re.compile(r'^(sal|crn)_')
_LINE = {'sku': 'sku', 'quantity': 'quantity', 'unit_price': 'unit_price', 'name': 'name', 'tax_type': 'tax', 'item_class': 'class_code',
         'product_type': 'type', 'quantity_unit': 'unit', 'packaging_unit': 'package', 'discount_rate': 'discount_percent'}


def old_id(i):
    """A document id of the old service."""
    return bool(_ID.match(str(i or '')))


def old_body(p):
    return 'reference' in p and 'type' not in p


def _dict(text):
    try:
        p = json.loads(text or '{}')
    except ValueError:
        p = {}
    return p if isinstance(p, dict) else {}


def run(store, shop, now):
    """Bring a company's unsigned rows ('' = every company) to version 2; the rows that changed. Safe to run again: rows
    it changed are not old any more."""
    out = []
    for job in store.old_rows(shop):
        p = _dict(job['payload'])
        if not old_body(p):
            continue
        f = {'payload': dumps(body(job['kind'], p, now)), 'lease_until': 0}
        code, had, tries = job['error_code'], bool(job['sale_id']), int(job['attempts'])
        if job['status'] == 'waiting' or (had and code != 'rejected_kra'):
            f.update(_attention('old_accepted'))
        elif job['status'] == 'failed' and code in ('invalid', 'rejected', 'sale_failed'):
            f['sale_id'] = ''  # refused before it was signed: corrected and sent again by a person, as before
        elif job['status'] == 'pending' and (tries == 0 or (tries == 1 and code in NOT_SENT)):
            f.update({'attempts': 0, 'next_at': now, 'error_code': '', 'error': ''})
        else:
            f.update(_attention('old_uncertain'), sale_id='')
        store.update(int(job['id']), f, now)
        out.append(job)
    return out


def _attention(code):
    return {'status': 'failed', 'error_code': code, 'error': strings.t('err.' + code)}


def body(kind, p, now):
    """A version 1 body written for Beep Tax: the same reference, lines, prices and buyer."""
    def s(k):
        return str(p[k]) if isinstance(p.get(k), (str, int, float)) else ''
    meta = {k: str(v) for k, v in p['metadata'].items() if isinstance(v, (str, int, float))} if isinstance(p.get('metadata'), dict) else {}
    lines = [x for x in p['lines'] if isinstance(x, dict)] if isinstance(p.get('lines'), list) else []
    if kind == 'credit':
        b = {'type': 'credit_note', 'original': '', 'reference': s('reference'), 'reason': s('reason') if s('reason') in credit_builder.REASONS else 'refund'}
        if 'lines' in p:
            b['lines'] = [{k: v for k, v in x.items() if k in ('sku', 'quantity', 'unit_price')} for x in lines]
        b['metadata'] = meta
        if p.get('_sale_key'):
            b['_sale_key'] = p['_sale_key']
    else:
        b = {'type': 'invoice', 'reference': s('reference'), 'payment_method': payment_type.valid(s('payment_type')), 'lines': []}
        for x in lines:
            line = {new: str(x[old]) for old, new in _LINE.items() if x.get(old) not in (None, '')}
            line['tax'] = taxmap.WORDS.get(line.get('tax', 'B'), 'standard')
            line['name'] = sale_builder.name(line.get('name') or line['sku'])
            if 'type' in line:
                line['type'] = 'service' if line['type'] == 'service' else 'goods'
            b['lines'].append(line)
        if s('branch'):
            b['branch'] = s('branch')
        c = p.get('customer') if isinstance(p.get('customer'), dict) else {}
        if c.get('pin'):
            b['customer'] = dict({'tax_id': str(c['pin'])}, **{k: v for k, v in c.items() if k in ('name', 'phone')})
        t = _time(s('confirmed_at'))
        if 0 < t <= now and now - t < 6 * 86400:
            b['issued_at'] = s('confirmed_at')
        b['metadata'] = meta
    if p.get('_gen'):
        b['_gen'] = int(p['_gen'])
    return b


def _time(iso):
    try:
        return int(datetime.datetime.fromisoformat(iso.replace('Z', '+00:00')).timestamp()) if iso else 0
    except ValueError:
        return 0


def history(sale, mode, now):
    """An invoice the old service signed, as a record for Beep Tax (signed_elsewhere: nothing is signed again), so that a
    credit note made after the upgrade can credit it. (body, '') or (None, the text key of what prevents it)."""
    r, p = _dict(sale['receipt']), _dict(sale['payload'])
    if ('test' if r.get('test') else 'live') != mode:
        return None, 'err.old_mode'
    e = {new: str(r.get(old) or '') for new, old in (('number', 'invoice_no'), ('receipt_no', 'receipt_no'), ('total_receipt_no', 'total_receipt_no'),
                                                    ('internal_data', 'internal_data'), ('signature', 'signature'), ('signed_at', 'signed_at'))}
    if not p or '' in e.values():
        return None, 'err.old_data'
    b = body('sale', p, now) if old_body(p) else p
    b.pop('_gen', None)
    return dict(b, issued_at=e['signed_at'], signed_elsewhere=e), ''
