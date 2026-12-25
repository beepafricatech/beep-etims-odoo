# What an ERP adapter calls when an invoice is submitted or credited: build the eTIMS document and queue it under a
# stable key. Port of core/src/Connector.php (+ SMS jobs).
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import datetime
import json
import time

from . import credit_builder, keys, sale_builder, strings, upgrade
from .client import dumps
from .errors import BuildError
from .store import NEW_KEY


def find(store, make, platform, shop, store_key, doc_id):
    """The queued document of an invoice or credit note. Its key names the company and the installation (store_key);
    documents queued before that name the company (shop) only."""
    return store.by_key(make(platform, store_key, doc_id)) or (store.by_key(make(platform, shop, doc_id)) if store_key != shop else None)


def sale(store, platform, shop, store_key, order, settings, now=None, version=1):
    """'queued' | 'exists' | 'failed'. version > 1: the invoice was reset and posted again after a refusal that left
    nothing at Beep (a new key, the same reference)."""
    now = int(now if now is not None else time.time())
    oid = str(order['order_id'])
    try:
        body, code, text = sale_builder.build(order, settings, platform, now), *old(order, now)
    except BuildError as e:
        body, code, text = {'_order': slim(order, settings)}, 'build', str(e)
    return _queue(store, platform, shop, store_key, 'sale', oid, oid, order['reference'], oid if version <= 1 else '%s-v%d' % (oid, version), body, now, code, text)


def credit(store, platform, shop, store_key, order_id, refund_id, refund, now=None, sale_key=''):
    now = int(now if now is not None else time.time())
    had = find(store, keys.credit, platform, shop, store_key, refund_id)
    try:
        body, code, text = credit_body(store, platform, shop, order_id, refund, sale_key, had), *old(refund, now)
    except BuildError as e:
        body, code, text = {}, 'build', str(e)
    return _queue(store, platform, shop, store_key, 'credit', refund_id, order_id, refund['reference'], refund_id, body, now, code, text)


def credit_body(store, platform, shop, order_id, refund, sale_key='', had=None):
    """The credit note against what was sent for its invoice: what is left of it, less the other credit notes (had is
    this one's own earlier row)."""
    refund = dict(refund, credits=[])
    for j in store.for_order(shop, order_id):
        try:
            p = json.loads(j['payload'] or '')
        except ValueError:
            continue
        if j['kind'] == 'sale' and isinstance(p, dict) and 'lines' in p:
            refund['sale'] = p
        elif (j['kind'] == 'credit' and not (had and had['id'] == j['id'])
              and (j['status'] != 'failed' or j['error_code'] in ('old_accepted', 'old_uncertain'))  # those may be signed
              and isinstance(p, dict) and 'reference' in p):
            refund['credits'].append(p)
    if 'sale' in refund:
        cur = str(refund['sale'].get('currency') or 'KES')
        if refund.get('currency', cur) != cur:
            raise BuildError('erp.credit_currency', (refund['currency'], cur))
    body = credit_builder.build(refund, platform, order_id)
    if sale_key:
        body['_sale_key'] = sale_key
    return body


def failed(store, platform, shop, store_key, kind, source_id, order_id, reference, key_id, message, now=None):
    """A document the adapter itself could not describe (e.g. a credit note without the invoice it returns)."""
    now = int(now if now is not None else time.time())
    return _queue(store, platform, shop, store_key, kind, source_id, order_id, reference, key_id, {}, now, 'build', message)


def old(doc, now):
    """KRA takes no date more than 7 days back, so such a document would be signed as a sale of today: a person says so."""
    try:
        day = datetime.date.fromisoformat(str(doc.get('date') or '')[:10])
    except ValueError:
        return '', ''
    late = (datetime.datetime.fromtimestamp(now, sale_builder.NAIROBI).date() - day).days > 7
    return ('old', strings.t('erp.old', 'en', (day.isoformat(),))) if late else ('', '')


def _queue(store, platform, shop, store_key, kind, source_id, order_id, reference, key_id, body, now, code, text):
    make = keys.credit if kind == 'credit' else keys.sale
    had = find(store, make, platform, shop, store_key, key_id)
    if had is None:
        new = store.enqueue(shop, kind, source_id, order_id, reference, make(platform, store_key, key_id), body, now, 'failed' if code else 'pending', code, text)
        return ('failed' if code else 'queued') if new else 'exists'
    if had['status'] != 'failed' or had['error_code'] not in ('build',) + NEW_KEY:
        return 'exists'
    # Posted again (or its number was used again) after its last document left nothing at Beep Tax: what it says now counts.
    if not code:
        return 'queued' if store.retry(shop, had['id'], now, body) else 'exists'
    try:
        gen = int(json.loads(had['payload'] or '{}').get('_gen', 1) or 1)  # its next key must be a new one too
    except (ValueError, AttributeError):
        gen = 1
    store.update(int(had['id']), {'reference': str(reference)[:64], 'payload': dumps(dict(body, _gen=gen)), 'error_code': code, 'error': text}, now)
    return 'failed'


def sms(store, platform, shop, store_key, invoice_id, event, to, message, now=None):
    """Queue one SMS (kind "sms") under a stable key: the same invoice and event never send twice."""
    now = int(now if now is not None else time.time())
    key = keys.sms(platform, store_key, invoice_id, event)
    if store.by_key(key) is not None:
        return 'exists'
    return 'queued' if store.enqueue(shop, 'sms', str(invoice_id), str(invoice_id), event, key, {'to': to, 'message': message}, now) else 'exists'


def slim(order, settings=None):
    """What is kept of an invoice that failed to build: amounts and codes, and of the buyer only what the "Buyer
    details on KRA receipts" setting would send."""
    o = dict(order)
    mode = sale_builder.buyer_mode(str((settings or {}).get('buyer_details', '') or ''))
    if mode == sale_builder.BUYER_PIN:
        o.pop('customer_name', None)
        o.pop('customer_company', None)
    if mode != sale_builder.BUYER_PIN_NAME_PHONE:
        o.pop('customer_phone', None)
    return o


def retry(store, shop, jid, settings, platform, now=None, make=None):
    """A person asks to send a document again. make(job) -> the document built again from the invoice as it is now, or
    None when it may not be sent (the invoice is a draft again or gone); used only when the last one left nothing at Beep Tax (a refusal corrected in the ERP, a tax now mapped)."""
    now = int(now if now is not None else time.time())
    upgrade.run(store, shop, now)
    job = store.get(shop, jid)
    if not job or job['status'] not in ('failed', 'pending'):
        return False
    if make and job['kind'] in ('sale', 'credit') and job['error_code'] in ('build',) + NEW_KEY:
        try:
            body = make(job)
        except BuildError as e:
            store.update(int(job['id']), {'status': 'failed', 'error_code': 'build', 'error': str(e)}, now)
            return False
        return bool(body) and store.retry(shop, jid, now, body)
    if job['error_code'] == 'build':
        return rebuild(store, job, settings, platform, now)
    return store.retry(shop, jid, now)


def rebuild(store, job, settings, platform, now=None):
    now = int(now if now is not None else time.time())
    try:
        p = json.loads(job['payload'] or '{}')
    except ValueError:
        p = None
    if job['error_code'] != 'build' or not isinstance(p, dict) or '_order' not in p:
        return False
    try:
        body = sale_builder.build(p['_order'], settings, platform, now)
    except BuildError as e:
        store.update(int(job['id']), {'error': str(e)}, now)
        return False
    store.update(int(job['id']), {'payload': dumps(body), 'status': 'pending', 'next_at': now, 'error_code': '', 'error': ''}, now)
    return True
