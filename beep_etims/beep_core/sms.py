# The Beep SMS API (https://sms.beepafrica.com/SMSApi; contract: beepafrica.com API docs "Send SMS Batch" and the
# beep/sms-php SDK in beep-etims-api/sdks/sms-php): POST form fields sendMethod=quick, mobile, msg, senderid, msgType,
# duplicatecheck, output=json, with the key in the apiKey header. Answers {"status": "success", "transactionId", ...}
# or {"status": "error", "statusCode", "reason"}.
#
# The API takes no idempotency key, so a send whose answer was lost (timeout, a dropped connection, a 5xx from a
# proxy) is NOT repeated by itself: it is "uncertain" and a person decides. Only answers that prove nothing was sent
# (connection refused, 429, 503) are retried.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import json
import re
import urllib.parse

from . import client as api, scrub

BASE_URL = 'https://sms.beepafrica.com/SMSApi'
SENDER_RE = re.compile(r'^[A-Za-z0-9 ._-]{2,11}$')
KEY_RE = re.compile(r'^[A-Za-z0-9_\-.]{8,200}$')
_GSM = re.compile('^[\\n\\r @£$¥èéùìòÇØøÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ!"#¤%&\'()*+,\\-./0-9:;<=>?¡A-ZÄÖÑÜ§¿a-zäöñüà^{}\\[\\]~\\\\|€]*$')
_CTRL = re.compile(r'[\x00-\x09\x0b-\x1f\x7f]+')
MAX_PARTS = 3


def normalize(phone, country='254'):
    """Kenyan numbers as 2547XXXXXXXX / 2541XXXXXXXX; others with their country code; None when not a number."""
    d = re.sub(r'[^0-9+]', '', str(phone or ''))
    if d.startswith('+'):
        d = d[1:]
    elif d.startswith('00'):
        d = d[2:]
    elif d.startswith('0'):
        d = country + d[1:]
    elif country == '254' and re.match(r'^[17][0-9]{8}$', d):
        d = '254' + d
    if '+' in d or not re.match(r'^[1-9][0-9]{7,14}$', d):
        return None
    if d.startswith('254') and not re.match(r'^254[17][0-9]{8}$', d):
        return None
    return d


def is_unicode(text):
    return not _GSM.match(text)


def parts(text):
    if is_unicode(text):
        n = len(text)
        return 1 if n <= 70 else -(-n // 67)
    n = len(text) + len(re.findall(r'[\^{}\[\]~\\|€]', text))
    return 1 if n <= 160 else -(-n // 153)


def plain(text):
    """Plain text for an SMS: no markup, no control characters, spaces collapsed, at most 3 parts."""
    t = re.sub(r'<[^>]*(?:>|$)', '', str(text or ''))
    t = _CTRL.sub(' ', t)
    t = re.sub(r'[ \t]{2,}', ' ', t).strip()
    while t and parts(t) > MAX_PARTS:
        t = t[:-1]
    return t


class SmsResult:
    def __init__(self, kind, code='', message='', transaction_id='', retry_after=0, data=None):
        self.kind = kind  # sent | retry | auth | failed | uncertain
        self.code = code
        self.message = message
        self.transaction_id = transaction_id
        self.retry_after = retry_after
        self.data = data or {}

    def __repr__(self):
        return '<SmsResult %s %s>' % (self.kind, self.code)


class SmsClient:
    def __init__(self, key, sender_id, transport=None, base=None, timeout=15, platform='erp'):
        self.key = str(key or '').strip()
        self.sender = str(sender_id or '').strip()
        self.base = (base or BASE_URL).rstrip('/')
        self.transport = transport or api.urllib_transport
        self.timeout = timeout
        self.user_agent = 'BeepConnector/%s (%s)' % (api.VERSION, re.sub(r'[^A-Za-z0-9./ -]', '', platform))
        if not api.base_allowed(self.base):
            raise ValueError('base_url_not_allowed')

    def _post(self, action, fields):
        headers = {'apiKey': self.key, 'Accept': 'application/json', 'User-Agent': self.user_agent,
                   'Content-Type': 'application/x-www-form-urlencoded'}
        return self.transport('POST', self.base + '/' + action, headers, urllib.parse.urlencode(fields), self.timeout)

    def send(self, to, message):
        number = normalize(to)
        if number is None:
            return SmsResult('failed', 'invalid_number', 'invalid number')
        msg = plain(message)
        if not msg:
            return SmsResult('failed', 'empty', 'empty message')
        if not SENDER_RE.match(self.sender):
            return SmsResult('failed', 'sender', 'no sender ID')
        r = self._post('send', {'sendMethod': 'quick', 'mobile': number, 'msg': msg, 'senderid': self.sender,
                                'msgType': 'unicode' if is_unicode(msg) else 'text', 'duplicatecheck': 'true', 'output': 'json'})
        return self._read(r, number)

    def balance(self):
        r = self._post('account/readstatus', {'output': 'json'})
        res = self._read(r, None)
        if res.kind != 'sent':
            return res
        acc = (res.data.get('response') or {}).get('account') or {}
        res.message = str(acc.get('smsBalance', ''))
        return res

    def _read(self, r, number):
        st = int(r.get('status') or 0)
        if st == 0:
            if r.get('error') == 'connection_failed':
                return SmsResult('retry', 'connection_failed', 'No answer from Beep SMS')
            return SmsResult('uncertain', r.get('error') or 'no_answer', 'No answer from Beep SMS')
        hdr = {str(k).lower(): str(v) for k, v in (r.get('headers') or {}).items()}
        if st in (429, 503):
            ra = hdr.get('retry-after', '')
            return SmsResult('retry', 'http_%d' % st, 'Beep SMS is busy', retry_after=min(3600, int(ra)) if ra.isdigit() else 0)
        if st in (401, 403):
            return SmsResult('auth', 'http_%d' % st, 'The Beep SMS API key was refused')
        try:
            j = json.loads(r.get('body') or b'')
        except (ValueError, TypeError):
            j = None
        if st >= 500 or not isinstance(j, dict):
            return SmsResult('uncertain', 'http_%d' % st, 'Beep SMS answered HTTP %d' % st)
        status = str(j.get('status') or (j.get('response') or {}).get('status') or '').lower()
        code = str(j.get('statusCode') or (j.get('response') or {}).get('code') or st)
        reason = scrub.text(str(j.get('reason') or (j.get('response') or {}).get('msg') or ''))
        if st >= 400 or status in ('error', 'failed'):
            if re.search(r'api ?key|auth|credential|login', reason, re.I):
                return SmsResult('auth', code, reason or 'refused')
            return SmsResult('failed', code, (reason or 'refused') + ' (' + code + ')')
        invalid = [x for x in str(j.get('invalidMobile') or '').split(',') if x]
        if number and number in invalid:
            return SmsResult('failed', 'invalid_number', 'invalid number')
        return SmsResult('sent', code, 'sent', str(j.get('transactionId') or ''), data=j)
