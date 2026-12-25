# Beep Tax settings, one record per company (Accounting > Configuration > Beep Tax). Only accounting managers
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

from ..beep_core import account, client as api_client, sale_builder, strings, webhook
from . import secret

LETTERS = [('A', 'A: exempt'), ('B', 'B: VAT 16%'), ('C', 'C: zero-rated'), ('D', 'D: non-VAT'), ('E', 'E: VAT 8%')]
PAYMENT_TYPES = [('credit', 'Credit (invoice on account)'), ('cash', 'Cash'), ('mobile_money', 'Mobile money (M-PESA)'),
                 ('card', 'Card'), ('bank_transfer', 'Bank transfer'), ('cheque', 'Cheque'), ('other', 'Other')]
PLATFORM = 'odoo'


def api_base():
    return odoo_config.get('beep_etims_api_url') or api_client.BASE_URL


class BeepEtimsConfig(models.Model):
    _name = 'beep.etims.config'
    _description = 'Beep Tax settings'
    _rec_name = 'company_id'

    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company, ondelete='cascade')
    enabled = fields.Boolean('Send posted customer invoices to eTIMS', default=False)
    api_key = fields.Char('Beep Tax API key', compute='_compute_api_key', inverse='_inverse_api_key', store=False,
                          help='From Beep Tax: Developers, API keys, For: Only your business. Test keys start with bt_test_ and sign TEST '
                               'receipts only; live keys start with bt_live_. Leave empty to keep the saved key.')
    api_key_sealed = fields.Char(groups='base.group_system', copy=False)
    api_key_hint = fields.Char('Saved key', readonly=True, copy=False)
    key_mode = fields.Selection([('test', 'Test'), ('live', 'Live')], readonly=True, copy=False)
    reference_prefix = fields.Char('Reference prefix', size=20,
                                   help='Put before the invoice number on eTIMS, so invoices from this company never clash '
                                        'with your other systems on the same KRA PIN.')
    vat_registered = fields.Boolean('The business is registered for VAT', default=True)
    zero_rate = fields.Selection([('C', 'C: zero-rated'), ('A', 'A: exempt'), ('D', 'D: non-VAT'), ('B', 'B: VAT 16%, inside the price')], 'Lines with 0% tax are',
                                 help='Not chosen: invoices with such lines wait until it is.')
    charges_tax_type = fields.Selection(LETTERS, 'Rounding and other charges are', default='B')
    item_class = fields.Char('Default KRA item class', size=10,
                             help="A KRA classification code (8 digits, as in KRA's list; 10-digit codes also work) for products without one.")
    branch = fields.Char('KRA branch', size=2, help='"00" is the head office. Empty: 00.')
    buyer_details = fields.Selection([('pin', 'KRA PIN only'), ('pin_name', 'KRA PIN and business name'),
                                      ('pin_name_phone', 'KRA PIN, name and phone')], 'Buyer details on KRA receipts',
                                     default='pin', required=True,
                                     help='Sent only when the customer has a KRA PIN (Tax ID). These details are printed on the KRA receipt and kept by KRA.')
    payment_type = fields.Selection(PAYMENT_TYPES, 'Payment type of invoices', default='credit', required=True,
                                    help="KRA's payment type for invoices.")
    webhook_token = fields.Char(readonly=True, copy=False, default=lambda s: pysecrets.token_urlsafe(32))
    webhook_secret_sealed = fields.Char(groups='base.group_system', copy=False)
    webhook_endpoint = fields.Char('Webhook', readonly=True, copy=False)
    beep_account = fields.Char('Beep Tax account', readonly=True, copy=False)
    status_text = fields.Text('Last check', readonly=True, copy=False)
    problem_text = fields.Text('Problem', compute='_compute_problem_text')

    _sql_constraints = [('company_uniq', 'unique(company_id)', 'One Beep Tax configuration per company.')]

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
            r._resume()

    def _queue(self):
        return self.env['beep.etims.job'].sudo()._store()

    def _resume(self):
        """The key was changed or works: what waited for it is sent now."""
        self.ensure_one()
        self._queue().key_changed(str(self.company_id.id), int(time.time()))
        self.env.ref('beep_etims.ir_cron_beep_etims_send')._trigger()

    def _compute_problem_text(self):
        for r in self:
            r.problem_text = account.problem(self._queue(), str(r.company_id.id), api_client.old_key(r._key()), self.env.lang or 'en') if r.enabled else ''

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
        return {'vat_registered': self.vat_registered, 'zero_rate': self.zero_rate or '',
                'map': {str(t.id): t.beep_tax_type for t in taxes}, 'shipping': '', 'charges': self.charges_tax_type or 'B',
                'item_class': self.item_class or '', 'branch': self.branch or '', 'buyer_details': self.buyer_details or 'pin'}

    @api.model
    def _store_key(self, company):
        """What new Idempotency-Keys name: the company and this database, so that two databases (their numbers both start
        at 1) never answer for each other."""
        params = self.env['ir.config_parameter'].sudo()
        db = params.get_param('beep_etims.install')
        if not db:
            db = pysecrets.token_hex(4)
            params.set_param('beep_etims.install', db)
        return '%s.%s' % (company.id, db)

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
            raise UserError(strings.t('set.key_old' if api_client.old_key(self._key()) else 'err.not_configured'))
        r = account.check(c.account(), branch=self.branch or '')
        lines = r['lines']
        if not r['ok']:
            self.sudo().status_text = '\n'.join(lines)
            return self._notify(self.status_text, 'danger')
        vals = {'beep_account': r['account']}
        base = self.get_base_url()
        if base.startswith('https://'):
            if not self.webhook_endpoint:
                url = '%s/beep_etims/webhook/%s' % (base.rstrip('/'), self.webhook_token)
                w = c.register_webhook(url, webhook.EVENTS, 'Odoo: ' + (self.company_id.name or ''))
                if w.http == 201 and str(w.data.get('secret', '')).startswith('whsec_'):
                    vals['webhook_secret_sealed'] = secret.seal(self.env, w.data['secret'])
                    vals['webhook_endpoint'] = url
                    lines.append(strings.t('set.webhook_ok'))
                else:
                    lines.append(strings.t('set.webhook_fail', 'en', (w.message or w.code,)))
        else:
            lines.append(strings.t('erp.https'))
        vals['status_text'] = '\n'.join(lines)
        self.sudo().write(vals)
        self.sudo()._resume()
        return self._notify(vals['status_text'], 'success')

    def _notify(self, msg, kind):
        return {'type': 'ir.actions.client', 'tag': 'display_notification',
                'params': {'title': 'Beep Tax', 'message': msg, 'type': kind, 'sticky': False}}

    def action_send_now(self):
        self._check_manager()
        self.env['beep.etims.job'].sudo()._cron_send(seconds=20)
        return True

