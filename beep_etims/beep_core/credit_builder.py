# A credit note (return) becomes the body of POST /v1/credit-notes (API section 6). "sale" is filled in when the job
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
    body = {'sale': '', 'reference': str(refund['reference']), 'reason': reason}
    if not refund.get('full'):
        lines_in = []
        for x in refund.get('lines') or []:
            m = money.milli(x['quantity'])
            if m is None or m <= 0:
                continue
            lines_in.append({'sku': skus.of(str(x.get('sku', '') or ''), str(x.get('product_id', '') or '')),
                             'quantity': x['quantity'], 'total_cents': max(0, int(x['total_cents']))})
        adj = int(refund.get('adjustment_cents', 0) or 0)
        if adj != 0 and not lines_in and adj > 0:
            for x in refund.get('sale_lines') or []:
                m = money.milli(x['quantity'])
                if m is None or m <= 0:
                    continue
                lines_in.append({'sku': skus.of(str(x.get('sku', '') or ''), str(x.get('product_id', '') or '')),
                                 'quantity': '1' if m >= 1000 else money.quantity(m),
                                 'weight': max(0, int(x['total_cents'])), 'total_cents': 0})
        if adj != 0 and lines_in:
            weights = [x.get('weight', x['total_cents']) for x in lines_in]
            s = sum(weights)
            if adj < 0:
                adj = -min(-adj, s)
            elif 'weight' in lines_in[0]:
                adj = min(adj, s)
            parts = money.allocate(abs(adj), weights)
            for i, x in enumerate(lines_in):
                x['total_cents'] = max(0, x['total_cents'] + (-parts[i] if adj < 0 else parts[i]))
        out = []
        for x in lines_in:
            if x['total_cents'] <= 0:
                continue
            out.extend(sale_builder.priced(x['sku'], x['quantity'], x['total_cents']))
        ship = int(refund.get('shipping_cents', 0) or 0)
        if ship > 0:
            out.append({'sku': sale_builder.SHIPPING_SKU, 'quantity': '1', 'unit_price': money.decimal(ship)})
        if not out:
            raise BuildError('err.no_lines')
        body['lines'] = out
    body['metadata'] = {'source': platform[:40], 'order_id': str(order_id)[:64]}
    return body
