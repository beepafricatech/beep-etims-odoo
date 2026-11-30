# Sends due jobs, oldest first, and records what Beep eTIMS (or Beep SMS) answered. Safe to run from several workers
# at once (jobs are claimed), safe to stop at any point (a claimed job is picked up again after its lease), and it
# never marks a document signed unless an answer from the API says "signed" with a KRA invoice number. Port of
# core/src/Worker.php, plus SMS jobs (kind "sms").
#
# After an outage (no answer, 5xx, 429) the company is paused with the back-off delay and its jobs keep their order:
# the oldest job is tried first when the pause ends, and the backlog then drains in order. SMS problems pause only the
# SMS jobs (state key "<company>|sms").
#
# The platform object gives: client(shop) -> Client | None, sms_client(shop) -> sms.SmsClient | None,
# signed(job, receipt) -> bool (write the receipt to the ERP invoice), failed(job) (optional: show the problem on the
# invoice), log(level, message).
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import json
import re
import time

from . import backoff, keys, outcome as oc, receipt as rcpt, scrub, strings
from .client import dumps
from .outcome import Outcome


def state_key(job_or_shop, kind=''):
    if isinstance(job_or_shop, dict):
        return str(job_or_shop['shop']) + ('|sms' if job_or_shop.get('kind') == 'sms' else '')
    return str(job_or_shop) + ('|sms' if kind == 'sms' else '')


class Worker:
    def __init__(self, store, platform, clock=None):
        self.store = store
        self.platform = platform
        self.clock = clock or (lambda: int(time.time()))

    def now(self):
        return int(self.clock())

    def run(self, shop='', limit=200, seconds=45):
        start = time.monotonic()
        done = {'signed': 0, 'queued': 0, 'failed': 0, 'retry': 0, 'skipped': 0, 'sent': 0}
        stopped = set()
        batch = max(1, min(500, limit))
        while limit > 0 and time.monotonic() - start < seconds:
            jobs = self.store.due(shop, self.now(), batch)
            if not jobs:
                break
            progress = False
            for job in jobs:
                if limit <= 0 or time.monotonic() - start >= seconds:
                    break
                sk = state_key(job)
                if sk in stopped:
                    continue
                st = self.store.state(sk)
                if st['paused_until'] > self.now() and job['status'] != 'signed':
                    stopped.add(sk)
                    done['skipped'] += 1
                    continue
                if not self.store.claim(job, self.now()):
                    continue
                job = self.store.get(job['shop'], job['id'])
                if not job:
                    continue
                progress = True
                limit -= 1
                r = self.one(job)
                done[r] = done.get(r, 0) + 1
                cm = getattr(self.platform, 'commit', None)
                if cm:
                    cm()  # each answer is kept at once: a crash later never loses it
                if r == 'stop':
                    stopped.add(sk)
            if not progress:
                break
        return done

    def one(self, job):
        now = self.now()
        jid, shop = int(job['id']), str(job['shop'])
        if job['kind'] == 'sms':
            return self.sms(job)
        if job['status'] == 'signed':
            return self._push(job, now)
        client = self.platform.client(shop)
        if client is None:
            self.store.update(jid, {'status': 'waiting' if job['status'] == 'waiting' else 'pending', 'next_at': now + 900,
                                    'lease_until': 0, 'error_code': 'not_configured', 'error': strings.t('err.not_configured')}, now)
            return 'stop'
        try:
            payload = json.loads(job['payload'] or '{}')
        except ValueError:
            payload = {}
        payload = payload if isinstance(payload, dict) else {}
        gen = int(payload.pop('_gen', 1) or 1)
        try:
            if job['status'] == 'waiting' and job['sale_id']:
                o = client.get_credit_note(job['sale_id']) if job['kind'] == 'credit' else client.get_sale(job['sale_id'])
            else:
                if job['kind'] == 'credit':
                    sale = self.store.by_key(payload['_sale_key']) if payload.get('_sale_key') else self.store.sale_of(shop, job['order_id'])
                    if sale and str(sale['shop']) != shop:
                        sale = None
                    payload.pop('_sale_key', None)
                    if not sale or (sale['status'] == 'failed' and not sale['sale_id']):
                        self.store.update(jid, {'status': 'failed' if sale else 'pending', 'next_at': now + 300, 'lease_until': 0,
                                                'error_code': 'sale_failed' if sale else 'waiting_for_sale',
                                                'error': strings.t('err.sale_failed' if sale else 'err.waiting_for_sale')}, now)
                        return 'failed' if sale else 'retry'
                    if not sale['sale_id']:
                        self.store.update(jid, {'status': 'pending', 'next_at': now + 60, 'lease_until': 0,
                                                'error_code': 'waiting_for_sale', 'error': strings.t('err.waiting_for_sale')}, now)
                        return 'retry'
                    payload['sale'] = str(sale['sale_id'])
                    o = client.create_credit_note_raw(dumps(payload), keys.with_generation(job['idem_key'], gen))
                else:
                    o = client.create_sale_raw(dumps(payload), keys.with_generation(job['idem_key'], gen))
                self.store.update(jid, {'attempts': int(job['attempts']) + 1}, now)
                job['attempts'] = int(job['attempts']) + 1
        except Exception as e:  # noqa: BLE001 - any failure of one attempt is a retry, never a lost document
            o = Outcome(oc.RETRY, 0)
            o.code = 'client_error'
            o.message = scrub.text(str(e))
        if o.kind == oc.DUPLICATE and o.existing_id:
            o2 = client.get_credit_note(o.existing_id) if job['kind'] == 'credit' else client.get_sale(o.existing_id)
            if o2.kind in (oc.SIGNED, oc.QUEUED, oc.REJECTED):
                o = o2
        return self.apply(job, o, payload, gen)

    def apply(self, job, o, payload=None, gen=1):
        payload = payload if payload is not None else {}
        now = self.now()
        jid, shop = int(job['id']), str(job['shop'])
        if o.kind == oc.SIGNED:
            rc = rcpt.from_document(o.data)
            self.store.update(jid, {'status': 'signed', 'sale_id': rc['id'], 'invoice_no': rc['invoice_no'], 'receipt': dumps(rc),
                                    'lease_until': 0, 'next_at': now, 'error_code': '', 'error': ''}, now)
            self._ok(shop, now)
            self.platform.log('info', 'eTIMS signed %s %s as KRA invoice %s' % (job['kind'], job['reference'], rc['invoice_no']))
            j = self.store.get(shop, jid)
            if j:
                self._push(j, now)
            return 'signed'
        if o.kind == oc.QUEUED:
            doc = o.data
            tries = max(1, int(job['attempts']))
            inv = doc.get('kra_invoice_no')
            self.store.update(jid, {'status': 'waiting', 'sale_id': str(doc.get('id', ''))[:64],
                                    'invoice_no': str(inv)[:64] if isinstance(inv, (int, str)) and not isinstance(inv, bool) and inv is not None else '',
                                    'lease_until': 0, 'next_at': now + backoff.delay(tries, 60, 1800), 'error_code': '', 'error': ''}, now)
            self._ok(shop, now)
            self._notify(jid, shop)
            return 'queued'
        if o.kind == oc.REJECTED:
            kra = o.stage == 'kra'
            self.store.update(jid, {'status': 'failed', 'sale_id': str(o.data.get('id', ''))[:64] if kra else '', 'lease_until': 0,
                                    'error_code': 'rejected_kra' if kra else 'rejected',
                                    'error': (strings.t('err.rejected_kra') + ' ' + o.message) if kra else strings.t('err.rejected', 'en', (o.message,))}, now)
            self._ok(shop, now)
            self.platform.log('warning', 'eTIMS refused %s %s: %s' % (job['kind'], job['reference'], o.code))
            self._notify(jid, shop)
            return 'failed'
        if o.kind in (oc.INVALID, oc.DUPLICATE):
            if o.param == 'confirmed_at' and 'confirmed_at' in payload:
                # Waited too long (over 7 days): send it dated now, with a new key (a 4xx is remembered, section 3).
                payload.pop('confirmed_at')
                payload['_gen'] = gen + 1
                self.store.update(jid, {'status': 'pending', 'next_at': now, 'lease_until': 0, 'payload': dumps(payload)}, now)
                return 'retry'
            msg = o.message + (' (%s)' % o.request_id if o.request_id else '')
            self.store.update(jid, {'status': 'failed', 'lease_until': 0, 'error_code': 'reused' if o.code == 'idempotency_key_reused' else 'invalid',
                                    'error': strings.t('err.invalid', 'en', (msg,))}, now)
            self.platform.log('warning', 'eTIMS request refused for %s: %s %s' % (job['reference'], o.code, o.param))
            self._notify(jid, shop)
            return 'failed'
        if o.kind == oc.AUTH:
            self.store.update(jid, {'status': 'waiting' if job['status'] == 'waiting' else 'pending', 'lease_until': 0, 'next_at': now + 900,
                                    'error_code': 'auth', 'error': o.code}, now)
            self.store.set_state(shop, {'paused_until': now + 900, 'problem': 'auth:' + o.code})
            self.platform.log('error', 'Beep eTIMS refused the API key: ' + o.code)
            return 'stop'
        st = self.store.state(shop)
        fails = st['failures'] + 1
        wait = max(o.retry_after, 2 if o.code == 'idempotency_in_progress' else backoff.delay(fails, 30, 3600))
        self.store.update(jid, {'status': 'waiting' if job['status'] == 'waiting' else 'pending', 'lease_until': 0, 'next_at': now + wait,
                                'error_code': o.code[:64], 'error': o.message}, now)
        if o.code != 'idempotency_in_progress':
            self.store.set_state(shop, {'paused_until': now + wait, 'failures': fails, 'problem': 'down:' + o.code})
        return 'stop'

    def _notify(self, jid, shop):
        cb = getattr(self.platform, 'changed', None)
        if cb:
            j = self.store.get(shop, jid)
            if j:
                try:
                    cb(j)
                except Exception as e:  # noqa: BLE001
                    self.platform.log('warning', 'Could not show the eTIMS status on invoice: ' + scrub.text(str(e)))

    def _push(self, job, now):
        try:
            rc = json.loads(job['receipt'] or 'null')
        except ValueError:
            rc = None
        ok = False
        try:
            ok = isinstance(rc, dict) and bool(self.platform.signed(job, rc))
        except Exception as e:  # noqa: BLE001
            self.platform.log('warning', 'Could not write the eTIMS receipt to invoice %s: %s' % (job['reference'], scrub.text(str(e))))
        tries = int(job['attempts']) + 1
        self.store.update(int(job['id']), {'pushed': 1, 'lease_until': 0} if ok else
                          {'pushed': 0, 'lease_until': 0, 'attempts': tries, 'next_at': now + backoff.delay(tries, 60, 3600)}, now)
        return 'signed'

    def _ok(self, shop, now):
        st = self.store.state(shop)
        if st['failures'] > 0 or st['paused_until'] > 0 or st['problem'] or now - st['last_ok_at'] > 60:
            self.store.set_state(shop, {'paused_until': 0, 'failures': 0, 'problem': '', 'last_ok_at': now})

    def event(self, shop, ev):
        """A verified webhook event (signature checked, account checked by the caller)."""
        typ = str(ev.get('type', ''))
        if not re.match(r'^(sale|credit_note)\.(signed|rejected)$', typ):
            return 'ignored'
        data = ev.get('data') if isinstance(ev.get('data'), dict) else {}
        doc = data.get('object') if isinstance(data.get('object'), dict) else {}
        job = self.store.by_sale_id(shop, doc['id'] if isinstance(doc.get('id'), str) else '')
        if not job or job['status'] == 'signed':
            return 'already' if job else 'unknown'
        if (job['kind'] == 'credit') != typ.startswith('credit_note.'):
            return 'ignored'
        o = Outcome.from_response({'status': 200, 'headers': {}, 'body': dumps(doc), 'error': ''})
        if o.kind not in (oc.SIGNED, oc.REJECTED):
            return 'ignored'
        return self.apply(job, o)

    # ---- SMS jobs (Beep SMS has no idempotency key: a send whose answer was lost is never repeated by itself) ----
    def sms(self, job):
        now = self.now()
        jid, shop = int(job['id']), str(job['shop'])
        sk = state_key(job)
        client = self.platform.sms_client(shop)
        if client is None:
            self.store.update(jid, {'status': 'pending', 'next_at': now + 900, 'lease_until': 0, 'error_code': 'not_configured',
                                    'error': strings.t('err.not_configured')}, now)
            return 'stop'
        try:
            p = json.loads(job['payload'] or '{}')
        except ValueError:
            p = {}
        self.store.update(jid, {'attempts': int(job['attempts']) + 1}, now)
        r = client.send(str(p.get('to', '')), str(p.get('message', '')))
        if r.kind == 'sent':
            self.store.update(jid, {'status': 'signed', 'pushed': 1, 'lease_until': 0, 'sale_id': str(r.transaction_id or '')[:64],
                                    'error_code': '', 'error': ''}, now)
            self.store.set_state(sk, {'paused_until': 0, 'failures': 0, 'problem': '', 'last_ok_at': now})
            self._notify(jid, shop)
            return 'sent'
        if r.kind == 'retry':
            st = self.store.state(sk)
            fails = st['failures'] + 1
            wait = max(r.retry_after, backoff.delay(fails, 30, 3600))
            self.store.update(jid, {'status': 'pending', 'lease_until': 0, 'next_at': now + wait, 'error_code': r.code[:64], 'error': r.message}, now)
            self.store.set_state(sk, {'paused_until': now + wait, 'failures': fails, 'problem': 'down:' + r.code})
            return 'stop'
        if r.kind == 'auth':
            self.store.update(jid, {'status': 'pending', 'lease_until': 0, 'next_at': now + 900, 'error_code': 'auth', 'error': r.message}, now)
            self.store.set_state(sk, {'paused_until': now + 900, 'problem': 'auth:' + r.code})
            return 'stop'
        # failed (refused) or uncertain (no answer after the request went): a person decides, never sent twice by us.
        self.store.update(jid, {'status': 'failed', 'lease_until': 0, 'error_code': 'sms_uncertain' if r.kind == 'uncertain' else 'sms_refused',
                                'error': strings.t('sms.uncertain') if r.kind == 'uncertain' else strings.t('sms.failed', 'en', (r.message,))}, now)
        self._notify(jid, shop)
        return 'failed'
