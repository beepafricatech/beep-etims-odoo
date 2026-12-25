# The queue's rows in the ERP's own database. Every query names the company ("shop"), so one company never reads or
# changes another's rows. Port of core/src/JobStore.php over a small adapter (SqliteAdapter here for tests and the
# stress run; ERPNext's adapter uses frappe.db, Odoo's the cursor). Every value goes in as a bound parameter; table and
# column names come only from this file.
#
# Job statuses:
#   pending  waiting to be sent (next_at), also after a failed attempt that will be retried
#   sending  claimed by a worker until lease_until (a crashed worker's job is picked up again after it)
#   waiting  accepted by Beep Tax (202): waiting for the webhook, polled from time to time
#   signed   KRA signed it (receipt filled); pushed = 1 once written to the ERP's invoice (kind "sms": sent)
#   failed   needs a person
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import json

from . import scrub
from .client import dumps

LEASE = 120
NEW_KEY = ('rejected', 'invalid', 'reused', 'duplicate', 'old_sale', 'old_uncertain', 'old', 'sale_failed')  # nothing of ours is at Beep Tax: the next send is a new attempt
COLUMNS = ('status', 'attempts', 'next_at', 'lease_until', 'sale_id', 'invoice_no', 'receipt', 'pushed', 'error_code',
           'error', 'payload', 'reference')
LIST_COLUMNS = ('id', 'kind', 'source_id', 'order_id', 'reference', 'status', 'attempts', 'next_at', 'sale_id',
                'invoice_no', 'receipt', 'error_code', 'error', 'created_at', 'updated_at')


class SqliteAdapter:
    """For tests, the stress run and the harness: the same SQL the ERPs run, on SQLite."""

    dialect = 'sqlite'
    ID = 'id'

    def __init__(self, conn):
        self.conn = conn
        conn.row_factory = _dict_row
        self.conn.execute('PRAGMA busy_timeout = 30000')

    def table(self, t):
        return 'beep_etims_' + t

    def rows(self, sql, params=()):
        cur = self.conn.execute(sql, tuple(params))
        r = cur.fetchall()
        cur.close()
        return r

    def exec(self, sql, params=()):
        cur = self.conn.execute(sql, tuple(params))
        n = cur.rowcount
        self.conn.commit()
        return n

    def insert_ignore(self, table, values):
        cols = ', '.join(values)
        marks = ', '.join('?' for _ in values)
        return self.exec('INSERT OR IGNORE INTO %s (%s) VALUES (%s)' % (self.table(table), cols, marks), list(values.values())) > 0

    def upsert(self, table, key, values):
        cols = ', '.join(values)
        marks = ', '.join('?' for _ in values)
        self.exec('INSERT OR REPLACE INTO %s (%s) VALUES (%s)' % (self.table(table), cols, marks), list(values.values()))

    def create_schema(self):
        for sql in (
            "CREATE TABLE IF NOT EXISTS beep_etims_job (id INTEGER PRIMARY KEY AUTOINCREMENT, shop TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL, source_id TEXT NOT NULL, order_id TEXT NOT NULL, reference TEXT NOT NULL DEFAULT '', idem_key TEXT NOT NULL UNIQUE, payload TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0, next_at INTEGER NOT NULL DEFAULT 0, lease_until INTEGER NOT NULL DEFAULT 0, sale_id TEXT NOT NULL DEFAULT '', invoice_no TEXT NOT NULL DEFAULT '', receipt TEXT NOT NULL DEFAULT '', pushed INTEGER NOT NULL DEFAULT 0, error_code TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)",
            'CREATE INDEX IF NOT EXISTS beep_etims_job_due ON beep_etims_job (status, next_at)',
            'CREATE INDEX IF NOT EXISTS beep_etims_job_order ON beep_etims_job (shop, order_id)',
            'CREATE INDEX IF NOT EXISTS beep_etims_job_sale ON beep_etims_job (sale_id)',
            'CREATE INDEX IF NOT EXISTS beep_etims_job_ref ON beep_etims_job (reference)',
            'CREATE TABLE IF NOT EXISTS beep_etims_event (id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL UNIQUE, received_at INTEGER NOT NULL)',
            "CREATE TABLE IF NOT EXISTS beep_etims_state (shop TEXT PRIMARY KEY, paused_until INTEGER NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0, problem TEXT NOT NULL DEFAULT '', last_ok_at INTEGER NOT NULL DEFAULT 0)",
        ):
            self.conn.execute(sql)
        self.conn.commit()


def _dict_row(cursor, row):
    return {d[0]: row[i] for i, d in enumerate(cursor.description)}


class JobStore:
    def __init__(self, db):
        self.db = db
        self.J = db.table('job')
        self.E = db.table('event')
        self.S = db.table('state')
        self.ID = db.ID

    def _rows(self, sql, p=()):
        out = []
        for r in self.db.rows(sql, p):
            r = dict(r)
            if self.ID != 'id' and self.ID in r:
                r['id'] = r.pop(self.ID)
            out.append(r)
        return out

    def enqueue(self, shop, kind, source_id, order_id, reference, idem_key, payload, now, status='pending', error_code='', error=''):
        """Add a job unless its key is already queued. True when a new row was made."""
        return self.db.insert_ignore('job', {
            'shop': shop, 'kind': kind, 'source_id': str(source_id)[:64], 'order_id': str(order_id)[:64],
            'reference': str(reference)[:64], 'idem_key': idem_key, 'payload': dumps(payload), 'status': status,
            'attempts': 0, 'next_at': int(now), 'lease_until': 0, 'sale_id': '', 'invoice_no': '', 'receipt': '',
            'pushed': 0, 'error_code': str(error_code)[:64], 'error': scrub.text(error), 'created_at': int(now),
            'updated_at': int(now)})

    def get(self, shop, jid):
        r = self._rows('SELECT * FROM %s WHERE shop = ? AND %s = ?' % (self.J, self.ID), (shop, int(jid)))
        return r[0] if r else None

    def by_key(self, idem_key):
        r = self._rows('SELECT * FROM %s WHERE idem_key = ?' % self.J, (idem_key,))
        return r[0] if r else None

    def by_sale_id(self, shop, sale_id):
        if not sale_id:
            return None
        r = self._rows('SELECT * FROM %s WHERE shop = ? AND sale_id = ?' % self.J, (shop, sale_id))
        return r[0] if r else None

    def by_reference(self, shop, kind, reference):
        """The document of a kind under a reference that Beep Tax has not named an id for yet."""
        if not reference:
            return None
        r = self._rows('SELECT * FROM %s WHERE shop = ? AND kind = ? AND reference = ? AND sale_id = \'\' ORDER BY %s DESC LIMIT 1' % (self.J, self.ID), (shop, kind, str(reference)[:64]))
        return r[0] if r else None

    def old_rows(self, shop):
        """Unsigned rows written before version 2 (upgrade.py)."""
        p = ['{"reference":%', '{"sale":%'] + ([shop] if shop else [])
        return self._rows("SELECT * FROM %s WHERE status IN ('pending', 'sending', 'waiting', 'failed') AND kind <> 'sms' AND (payload LIKE ? OR payload LIKE ?)%s ORDER BY %s LIMIT 5000"
                          % (self.J, ' AND shop = ?' if shop else '', self.ID), p)

    def sale_of(self, shop, order_id):
        r = self._rows("SELECT * FROM %s WHERE shop = ? AND order_id = ? AND kind = 'sale' ORDER BY %s LIMIT 1" % (self.J, self.ID), (shop, str(order_id)))
        return r[0] if r else None

    def for_order(self, shop, order_id):
        return self._rows('SELECT * FROM %s WHERE shop = ? AND order_id = ? ORDER BY %s' % (self.J, self.ID), (shop, str(order_id)))

    def due(self, shop, now, limit):
        """Due jobs, oldest first; those of a paused company are left out, so they never hold up another company's."""
        where = ("((status = 'pending' AND next_at <= ?) OR (status = 'sending' AND lease_until < ?) OR "
                 "(status = 'waiting' AND next_at <= ?) OR (status = 'signed' AND pushed = 0 AND next_at <= ?))")
        p = [now, now, now, now]
        if shop != '':
            where += ' AND shop = ?'
            p.append(shop)
        for r in self.db.rows('SELECT shop, problem FROM %s WHERE paused_until > ?' % self.S, (int(now),)):
            key, sms = str(r['shop']), str(r['shop']).endswith('|sms')
            hold = " AND status <> 'waiting'" if str(r['problem'] or '').startswith('hold:') else ''  # still polled
            where += " AND NOT (shop = ? AND status <> 'signed' AND kind %s 'sms'%s)" % ('=' if sms else '<>', hold)
            p.append(key[:-4] if sms else key)
        p.append(max(1, min(1000, int(limit))))
        return self._rows('SELECT * FROM %s WHERE %s ORDER BY %s LIMIT ?' % (self.J, where, self.ID), p)

    def claim(self, job, now):
        """Take a job for this worker. False when another worker has it (compare-and-set on status/updated_at/lease)."""
        st = job['status']
        new = 'signed' if st == 'signed' else ('waiting' if st == 'waiting' else 'sending')
        return self.db.exec(
            'UPDATE %s SET status = ?, lease_until = ?, updated_at = ? WHERE %s = ? AND status = ? AND updated_at = ? AND lease_until = ?' % (self.J, self.ID),
            (new, now + LEASE, now, int(job['id']), st, int(job['updated_at']), int(job['lease_until']))) == 1

    def update(self, jid, f, now):
        sets, p = [], []
        for k, v in f.items():
            if k not in COLUMNS:
                raise ValueError('bad_column')
            sets.append(k + ' = ?')
            p.append(scrub.text(str(v)) if k == 'error' else v)
        sets.append('updated_at = ?')
        p += [now, int(jid)]
        # A signed document never becomes anything else, whichever answer comes last (webhook, poll, two workers).
        keep = " AND status <> 'signed'" if f.get('status', 'signed') != 'signed' else ''
        self.db.exec('UPDATE %s SET %s WHERE %s = ?%s' % (self.J, ', '.join(sets), self.ID, keep), p)

    def retry(self, shop, jid, now, body=None):
        """A person asks to send a job again (failed or pending only). body: the corrected document, only taken when the
        last one left nothing at Beep Tax. After a refusal the corrected document needs a new key; a document whose
        answer was lost keeps its key and body, so it is never signed twice."""
        j = self.get(shop, jid)
        if not j or j['status'] not in ('failed', 'pending') or j['error_code'] == 'old_accepted' or (j['error_code'] == 'build' and not body):
            return False
        try:
            payload = json.loads(j['payload'] or '{}')
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        gen = int(payload.get('_gen', 1) or 1)
        if body and (j['error_code'] in NEW_KEY + ('build',)):
            payload = dict(body)
            self.update(jid, {'reference': str(body['reference'])[:64]}, now)
        if j['error_code'] in NEW_KEY + ('build',):
            payload['_gen'] = gen + 1
        self.update(jid, {'status': 'pending', 'next_at': now, 'attempts': 0,
                          'sale_id': '' if j['error_code'] in NEW_KEY else j['sale_id'], 'error_code': '',
                          'error': '', 'payload': dumps(payload)}, now)
        self.set_state(shop, {'paused_until': 0})
        return True

    def list_for(self, shop, status, limit, offset):
        p = [shop]
        w = 'shop = ?'
        if status:
            w += ' AND status = ?'
            p.append(status)
        p += [max(1, min(200, int(limit))), max(0, int(offset))]
        cols = ', '.join(self.ID if c == 'id' else c for c in LIST_COLUMNS)
        return self._rows('SELECT %s FROM %s WHERE %s ORDER BY %s DESC LIMIT ? OFFSET ?' % (cols, self.J, w, self.ID), p)

    def counts(self, shop):
        out = {'pending': 0, 'sending': 0, 'waiting': 0, 'signed': 0, 'failed': 0}
        for r in self._rows('SELECT status, COUNT(*) AS n FROM %s WHERE shop = ? GROUP BY status' % self.J, (shop,)):
            out[str(r['status'])] = int(r['n'])
        return out

    def claim_event(self, event_id, now):
        """True the first time an event id is seen."""
        return self.db.insert_ignore('event', {'event_id': str(event_id)[:191], 'received_at': int(now)})

    def forget_events(self, before):
        self.db.exec('DELETE FROM %s WHERE received_at < ?' % self.E, (int(before),))

    def state(self, shop):
        r = self.db.rows('SELECT * FROM %s WHERE shop = ?' % self.S, (shop,))
        s = r[0] if r else {}
        return {'paused_until': int(s.get('paused_until') or 0), 'failures': int(s.get('failures') or 0),
                'problem': str(s.get('problem') or ''), 'last_ok_at': int(s.get('last_ok_at') or 0)}

    def set_state(self, shop, f):
        s = self.state(shop)
        s.update(f)
        self.db.upsert('state', 'shop', {'shop': shop, 'paused_until': int(s['paused_until']), 'failures': int(s['failures']),
                                         'problem': scrub.text(str(s['problem']))[:255], 'last_ok_at': int(s['last_ok_at'])})

    def key_changed(self, shop, now):
        """A new key was saved, or it works again: forget the pause and its problem, and send what waits now."""
        self.set_state(shop, {'paused_until': 0, 'failures': 0, 'problem': ''})
        self.db.exec("UPDATE %s SET next_at = ? WHERE shop = ? AND kind <> 'sms' AND status IN ('pending', 'waiting') AND error_code <> ''" % self.J,
                     (int(now), shop))

    def purge_shop(self, shop):
        self.db.exec('DELETE FROM %s WHERE shop = ?' % self.J, (shop,))
        self.db.exec('DELETE FROM %s WHERE shop = ?' % self.S, (shop,))
