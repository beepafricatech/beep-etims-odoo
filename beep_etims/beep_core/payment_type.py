# ERP payment methods -> the API's payment_method. A bank transfer is "bank_transfer", never "cheque". Port of core/src/PaymentType.php.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import re

TYPES = ('cash', 'credit', 'mobile_money', 'card', 'cheque', 'bank_transfer', 'other')
# Upgrade: names older versions of the settings saved.
OLD = {'cash_credit': 'credit', 'bank_check': 'cheque'}

_RULES = (
    ('mobile_money', re.compile(r'(m-?pesa|mpesa|airtel|mobile|daraja|lipa|t-?kash|equitel|mobile_money)')),
    ('card', re.compile(r'(card|stripe|braintree|paypal|adyen|visa|mastercard|cybersource|dpo|pesapal|flutterwave|paystack|shopify_payments|authorize|checkmo_card)')),
    ('cash', re.compile(r'(cash|cod|cashondelivery|pay_on_delivery)')),
    ('cheque', re.compile(r'(cheque|check(?!out)|checkmo|ps_checkpayment)')),
    ('bank_transfer', re.compile(r'(bank|transfer|bacs|wire|banktransfer|ps_wirepayment|pesalink|rtgs)')),
    ('credit', re.compile(r'(credit|invoice|purchaseorder|net30|on_account)')),
)


def of(method, mapping=None):
    m = str(method or '').strip().lower()
    mapping = mapping or {}
    if m in mapping and OLD.get(mapping[m], mapping[m]) in TYPES:
        return OLD.get(mapping[m], mapping[m])
    if m == '':
        return 'other'
    for t, rx in _RULES:
        if rx.search(m):
            return t
    return 'other'


def valid(t):
    t = OLD.get(t, t)
    return t if t in TYPES else 'other'
