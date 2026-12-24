# Log hygiene: phone numbers keep their last 3 digits, e-mail addresses keep their domain, keys and tokens are removed.
# Every message the connectors keep or log goes through here. Port of core/src/Scrub.php.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import re

from . import phone

SECRET_KEYS = re.compile(r'(pass(word|key)?|secret|token|credential|authorization|api[_-]?key|cookie|signature|hmac)', re.I)
PHONE_KEYS = re.compile(r'(phone|msisdn|mobile|telephone)', re.I)
NAME_KEYS = re.compile(r'^(first_?name|last_?name|middle_?name|name|buyer_name|customer_name|full_?name|firstname|lastname)$', re.I)
MAIL_KEYS = re.compile(r'(e-?mail)', re.I)

_PHONE = re.compile(r'(?<![\d])(?:\+?254|0)[17]\d{8}(?![\d])')
_BEARER = re.compile(r'\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{8,}', re.I)
_KEY = re.compile(r'\b(bt_(test|live)_|b?et[kp]_(test|live)_|whsec_|shpat_|shpss_|shpca_|bec1:)[A-Za-z0-9_\-+/=]{4,}')
_MAIL = re.compile(r'[A-Za-z0-9._%+\-]+@([A-Za-z0-9.\-]+\.[A-Za-z]{2,})')
# Beep SMS keys have no prefix: a long run of letters and digits after "apiKey" is hidden too.
_APIKEY = re.compile(r'(api[_-]?key["\'=:\s]+)[A-Za-z0-9_\-]{8,}', re.I)


def text(s):
    s = _PHONE.sub(lambda m: phone.mask(m.group(0)), str(s))
    s = _BEARER.sub(lambda m: m.group(1) + ' [hidden]', s)
    s = _KEY.sub('[hidden]', s)
    s = _APIKEY.sub(lambda m: m.group(1) + '[hidden]', s)
    s = _MAIL.sub(lambda m: '***@' + m.group(1), s)
    return s[:2000] + '…' if len(s) > 2000 else s


def data(v, depth=0):
    if depth > 8:
        return '[…]'
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            name = k if isinstance(k, str) else ''
            if name and SECRET_KEYS.search(name) and not isinstance(x, (dict, list)):
                out[k] = '[hidden]'
            elif name and PHONE_KEYS.search(name) and isinstance(x, (str, int, float)):
                out[k] = phone.mask(str(x))
            elif name and NAME_KEYS.search(name) and isinstance(x, str):
                out[k] = '' if x == '' else x[:1] + '.'
            elif name and MAIL_KEYS.search(name) and isinstance(x, str):
                at = x.rfind('@')
                out[k] = '***' if at < 0 else '***' + x[at:]
            else:
                out[k] = data(x, depth + 1)
        return out
    if isinstance(v, list):
        return [data(x, depth + 1) for x in v]
    return text(v) if isinstance(v, str) else v
