# What one call to the Beep eTIMS API means for the queue (API sections 2, 3, 5). Port of core/src/Api/Outcome.php.
#   signed     2xx with status "signed" and a KRA invoice number: the only state shown as final
#   queued     202 (or a replay with status "queued"): stored and numbered in order at Beep
#   rejected   the document exists at Beep and was refused (stage "before_numbering" or "kra")
#   invalid    4xx: nothing stored at Beep; a person corrects the invoice or the settings
#   duplicate  409 duplicate_reference: Beep already has this reference (existing_id): adopt it
#   auth       401/403: the key is wrong, revoked or lacks a scope; nothing is sent until it is fixed
#   retry      no answer, 409 idempotency_in_progress, 408, 429, 5xx: send again later with the same key
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import json

from . import scrub

SIGNED, QUEUED, REJECTED, INVALID, DUPLICATE, AUTH, RETRY = 'signed', 'queued', 'rejected', 'invalid', 'duplicate', 'auth', 'retry'


class Outcome:
    def __init__(self, kind, http, data=None):
        self.kind = kind
        self.http = http
        self.data = data if isinstance(data, dict) else {}
        self.code = ''
        self.message = ''
        self.param = ''
        self.stage = ''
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
        ra = h.get('retry-after', '')
        retry_after = min(3600, int(ra)) if ra.isdigit() else 0
        err = data.get('error') if isinstance(data.get('error'), dict) else {}
        code = err.get('code') if isinstance(err.get('code'), str) else ''
        if status == 0:
            o = cls(RETRY, 0)
            o.code = r.get('error') or 'no_answer'
            o.message = 'No answer from Beep eTIMS'
            return o
        if 200 <= status < 300:
            state = data.get('status') if isinstance(data.get('status'), str) else ''
            if data.get('object') not in ('sale', 'credit_note') or not isinstance(data.get('id'), str) or not data.get('id'):
                o = cls(RETRY, status, data)  # a 2xx that is not a document is not a confirmation
                o.code = 'unexpected_answer'
                o.message = 'Beep eTIMS answered without a document'
                return o
            if state == 'signed' and _has_invoice_no(data):
                o = cls(SIGNED, status, data)
            elif state == 'rejected':
                o = cls(REJECTED, status, data)
                rej = data.get('rejection') if isinstance(data.get('rejection'), dict) else {}
                o.code = str(rej.get('code') or 'rejected')
                o.stage = str(rej.get('stage') or '')
                o.message = scrub.text(('%s %s' % (rej.get('message') or '', rej.get('fix') or '')).strip())
            else:
                o = cls(QUEUED, status, data)
            o.request_id = h.get('request-id', '')
            return o
        if status in (401, 403):
            kind = AUTH
        elif status == 409 and code == 'duplicate_reference':
            kind = DUPLICATE
        elif (status == 409 and code == 'idempotency_in_progress') or status in (408, 429) or status >= 500:
            kind = RETRY
        else:
            kind = INVALID
        o = cls(kind, status, data)
        o.code = code or 'http_%d' % status
        o.message = scrub.text(err['message'] if isinstance(err.get('message'), str) else 'HTTP %d' % status)
        o.param = err['param'] if isinstance(err.get('param'), str) else ''
        o.existing_id = err['existing_id'] if isinstance(err.get('existing_id'), str) else ''
        o.retry_after = retry_after
        o.request_id = h.get('request-id', '') or str(err.get('request_id') or '')
        return o


def _has_invoice_no(d):
    v = d.get('kra_invoice_no')
    return (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, str) and v != '')
