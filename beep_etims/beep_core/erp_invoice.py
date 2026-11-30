# An ERP invoice or credit note, described the same way by the ERPNext and the Odoo adapters, becomes SaleBuilder's
# order or CreditBuilder's refund. The adapters only read their own records into this shape:
#
#   inv = {'id': '42', 'number': 'INV/2026/00042', 'currency': 'KES', 'total': '1160.00', 'posted_at': 1795592527,
#          'payment_type': 'credit', 'reason': 'refund',
#          'customer': {'pin': 'P000000000A', 'company': 'Umoja Traders', 'name': '', 'phone': '0700000012'},
#          'lines': [{'sku': 'MUG', 'product_id': '7', 'name': 'Mug', 'quantity': '2', 'gross': '1160.00',
#                     'rate': '16', 'class_key': '3', 'letter': '', 'item_class': '', 'product_type': 'goods',
#                     'unit': 'U'}]}
#
# 'gross' is what the customer pays for the line, VAT included, after its discount, in KES. 'letter' is an explicit
# eTIMS tax type (a mapped tax), else 'rate' and 'class_key' go through TaxMap. Negative lines (discount lines) are a
# document discount; what the lines do not explain (cash rounding, charges outside the lines) is put on the largest
# line when it is a cent per line at most (rounding), else a "Charges" line (positive) or a discount (negative); the
# eTIMS document then equals the ERP's total to the cent. Each product is sent under its eTIMS tax type ("MUG-B"),
# so the same product sold at 0 % for export and at 16 % at home are two eTIMS items.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

from . import keys, money, sale_builder, sku as skus, strings, taxmap
from .errors import BuildError

CHARGES_SKU = 'CHARGES'


def _letter(line, settings):
    if 'vat_registered' in settings and not settings['vat_registered']:
        return 'D'
    if line.get('letter') in taxmap.LETTERS:
        return line['letter']
    return taxmap.letter(line.get('rate', '0') if line.get('rate') not in (None, '') else '0', str(line.get('class_key') or ''), settings)


def _lines(inv, settings):
    out, disc = [], 0
    for x in inv.get('lines') or []:
        g = money.cents(x.get('gross'))
        q = money.milli(str(x.get('quantity')).lstrip('-')) if x.get('quantity') is not None else None
        if g is None or q is None:
            raise BuildError('err.invalid', ('amount or quantity of line %s' % (x.get('name') or x.get('sku') or ''),))
        neg = str(x.get('quantity')).startswith('-')
        if q == 0 or g == 0:
            continue
        if g < 0 or neg:
            disc += abs(g)
            continue
        letter = _letter(x, settings)
        code = sale_builder.suffixed(skus.of(str(x.get('sku') or ''), str(x.get('product_id') or '')), letter)
        line = {'sku': code, 'product_id': str(x.get('product_id') or ''), 'name': str(x.get('name') or code),
                'quantity': money.quantity(q), 'total_cents': g, 'tax_type': letter}
        if x.get('item_class'):
            line['item_class'] = str(x['item_class'])
        if x.get('product_type') in sale_builder.PRODUCT_TYPES:
            line['product_type'] = x['product_type']
        if x.get('unit'):
            line['quantity_unit'] = str(x['unit'])
        out.append(line)
    return out, disc


def _balance(inv, lines, disc, settings):
    total = money.cents(inv.get('total'))
    if total is None:
        raise BuildError('err.invalid', ('total',))
    total = abs(total)
    diff = total - (sum(x['total_cents'] for x in lines) - disc)
    if diff != 0:
        if lines and abs(diff) <= len(lines):
            big = max(range(len(lines)), key=lambda i: lines[i]['total_cents'])
            lines[big]['total_cents'] += diff
        elif diff > 0:
            letter = 'D' if ('vat_registered' in settings and not settings['vat_registered']) else (
                settings.get('charges') if settings.get('charges') in taxmap.LETTERS else 'B')
            lines.append({'sku': sale_builder.suffixed(CHARGES_SKU, letter), 'name': 'Charges', 'quantity': '1',
                          'total_cents': diff, 'tax_type': letter, 'product_type': 'service'})
        else:
            disc += -diff
    if disc > sum(x['total_cents'] for x in lines):
        raise BuildError('erp.totals', (money.decimal(sum(x['total_cents'] for x in lines) - disc), money.decimal(total)))
    return disc


def sale_order(inv, settings, prefix=''):
    """SaleBuilder's order for an invoice."""
    cur = str(inv.get('currency') or 'KES').upper()
    if cur != 'KES':
        raise BuildError('err.currency', (cur,))
    lines, disc = _lines(inv, settings)
    disc = _balance(inv, lines, disc, settings)
    c = inv.get('customer') or {}
    return {'reference': keys.reference(prefix, inv['number']), 'order_id': str(inv['id']), 'currency': 'KES',
            'paid_at': int(inv.get('posted_at') or 0), 'payment_type': inv.get('payment_type') or 'credit',
            'customer_pin': c.get('pin') or '', 'customer_company': c.get('company') or '', 'customer_name': c.get('name') or '',
            'customer_phone': c.get('phone') or '', 'lines': lines, 'discount_cents': disc}


def credit_refund(inv, settings, prefix=''):
    """CreditBuilder's refund for a credit note (return): the lines it gives back, at what they are given back for."""
    cur = str(inv.get('currency') or 'KES').upper()
    if cur != 'KES':
        raise BuildError('err.currency', (cur,))
    lines, disc = _lines(inv, settings)
    disc = _balance(inv, lines, disc, settings)
    return {'reference': keys.reference(prefix, inv['number']), 'full': False,
            'lines': [{'sku': x['sku'], 'quantity': x['quantity'], 'total_cents': x['total_cents']} for x in lines],
            'adjustment_cents': -disc, 'reason': inv.get('reason') or 'refund'}


def error_text(e):
    return str(e) if isinstance(e, BuildError) else strings.t('err.invalid', 'en', (str(e),))
