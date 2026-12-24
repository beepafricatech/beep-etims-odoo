# Checks a delivery from Beep Tax (CONTRACT.md): X-Signature "t=<unix>,v1=<hex>[,v1=<hex>]",
# v1 = hex HMAC-SHA256(secret, "<t>.<raw body>"), constant-time compare, +-300 s; the caller then claims the event id
# once (JobStore.claim_event). Port of core/src/Webhook.php.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import hashlib
import hmac
import json
import re

HEADER = 'X-Signature'
EVENTS = ('document.signed', 'document.rejected')
WINDOW = 300
_HEX = re.compile(r'^[0-9a-fA-F]{64}$')
_ID = re.compile(r'^[A-Za-z0-9_\-]{4,100}$')


def verify(secrets, header, body, now):
    """'' when good, else no_secret | bad_header | bad_timestamp | bad_signature. body: the raw bytes."""
    secrets = [s for s in secrets if isinstance(s, str) and len(s) >= 16]
    if not secrets:
        return 'no_secret'
    if isinstance(body, str):
        body = body.encode('utf-8')
    t = ''
    sigs = []
    for part in str(header or '').split(','):
        kv = part.strip().split('=', 1)
        if len(kv) != 2:
            continue
        if kv[0] == 't':
            t = kv[1]
        elif kv[0] == 'v1' and _HEX.match(kv[1]):
            sigs.append(kv[1].lower())
    if t == '' or not sigs or len(sigs) > 4:
        return 'bad_header'
    if not t.isdigit() or not t.isascii() or abs(int(now) - int(t)) > WINDOW:
        return 'bad_timestamp'
    ok = False
    for secret in secrets:
        want = hmac.new(secret.encode(), t.encode() + b'.' + body, hashlib.sha256).hexdigest()
        for sig in sigs:
            ok = hmac.compare_digest(want, sig) or ok
    return '' if ok else 'bad_signature'


def sign(secret, body, t):
    if isinstance(body, str):
        body = body.encode('utf-8')
    return 't=%d,v1=%s' % (t, hmac.new(secret.encode(), str(t).encode() + b'.' + body, hashlib.sha256).hexdigest())


def event(body):
    try:
        e = json.loads(body)
    except (ValueError, TypeError):
        return None
    if not isinstance(e, dict) or not isinstance(e.get('data'), dict):
        return None
    if not isinstance(e.get('id'), str) or not _ID.match(e['id']) or not isinstance(e.get('event'), str) or not e['event']:
        return None
    return e
