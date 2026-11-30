# The address Beep eTIMS posts sale.* and credit_note.* events to: /beep_etims/webhook/<token>. The token (random,
# one per company) only says which company's secret to check: the proof is the Beep-Signature HMAC over the raw body
# (+-300 s), then the event id is claimed once (a replayed delivery changes nothing) and the event must name this
# company's Beep account. The document in the event is read exactly like an API answer: "signed" only with a KRA
# invoice number.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. License LGPL-3.0 or later.

import logging
import re
import time

from odoo import http
from odoo.http import request

from ..beep_core import webhook
from ..beep_core.store import JobStore
from ..beep_core.worker import Worker
from ..models.beep_etims_job import OdooAdapter, OdooPlatform

_logger = logging.getLogger(__name__)
_TOKEN = re.compile(r'^[A-Za-z0-9_\-]{32,64}$')
MAX_BODY = 1024 * 1024


def _answer(status, text):
    return request.make_response(text, headers=[('Content-Type', 'text/plain; charset=utf-8'), ('Cache-Control', 'no-store')], status=status)


class BeepEtimsWebhook(http.Controller):

    # readonly=False: Odoo 18 runs auth='none' routes on a read-only cursor by default (17 ignores the flag).
    @http.route('/beep_etims/webhook/<string:token>', type='http', auth='none', methods=['POST'], csrf=False, save_session=False,
                readonly=False)
    def webhook(self, token, **kw):
        if not _TOKEN.match(token or '') or not request.db:
            return _answer(404, 'not found')
        raw = request.httprequest.get_data(cache=False)
        if len(raw) > MAX_BODY:
            return _answer(413, 'too large')
        env = request.env(su=True)
        cfg = env['beep.etims.config'].search([('webhook_token', '=', token)], limit=1)
        if not cfg:
            return _answer(404, 'not found')
        bad = webhook.verify([cfg._webhook_secret()], request.httprequest.headers.get('Beep-Signature', ''), raw, int(time.time()))
        if bad:
            _logger.warning('Beep eTIMS webhook refused: %s', bad)
            return _answer(401, bad)
        ev = webhook.event(raw)
        if ev is None:
            return _answer(400, 'not an event')
        if cfg.beep_account and ev.get('account') and ev.get('account') != cfg.beep_account:
            return _answer(403, 'another account')
        if cfg.key_mode and ev.get('mode') and ev.get('mode') != cfg.key_mode:
            return _answer(200, 'ignored')
        store = JobStore(OdooAdapter(env))
        if not store.claim_event(ev['id'], int(time.time())):
            return _answer(200, 'already')
        platform = OdooPlatform(env, commit=False)
        did = Worker(store, platform).event(str(cfg.company_id.id), ev)
        platform.commit()
        return _answer(200, did)
