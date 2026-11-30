# Beep SMS for Odoo: settings per company (key encrypted, write-only, like Beep eTIMS'), customers' consent, the
# invoice SMS (posted / paid; queued in beep.etims.job as kind "sms" under one key per invoice and event, so the same
# SMS never goes twice) and the gateway: with "Send Odoo's own SMS through Beep SMS" on, sms.sms records of that company
# are sent by BeepSmsApi instead of Odoo's own SMS service (sms.sms._split_by_api / res.company._get_sms_api_class).
#
# Copyright (C) 2026 Beep Africa Technologies Limited. License LGPL-3.0 or later.

import logging
import time

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import config as odoo_config

from odoo.addons.beep_etims.beep_core import connector, money, sms as beep_sms, strings
from odoo.addons.beep_etims.models import secret

try:  # Odoo 17.0 (current) and 18.0: a pluggable SMS API class
    from odoo.addons.sms.tools.sms_api import SmsApiBase
except ImportError:  # pragma: no cover - older 17.0 builds
    SmsApiBase = object

_logger = logging.getLogger(__name__)
PLATFORM = 'odoo'


def sms_base():
    return odoo_config.get('beep_sms_api_url') or beep_sms.BASE_URL


class BeepSmsConfig(models.Model):
    _name = 'beep.sms.config'
    _description = 'Beep SMS settings'
    _rec_name = 'company_id'

    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company, ondelete='cascade')
    api_key = fields.Char('Beep SMS API key', compute='_compute_api_key', inverse='_inverse_api_key', store=False,
                          help='From your Beep SMS account (API keys). Leave empty to keep the saved key.')
    api_key_sealed = fields.Char(groups='base.group_system', copy=False)
    api_key_hint = fields.Char('Saved key', readonly=True, copy=False)
    sender_id = fields.Char('Sender ID', size=11, help='Your approved sender ID (up to 11 letters or digits).')
    on_post = fields.Boolean('SMS the customer when an invoice is posted')
    on_paid = fields.Boolean('SMS the customer when an invoice is paid')
    tpl_post = fields.Char('Posted invoice SMS', default='{company}: invoice {invoice} for {amount}. Thank you.',
                           help='Plain text. Marks: {company}, {customer}, {invoice}, {amount}, {kra}.')
    tpl_paid = fields.Char('Paid invoice SMS', default='{company}: we received your payment for invoice {invoice} ({amount}). Thank you.')
    route_odoo_sms = fields.Boolean("Send Odoo's own SMS through Beep SMS",
                                    help="SMS templates, reminders and SMS marketing of this company go through Beep SMS with your sender ID instead of Odoo's SMS service.")
    status_text = fields.Text('Last check', readonly=True)

    _sql_constraints = [('company_uniq', 'unique(company_id)', 'One Beep SMS configuration per company.')]

    def _compute_api_key(self):
        for r in self:
            r.api_key = False

    def _inverse_api_key(self):
        for r in self:
            k = (r.api_key or '').strip()
            if not k:
                continue
            if not beep_sms.KEY_RE.match(k):
                raise ValidationError('This does not look like a Beep SMS API key.')
            r.sudo().write({'api_key_sealed': secret.seal(self.env, k), 'api_key_hint': '…' + k[-4:]})

    @api.constrains('sender_id')
    def _check_sender(self):
        for r in self:
            if r.sender_id and not beep_sms.SENDER_RE.match(r.sender_id):
                raise ValidationError('A sender ID is 2 to 11 letters, digits or spaces.')

    def _client(self):
        self.ensure_one()
        k = secret.unseal(self.env, self.sudo().api_key_sealed)
        if not k or not self.sender_id:
            return None
        return beep_sms.SmsClient(k, self.sender_id, base=sms_base(), platform=PLATFORM)

    @api.model
    def _for_company(self, company):
        return self.sudo().search([('company_id', '=', company.id)], limit=1)

    def action_test(self):
        self.ensure_one()
        if not (self.env.user.has_group('account.group_account_manager') or self.env.user.has_group('base.group_system')):
            raise UserError(strings.t('erp.not_allowed'))
        c = self.sudo()._client()
        if c is None:
            raise UserError(strings.t('err.not_configured'))
        r = c.balance()
        self.sudo().status_text = strings.t('sms.test_ok', 'en', (r.message,)) if r.kind == 'sent' else strings.t('sms.failed', 'en', (r.message,))
        return True

    def _message(self, tpl, move):
        vals = {'company': move.company_id.name or '', 'customer': move.partner_id.commercial_partner_id.name or '',
                'invoice': move.name or '', 'amount': money.kes(money.cents('%.2f' % move.amount_total) or 0),
                'kra': move.beep_kra_invoice_no or ''}
        out = str(tpl or '')
        for k, v in vals.items():
            out = out.replace('{' + k + '}', str(v))
        return beep_sms.plain(out)


class ResPartner(models.Model):
    _inherit = 'res.partner'
    beep_sms_consent = fields.Boolean('Agrees to SMS about invoices', help='SMS go only to customers who agreed and have a mobile number.')


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _beep_sms_queue(self, event):
        Job = self.env['beep.etims.job'].sudo()
        store = Job._store()
        now = int(time.time())
        for move in self.filtered(lambda m: m.move_type == 'out_invoice'):
            cfg = self.env['beep.sms.config']._for_company(move.company_id)
            if not cfg or not (cfg.on_post if event == 'posted' else cfg.on_paid):
                continue
            p = move.partner_id
            if not (p.beep_sms_consent or p.commercial_partner_id.beep_sms_consent):
                continue  # consent first: no agreement, no SMS
            to = beep_sms.normalize(p.mobile or p.phone or '')
            if not to:
                continue
            msg = cfg._message(cfg.tpl_post if event == 'posted' else cfg.tpl_paid, move)
            if msg:
                connector.sms(store, PLATFORM, str(move.company_id.id), str(move.company_id.id), str(move.id), event, to, msg, now)
        Job.invalidate_model()
        self.env.ref('beep_etims.ir_cron_beep_etims_send')._trigger()

    def _post(self, soft=True):
        posted = super()._post(soft)
        posted._beep_sms_queue('posted')
        return posted

    def _invoice_paid_hook(self):
        res = super()._invoice_paid_hook()
        self._beep_sms_queue('paid')
        return res


class ResCompany(models.Model):
    _inherit = 'res.company'

    def _get_sms_api_class(self):
        cfg = self.env['beep.sms.config']._for_company(self) if len(self) == 1 else None
        if cfg and cfg.route_odoo_sms and cfg._client():
            return BeepSmsApi
        return super()._get_sms_api_class()


class SmsSms(models.Model):
    _inherit = 'sms.sms'

    def _split_by_api(self):
        """Odoo groups its SMS by API: this company's go to Beep SMS when the gateway is on."""
        beep, rest = self.browse(), self.browse()
        for s in self:
            company = s._get_sms_company()
            cfg = self.env['beep.sms.config']._for_company(company)
            if cfg and cfg.route_odoo_sms and cfg._client():
                beep |= s
            else:
                rest |= s
        by_company = {}
        for s in beep:
            by_company.setdefault(s._get_sms_company().id, self.browse())
            by_company[s._get_sms_company().id] |= s
        for cid, recs in by_company.items():
            api_ = BeepSmsApi(self.env)
            api_._set_company(self.env['res.company'].browse(cid))
            yield api_, recs
        if rest:
            yield from super(SmsSms, rest)._split_by_api()


class BeepSmsApi(SmsApiBase):
    """Odoo's SMS API, answered by Beep SMS. One request per number; plain text; results in Odoo's own states."""

    PROVIDER_TO_SMS_FAILURE_TYPE = {'server_error': 'sms_server', 'sms_number_missing': 'sms_number_missing',
                                    'wrong_number_format': 'sms_number_format', 'unregistered': 'sms_acc'}

    def __init__(self, env, *args, **kwargs):
        self.env = env
        self.company = env.company

    def _set_company(self, company):
        self.company = company

    def _get_sms_api_error_messages(self):
        return {'server_error': 'Beep SMS did not send it (busy or no answer): use Resend.',
                'unregistered': 'The Beep SMS API key or sender ID was refused.',
                'wrong_number_format': "The number you're trying to reach is not correctly formatted."}

    def _send_sms_batch(self, messages, delivery_reports_url=False):
        cfg = self.env['beep.sms.config']._for_company(self.company)
        client = cfg._client() if cfg else None
        out = []
        for m in messages:
            for n in m.get('numbers', []):
                if client is None:
                    out.append({'uuid': n['uuid'], 'state': 'unregistered'})
                    continue
                r = client.send(n.get('number') or '', m.get('content') or '')
                if r.kind == 'sent':
                    out.append({'uuid': n['uuid'], 'state': 'success'})
                elif r.code == 'invalid_number':
                    out.append({'uuid': n['uuid'], 'state': 'wrong_number_format'})
                elif r.kind == 'auth':
                    out.append({'uuid': n['uuid'], 'state': 'unregistered'})
                else:  # busy, refused, or no answer: Odoo keeps it as an error a person can resend (never resent by itself)
                    out.append({'uuid': n['uuid'], 'state': 'server_error'})
        return out
