# Sends due jobs, oldest first, and records what Beep Tax (or Beep SMS) answered. Safe to run from several workers
# at once (jobs are claimed), safe to stop at any point (a claimed job is picked up again after its lease), and it
# never marks a document signed unless an answer from the API says "signed" with a KRA number. Port of
# core/src/Worker.php, plus SMS jobs (kind "sms").
#
# After an outage (no answer, 5xx, 429) the company is paused with the back-off delay and its jobs keep their order:
# the oldest job is tried first when the pause ends, and the backlog then drains in order. SMS problems pause only the
# SMS jobs (state key "<company>|sms").
#
# The platform object gives: client(shop) -> Client | None, sms_client(shop) -> sms.SmsClient | None,
# signed(job, receipt) -> bool (write the receipt to the ERP invoice), failed(job) (optional: show the problem on the
# invoice), no_client(shop) (optional: the text key that says why there is no client), log(level, message).
#
# A used-up balance or a business that is not ready yet puts the company on hold: tried again every hour, while
# documents Beep Tax already has are still polled. A refused key stops sending until it works again (checked every hour
# with GET /account, no document) or another key is saved.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import json
import time

from . import backoff, keys, money, outcome as oc, receipt as rcpt, scrub, strings, upgrade
from .client import dumps, mode as key_mode
from .outcome import Outcome

HOLD_WAIT = 3600


def state_key(job_or_shop, kind=''):
    if isinstance(job_or_shop, dict):
        return str(job_or_shop['shop']) + ('|sms' if job_or_shop.get('kind') == 'sms' else '')
    return str(job_or_shop) + ('|sms' if kind == 'sms' else '')


def named(payload, job):
    """The body with the queue's own key in its metadata: how a document with our reference is known as this invoice's."""
    return dict(payload, metadata=dict(payload.get('metadata') or {}, job=str(job['idem_key'])))


def ours(job, payload, doc):
    """Whether a document of Beep Tax is this job's: its metadata names the job; or, made by an earlier version or another
    program, the same invoice, or no metadata at all, and the same total."""
    if doc.get('type') != ('credit_note' if job['kind'] == 'credit' else 'invoice') or doc.get('reference') != job['reference']:
        return False
    meta = doc.get('metadata') if isinstance(doc.get('metadata'), dict) else {}
    if 'job' in meta:
        return meta['job'] == job['idem_key']
    mine = payload.get('metadata') if isinstance(payload.get('metadata'), dict) else {}
    if meta and any(k not in meta or meta[k] != mine.get(k) for k in ('source', 'order_id')):
        return False
    total = total_of(payload)
    return total is not None and isinstance(doc.get('totals'), dict) and total == money.cents(doc['totals'].get('total'))


def total_of(payload):
    """The amount of one of our bodies in cents (prices include tax and are after discounts), None when it has no lines
    (a full credit)."""
    t = 0
    for x in payload.get('lines') or []:
        t += (money.milli(x['quantity']) // 10 * money.cents(x['unit_price']) + 50) // 100
    return t if payload.get('lines') else None


def on_hold(st):
    return st['problem'].startswith('hold:')


class Worker:
    def __init__(self, store, platform, clock=None):
        self.store = store
        self.platform = platform
        self.clock = clock or (lambda: int(time.time()))
        self.slow = 0

    def now(self):
        return int(self.clock())

    def run(self, shop='', limit=200, seconds=45):
        start = time.monotonic()
        for old in upgrade.run(self.store, shop, self.now()):
            self._notify(int(old['id']), str(old['shop']))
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
                if st['paused_until'] > self.now() and job['status'] != 'signed' and not (job['status'] == 'waiting' and on_hold(st)):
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
                if r == 'slow':
                    time.sleep(self.slow)  # too many requests a second: wait the second or two asked for, then go on in order
                    break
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
            why = getattr(self.platform, 'no_client', None)
            text = (why(shop) if why else '') or 'err.not_configured'
            self.store.update(jid, {'status': 'waiting' if job['status'] == 'waiting' else 'pending', 'next_at': now + 900,
                                    'lease_until': 0, 'error_code': 'not_configured', 'error': strings.t(text)}, now)
            return 'stop'
        try:
            payload = json.loads(job['payload'] or '{}')
        except ValueError:
            payload = {}
        payload = payload if isinstance(payload, dict) else {}
        gen = int(payload.pop('_gen', 1) or 1)
        poll = job['status'] == 'waiting' and bool(job['sale_id'])
        try:
            if not poll and self.store.state(shop)['problem'].startswith('auth:'):
                o = client.account()  # a refused key: no document goes out until the key works again
                if o.kind == oc.AUTH:
                    return self.apply(job, o)
            if poll:
                o = client.get_document(job['sale_id'])
            else:
                if job['kind'] == 'credit':
                    sale = self.store.by_key(payload['_sale_key']) if payload.get('_sale_key') else self.store.sale_of(shop, job['order_id'])
                    if sale and str(sale['shop']) != shop:
                        sale = None
                    payload.pop('_sale_key', None)
                    if sale and sale['status'] == 'failed':
                        return self._fail(job, 'sale_failed', strings.t('err.sale_failed'), now)
                    if not sale or not sale['sale_id']:
                        self.store.update(jid, {'status': 'pending', 'next_at': now + (60 if sale else 300), 'lease_until': 0,
                                                'error_code': 'waiting_for_sale', 'error': strings.t('err.waiting_for_sale')}, now)
                        return 'retry'
                    if upgrade.old_id(sale['sale_id']):
                        o = self._history(client, job, sale, gen)
                        if o is None:
                            return 'failed'
                        if o.kind not in (oc.SIGNED, oc.QUEUED):
                            return self.apply(job, o)
                        sale['sale_id'] = str(o.data['id'])
                    payload['original'] = str(sale['sale_id'])
                    o = client.create_document_raw(dumps(named(payload, job)), keys.with_generation(job['idem_key'], gen))
                else:
                    o = client.create_document_raw(dumps(named(payload, job)), keys.with_generation(job['idem_key'], gen))
                self.store.update(jid, {'attempts': int(job['attempts']) + 1}, now)
                job['attempts'] = int(job['attempts']) + 1
            if o.kind == oc.DUPLICATE and o.existing_id:
                o = self._adopt(client, job, payload, o)
        except Exception as e:  # noqa: BLE001 - any failure of one attempt is a retry, never a lost document
            o = Outcome(oc.RETRY, 0)
            o.code = 'client_error'
            o.message = scrub.text(str(e))
        if poll and o.kind in (oc.INVALID, oc.DUPLICATE):
            # Another business's key, or gone: it was accepted once, so it is never sent again. Ask again now and then.
            self.store.update(jid, {'lease_until': 0, 'next_at': now + HOLD_WAIT, 'error_code': 'unknown', 'error': strings.t('err.unknown')}, now)
            return 'queued'
        return self.apply(job, o, payload, gen)

    def _fail(self, job, code, text, now):
        self.store.update(int(job['id']), {'status': 'failed', 'lease_until': 0, 'error_code': code, 'error': text}, now)
        self._notify(int(job['id']), str(job['shop']))
        return 'failed'

    def _adopt(self, client, job, payload, o):
        """409 duplicate_reference: that document is taken as ours only when it is this invoice's; else a person looks."""
        had = client.get_document(o.existing_id)
        if had.kind in (oc.RETRY, oc.AUTH, oc.HOLD):
            return had
        return had if ours(job, payload, had.data) else o

    def _history(self, client, job, sale, gen):
        """A credit note of an invoice the old service signed: Beep Tax must know that invoice first. None when it cannot be
        recorded (the credit note then needs a person)."""
        now = self.now()
        body, why = upgrade.history(sale, key_mode(client.key), now)
        for j in self.store.for_order(str(job['shop']), job['order_id']):
            if j['kind'] == 'credit' and (upgrade.old_id(j['sale_id']) or j['error_code'] == 'old_uncertain'):
                body, why = None, 'err.old_credits'
        why = strings.t(why) if why else ''
        if body:
            o = client.create_document_raw(dumps(named(body, sale)), keys.with_generation(sale['idem_key'] + '-history', gen))
            if o.kind == oc.DUPLICATE and o.existing_id:
                o = self._adopt(client, sale, body, o)
            if o.kind in (oc.SIGNED, oc.QUEUED):
                self.store.update(int(sale['id']), {'sale_id': str(o.data['id'])[:64]}, now)
                return o
            if o.kind not in (oc.REJECTED, oc.INVALID, oc.DUPLICATE):
                return o
            why = o.message
        self._fail(job, 'old_sale', strings.t('err.old_sale', 'en', (why,)), now)
        return None

    def apply(self, job, o, payload=None, gen=1):
        payload = payload if payload is not None else {}
        now = self.now()
        jid, shop = int(job['id']), str(job['shop'])
        if o.kind == oc.SIGNED:
            rc = rcpt.from_document(o.data)
            self.store.update(jid, {'status': 'signed', 'sale_id': rc['id'], 'invoice_no': rc['invoice_no'], 'receipt': dumps(rc),
                                    'lease_until': 0, 'next_at': now, 'error_code': '', 'error': ''}, now)
            self._ok(shop, now, job)
            self.platform.log('info', 'eTIMS signed %s %s as KRA invoice %s' % (job['kind'], job['reference'], rc['invoice_no']))
            j = self.store.get(shop, jid)
            if j:
                self._push(j, now)
            return 'signed'
        if o.kind == oc.QUEUED:
            doc = o.data
            # Asked often at first, then less: the webhook usually comes sooner.
            wait = max(60, min(1800, (now - int(job['created_at'])) // 5))
            self.store.update(jid, {'status': 'waiting', 'sale_id': str(doc.get('id', ''))[:64],
                                    'lease_until': 0, 'next_at': now + wait, 'error_code': '', 'error': ''}, now)
            self._ok(shop, now, job)
            self._notify(jid, shop)
            return 'queued'
        if o.kind == oc.REJECTED:
            self.store.update(jid, {'status': 'failed', 'sale_id': '', 'lease_until': 0, 'error_code': 'rejected',
                                    'error': strings.t('err.rejected', 'en', (o.message.rstrip('. ') + '.',))}, now)
            self._ok(shop, now, job)
            self.platform.log('warning', 'eTIMS refused %s %s: %s' % (job['kind'], job['reference'], o.code))
            self._notify(jid, shop)
            return 'failed'
        if o.kind == oc.DUPLICATE:
            self.platform.log('warning', 'Beep Tax has another document with the reference %s' % job['reference'])
            return self._fail(job, 'duplicate', strings.t('err.duplicate', 'en', (job['reference'],)), now)
        if o.kind == oc.INVALID:
            if o.code == 'invalid_issued_at' and 'issued_at' in payload:
                # Waited too long (over 7 days): send it dated now. Nothing was stored, but another body gets another key.
                payload.pop('issued_at')
                payload['_gen'] = gen + 1
                self.store.update(jid, {'status': 'pending', 'next_at': now, 'lease_until': 0, 'payload': dumps(payload)}, now)
                return 'retry'
            msg = o.message + (' (%s)' % o.request_id if o.request_id else '')
            self.platform.log('warning', 'Beep Tax refused the request for %s: %s %s' % (job['reference'], o.code, o.field))
            return self._fail(job, 'reused' if o.code == 'idempotency_key_reused' else 'invalid', strings.t('err.invalid', 'en', (msg,)), now)
        if o.kind in (oc.AUTH, oc.HOLD):
            auth = o.kind == oc.AUTH
            problem = 'auth:' + o.code if auth else 'hold:%s|%s' % ('balance' if o.http == 402 else o.code, o.message)
            self.store.update(jid, {'status': 'waiting' if job['status'] == 'waiting' else 'pending', 'lease_until': 0, 'next_at': now + HOLD_WAIT,
                                    'error_code': 'auth' if auth else 'hold', 'error': o.message}, now)
            self.store.set_state(shop, {'paused_until': now + HOLD_WAIT, 'problem': problem})
            self.platform.log('error', ('Beep Tax refused the API key: ' if auth else 'Beep Tax cannot sign for this business now: ') + o.code)
            return 'stop'
        if o.http == 429 and 0 < o.retry_after <= 5:
            self.slow = o.retry_after
            self.store.update(jid, {'status': 'waiting' if job['status'] == 'waiting' else 'pending', 'lease_until': 0, 'next_at': now}, now)
            return 'slow'
        st = self.store.state(shop)
        fails = st['failures'] + 1
        wait = max(o.retry_after, backoff.delay(fails, 30, 3600))
        self.store.update(jid, {'status': 'waiting' if job['status'] == 'waiting' else 'pending', 'lease_until': 0, 'next_at': now + wait,
                                'error_code': o.code[:64], 'error': o.message}, now)
        hold = on_hold(st) and job['status'] == 'waiting' and st['paused_until'] > now + wait  # a failed poll does not shorten a hold
        self.store.set_state(shop, {'failures': fails} if hold else {'paused_until': now + wait, 'failures': fails, 'problem': 'down:' + o.code})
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

    def _ok(self, shop, now, job):
        """Beep Tax answered with a document: the trouble is over. Reading one it already has (a poll, an event) does not end
        a hold: only sending shows that the balance or the setup is right again."""
        st = self.store.state(shop)
        if on_hold(st) and job['status'] != 'sending':
            self.store.set_state(shop, {'failures': 0, 'last_ok_at': now})
            return
        if st['failures'] > 0 or st['paused_until'] > 0 or st['problem'] or now - st['last_ok_at'] > 60:
            self.store.set_state(shop, {'paused_until': 0, 'failures': 0, 'problem': '', 'last_ok_at': now})

    def event(self, shop, ev):
        """A verified webhook event (signature checked, account checked by the caller)."""
        if ev.get('event') not in ('document.signed', 'document.rejected'):
            return 'ignored'
        doc = ev.get('data') if isinstance(ev.get('data'), dict) else {}
        o = Outcome.from_response({'status': 200, 'headers': {}, 'body': dumps(doc), 'error': ''})
        if o.kind != (oc.SIGNED if ev['event'] == 'document.signed' else oc.REJECTED):
            return 'ignored'
        kind = 'credit' if doc['type'] == 'credit_note' else 'sale'
        job = self.store.by_sale_id(shop, doc['id'])
        if job and job['kind'] != kind:
            return 'ignored'
        if not job and o.kind == oc.SIGNED:
            # The answer to our request was lost: the signed document names our reference and job. A refusal is not taken
            # this way: it may be of an earlier attempt, and the next answer tells.
            ref = doc.get('reference')
            job = self.store.by_reference(shop, kind, ref if isinstance(ref, str) else '')
            if job:
                try:
                    p = json.loads(job['payload'] or '{}')
                except ValueError:
                    p = {}
                if not isinstance(p, dict) or not ours(job, p, doc) or (job['status'] == 'sending' and job['lease_until'] >= self.now()):
                    return 'unknown'  # another program's, or a worker is sending it right now and gets this answer itself
        if not job or job['status'] == 'signed':
            return 'already' if job else 'unknown'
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
