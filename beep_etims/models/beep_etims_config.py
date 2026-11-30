# Beep eTIMS settings, one record per company (Accounting > Configuration > Beep eTIMS). Only accounting managers
# and administrators can open them (security/ir.model.access.csv); the API key and the webhook secret are write-only
# for them and kept encrypted in fields only administrators can read (models/secret.py). The API address is fixed in
# code: only the server's configuration file can change it (option beep_etims_api_url, for a local test service).
#
# Copyright (C) 2026 Beep Africa Technologies Limited. License LGPL-3.0 or later.

import secrets as pysecrets
import time

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import config as odoo_config

from ..beep_core import client as api_client, keys, sale_builder, strings
from . import secret

LETTERS = [('A', 'A: exempt'), ('B', 'B: VAT 16%'), ('C', 'C: zero-rated'), ('D', 'D: non-VAT'), ('E', 'E: VAT 8%')]
PAYMENT_TYPES = [('credit', 'Credit (invoice on account)'), ('cash', 'Cash'), ('cash_credit', 'Cash and credit'),
                 ('bank_check', 'Cheque'), ('card', 'Card'), ('mobile_money', 'Mobile money (M-PESA)'),
                 ('other', 'Other (e.g. bank transfer)')]
PLATFORM = 'odoo'


def api_base():
    return odoo_config.get('beep_etims_api_url') or api_client.BASE_URL


class BeepEtimsConfig(models.Model):
    _name = 'beep.etims.config'
    _description = 'Beep eTIMS settings'
    _rec_name = 'company_id'

    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company, ondelete='cascade')
    enabled = fields.Boolean('Send posted customer invoices to eTIMS', default=False)
    api_key = fields.Char('Beep eTIMS API key', compute='_compute_api_key', inverse='_inverse_api_key', store=False,
                          help='From your Beep eTIMS console. Test keys start with etk_test_ and sign TEST receipts only; '
                               'live keys start with etk_live_. Leave empty to keep the saved key.')
    api_key_sealed = fields.Char(groups='base.group_system', copy=False)
    api_key_hint = fields.Char('Saved key', readonly=True, copy=False)
    key_mode = fields.Selection([('test', 'Test'), ('live', 'Live')], readonly=True, copy=False)
    reference_prefix = fields.Char('Reference prefix', size=20,
                                   help='Put before the invoice number on eTIMS, so invoices from this company never clash '
                                        'with your other systems on the same KRA PIN.')
    vat_registered = fields.Boolean('The business is registered for VAT', default=True)
    zero_rate = fields.Selection([('C', 'C: zero-rated'), ('A', 'A: exempt'), ('D', 'D: non-VAT')], 'Lines with 0% tax are', default='C', required=True)
    charges_tax_type = fields.Selection(LETTERS, 'Rounding and other charges are', default='B')
    item_class = fields.Char('Default KRA item class', size=10,
                             help="A KRA classification code (8 digits, as in KRA's list; 10-digit codes also work) for products without one.")
    branch = fields.Char('KRA branch', size=2, help='"00" is the head office. Empty: the Beep eTIMS account default.')
    buyer_details = fields.Selection([('pin', 'KRA PIN only'), ('pin_name', 'KRA PIN and business name'),
                                      ('pin_name_phone', 'KRA PIN, name and phone')], 'Buyer details on KRA receipts',
                                     default='pin', required=True,
                                     help='Sent only when the customer has a KRA PIN (Tax ID). These details are printed on the KRA receipt and kept by KRA.')
    payment_type = fields.Selection(PAYMENT_TYPES, 'Payment type of invoices', default='credit', required=True,
                                    help="KRA's payment type for invoices. A bank transfer is \"Other\", never \"Cheque\".")
    webhook_token = fields.Char(readonly=True, copy=False, default=lambda s: pysecrets.token_urlsafe(32))
    webhook_secret_sealed = fields.Char(groups='base.group_system', copy=False)
    webhook_endpoint = fields.Char('Webhook', readonly=True, copy=False)
    beep_account = fields.Char('Beep eTIMS account', readonly=True, copy=False)
    status_text = fields.Text('Last check', readonly=True, copy=False)

    _sql_constraints = [('company_uniq', 'unique(company_id)', 'One Beep eTIMS configuration per company.')]

    def _compute_api_key(self):
        for r in self:
            r.api_key = False  # write-only: the saved key is never shown again

    def _inverse_api_key(self):
        for r in self:
            k = (r.api_key or '').strip()
            if not k:
                continue
            if not api_client.valid_key(k):
                raise ValidationError(strings.t('set.key_invalid'))
            r.sudo().write({'api_key_sealed': secret.seal(self.env, k), 'api_key_hint': api_client.masked(k),
                            'key_mode': api_client.mode(k), 'webhook_endpoint': False, 'beep_account': False})

    @api.constrains('item_class', 'branch')
    def _check_codes(self):
        for r in self:
            if r.item_class and not sale_builder.item_class(r.item_class):
                raise ValidationError(_('A KRA item class has 8 digits (10-digit codes also work).'))
            if r.branch and not (len(r.branch) == 2 and r.branch.isdigit()):
                raise ValidationError(_('A KRA branch is two digits, e.g. 00.'))

    # ---- used by the queue (always as superuser, never shown) ----
    def _key(self):
        self.ensure_one()
        return secret.unseal(self.env, self.sudo().api_key_sealed)

    def _webhook_secret(self):
        self.ensure_one()
        return secret.unseal(self.env, self.sudo().webhook_secret_sealed)

    def _client(self):
        self.ensure_one()
        k = self._key()
        if not api_client.valid_key(k):
            return None
        return api_client.Client(k, PLATFORM, base=api_base())

    def _settings(self):
        self.ensure_one()
        taxes = self.env['account.tax'].sudo().with_context(active_test=False).search([('company_id', '=', self.company_id.id), ('beep_tax_type', '!=', False)])
        return {'vat_registered': self.vat_registered, 'zero_rate': self.zero_rate or 'C',
                'map': {str(t.id): t.beep_tax_type for t in taxes}, 'shipping': '', 'charges': self.charges_tax_type or 'B',
                'item_class': self.item_class or '', 'branch': self.branch or '', 'buyer_details': self.buyer_details or 'pin'}

    @api.model
    def _for_company(self, company):
        return self.sudo().search([('company_id', '=', company.id)], limit=1)

    # ---- buttons ----
    def _check_manager(self):
        if not (self.env.user.has_group('account.group_account_manager') or self.env.user.has_group('base.group_system')):
            raise UserError(strings.t('erp.not_allowed'))

    def action_test_connection(self):
        self.ensure_one()
        self._check_manager()
        c = self.sudo()._client()
        if c is None:
            raise UserError(strings.t('err.not_configured'))
        o = c.account()
        if o.http != 200 or o.data.get('object') != 'account':
            self.sudo().status_text = strings.t('set.test_fail', 'en', (o.message or o.code or 'HTTP %s' % o.http,))
            return self._notify(self.status_text, 'danger')
        d = o.data
        lines = [strings.t('set.test_ok', 'en', (d.get('name', ''), d.get('kra_pin', ''), d.get('mode', '')))]
        billing = d.get('billing') if isinstance(d.get('billing'), dict) else {}
        month = billing.get('month') if isinstance(billing.get('month'), dict) else {}
        if billing:
            lines.append('%s: %s. %s' % (strings.t('pl.plan'), billing.get('plan_name') or billing.get('plan') or '',
                                         strings.t('pl.month', 'en', (month.get('documents', 0), month.get('included', 0)))))
        vals = {'beep_account': str(d.get('id', ''))[:64]}
        base = self.get_base_url()
        if base.startswith('https://'):
            if not self.webhook_endpoint:
                url = '%s/beep_etims/webhook/%s' % (base.rstrip('/'), self.webhook_token)
                w = c.create_webhook_endpoint(url, ['sale.signed', 'sale.rejected', 'credit_note.signed', 'credit_note.rejected'],
                                              keys.sale(PLATFORM, str(self.company_id.id), 'webhook-%d' % int(time.time())))
                if w.http in (200, 201) and str(w.data.get('secret', '')).startswith('whsec_'):
                    vals['webhook_secret_sealed'] = secret.seal(self.env, w.data['secret'])
                    vals['webhook_endpoint'] = url
                    lines.append(strings.t('set.webhook_ok'))
                else:
                    lines.append(strings.t('set.webhook_fail', 'en', (w.message or w.code,)))
        else:
            lines.append(strings.t('erp.https'))
        vals['status_text'] = '\n'.join(lines)
        self.sudo().write(vals)
        return self._notify(vals['status_text'], 'success')

    def _notify(self, msg, kind):
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': 'Beep eTIMS', 'message': msg, 'type': kind, 'sticky': False}}

    def action_send_now(self):
        self._check_manager()
        self.env['beep.etims.job'].sudo()._cron_send(seconds=20)
        return True

