# Beep Tax on a real Odoo database, against the connectors' fake Beep Tax API (beep-etims-connectors
# fake-api/server.php, checked against the API's OpenAPI contract). Run by tests/erp/run-odoo.sh, which starts the
# fake and passes its address in BEEP_ETIMS_FAKE_URL (the API address can only be changed by the server's
# configuration, never by a settings page). Without BEEP_ETIMS_FAKE_URL these tests are skipped.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. License LGPL-3.0 or later.

import json
import os
import time
import urllib.request

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, tagged
from odoo.tools import config, mute_logger

from ..beep_core import webhook
from ..models import secret

FAKE = os.environ.get('BEEP_ETIMS_FAKE_URL', '')
KEY = 'bt_test_' + '0d' * 24


def control(path, body=None):
    req = urllib.request.Request(FAKE + '/__control/' + path, data=json.dumps(body or {}).encode(), method='POST' if path != 'stats' else 'GET',
                                 headers={'Content-Type': 'application/json', 'X-Fake-Control': '1'})
    with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 - the local fake only
        return json.loads(r.read() or b'{}')


def api(path, body, key=KEY):
    req = urllib.request.Request(FAKE + path, data=json.dumps(body).encode(), method='POST',
                                 headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key})
    with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310
        return json.loads(r.read() or b'{}')


class BeepCase(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not FAKE:
            cls.skipTest(cls, 'BEEP_ETIMS_FAKE_URL not set')
        config['beep_etims_api_url'] = FAKE
        kes = cls.env.ref('base.KES')
        kes.active = True
        cls.company = cls.env['res.company'].create({'name': 'Umoja Traders', 'currency_id': kes.id})
        cls.env.user.company_ids |= cls.company
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=[cls.company.id]))
        cls.env['account.chart.template'].try_loading('generic_coa', company=cls.company, install_demo=False)
        cls.company.currency_id = kes  # the generic chart brings USD
        Tax = cls.env['account.tax']
        cls.vat16 = Tax.create({'name': 'VAT 16% (test)', 'amount': 16, 'amount_type': 'percent', 'type_tax_use': 'sale', 'company_id': cls.company.id})
        incl = {'price_include_override': 'tax_included'} if 'price_include_override' in Tax._fields else {'price_include': True}  # 18.0 / 17.0
        cls.vat16_inc = Tax.create(dict({'name': 'VAT 16% incl (test)', 'amount': 16, 'amount_type': 'percent',
                                         'type_tax_use': 'sale', 'company_id': cls.company.id}, **incl))
        cls.vat8 = Tax.create({'name': 'VAT 8% (test)', 'amount': 8, 'amount_type': 'percent', 'type_tax_use': 'sale', 'company_id': cls.company.id})
        cls.zero = Tax.create({'name': 'Zero (test)', 'amount': 0, 'amount_type': 'percent', 'type_tax_use': 'sale', 'company_id': cls.company.id})
        cls.exempt = Tax.create({'name': 'Exempt (test)', 'amount': 0, 'amount_type': 'percent', 'type_tax_use': 'sale',
                                 'company_id': cls.company.id, 'beep_tax_type': 'A'})
        cls.mug = cls.env['product.product'].create({'name': 'Mug', 'default_code': 'MUG', 'list_price': 500, 'beep_item_class': '10101501'})
        cls.flour = cls.env['product.product'].create({'name': 'Unga 2kg', 'default_code': 'FLOUR 2KG', 'list_price': 210})
        cls.service = cls.env['product.product'].create({'name': 'Delivery', 'type': 'service', 'list_price': 300})
        cls.partner = cls.env['res.partner'].create({'name': 'Kilima Farmers Group', 'is_company': True, 'vat': 'P000000000A',
                                                     'phone': '0700 000 012', 'company_id': False})
        cls.cfg = cls.env['beep.etims.config'].create({'company_id': cls.company.id, 'enabled': True, 'api_key': KEY,
                                                       'buyer_details': 'pin_name'})

    def setUp(self):
        super().setUp()
        control('reset')
        control('api', {'state': 'up'})
        self.env['beep.etims.job'].sudo().search([]).unlink()
        self.env.cr.execute('DELETE FROM beep_etims_state')

    # ---- helpers ----
    def invoice(self, lines=None, partner=None, post=True, move_type='out_invoice'):
        lines = lines or [(self.mug, 2, 500, self.vat16)]
        m = self.env['account.move'].with_company(self.company).create({
            'move_type': move_type, 'partner_id': (partner or self.partner).id, 'company_id': self.company.id,
            'currency_id': self.company.currency_id.id,
            'invoice_line_ids': [Command.create({'product_id': p.id, 'quantity': q, 'price_unit': u, 'tax_ids': [Command.set(t.ids if t else [])]})
                                 for p, q, u, t in lines]})
        if post:
            m.action_post()
        return m

    def send(self):
        return self.env['beep.etims.job'].sudo()._cron_send(seconds=30)

    def job(self, move):
        return self.env['beep.etims.job'].sudo().search([('move_id', '=', move.id)], order='id desc', limit=1)

    def due_now(self):
        self.env.cr.execute('UPDATE beep_etims_job SET next_at = 0')
        self.env.cr.execute('UPDATE beep_etims_state SET paused_until = 0')
        self.env['beep.etims.job'].invalidate_model()


@tagged('post_install', '-at_install', 'beep_etims')
class TestBeepEtims(BeepCase):

    def test_01_post_signs_with_receipt_on_pdf(self):
        m = self.invoice([(self.mug, 2, 500, self.vat16), (self.service, 1, 300, self.vat16)])
        self.assertEqual(m.beep_etims_state, 'pending', m.beep_etims_error)
        self.assertEqual(self.job(m).status, 'pending', 'posting only queues: nothing waits for Beep')
        done = self.send()
        self.assertEqual(done['signed'], 1)
        m.invalidate_recordset()
        self.assertEqual(m.beep_etims_state, 'signed')
        self.assertTrue(m.beep_kra_invoice_no)
        body = json.loads(self.job(m).sudo().payload)
        self.assertEqual(body['reference'], m.name)
        self.assertEqual(body['customer'], {'tax_id': 'P000000000A', 'name': 'Kilima Farmers Group'})
        self.assertEqual(sum(round(float(x['quantity']) * float(x['unit_price']) * 100) for x in body['lines']), round(m.amount_total * 100))
        self.assertEqual({x['sku'] for x in body['lines']}, {'MUG-B', 'ID-%d-B' % self.service.id})
        self.assertEqual([x.get('class_code') for x in body['lines'] if x['sku'] == 'MUG-B'], ['10101501'])
        html = self.env['ir.actions.report']._render_qweb_html('account.account_invoices', m.ids)[0].decode()
        self.assertIn('KRA invoice number', html)
        self.assertIn(m.beep_kra_invoice_no, html)
        self.assertIn('TEST receipt: not a tax invoice', html)
        self.assertIn('data:image/png;base64,', html)
        self.assertIn('https://etims-sbx.kra.go.ke/', html)

    def test_02_never_signed_twice(self):
        m = self.invoice()
        m._beep_etims_enqueue()  # a second "posted" event
        self.assertEqual(self.env['beep.etims.job'].sudo().search_count([('move_id', '=', m.id)]), 1)
        self.send()
        # The answer is lost after Beep stored it: sent again with the same key, replayed, never a second sale.
        self.env.cr.execute("UPDATE beep_etims_job SET status = 'pending', next_at = 0, sale_id = '', receipt = '', pushed = 0 WHERE move_id = %s", (m.id,))
        self.env['beep.etims.job'].invalidate_model()
        self.send()
        st = control('stats')
        self.assertEqual(st['invoices'], 1)
        self.assertEqual(st['replays'], 1)
        self.assertEqual(self.job(m).status, 'signed')

    def test_03_kra_down_then_polled(self):
        control('kra', {'state': 'down'})
        m = self.invoice()
        self.send()
        j = self.job(m)
        self.assertEqual(j.status, 'waiting')
        self.assertTrue(j.sale_id, 'taken by Beep, waiting for KRA')
        self.assertFalse(j.invoice_no)
        m.invalidate_recordset()
        self.assertNotEqual(m.beep_etims_state, 'signed')
        control('flush')
        self.due_now()
        self.send()
        self.assertEqual(self.job(m).status, 'signed')

    def test_04_outage_keeps_order_and_backs_off(self):
        control('api', {'state': 'error500'})
        moves = [self.invoice() for _ in range(3)]
        r = self.send()
        self.assertEqual(r['signed'], 0)
        self.assertEqual(r.get('stop'), 1, 'one failure pauses the company: the backlog is not hammered')
        self.assertEqual(set(self.env['beep.etims.job'].sudo().search([]).mapped('status')), {'pending'})
        control('api', {'state': 'up'})
        self.due_now()
        self.send()
        nos = [int(self.job(x).invoice_no) for x in moves]
        self.assertEqual(nos, sorted(nos), 'oldest first after an outage')
        control('api', {'state': 'ratelimit'})
        m = self.invoice()
        self.send()
        j = self.job(m)
        self.assertEqual(j.error_code, 'rate_limited')
        self.assertGreaterEqual(float(j.next_at) - time.time(), 6, 'Retry-After honoured')

    def test_05_credit_note_after_its_sale(self):
        m = self.invoice([(self.mug, 3, 500, self.vat16)])
        wiz = self.env['account.move.reversal'].with_context(active_model='account.move', active_ids=m.ids).create(
            {'journal_id': m.journal_id.id, 'reason': 'one broken', 'date': m.invoice_date})
        res = wiz.refund_moves()
        r = self.env['account.move'].browse(res['res_id'])
        r.invoice_line_ids.write({'quantity': 1})
        r.beep_credit_reason = 'damaged'
        r.action_post()
        self.send()  # the sale first, then (same run) the credit note
        self.send()
        jr = self.job(r)
        self.assertEqual(jr.kind, 'credit')
        self.assertEqual(jr.status, 'signed', jr.error)
        body = json.loads(jr.sudo().payload)
        self.assertEqual(body['reason'], 'damaged')
        self.assertEqual(body['lines'], [{'sku': 'MUG-B', 'quantity': '1', 'unit_price': '580.00'}])
        self.assertEqual(control('stats')['credits'], 1)

    def test_06_signed_invoice_cannot_be_reset(self):
        m = self.invoice()
        with self.assertRaises(UserError):
            m.button_draft()  # queued: it may be signed any moment
        self.send()
        with self.assertRaises(UserError):
            m.button_draft()
        with self.assertRaises(UserError):
            m.button_cancel()

    def test_07_refused_before_numbering_then_fixed(self):
        control('fault', {'fault': 'refuse'})
        m = self.invoice()
        self.send()
        j = self.job(m)
        self.assertEqual(j.status, 'failed')
        self.assertEqual(j.error_code, 'rejected')
        m.invalidate_recordset()
        self.assertEqual(m.beep_etims_state, 'failed')
        self.assertIn('refused', m.beep_etims_error)
        m.action_beep_etims_retry()
        self.send()
        self.assertEqual(self.job(m).status, 'signed', 'a new Idempotency-Key, the same reference')
        self.assertEqual(control('stats')['invoices'], 2)

    def test_08_reset_after_nothing_at_beep_is_a_new_version(self):
        control('fault', {'fault': 'refuse'})
        m = self.invoice()
        self.send()
        m.button_draft()  # allowed: Beep refused it before numbering
        m.invoice_line_ids[0].quantity = 5
        m.action_post()
        self.send()
        jobs = self.env['beep.etims.job'].sudo().search([('move_id', '=', m.id)], order='id')
        self.assertEqual(len(jobs), 2)
        self.assertTrue(jobs[1].idem_key.endswith('-v2-paid'))
        self.assertEqual(jobs[1].status, 'signed')

    def test_09_tax_types(self):
        waits = self.invoice([(self.service, 1, 100, self.zero)])   # nobody has said yet why a line has no tax
        self.assertEqual(waits.beep_etims_state, 'failed')
        self.assertIn('lines without tax', waits.beep_etims_error)
        self.cfg.zero_rate = 'C'
        m = self.invoice([(self.mug, 1, 100, self.vat16), (self.flour, 1, 100, self.vat8), (self.service, 1, 100, self.zero),
                          (self.mug, 1, 100, self.exempt), (self.mug, 1, 116, self.vat16_inc)])
        body = json.loads(self.job(m).sudo().payload)
        got = sorted((x['sku'], x['tax'], x['unit_price']) for x in body['lines'])
        self.assertEqual(got, sorted([('MUG-B', 'standard', '116.00'), ('MUG-B', 'standard', '116.00'), (self._flour_sku('E'), 'reduced', '108.00'),
                                      ('ID-%d-C' % self.service.id, 'zero', '100.00'), ('MUG-A', 'exempt', '100.00')]))

    def _flour_sku(self, letter):
        from ..beep_core import sku
        return sku.of('FLOUR 2KG', str(self.flour.id)) + '-' + letter

    def test_10_other_currency_goes_with_its_rate(self):
        usd = self.env.ref('base.USD')
        usd.active = True
        self.env['res.currency.rate'].create({'currency_id': usd.id, 'company_id': self.company.id, 'name': '2020-01-01', 'rate': 1 / 129.5})
        m = self.env['account.move'].with_company(self.company).create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id, 'currency_id': usd.id,
            'invoice_line_ids': [Command.create({'product_id': self.mug.id, 'quantity': 1, 'price_unit': 5, 'tax_ids': [Command.set(self.vat16.ids)]})]})
        m.action_post()
        self.assertEqual(m.beep_etims_state, 'pending', m.beep_etims_error)
        body = json.loads(self.job(m).sudo().payload)
        self.assertEqual((body['currency'], body['exchange_rate']), ('USD', '129.5'))

    def test_10b_corrected_credit_note_is_sent(self):
        m = self.invoice([(self.mug, 1, 1000, self.vat16)])
        bad = self.env['account.tax'].create({'name': 'VAT 14% (test)', 'amount': 14, 'amount_type': 'percent', 'type_tax_use': 'sale', 'company_id': self.company.id})
        r = self.env['account.move'].browse(self.env['account.move.reversal'].with_context(active_model='account.move', active_ids=m.ids).create(
            {'journal_id': m.journal_id.id, 'date': m.invoice_date}).refund_moves()['res_id'])
        r.invoice_line_ids.write({'tax_ids': [Command.set(bad.ids)]})
        r.action_post()
        self.assertEqual(r.beep_etims_state, 'failed')
        r.button_draft()
        r.invoice_line_ids.write({'tax_ids': [Command.set(self.vat16.ids)]})
        r.action_post()
        self.assertEqual(r.beep_etims_state, 'pending', r.beep_etims_error)
        self.send()
        self.send()
        self.assertEqual(self.job(r).status, 'signed', self.job(r).error)

    def test_11_settings_validation_and_key_storage(self):
        with self.assertRaises(ValidationError):
            self.cfg.api_key = 'sk_live_not_beep'
        sealed = self.cfg.sudo().api_key_sealed
        self.assertTrue(sealed and KEY not in sealed, 'the key is kept encrypted')
        self.assertEqual(secret.unseal(self.env, sealed), KEY)
        self.assertEqual(self.cfg.api_key, False, 'the key is never shown again')
        self.assertTrue(self.cfg.api_key_hint.startswith('bt_test_…'))
        with self.assertRaises(ValidationError):
            self.cfg.item_class = '123'
        self.env.cr.execute('SELECT 1 FROM ir_config_parameter WHERE value LIKE %s', ('%' + KEY + '%',))
        self.assertFalse(self.env.cr.fetchall())

    def test_12_test_connection(self):
        self.cfg.action_test_connection()
        self.assertTrue(self.cfg.beep_account.isdigit())
        self.assertIn('Umoja Traders', self.cfg.status_text)


    def test_13_change_to_beep_tax(self):
        """A document queued before 2.0.0 is written again for Beep Tax; nothing goes out until the new key is saved."""
        self.cfg.sudo().write({'api_key_sealed': secret.seal(self.env, 'etk_live_' + 'A' * 40)})
        m = self.invoice()
        old = {'reference': m.name, 'payment_type': 'bank_check', 'lines': [{'sku': 'MUG-B', 'quantity': '2', 'unit_price': '580.00', 'name': 'Mug', 'tax_type': 'B'}],
               'metadata': {'source': 'odoo', 'order_id': str(m.id)}}
        self.job(m).sudo().payload = json.dumps(old, separators=(',', ':'))
        taken = self.invoice()
        self.job(taken).sudo().write({'status': 'waiting', 'sale_id': 'sal_01J0000000000000000000', 'payload': json.dumps(dict(old, reference=taken.name), separators=(',', ':'))})
        self.env.flush_all()
        self.send()
        self.env.invalidate_all()
        j = self.job(m)
        self.assertEqual((j.status, j.error_code, json.loads(j.sudo().payload)['payment_method']), ('pending', 'not_configured', 'cheque'))
        self.assertEqual((self.job(taken).status, self.job(taken).error_code, taken.beep_etims_state), ('failed', 'old_accepted', 'failed'))
        with self.assertRaises(UserError):
            taken.button_draft()  # the old service had it: it may be signed
        self.assertIn('Beep Tax key', self.cfg.problem_text)
        self.assertEqual(control('stats')['posts'], 0)
        self.cfg.api_key = KEY  # everything waiting is due at once
        self.env.flush_all()
        self.send()
        self.env.invalidate_all()
        self.assertEqual((self.job(m).status, self.job(taken).status), ('signed', 'failed'))
        self.assertFalse(self.cfg.problem_text)


@tagged('post_install', '-at_install', 'beep_etims')
class TestBeepEtimsWebhook(BeepCase):
    """Webhook deliveries, signed (and forged, replayed, for another account): over HTTP to the running Odoo."""

    SECRET = 'whsec_' + 'a' * 48

    def setUp(self):
        super().setUp()
        self.cfg.sudo().write({'webhook_secret_sealed': secret.seal(self.env, self.SECRET), 'beep_account': ''})
        self.url = '/beep_etims/webhook/' + self.cfg.webhook_token

    def post(self, body, sig=None, url=None):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        return self.url_open(url or self.url, data=raw, headers={'Content-Type': 'application/json',
                                                                 webhook.HEADER: sig if sig is not None else webhook.sign(self.SECRET, raw, int(time.time()))})

    def waiting(self):
        control('kra', {'state': 'down'})
        m = self.invoice()
        self.send()
        j = self.job(m)
        self.assertEqual(j.status, 'waiting')
        return m, j

    def event(self, j, typ='document.signed', eid='evt_test0001', account=None):
        control('flush')
        doc = next(d for d in control('docs')['data'] if d['id'] == j.sale_id) if FAKE else {}
        return {'event': typ, 'id': eid, 'created': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'account_id': account or 7001, 'data': doc}

    def test_01_signed_event(self):
        m, j = self.waiting()
        ev = self.event(j)
        r = self.post(ev)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.text, 'signed')
        j.invalidate_recordset()
        self.assertEqual(j.status, 'signed')
        r = self.post(ev)  # the same delivery again
        self.assertEqual(r.text, 'already')

    @mute_logger('odoo.addons.beep_etims.controllers.main')
    def test_02_forged_and_stale(self):
        m, j = self.waiting()
        ev = self.event(j, eid='evt_forged01')
        raw = json.dumps(ev).encode()
        self.assertEqual(self.post(raw, sig=webhook.sign('whsec_' + 'b' * 48, raw, int(time.time()))).status_code, 401)
        self.assertEqual(self.post(raw, sig=webhook.sign(self.SECRET, raw, int(time.time()) - 400)).status_code, 401, 'too old: a replay')
        self.assertEqual(self.post(raw, sig='').status_code, 401)
        self.assertEqual(self.post(raw, url='/beep_etims/webhook/' + 'x' * 43).status_code, 404)
        tampered = json.loads(raw)
        tampered['data']['fiscal']['number'] = '999999'
        self.assertEqual(self.post(json.dumps(tampered).encode(), sig=webhook.sign(self.SECRET, raw, int(time.time()))).status_code, 401)
        j.invalidate_recordset()
        self.assertEqual(j.status, 'waiting')

    def test_03_other_account_and_unsigned_document(self):
        m, j = self.waiting()
        self.cfg.sudo().beep_account = '7001'
        self.assertEqual(self.post(self.event(j, eid='evt_other001', account=7002)).status_code, 403)
        ev = self.event(j, eid='evt_nosig001', account=7001)
        ev['data']['fiscal']['number'] = None  # "signed" without a KRA number is never a signature
        r = self.post(ev)
        self.assertEqual(r.text, 'ignored')
        j.invalidate_recordset()
        self.assertEqual(j.status, 'waiting')

    def test_04_fake_delivers_to_odoo(self):
        m, j = self.waiting()
        port = config['http_port']
        ep = api('/api/v1/webhooks', {'url': 'http://127.0.0.1:%s%s' % (port, self.url), 'events': ['document.signed']})
        self.cfg.sudo().webhook_secret_sealed = secret.seal(self.env, ep['secret'])
        control('flush')
        self.env.cr.flush()
        delivered = control('deliver')['delivered']
        self.assertGreaterEqual(delivered, 1)
        j.invalidate_recordset()
        self.assertEqual(j.status, 'signed')


    def test_05_large_body_and_garbage(self):
        big = b'{"id": "evt_big00001", "event": "document.signed", "pad": "' + b'x' * (1024 * 1024) + b'"}'
        self.assertEqual(self.post(big).status_code, 413)
        self.assertEqual(self.post(b'not json at all').status_code, 400)
        self.assertNotEqual(self.url_open(self.url).status_code, 200, 'POST only')

@tagged('post_install', '-at_install', 'beep_etims')
class TestBeepEtimsAccess(BeepCase):
    """A billing user (no accounting manager rights) and a portal user try to read the key and change the settings."""

    def setUp(self):
        super().setUp()
        self.clerk = self.env['res.users'].create({'name': 'Clerk', 'login': 'clerk_beep', 'password': 'clerk_beep_pw_1',
                                                   'company_id': self.company.id, 'company_ids': [Command.set(self.company.ids)],
                                                   'groups_id': [Command.set([self.env.ref('account.group_account_invoice').id])]})
        self.portal = self.env['res.users'].create({'name': 'Portal', 'login': 'portal_beep', 'password': 'portal_beep_pw_1',
                                                    'groups_id': [Command.set([self.env.ref('base.group_portal').id])]})

    def test_00_receipt_and_state_only_from_beep(self):
        m = self.invoice()
        self.send()
        m.invalidate_recordset()
        number, clerk = m.beep_kra_invoice_no, m.with_user(self.clerk)
        for vals in ({'state': 'draft'}, {'state': 'cancel'}, {'beep_kra_invoice_no': 'KRA-1'}, {'beep_etims_test': False}, {'beep_etims_state': 'signed'}, {'beep_etims_version': 9}):
            for ctx in ({}, {'beep_etims_internal': True}):
                with self.assertRaises(UserError):
                    clerk.with_context(**ctx).write(vals)
        self.assertEqual((m.state, m.beep_kra_invoice_no, m.beep_etims_state), ('posted', number, 'signed'))
        new = self.env['account.move'].with_user(self.clerk).with_company(self.company).with_context(default_beep_kra_invoice_no='KRA-2').create({
            'move_type': 'out_invoice', 'partner_id': self.partner.id, 'beep_kra_invoice_no': 'KRA-1', 'beep_etims_state': 'signed'})
        self.assertFalse(new.beep_kra_invoice_no or new.beep_etims_state)
        new.write({'ref': 'a clerk still edits a draft'})

    def test_01_orm(self):
        Cfg = self.env['beep.etims.config'].with_user(self.clerk)
        with self.assertRaises(AccessError):
            Cfg.search([]).read(['api_key_hint'])
        with self.assertRaises(AccessError):
            self.cfg.with_user(self.clerk).write({'api_key': 'bt_live_' + 'ab' * 24})
        mgr = self.env['res.users'].create({'name': 'Accountant', 'login': 'acct_beep', 'company_id': self.company.id,
                                            'company_ids': [Command.set(self.company.ids)],
                                            'groups_id': [Command.set([self.env.ref('account.group_account_manager').id])]})
        with self.assertRaises(AccessError):
            self.cfg.with_user(mgr).read(['api_key_sealed'])  # even an accountant never reads the key back
        self.assertFalse(self.cfg.with_user(mgr).read(['api_key'])[0]['api_key'])
        # the queue: readable by billing users, never writable, payloads hidden
        m = self.invoice()
        j = self.job(m).with_user(self.clerk)
        self.assertEqual(j.status, 'pending')
        with self.assertRaises(AccessError):
            j.write({'status': 'signed'})
        with self.assertRaises(AccessError):
            j.read(['payload'])

    def test_02_json_rpc_as_clerk(self):
        self.authenticate('clerk_beep', 'clerk_beep_pw_1')
        for method, args in (('search_read', [[], ['api_key_sealed', 'webhook_secret_sealed']]), ('write', [[self.cfg.id], {'enabled': False}]),
                             ('action_test_connection', [[self.cfg.id]])):
            r = self.url_open('/web/dataset/call_kw', data=json.dumps({'jsonrpc': '2.0', 'method': 'call', 'params': {
                'model': 'beep.etims.config', 'method': method, 'args': args, 'kwargs': {}}}), headers={'Content-Type': 'application/json'})
            self.assertIn('error', r.json(), method)
        self.assertTrue(self.cfg.enabled)

    def test_03_xss_in_customer_name_on_pdf(self):
        evil = self.env['res.partner'].create({'name': '<script>alert(1)</script><img src=x onerror=alert(2)>', 'vat': 'P000000000A', 'is_company': True})
        self.cfg.buyer_details = 'pin_name_phone'
        m = self.invoice(partner=evil)
        self.send()
        html = self.env['ir.actions.report']._render_qweb_html('account.account_invoices', m.ids)[0].decode()
        self.assertNotIn('<script>alert(1)', html)
        self.assertNotIn('onerror=alert(2)>', html)
        body = json.loads(self.job(m).sudo().payload)
        self.assertEqual(body['customer']['name'], 'alert(1)', 'markup never goes to KRA')

