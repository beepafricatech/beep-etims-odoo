# Stress on a real Odoo: 1,000 posted invoices and 100 credit notes sent through a faulty network (tests/erp/
# fault_proxy.py: 429, 503, slow answers, answers lost after Beep stored the document, 502s) with KRA away for a while.
# Every document must end signed exactly once, KRA numbers gap-free. Runs only with BEEP_ETIMS_STRESS_URL (STRESS=1
# tests/erp/run-odoo.sh); the queue's back-off waits are skipped by moving next_at between rounds (a fault stops a
# round for the company, as after a real outage, so a round sends a few documents).
#
# Copyright (C) 2026 Beep Africa Technologies Limited. License LGPL-3.0 or later.

import json
import os
import time

from odoo import Command
from odoo.tests import tagged
from odoo.tools import config

from .test_beep_etims import BeepCase, api, control

PROXY = os.environ.get('BEEP_ETIMS_STRESS_URL', '')
N, NC = int(os.environ.get('BEEP_STRESS_N', '1000')), 100


@tagged('post_install', '-at_install', 'beep_etims')
class TestBeepEtimsStress(BeepCase):

    def test_stress(self):
        if not PROXY:
            self.skipTest('BEEP_ETIMS_STRESS_URL not set')
        t0 = time.time()
        moves = self.env['account.move']
        vals = [{'move_type': 'out_invoice', 'partner_id': self.partner.id, 'company_id': self.company.id, 'currency_id': self.company.currency_id.id,
                 'invoice_line_ids': [Command.create({'product_id': self.mug.id, 'quantity': 3, 'price_unit': 333.33, 'tax_ids': [Command.set(self.vat16.ids)]}),
                                      Command.create({'product_id': self.flour.id, 'quantity': 1.5, 'price_unit': 100 + n % 50, 'tax_ids': [Command.set(self.zero.ids)]})]}
                for n in range(N)]
        for i in range(0, N, 100):
            m = self.env['account.move'].with_company(self.company).create(vals[i:i + 100])
            m.action_post()
            moves |= m
            if i == 0:
                self.env.cr.execute('ANALYZE account_move_line')  # fresh tables: give the planner statistics
        posted = time.time() - t0
        self.env.cr.execute('ANALYZE account_move_line')
        self.env.cr.execute('ANALYZE account_move')
        # Credit notes of the first 100 invoices, made like the reversal wizard makes them but without reconciling them
        # (reconciling 100 credit notes against 1,000 open invoices of one customer is Odoo's work, not ours).
        rvals = [{'move_type': 'out_refund', 'partner_id': self.partner.id, 'company_id': self.company.id, 'currency_id': self.company.currency_id.id,
                  'reversed_entry_id': m.id, 'beep_credit_reason': 'refund',
                  'invoice_line_ids': [Command.create({'product_id': self.mug.id, 'quantity': 1, 'price_unit': 333.33, 'tax_ids': [Command.set(self.vat16.ids)]})]}
                 for m in moves[:NC]]
        refunds = self.env['account.move'].with_company(self.company).create(rvals)
        refunds.action_post()
        self.env.cr.execute('ANALYZE beep_etims_job')
        config['beep_etims_api_url'] = PROXY
        t1 = time.time()
        rounds = 0
        try:
            while rounds < 2000 and time.time() - t1 < 1800:
                rounds += 1
                if rounds == 3:
                    api('/v1/test/kra', {'state': 'down'})
                if rounds == 8:
                    api('/v1/test/kra', {'state': 'up'})
                self.env['beep.etims.job'].sudo()._cron_send(seconds=60, limit=2000)
                self.env.cr.execute("SELECT count(*) FROM beep_etims_job WHERE status <> 'signed'")
                left = self.env.cr.fetchone()[0]
                if not left:
                    break
                self.due_now()
        finally:
            config['beep_etims_api_url'] = os.environ['BEEP_ETIMS_FAKE_URL']
        st = control('stats')
        self.env.cr.execute("SELECT status, count(*) FROM beep_etims_job GROUP BY status")
        counts = dict(self.env.cr.fetchall())
        self.env.cr.execute("SELECT invoice_no FROM beep_etims_job WHERE status = 'signed'")
        nos = [int(r[0]) for r in self.env.cr.fetchall()]
        faults = json.loads(__import__('urllib.request').request.urlopen(PROXY + '/__proxy/stats', timeout=10).read())  # noqa: S310
        report = {'invoices': N, 'credit_notes': NC, 'post_s': round(posted, 1), 'send_s': round(time.time() - t1, 1), 'rounds': rounds,
                  'counts': counts, 'fake': st, 'faults': faults}
        print('BEEP-STRESS ' + json.dumps(report))
        self.assertEqual(counts, {'signed': N + NC}, report)
        self.assertEqual((st['sales'], st['credits'], st['distinct_refs'], st['max_invoice']), (N, NC, N + NC, N + NC), report)
        self.assertEqual(len(set(nos)), N + NC)
        self.assertGreater(faults['lost'], 0)
        moves.invalidate_recordset()
        self.assertEqual(set(moves.mapped('beep_etims_state')), {'signed'})
