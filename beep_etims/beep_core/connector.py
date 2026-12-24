# What an ERP adapter calls when an invoice is submitted or credited: build the eTIMS document and queue it under a
# stable key. Port of core/src/Connector.php (+ SMS jobs).
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import json
import time

from . import credit_builder, keys, sale_builder, upgrade
from .client import dumps
from .errors import BuildError
from .store import NEW_KEY


def sale(store, platform, shop, store_key, order, settings, now=None, version=1):
    """'queued' | 'exists' | 'failed'. version > 1: the invoice was reset and posted again after a refusal that left
    nothing at Beep (a new key, the same reference)."""
    now = int(now if now is not None else time.time())
    oid = str(order['order_id'])
    key = keys.sale(platform, store_key, oid if version <= 1 else '%s-v%d' % (oid, version))
    if store.by_key(key) is not None:
        return 'exists'
    try:
        body = sale_builder.build(order, settings, platform, now)
        return 'queued' if store.enqueue(shop, 'sale', oid, oid, order['reference'], key, body, now) else 'exists'
    except BuildError as e:
        store.enqueue(shop, 'sale', oid, oid, order['reference'], key, {'_order': slim(order, settings)}, now, 'failed', 'build', str(e))
        return 'failed'


def credit(store, platform, shop, store_key, order_id, refund_id, refund, now=None, sale_key=''):
    now = int(now if now is not None else time.time())
    key = keys.credit(platform, store_key, refund_id)
    if store.by_key(key) is not None:
        return 'exists'
    # What was sent for this order: money given back without items takes its share of what is left of the sale.
    refund = dict(refund, credits=[])
    for j in store.for_order(shop, order_id):
        try:
            p = json.loads(j['payload'] or '')
        except ValueError:
            continue
        if j['kind'] == 'sale' and isinstance(p, dict) and 'lines' in p:
            refund['sale'] = p
        elif (j['kind'] == 'credit' and (j['status'] != 'failed' or j['error_code'] in ('old_accepted', 'old_uncertain'))  # those may be signed
              and isinstance(p, dict) and 'reference' in p):
            refund['credits'].append(p)
    try:
        body = credit_builder.build(refund, platform, order_id)
        if sale_key:
            body['_sale_key'] = sale_key
        return 'queued' if store.enqueue(shop, 'credit', refund_id, order_id, refund['reference'], key, body, now) else 'exists'
    except BuildError as e:
        store.enqueue(shop, 'credit', refund_id, order_id, refund['reference'], key, {}, now, 'failed', 'build', str(e))
        return 'failed'


def failed(store, platform, shop, store_key, kind, source_id, order_id, reference, key_id, message, now=None):
    """A document the adapter itself could not describe (e.g. a credit note without the invoice it returns)."""
    now = int(now if now is not None else time.time())
    key = keys.credit(platform, store_key, key_id) if kind == 'credit' else keys.sale(platform, store_key, key_id)
    if store.by_key(key) is not None:
        return 'exists'
    store.enqueue(shop, kind, source_id, order_id, reference, key, {}, now, 'failed', 'build', message)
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
