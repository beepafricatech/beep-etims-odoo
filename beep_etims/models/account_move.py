# Customer invoices and credit notes: posted -> queued for Beep Tax (in the same transaction; sent by the cron after
# the commit), the KRA receipt shown on the form and printed on the PDF, and a signed (or possibly signed) invoice can
# no longer be reset to draft or cancelled: a credit note corrects it.
#
# Idempotency: one key per invoice and version ("odoo-<company>.<database>-<move id>-paid", "...-v2" ...). The version
# goes up only when an invoice whose last document left nothing at Beep Tax (refused, invalid, or never built)
# is reset and posted again; posting the same version twice, two crons, a crash: never a second KRA invoice. A credit
# note posted again after such an end keeps its row, with the corrected document and a new key (connector.py).
#
# Copyright (C) 2026 Beep Africa Technologies Limited. License LGPL-3.0 or later.

import time

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..beep_core import connector, erp_invoice, keys, sale_builder, strings
from ..beep_core.errors import BuildError

REASONS = [('refund', 'Refund'), ('damaged', 'Damaged'), ('missing_quantity', 'Missing quantity'), ('missing_data', 'Missing data'),
           ('wasted', 'Wasted'), ('raw_material_shortage', 'Raw material shortage'), ('wrong_customer_pin', 'Wrong customer PIN'),
           ('wrong_customer_name', 'Wrong customer name'), ('wrong_amount', 'Wrong amount'), ('wrong_quantity', 'Wrong quantity'),
           ('wrong_items', 'Wrong items'), ('wrong_tax_type', 'Wrong tax type'), ('other', 'Other')]
PLATFORM = 'odoo'
# What Beep Tax and KRA answered: written by this module only, never by a user (a form's readonly does not bind an API call).
ANSWER = {'beep_etims_state': False, 'beep_kra_invoice_no': False, 'beep_etims_error': False, 'beep_etims_test': False, 'beep_etims_version': 0}


class AccountMove(models.Model):
    _inherit = 'account.move'

    beep_etims_state = fields.Selection([('pending', 'eTIMS signature pending'), ('waiting', 'Waiting for KRA'),
                                         ('signed', 'Signed by KRA'), ('failed', 'Needs attention')],
                                        'eTIMS', readonly=True, copy=False, tracking=True)
    beep_kra_invoice_no = fields.Char('KRA invoice number', readonly=True, copy=False)
    beep_etims_error = fields.Text('eTIMS problem', readonly=True, copy=False)
    beep_etims_test = fields.Boolean('TEST receipt', readonly=True, copy=False)
    beep_etims_version = fields.Integer(readonly=True, copy=False, default=0)
    beep_credit_reason = fields.Selection(REASONS, 'Credit note reason (KRA)', default='refund', copy=False)
    beep_etims_html = fields.Html('KRA eTIMS', compute='_compute_beep_etims_html', sanitize=False)

    @api.depends('beep_etims_state', 'beep_kra_invoice_no')
    def _compute_beep_etims_html(self):
        jobs = self.env['beep.etims.job'].sudo()
        for m in self:
            j = jobs.search([('move_id', '=', m.id), ('kind', 'in', ('sale', 'credit'))], limit=1, order='id desc') if m.id else jobs
            m.beep_etims_html = Markup(j._html(self.env.lang or 'en', admin=True)) if j else False  # values escaped by view.py

    def _beep_etims_job(self):
        self.ensure_one()
        return self.env['beep.etims.job'].sudo().search([('move_id', '=', self.id), ('kind', 'in', ('sale', 'credit'))], limit=1, order='id desc')

    def _beep_receipt_html(self):
        """For the PDF (QWeb): the receipt block in the customer's language, without staff-only details."""
        self.ensure_one()
        j = self._beep_etims_job()
        return Markup(j._html(self.partner_id.lang or self.env.lang or 'en', admin=False)) if j else ''  # values escaped by view.py

    # ---- queueing ----
    def _post(self, soft=True):
        posted = super()._post(soft)
        todo = posted.filtered(lambda m: m.move_type in ('out_invoice', 'out_refund'))
        if todo:
            todo._beep_etims_enqueue()
        return posted

    def _beep_etims_enqueue(self):
        Job = self.env['beep.etims.job'].sudo()
        store = Job._store()
        now = int(time.time())
        queued = False
        for move in self:
            cfg = self.env['beep.etims.config']._for_company(move.company_id)
            if not cfg or not cfg.enabled:
                continue
            settings = cfg._settings()
            shop, key = str(move.company_id.id), cfg._store_key(move.company_id)
            prefix = cfg.reference_prefix or ''
            try:
                inv = move._beep_describe(cfg, now)
                doc = (erp_invoice.sale_order if move.move_type == 'out_invoice' else erp_invoice.credit_refund)(inv, settings, prefix)
            except BuildError as e:   # the invoice is posted all the same; its receipt waits for whoever can answer
                if e.key == 'erp.zero':
                    move.message_post(body='Beep Tax: ' + str(e))
                    continue
                inv, err = None, e
            if move.move_type == 'out_invoice':
                version = max(1, move.beep_etims_version or 1)
                if inv is None:
                    connector.failed(store, PLATFORM, shop, key, 'sale', str(move.id), str(move.id), keys.reference(prefix, move.name),
                                     str(move.id) if version <= 1 else '%s-v%d' % (move.id, version), str(err), now)
                    r = 'failed'
                else:
                    r = connector.sale(store, PLATFORM, shop, key, doc, settings, now, version)
            else:
                sale = move.reversed_entry_id
                sale_job = connector.find(store, keys.sale, PLATFORM, shop, key, str(sale.id) if (sale.beep_etims_version or 1) <= 1 else '%s-v%d' % (sale.id, sale.beep_etims_version)) if sale else None
                ref = keys.reference(prefix, move.name)
                if inv is None or not sale_job:
                    r = connector.failed(store, PLATFORM, shop, key, 'credit', str(move.id), str(sale.id or '') if sale else '', ref, str(move.id),
                                         str(err) if inv is None else strings.t('erp.no_sale' if sale else 'erp.no_original'), now)
                else:
                    r = connector.credit(store, PLATFORM, shop, key, str(sale.id), str(move.id), doc, now, sale_job['idem_key'])
            Job.invalidate_model()
            j = move._beep_etims_job()  # what the queue says, also when this document was already there
            st = j.status if j else 'pending'
            vals = {'beep_etims_state': 'pending' if st == 'sending' else st, 'beep_etims_error': j.error if st == 'failed' else False}
            if move.move_type == 'out_invoice' and not move.beep_etims_version:
                vals['beep_etims_version'] = 1
            move.sudo().with_context(beep_etims_internal=True).write(vals)
            queued = queued or r == 'queued'
        Job.invalidate_model()
        if queued:
            self.env.ref('beep_etims.ir_cron_beep_etims_send')._trigger()

    def _beep_rebuild(self, cfg, job):
        """The body for a queued document, from the invoice as it is now (raises BuildError when it cannot be described)."""
        self.ensure_one()
        settings, prefix = cfg._settings(), cfg.reference_prefix or ''
        inv = self._beep_describe(cfg, int(job['created_at']))
        if job['kind'] == 'sale':
            return sale_builder.build(erp_invoice.sale_order(inv, settings, prefix), settings, PLATFORM)
        sale = self.reversed_entry_id
        sale_job = sale._beep_etims_job() if sale else None
        if not sale_job:
            raise BuildError('erp.no_sale' if sale else 'erp.no_original')
        return connector.credit_body(self.env['beep.etims.job'].sudo()._store(), PLATFORM, job['shop'], str(sale.id),
                                     erp_invoice.credit_refund(inv, settings, prefix), sale_job.idem_key, job)

    def _beep_describe(self, cfg, now):
        """This move in the shape of beep_core/erp_invoice.py (raises BuildError when it cannot be described)."""
        self.ensure_one()
        fx = ''
        if self.currency_id.name != 'KES' and self.company_id.currency_id.name == 'KES':  # Odoo keeps dollars per shilling
            per = next((l.currency_rate for l in self.invoice_line_ids if l.currency_rate), 0)
            fx = ('%.6f' % (1 / per)).rstrip('0').rstrip('.') if per else ''
        p = self.partner_id.commercial_partner_id
        lines = []
        for l in self.invoice_line_ids:
            if l.display_type not in ('product', False):
                continue
            taxes = l.tax_ids.flatten_taxes_hierarchy()
            letter = next((t.beep_tax_type for t in taxes if t.beep_tax_type), '')
            if not letter and any(t.amount_type not in ('percent', 'division') for t in taxes):
                raise BuildError('err.tax_rate', (', '.join(taxes.mapped('name')),))
            rate = sum(t.amount for t in taxes if t.amount_type in ('percent', 'division'))
            prod = l.product_id
            tmpl = prod.product_tmpl_id
            cls = sale_builder.item_class(tmpl.beep_item_class or '') or sale_builder.item_class(tmpl.categ_id.beep_item_class or '') if prod else ''
            lines.append({'sku': prod.default_code or '', 'product_id': str(prod.id) if prod else 'L%s' % l.id,
                          'name': prod.name if prod else (l.name or 'Item'), 'quantity': '%.6f' % l.quantity,
                          'gross': '%.2f' % l.price_total,
                          'rate': '%.4f' % rate, 'class_key': str(taxes[:1].id) if taxes else '', 'letter': letter,
                          'item_class': cls, 'product_type': 'service' if (prod and prod.type == 'service') else 'goods',
                          'unit': (l.product_uom_id.beep_kra_unit or '') if l.product_uom_id else ''})
        return {'id': str(self.id), 'number': self.name, 'currency': self.currency_id.name, 'exchange_rate': fx,
                'date': str(self.invoice_date or ''), 'total': '%.2f' % self.amount_total, 'posted_at': now, 'lines': lines,
                'payment_type': cfg.payment_type or 'credit', 'reason': self.beep_credit_reason or 'refund',
                'customer': {'pin': (p.vat or '').strip().upper(), 'company': p.name if p.is_company else '', 'name': p.name or '',
                             'phone': (p.mobile if 'mobile' in p._fields else '') or p.phone or ''}}

    # ---- a signed invoice stays as it is ----
    @api.model_create_multi
    def create(self, vals_list):
        return super().create([dict(v, **ANSWER) for v in vals_list])

    def write(self, vals):
        # superuser as well as the flag: a user can send any context with a call
        if ANSWER.keys() & vals.keys() and not (self.env.su and self.env.context.get('beep_etims_internal')):
            raise UserError(strings.t('erp.answer_only'))
        if vals.get('state', 'posted') != 'posted' and self._beep_locked():
            raise UserError(strings.t('erp.no_cancel'))
        return super().write(vals)

    def _beep_locked(self):
        for m in self.filtered(lambda m: m.move_type in ('out_invoice', 'out_refund')):
            j = m._beep_etims_job()
            if j and not (j.status == 'failed' and not j.sale_id):
                return True
        return False

    def button_draft(self):
        if self._beep_locked():
            raise UserError(strings.t('erp.no_cancel'))
        res = super().button_draft()
        for m in self.filtered(lambda m: m.move_type == 'out_invoice'):
            j = m._beep_etims_job()
            if j:  # the next post is a new version: a new Idempotency-Key, the same reference
                m.sudo().with_context(beep_etims_internal=True).write({'beep_etims_version': (m.beep_etims_version or 1) + 1,
                                                                        'beep_etims_state': False, 'beep_etims_error': False})
        return res

    def button_cancel(self):
        if self._beep_locked():
            raise UserError(strings.t('erp.no_cancel'))
        return super().button_cancel()

    def action_beep_etims_retry(self):
        jobs = self.env['beep.etims.job']
        for m in self:
            j = m._beep_etims_job()
            if j:
                jobs |= j
        return jobs.action_retry() if jobs else True
