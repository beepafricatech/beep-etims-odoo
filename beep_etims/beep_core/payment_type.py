# ERP payment methods -> the API's payment_type (KRA code list 07). A bank transfer is 07 "other", never 04 (04 is a
# cheque; owner, 26 Nov 2026). Port of core/src/PaymentType.php.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import re

TYPES = ('cash', 'credit', 'cash_credit', 'bank_check', 'card', 'mobile_money', 'other')

_RULES = (
    ('mobile_money', re.compile(r'(m-?pesa|mpesa|airtel|mobile|daraja|lipa|t-?kash|equitel|mobile_money)')),
    ('card', re.compile(r'(card|stripe|braintree|paypal|adyen|visa|mastercard|cybersource|dpo|pesapal|flutterwave|paystack|shopify_payments|authorize|checkmo_card)')),
    ('cash', re.compile(r'(cash|cod|cashondelivery|pay_on_delivery)')),
    ('bank_check', re.compile(r'(cheque|check(?!out)|checkmo|ps_checkpayment)')),
    ('other', re.compile(r'(bank|transfer|bacs|wire|banktransfer|ps_wirepayment|pesalink|rtgs)')),
    ('credit', re.compile(r'(credit|invoice|purchaseorder|net30|on_account)')),
)


def of(method, mapping=None):
    m = str(method or '').strip().lower()
    mapping = mapping or {}
    if m in mapping and mapping[m] in TYPES:
        return mapping[m]
    if m == '':
        return 'other'
    for t, rx in _RULES:
        if rx.search(m):
            return t
    return 'other'


def valid(t):
    return t if t in TYPES else 'other'
