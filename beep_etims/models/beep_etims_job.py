# The queue (beep.etims.job), webhook replay protection (beep.etims.event) and the per-company circuit breaker
# (beep.etims.state), and the bridge between the shared core (beep_core: worker, store) and Odoo. The core runs its
# SQL through OdooAdapter: every value is a bound parameter, table and column names come only from the core.
#
# Posting an invoice only adds a row (in the same transaction, so a rolled-back post leaves nothing) and triggers the
# cron: Beep Tax is called after the commit, by the cron (every minute and on trigger), never while the user waits.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. License LGPL-3.0 or later.

import base64
import json
import logging
import threading
import time

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..beep_core import client as api_client, connector, receipt as rcpt, scrub, strings, view
from ..beep_core.store import JobStore
from ..beep_core.worker import Worker

_logger = logging.getLogger(__name__)

STATUSES = [('pending', 'Waiting to send'), ('sending', 'Sending'), ('waiting', 'Waiting for KRA'), ('signed', 'Signed'), ('failed', 'Needs attention')]
TABLES = {'job': 'beep_etims_job', 'event': 'beep_etims_event', 'state': 'beep_etims_state'}


class OdooAdapter:
    dialect = 'postgres'
    ID = 'id'

    def __init__(self, env):
        self.env = env
        self.cr = env.cr

    def table(self, t):
        return TABLES[t]

    @staticmethod
    def _q(sql):
        return sql.replace('?', '%s')

    def rows(self, sql, params=()):
        self.cr.execute(self._q(sql), tuple(params))
        return self.cr.dictfetchall()

    def exec(self, sql, params=()):
        self.cr.execute(self._q(sql), tuple(params))
        return self.cr.rowcount

    def insert_ignore(self, table, values):
        v = dict(values)
        if table == 'job':
            v['company_id'] = int(v['shop']) if str(v['shop']).isdigit() else None
            src = v['order_id'] if v['kind'] == 'sale' else v['source_id']
            v['move_id'] = int(src) if str(src).isdigit() else None
        v['create_date'] = v['write_date'] = fields.Datetime.now()
        cols = ', '.join(v)
        marks = ', '.join('%s' for _ in v)
        conflict = '(idem_key)' if table == 'job' else '(event_id)'
        self.cr.execute('INSERT INTO %s (%s) VALUES (%s) ON CONFLICT %s DO NOTHING' % (TABLES[table], cols, marks, conflict), tuple(v.values()))
        return self.cr.rowcount > 0

    def upsert(self, table, key, values):
        cols = ', '.join(values)
        marks = ', '.join('%s' for _ in values)
        upd = ', '.join('%s = EXCLUDED.%s' % (c, c) for c in values if c != key)
        self.cr.execute('INSERT INTO %s (%s) VALUES (%s) ON CONFLICT (%s) DO UPDATE SET %s' % (TABLES[table], cols, marks, key, upd), tuple(values.values()))


class OdooPlatform:
    """What the core's worker needs from Odoo (always run as superuser by the cron or the webhook)."""

    def __init__(self, env, commit=True):
        self.env = env
        self.do_commit = commit and not getattr(threading.current_thread(), 'testing', False)
        self._clients = {}

    def _config(self, shop):
        if not str(shop).isdigit():
            return self.env['beep.etims.config']
        return self.env['beep.etims.config'].sudo().search([('company_id', '=', int(shop))], limit=1)

    def client(self, shop):
        if shop not in self._clients:
            cfg = self._config(shop)
            self._clients[shop] = cfg._client() if cfg and cfg.enabled else None
        return self._clients[shop]

    def no_client(self, shop):
        cfg = self._config(shop)
        return 'set.key_old' if cfg and api_client.old_key(cfg._key()) else 'err.not_configured'

    def rebuild(self, job):
        """The document built again from its invoice as it is now; None when that invoice is not posted (any more)."""
        move, cfg = self._move(job), self._config(job['shop'])
        return move._beep_rebuild(cfg, job) if move and move.state == 'posted' and cfg else None

    def sms_client(self, shop):
        if 'beep.sms.config' not in self.env:
            return None
        cfg = self.env['beep.sms.config'].sudo().search([('company_id', '=', int(shop))], limit=1) if str(shop).isdigit() else None
        return cfg._client() if cfg else None

    def signed(self, job, rc):
        move = self._move(job)
        if not move:
            return True  # the invoice is gone; the receipt stays in the queue
        move.write({'beep_etims_state': 'signed', 'beep_kra_invoice_no': rc.get('invoice_no') or False,
                    'beep_etims_error': False, 'beep_etims_test': bool(rc.get('test'))})
        return True

    def changed(self, job):
        move = self._move(job)
        if move and job['kind'] in ('sale', 'credit'):
            st = job['status'] if job['status'] in ('pending', 'sending', 'waiting', 'signed', 'failed') else 'pending'
            move.write({'beep_etims_state': 'pending' if st == 'sending' else st,
                        'beep_etims_error': (job['error'] or False) if st == 'failed' else False})

    def _move(self, job):
        src = job['order_id'] if job['kind'] == 'sale' else job['source_id']
        if not str(src).isdigit():
            return None
        m = self.env['account.move'].sudo().browse(int(src)).exists()
        return m.with_context(beep_etims_internal=True) if m else None

    def log(self, level, message):
        getattr(_logger, 'warning' if level == 'warning' else ('error' if level == 'error' else 'info'))(scrub.text(message))

    def commit(self):
        self.env['beep.etims.job'].invalidate_model()
        self.env['account.move'].invalidate_model(['beep_etims_state', 'beep_kra_invoice_no', 'beep_etims_error'])
        if self.do_commit:
            self.env.cr.commit()


class BeepEtimsJob(models.Model):
    _name = 'beep.etims.job'
    _description = 'Beep Tax document'
    _order = 'id desc'
    _rec_name = 'reference'

    shop = fields.Char(required=True, readonly=True, index=True)
    company_id = fields.Many2one('res.company', readonly=True, index=True)
    move_id = fields.Many2one('account.move', 'Invoice', readonly=True, index=True, ondelete='set null')
    kind = fields.Selection([('sale', 'Invoice'), ('credit', 'Credit note'), ('sms', 'SMS')], required=True, readonly=True)
    source_id = fields.Char(readonly=True)
    order_id = fields.Char(readonly=True, index=True)
    reference = fields.Char(readonly=True, index=True)
    idem_key = fields.Char(required=True, readonly=True)
    payload = fields.Text(readonly=True, groups='base.group_system')
    status = fields.Selection(STATUSES, required=True, default='pending', readonly=True, index=True)
    attempts = fields.Integer(readonly=True)
    next_at = fields.Float(digits=(16, 0), readonly=True)
    lease_until = fields.Float(digits=(16, 0), readonly=True)
    sale_id = fields.Char('Beep document', readonly=True, index=True)
    invoice_no = fields.Char('KRA invoice number', readonly=True)
    receipt = fields.Text(readonly=True)
    pushed = fields.Integer(readonly=True)
    error_code = fields.Char(readonly=True)
    error = fields.Text('Problem', readonly=True)
    created_at = fields.Float(digits=(16, 0), readonly=True)
    updated_at = fields.Float(digits=(16, 0), readonly=True)

    _sql_constraints = [('idem_key_uniq', 'unique(idem_key)', 'This document is already queued.')]

    def _store(self):
        return JobStore(OdooAdapter(self.env))

    @api.model
    def _cron_send(self, seconds=45, limit=500):
        platform = OdooPlatform(self.env)
        store = JobStore(OdooAdapter(self.env))
        worker = Worker(store, platform)
        done = worker.run('', limit, seconds)
        platform.commit()
        if store.due('', int(time.time()), 1):
            self.env.ref('beep_etims.ir_cron_beep_etims_send')._trigger()
        return done

    @api.model
    def _cron_clean(self):
        self._store().forget_events(int(time.time()) - 35 * 86400)

    def action_retry(self):
        """Send again (a person, from the list or the invoice): only failed or waiting ones; never a new document."""
        if not (self.env.user.has_group('account.group_account_invoice') or self.env.user.has_group('base.group_system')):
            raise UserError(strings.t('erp.not_allowed'))
        store = self.sudo()._store()
        for j in self.sudo():
            cfg = self.env['beep.etims.config'].sudo().search([('company_id', '=', j.company_id.id)], limit=1)
            if j.company_id not in self.env.user.company_ids:
                continue
            connector.retry(store, j.shop, j.id, cfg._settings() if cfg else {}, 'odoo', int(time.time()), OdooPlatform(self.env).rebuild)
        self.env['beep.etims.job'].invalidate_model()
        self.env.ref('beep_etims.ir_cron_beep_etims_send')._trigger()
        return True

    def _html(self, lang='en', admin=False):
        self.ensure_one()
        qr = ''
        try:
            rc = json.loads(self.receipt or '{}')
        except ValueError:
            rc = {}
        url = rcpt.safe_url(str(rc.get('qr_url') or '')) if isinstance(rc, dict) else ''
        if self.status == 'signed' and url:
            qr = _qr_png(self.env, url)
        return view.block({'kind': self.kind, 'status': self.status, 'receipt': self.receipt, 'error': self.error}, lang, qr, admin)


def _qr_png(env, url):
    """The QR picture of the checked KRA link: Odoo's own barcode service, else the qrcode package (an Odoo requirement;
    Odoo 18 with reportlab 4 installed by pip lacks the renderer the barcode service needs), else none (the link is still
    printed)."""
    try:
        png = env['ir.actions.report'].barcode('QR', url, width=220, height=220)
    except Exception:  # noqa: BLE001 - a missing renderer must never break the invoice PDF
        try:
            import io

            import qrcode
            buf = io.BytesIO()
            qrcode.make(url, border=2).save(buf, format='PNG')
            png = buf.getvalue()
        except Exception:  # noqa: BLE001
            _logger.info('No QR renderer: the KRA link is printed without its picture')
            return ''
    return 'data:image/png;base64,' + base64.b64encode(png).decode()


class BeepEtimsEvent(models.Model):
    _name = 'beep.etims.event'
    _description = 'Beep Tax webhook event (replay protection)'
    event_id = fields.Char(required=True, index=True)
    received_at = fields.Float(digits=(16, 0))
    _sql_constraints = [('event_uniq', 'unique(event_id)', 'Event already received.')]


class BeepEtimsState(models.Model):
    _name = 'beep.etims.state'
    _description = 'Beep Tax connection state per company'
    _rec_name = 'shop'
    shop = fields.Char(required=True, index=True)
    paused_until = fields.Float(digits=(16, 0))
    failures = fields.Integer()
    problem = fields.Char()
    last_ok_at = fields.Float(digits=(16, 0))
    _sql_constraints = [('shop_uniq', 'unique(shop)', 'One state per company.')]
