# An ERP invoice, as each adapter describes it, becomes the body of POST /documents (type "invoice"). Port of
# core/src/SaleBuilder.php (same input shape, same output, byte for byte: tests/erp/test_parity.py).
#
# The adapter gives VAT-inclusive line totals after the line's own discounts, plus any document-level discount and
# charges. Totals are kept exact to the cent: a document discount is shared over the lines by the largest remainder,
# and a line whose total does not divide by its quantity is sent as two lines of the same SKU (3 x 333.33 = 999.99
# becomes 2 x 333.33 + 1 x 333.34 for 1000.00), so the KRA invoice always equals the ERP invoice.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import datetime
import re
import time

from . import money, payment_type, sku as skus, taxmap
from .errors import BuildError

SHIPPING_SKU = 'DELIVERY'
PIN_RE = re.compile(r'^[A-Z]\d{9}[A-Z]$')
PRODUCT_TYPES = ('goods', 'service')
NAME_MAX = 120
BUYER_PIN = 'pin'
BUYER_PIN_NAME = 'pin_name'
BUYER_PIN_NAME_PHONE = 'pin_name_phone'
BUYER_MODES = (BUYER_PIN, BUYER_PIN_NAME, BUYER_PIN_NAME_PHONE)
_UNIT_RE = re.compile(r'^[A-Z0-9]{1,5}$')
_TAGS = re.compile(r'<[^>]*(?:>|$)')
_CTRL = re.compile(r'[\x00-\x1f\x7f]+')
_WS_CTRL = re.compile(r'[ \t\n\r\x0b\x0c\x00-\x1f\x7f]+')
NAIROBI = datetime.timezone(datetime.timedelta(hours=3))


def build(order, settings, platform, now=None):
    now = int(now if now is not None else time.time())
    currency = str(order.get('currency', 'KES')).upper()
    if currency != 'KES' and not order.get('exchange_rate'):
        raise BuildError('err.currency', (currency,))
    lines_in = [dict(x) for x in (order.get('lines') or [])]
    disc = max(0, int(order.get('discount_cents', 0) or 0))
    if disc > 0 and lines_in:
        weights = [max(0, int(x['total_cents'])) for x in lines_in]
        goods = min(disc, sum(weights))
        parts = money.allocate(goods, weights)
        ship = order.get('shipping')
        if disc > goods and isinstance(ship, dict) and int(ship.get('total_cents', 0) or 0) > 0:
            order = {**order, 'shipping': {**ship, 'total_cents': max(0, int(ship['total_cents']) - (disc - goods))}}  # more than the goods: the delivery was free too
        for i, x in enumerate(lines_in):
            x['total_cents'] = max(0, int(x['total_cents']) - parts[i])
    vat_off = 'vat_registered' in settings and not settings['vat_registered']
    default_class = item_class(str(settings.get('item_class', '') or ''))
    out = []
    items = {}  # sku -> its details: one SKU is one item, with one name, class and tax
    for x in lines_in:
        code = skus.of(str(x.get('sku', '') or ''), str(x.get('product_id', '') or ''))
        if x.get('tax_type') in taxmap.LETTERS:
            ttype = x['tax_type']
        else:
            ttype = taxmap.letter(x.get('tax_rate', '0'), str(x.get('tax_class', '') or ''), settings)
        if vat_off:
            ttype = 'D'
        extra = {'name': name(str(x.get('name', code) if x.get('name') is not None else code)), 'tax': taxmap.WORDS[ttype]}
        cls = item_class(str(x.get('item_class', '') or '')) or default_class
        if cls:
            extra['class_code'] = cls
        if x.get('product_type') in PRODUCT_TYPES:
            extra['type'] = x['product_type']
        for u, field in (('quantity_unit', 'unit'), ('packaging_unit', 'package')):
            if isinstance(x.get(u), str) and _UNIT_RE.match(x[u]):
                extra[field] = x[u]
        if code in items and items[code]['tax'] != extra['tax']:
            code = code[:62] + '-' + ttype
        # The same SKU twice on an invoice with another name: the first line's details, or it is refused.
        extra = items.setdefault(code, extra)
        for p in priced(code, x['quantity'], int(x['total_cents'])):
            row = dict(p)
            for k, v in extra.items():
                row.setdefault(k, v)
            out.append(row)
    s = order.get('shipping')
    if isinstance(s, dict) and int(s.get('total_cents', 0) or 0) > 0:
        fix = settings.get('shipping') if settings.get('shipping') in taxmap.LETTERS else ''
        if fix:
            ttype = fix
        elif s.get('tax_type') in taxmap.LETTERS:
            ttype = s['tax_type']
        else:
            ttype = taxmap.letter(s.get('tax_rate', '0'), str(s.get('tax_class', '') or ''), settings)
        if vat_off:
            ttype = 'D'
        line = {'sku': SHIPPING_SKU, 'quantity': '1', 'unit_price': money.decimal(int(s['total_cents'])),
                'name': name(str(s.get('name') or 'Delivery')), 'tax': taxmap.WORDS[ttype], 'type': 'service'}
        if default_class:
            line['class_code'] = default_class
        out.append(line)
    if not out:
        raise BuildError('err.no_lines')
    if not sum((money.milli(x['quantity']) // 10 * money.cents(x['unit_price']) + 50) // 100 for x in out):
        raise BuildError('err.free')
    if len(out) > 999:
        raise BuildError('err.invalid', ('more than 999 lines',))
    body = {'type': 'invoice', 'reference': str(order['reference']), 'payment_method': payment_type.valid(str(order.get('payment_type', '') or '')), 'lines': out}
    if currency != 'KES':
        body.update({'currency': currency, 'exchange_rate': str(order['exchange_rate'])})
    br = str(settings.get('branch', '') or '')
    if re.match(r'^\d{2}$', br):
        body['branch'] = br
    c = customer(order, str(settings.get('buyer_details', BUYER_PIN) or BUYER_PIN))
    if c is not None:
        body['customer'] = c
    paid = int(order.get('paid_at', 0) or 0)
    if 0 < paid <= now and now - paid < 6 * 86400:
        body['issued_at'] = nairobi(paid)
    body['metadata'] = {'source': platform[:40], 'order_id': str(order.get('order_id', '') or '')[:64]}
    return body


def priced(code, qty, total_cents):
    """One or two lines for a total over a quantity, exact to the cent."""
    ml = money.milli(qty)
    if ml is None or ml <= 0:
        raise BuildError('err.invalid', ('quantity of ' + code,))
    total_cents = max(0, int(total_cents))
    if ml % 1000 == 0:
        q = ml // 1000
        unit = total_cents // q
        rest = total_cents - unit * q
        if rest == 0:
            return [{'sku': code, 'quantity': str(q), 'unit_price': money.decimal(unit)}]
        res = []
        if q - rest > 0:
            res.append({'sku': code, 'quantity': str(q - rest), 'unit_price': money.decimal(unit)})
        res.append({'sku': code, 'quantity': str(rest), 'unit_price': money.decimal(unit + 1)})
        return res
    # KRA takes 2 decimals: the quantity is rounded to the hundredth (see the PHP core for the reasoning).
    h = max(1, (ml + 5) // 10)
    if h % 100 == 0:
        return priced(code, str(h // 100), total_cents)
    unit = unit_for(h, total_cents)
    if unit is not None:
        return [{'sku': code, 'quantity': money.quantity(h * 10), 'unit_price': money.decimal(unit)}]
    n = h // 100
    u1 = money.round_half_up(total_cents * 100, h)
    while u1 > 0 and n * u1 > total_cents:
        u1 -= 1
    u2 = unit_for(h % 100, total_cents - n * u1)
    return [
        {'sku': code, 'quantity': str(n), 'unit_price': money.decimal(u1)},
        {'sku': code, 'quantity': money.quantity((h % 100) * 10), 'unit_price': money.decimal(int(u2 or 0))},
    ]


def suffixed(code, letter):
    """The SKU of a product under one eTIMS tax type ("MUG-B", "MUG-C"): an ERP sells the same product at 16 % at
    home and 0 % for export (fiscal positions), and a KRA item has one tax type, so each tax type is its own item (erp_invoice.py; the WHMCS connector does the same)."""
    return code[:62] + '-' + letter


def unit_for(hundredths, c):
    guess = money.round_half_up(c * 100, hundredths)
    for d in range(4):
        for u in (guess - d, guess + d):
            if u >= 0 and (hundredths * u + 50) // 100 == c:
                return u
    return None


def item_class(c):
    c = re.sub(r'\s+', '', str(c or ''))
    return c if re.match(r'^\d{8}(\d{2})?$', c) else ''


def buyer_mode(mode):
    return mode if mode in BUYER_MODES else BUYER_PIN


def customer(order, mode):
    pin = str(order.get('customer_pin', '') or '').strip().upper()
    if not PIN_RE.match(pin):
        return None
    mode = buyer_mode(mode)
    c = {'tax_id': pin}
    if mode == BUYER_PIN:
        return c
    nm = buyer_name(str(order.get('customer_company', '') or '')) or buyer_name(str(order.get('customer_name', '') or ''))
    if nm:
        c['name'] = nm
    if mode == BUYER_PIN_NAME_PHONE:
        ph = buyer_phone(str(order.get('customer_phone', '') or ''))
        if ph:
            c['phone'] = ph
    return c


def _strip_tags(s):
    return _TAGS.sub('', s)


def buyer_name(n):
    n = _WS_CTRL.sub(' ', _strip_tags(n)).strip()
    return n[:60].strip()


def buyer_phone(p):
    p = p.strip()
    plus = p.startswith('+')
    d = re.sub(r'\D', '', p)
    if len(d) < 7:
        return ''
    m = re.match(r'^254([17]\d{8})$', d)
    if m:
        return '0' + m.group(1)
    return (('+' if plus else '') + d)[:20]


def name(n):
    n = _CTRL.sub(' ', _strip_tags(n)).strip()
    return 'Item' if n == '' else n[:NAME_MAX].strip()


def nairobi(ts):
    return datetime.datetime.fromtimestamp(int(ts), NAIROBI).strftime('%Y-%m-%dT%H:%M:%S+03:00')
