# The Beep eTIMS catalogue takes SKUs of 1-64 characters A-Z a-z 0-9 . _ / - (API section 7). Other codes become a
# stable code, so the same product is always the same eTIMS item. Port of core/src/Sku.php.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import hashlib
import re

_OK = re.compile(r'^[A-Za-z0-9._/\-]{1,64}$')


def of(sku, product_id=''):
    sku = str(sku or '').strip()
    if sku and _OK.match(sku):
        return sku
    if sku == '':
        return 'ID-' + re.sub(r'[^A-Za-z0-9]', '', str(product_id or ''))[:40]
    clean = re.sub(r'[^A-Za-z0-9._/\-]+', '-', sku).strip('-')
    h = hashlib.sha256(sku.encode('utf-8')).hexdigest()[:8]
    return (clean or 'SKU')[:55] + '-' + h
