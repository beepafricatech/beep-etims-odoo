# What one call to the Beep Tax API means for the queue (CONTRACT.md, "Outcome of a call"). Port of core/src/Api/Outcome.php.
#   signed     2xx with status "signed" and fiscal.number: the only state shown as final
#   queued     2xx with status "queued": Beep Tax has it and keeps trying KRA; ask for it by id, never send it again
#   rejected   refused: it has no KRA number; corrected, it is sent again with the same reference and a new key
#   invalid    4xx: nothing stored at Beep Tax; a person corrects the invoice or the settings
#   duplicate  409 duplicate_reference: Beep Tax already has this reference (existing_id)
#   auth       401 and most 403, business_required: the key is wrong or revoked; nothing is sent until it is changed
#   hold       402, setup not finished, account suspended: send again hourly with the same key, and tell the shop
#   retry      no answer, 408, 429, 5xx, or a 2xx without a document: send again later with the same key
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import json

from . import scrub

SIGNED, QUEUED, REJECTED, INVALID, DUPLICATE, AUTH, HOLD, RETRY = (
    'signed', 'queued', 'rejected', 'invalid', 'duplicate', 'auth', 'hold', 'retry')
HOLD_CODES = {409: ('branch_not_ready', 'business_not_ready'), 403: ('account_suspended', 'business_suspended', 'country_not_live')}


class Outcome:
    def __init__(self, kind, http, data=None):
        self.kind = kind
        self.http = http
        self.data = data if isinstance(data, dict) else {}
        self.code = ''
        self.message = ''
        self.field = ''
        self.existing_id = ''
        self.retry_after = 0
        self.request_id = ''

    def __repr__(self):
        return '<Outcome %s %s %s>' % (self.kind, self.http, self.code)

    @classmethod
    def from_response(cls, r):
        status = int(r.get('status') or 0)
        h = {str(k).lower(): str(v) for k, v in (r.get('headers') or {}).items()}
        data = {}
        body = r.get('body') or b''
        if body:
            try:
                d = json.loads(body)
                data = d if isinstance(d, dict) else {}
            except (ValueError, TypeError):
                data = {}
        if status == 0:
            o = cls(RETRY, 0)
            o.code = r.get('error') or 'no_answer'
            o.message = 'No answer from Beep Tax'
            return o
        rid = h.get('x-request-id', '') or _s(data, 'request_id')
        if 200 <= status < 300:
            state = _s(data, 'status')
            if not _s(data, 'id') or data.get('type') not in ('invoice', 'credit_note') or state not in ('signed', 'queued', 'rejected'):
                o = cls(RETRY, status, data)  # a 2xx that is not a document is not a confirmation
                o.code = 'unexpected_answer'
                o.message = 'Beep Tax answered without a document'
            elif state == 'signed' and _has_number(data):
                o = cls(SIGNED, status, data)
            elif state == 'rejected':
                o = cls(REJECTED, status, data)
                rej = data.get('rejection') if isinstance(data.get('rejection'), dict) else {}
                o.code = _s(rej, 'code') or 'rejected'
                o.message = scrub.text(_s(rej, 'message'))
            else:
                o = cls(QUEUED, status, data)
            o.request_id = rid
            return o
        code = _s(data, 'error')
        if status == 402 or code in HOLD_CODES.get(status, ()):
            kind = HOLD
        elif status in (401, 403) or code == 'business_required':
            kind = AUTH
        elif status == 409 and code == 'duplicate_reference':
            kind = DUPLICATE
        elif status in (408, 429) or status >= 500 or status < 400:
            kind = RETRY
        else:
            kind = INVALID
        o = cls(kind, status, data)
        o.code = code or 'http_%d' % status
        o.message = scrub.text(_s(data, 'message') or 'HTTP %d' % status)
        o.field = _s(data, 'field')
        o.existing_id = _s(data, 'existing_id')
        ra = h.get('retry-after', '')
        o.retry_after = min(3600, int(ra)) if ra.isdigit() and ra.isascii() else 0
        o.request_id = rid
        return o


def _s(d, k):
    return d[k] if isinstance(d.get(k), str) else ''


def _has_number(d):
    f = d.get('fiscal') if isinstance(d.get('fiscal'), dict) else {}
    v = f.get('number')
    return (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, str) and v != '')
