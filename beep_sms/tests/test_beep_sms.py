# Beep SMS on a real Odoo database against the fake Beep SMS API (tests/erp/fake_sms.py; BEEP_SMS_FAKE_URL) and the
# fake Beep eTIMS API (BEEP_ETIMS_FAKE_URL). Run by tests/erp/run-odoo.sh.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. License LGPL-3.0 or later.

import json
import os
import urllib.request

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools import config

from odoo.addons.beep_etims.tests.test_beep_etims import BeepCase

SMS = os.environ.get('BEEP_SMS_FAKE_URL', '')


def sms_ctl(path, body=None, get=False):
    base = SMS.rsplit('/SMSApi', 1)[0]
    req = urllib.request.Request(base + path, data=None if get else json.dumps(body or {}).encode(), method='GET' if get else 'POST',
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 - the local fake only
        return json.loads(r.read() or b'{}')


@tagged('post_install', '-at_install', 'beep_etims')
class TestBeepSms(BeepCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not SMS:
            cls.skipTest(cls, 'BEEP_SMS_FAKE_URL not set')
        config['beep_sms_api_url'] = SMS
        cls.smscfg = cls.env['beep.sms.config'].create({'company_id': cls.company.id, 'api_key': 'smsKeyUmoja0001', 'sender_id': 'UMOJA',
                                                        'on_post': True, 'on_paid': True})
        cls.partner.write({'beep_sms_consent': True, 'mobile': '0700 000 012'})
        cls.nope = cls.env['res.partner'].create({'name': 'No SMS please', 'mobile': '0700000013'})

    def setUp(self):
        super().setUp()
        sms_ctl('/__control/reset')

    def sent(self):
        return sms_ctl('/__control/sent', get=True)['sent']

    def test_01_posted_and_paid_sms_with_consent_only(self):
        m = self.invoice()
        self.invoice(partner=self.nope)
        jobs = self.env['beep.etims.job'].sudo().search([('kind', '=', 'sms')])
        self.assertEqual(len(jobs), 1, 'no consent, no SMS')
        self.send()
        s = self.sent()
        self.assertEqual(len(s), 1)
        self.assertEqual(s[0]['to'], '254700000012')
        self.assertEqual(s[0]['sender'], 'UMOJA')
        self.assertIn(m.name, s[0]['msg'])
        self.assertIn('KES 1,160.00', s[0]['msg'])
        m._beep_sms_queue('posted')  # the same event again
        self.send()
        self.assertEqual(len(self.sent()), 1, 'one SMS per invoice and event')
        self.env['account.payment.register'].with_context(active_model='account.move', active_ids=m.ids).create(
            {'payment_date': fields.Date.today()})._create_payments()
        self.assertEqual(m.payment_state in ('paid', 'in_payment'), True)
        self.send()
        s = self.sent()
        self.assertEqual(len(s), 2)
        self.assertIn('we received your payment', s[1]['msg'])

    def test_02_markup_is_plain_text(self):
        self.smscfg.tpl_post = '<b>{company}</b>: invoice {invoice} <script>x</script>'
        self.invoice()
        self.send()
        msg = self.sent()[0]['msg']
        self.assertNotIn('<', msg)
        self.assertIn('Umoja Traders: invoice', msg)

    def test_03_odoo_sms_through_beep(self):
        self.smscfg.route_odoo_sms = True
        s = self.env['sms.sms'].create({'number': '+254700000012', 'body': 'Your order is ready', 'partner_id': self.partner.id})
        s.mail_message_id = False
        self.env['sms.sms'].browse(s.ids).with_company(self.company).send(unlink_sent=False)
        self.assertIn('Your order is ready', [x['msg'] for x in self.sent()])
        bad = self.env['sms.sms'].create({'number': '12', 'body': 'x'})
        bad.with_company(self.company).send(unlink_sent=False, unlink_failed=False)
        self.assertEqual(bad.state, 'error')

    def test_04_key_is_hidden(self):
        clerk = self.env['res.users'].create({'name': 'Clerk2', 'login': 'clerk_sms', 'company_id': self.company.id,
                                              'company_ids': [Command.set(self.company.ids)],
                                              'groups_id': [Command.set([self.env.ref('account.group_account_invoice').id])]})
        with self.assertRaises(AccessError):
            self.smscfg.with_user(clerk).read(['sender_id'])
        self.assertNotIn('smsKeyUmoja0001', self.smscfg.sudo().api_key_sealed)
