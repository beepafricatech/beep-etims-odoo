# A small client for the Beep eTIMS API v1 (beep-etims-api docs/API.md), with only what the ERP connectors use.
# Every call is one attempt: retries belong to the queue (worker.py), always with the same Idempotency-Key.
#
# The base URL is fixed (https://etims-api.beepafrica.com). Only code may change it (tests, a local fake): the
# settings never take a URL, so a stolen admin session cannot point the key at another server. TLS certificates are
# verified (the system's CA store); redirects are never followed (the key would go with them). Port of
# core/src/Api/Client.php.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import http.client
import ipaddress
import json
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request

from .outcome import Outcome

BASE_URL = 'https://etims-api.beepafrica.com'
VERSION = '1.0.0'
KEY_RE = re.compile(r'^etk_(test|live)_[A-Za-z0-9_]{16,96}$')
_IDEM_RE = re.compile(r'^[A-Za-z0-9._:\-]{1,255}$')
_HOST_RE = re.compile(r'^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$')


def mode(key):
    m = KEY_RE.match(str(key or '').strip())
    return m.group(1) if m else ''


def valid_key(key):
    return mode(key) != ''


def masked(key):
    """etk_test_...abcd: what a settings page may show of a saved key."""
    k = str(key or '')
    if not k:
        return ''
    m = re.match(r'^(et[kp]_(?:test|live)_)', k)
    return (m.group(1) if m else '') + '…' + k[-4:]


def base_allowed(base):
    """HTTPS to a host name, or plain HTTP to the loopback address for a local fake. Nothing else."""
    try:
        p = urllib.parse.urlsplit(base)
        port = p.port
    except ValueError:
        return False
    if not p.scheme or not p.hostname or p.username or p.password or p.query or p.fragment or '@' in p.netloc:
        return False
    host = p.hostname.lower()
    if p.scheme == 'http':
        return host in ('127.0.0.1', 'localhost', '::1')
    if p.scheme != 'https':
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    del port
    return bool(_HOST_RE.match(host))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def urllib_transport(method, url, headers, body, timeout):
    """One HTTP exchange: {'status', 'headers', 'body', 'error'} (status 0 when there was no answer)."""
    ctx = ssl.create_default_context()
    opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=ctx))
    data = body.encode('utf-8') if isinstance(body, str) else body
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            return {'status': resp.status, 'headers': dict(resp.headers.items()), 'body': resp.read(2 * 1024 * 1024), 'error': ''}
    except urllib.error.HTTPError as e:
        try:
            b = e.read(2 * 1024 * 1024)
        except Exception:  # noqa: BLE001 - a broken error body is still an answer with a status
            b = b''
        return {'status': e.code, 'headers': dict(e.headers.items()) if e.headers else {}, 'body': b, 'error': ''}
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as e:
        return {'status': 0, 'headers': {}, 'body': b'', 'error': failure_kind(e)}


def failure_kind(e):
    """connection_failed: nothing reached the server (refused, DNS, TLS); timeout or lost: it may have arrived."""
    reason = getattr(e, 'reason', e)
    if isinstance(reason, (TimeoutError, socket.timeout)) or 'timed out' in str(reason):
        return 'timeout'
    if isinstance(reason, (ConnectionRefusedError, socket.gaierror, ssl.SSLError)):
        return 'connection_failed'
    if isinstance(e, ValueError):
        return 'connection_failed'
    return 'lost'


def dumps(v):
    """JSON as the PHP core writes it (no escaped slashes or Unicode), so frozen bodies are the same bytes."""
    return json.dumps(v, ensure_ascii=False, separators=(',', ':'))


class Client:
    def __init__(self, key, platform, transport=None, base=None, timeout=20):
        self.key = str(key or '').strip()
        self.base = (base or BASE_URL).rstrip('/')
        self.transport = transport or urllib_transport
        self.user_agent = 'BeepEtimsConnector/%s (%s)' % (VERSION, re.sub(r'[^A-Za-z0-9./ -]', '', platform))
        self.timeout = timeout
        if not base_allowed(self.base):
            raise ValueError('base_url_not_allowed')

    def create_sale_raw(self, js, idem):
        return self._call('POST', '/v1/sales', js, idem)

    def create_credit_note_raw(self, js, idem):
        return self._call('POST', '/v1/credit-notes', js, idem)

    def get_sale(self, i):
        return self._call('GET', '/v1/sales/' + urllib.parse.quote(i, safe=''), None, '')

    def get_credit_note(self, i):
        return self._call('GET', '/v1/credit-notes/' + urllib.parse.quote(i, safe=''), None, '')

    def account(self):
        return self._call('GET', '/v1/account', None, '')

    def create_webhook_endpoint(self, url, events, idem):
        return self._call('POST', '/v1/webhook-endpoints', dumps({'url': url, 'events': list(events)}), idem)

    def _call(self, method, path, body, idem):
        headers = {'Authorization': 'Bearer ' + self.key, 'Accept': 'application/json', 'User-Agent': self.user_agent}
        if body is not None:
            headers['Content-Type'] = 'application/json'
        if idem:
            if not _IDEM_RE.match(idem):
                raise ValueError('bad_idempotency_key')
            headers['Idempotency-Key'] = idem
        r = self.transport(method, self.base + path, headers, body, self.timeout)
        return Outcome.from_response(r)
