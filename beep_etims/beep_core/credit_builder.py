# A credit note (return) becomes the body of POST /documents (type "credit_note"). "original" is filled in when the job
# is sent, from the sale job of the same invoice (credit notes always wait for their sale). Port of
# core/src/CreditBuilder.php.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

from . import money, sale_builder, sku as skus
from .errors import BuildError

REASONS = ('missing_quantity', 'missing_data', 'damaged', 'wasted', 'raw_material_shortage', 'refund',
           'wrong_customer_pin', 'wrong_customer_name', 'wrong_amount', 'wrong_quantity', 'wrong_items',
           'wrong_tax_type', 'other')


def build(refund, platform, order_id):
    reason = refund.get('reason') if refund.get('reason') in REASONS else 'refund'
    body = {'type': 'credit_note', 'original': '', 'reference': str(refund['reference']), 'reason': reason}
    if not refund.get('full'):
        lines_in = []
        for x in refund.get('lines') or []:
            m = money.milli(x['quantity'])
            if m is None or m <= 0:
                continue
            lines_in.append({'sku': skus.of(str(x.get('sku', '') or ''), str(x.get('product_id', '') or '')),
                             'quantity': x['quantity'], 'total_cents': max(0, int(x['total_cents']))})
        adj = int(refund.get('adjustment_cents', 0) or 0)
        if adj < 0 and lines_in:
            # Kept back: the items returned are credited for that much less.
            weights = [x['total_cents'] for x in lines_in]
            parts = money.allocate(min(-adj, sum(weights)), weights)
            for i, x in enumerate(lines_in):
                x['total_cents'] = max(0, x['total_cents'] - parts[i])
        # What is left of the sale. Items take no more than is left of them: what was credited as money before is not
        # credited again, and money for an item of which nothing is left goes on the rest of the sale.
        sale = refund.get('sale') if isinstance(refund.get('sale'), dict) else {}
        rest = left(sale, refund.get('credits') if isinstance(refund.get('credits'), list) else [])
        adj = max(0, adj)
        if sale:
            kept = []
            for x in lines_in:
                has = rest.get(x['sku'], (0, 0))
                q = min((money.milli(x['quantity']) or 0) // 10, has[0])
                c = min(x['total_cents'], has[1]) if q > 0 else 0
                adj += x['total_cents'] - c
                if c <= 0:
                    continue
                kept.append({'sku': x['sku'], 'quantity': money.quantity(q * 10), 'total_cents': c})
                rest[x['sku']] = (has[0] - q, has[1] - c)
            lines_in = kept
        ship = int(refund.get('shipping_cents', 0) or 0)
        if ship > 0 and sale_builder.SHIPPING_SKU in rest:
            one = {sale_builder.SHIPPING_SKU: rest[sale_builder.SHIPPING_SKU]}
            lines_in += share(one, ship)
            rest.update(one)
            ship = 0
        if adj > 0:
            # On the goods; delivery and other charges take only what the goods cannot.
            goods = {k: v for k, v in rest.items() if k not in (sale_builder.SHIPPING_SKU, 'CHARGES')}
            other = {k: v for k, v in rest.items() if k not in goods}
            on = min(adj, sum(v[1] for v in goods.values()))
            lines_in += share(goods, on) + share(other, adj - on)
        out = []
        for x in lines_in:
            if x['total_cents'] <= 0:
                continue
            out.extend(sale_builder.priced(x['sku'], x['quantity'], x['total_cents']))
        if ship > 0:
            out.append({'sku': sale_builder.SHIPPING_SKU, 'quantity': '1', 'unit_price': money.decimal(ship)})
        if not out:
            raise BuildError('err.no_lines')
        body['lines'] = out
    body['metadata'] = {'source': platform[:40], 'order_id': str(order_id)[:64]}
    return body


def left(sale, credits):
    """What is left to credit per SKU: {sku: (quantity in hundredths, cents)}."""
    rest = {}
    for x in (sale or {}).get('lines') or []:
        m = money.milli(str(x['quantity'])) or 0
        q, c = rest.get(str(x['sku']), (0, 0))
        rest[str(x['sku'])] = (q + m // 10, c + (m * (money.cents(str(x['unit_price'])) or 0) + 500) // 1000)
    for cr in credits or []:
        if 'lines' not in cr:
            return {}  # a full credit note: nothing left
        for x in cr['lines'] or []:
            if str(x['sku']) in rest:
                m = money.milli(str(x['quantity'])) or 0
                q, c = rest[str(x['sku'])]
                # no price on the line: the items went back at the price of what was left
                took = (m * (money.cents(str(x['unit_price'])) or 0) + 500) // 1000 if 'unit_price' in x else (min(m // 10, q) * c // q if q > 0 else 0)
                rest[str(x['sku'])] = (max(0, q - m // 10), max(0, c - took))
    return {k: v for k, v in rest.items() if v[0] > 0 and v[1] > 0}


def share(rest, cents):
    """cents shared over rest, which is reduced by it: per SKU in proportion to its money, with a quantity in proportion
    (to KRA's hundredths), at least 0.01 and never all of it while money is left. No more than is left is shared."""
    w = {k: v[1] for k, v in rest.items() if v[0] > 0 and v[1] > 0}
    out = []
    for k, part in money.allocate(min(cents, sum(w.values())), w).items():
        if part <= 0:
            continue
        q, c = rest[k]
        qty = q
        if part < c:
            if q < 2:
                raise BuildError('err.credit_split')  # 0.01 is left with more money than this: it cannot be split again
            qty = max(1, min(q - 1, (2 * q * part + c) // (2 * c)))
        rest[k] = (q - qty, c - part)
        out.append({'sku': k, 'quantity': money.quantity(qty * 10), 'total_cents': part})
    return out

