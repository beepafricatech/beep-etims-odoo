# eTIMS codes on Odoo's own records: a tax's eTIMS tax type (wins over its rate), a product's (or its category's)
# KRA item class, a unit's KRA unit code.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. License LGPL-3.0 or later.

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from ..beep_core import sale_builder

LETTERS = [('A', 'A: exempt'), ('B', 'B: VAT 16%'), ('C', 'C: zero-rated'), ('D', 'D: non-VAT'), ('E', 'E: VAT 8%')]


def _check_class(records, field):
    for r in records:
        v = r[field]
        if v and not sale_builder.item_class(v):
            raise ValidationError('A KRA item class has 8 digits (10-digit codes also work).')


class AccountTax(models.Model):
    _inherit = 'account.tax'
    beep_tax_type = fields.Selection(LETTERS, 'eTIMS tax type', help='Empty: chosen by the rate (16% B, 8% E, 0% as set in Beep eTIMS).')


class ProductTemplate(models.Model):
    _inherit = 'product.template'
    beep_item_class = fields.Char('KRA item class', size=10, help="KRA's classification code (8 digits). Empty: the category's, else the default in Beep eTIMS.")

    @api.constrains('beep_item_class')
    def _check_beep_item_class(self):
        _check_class(self, 'beep_item_class')


class ProductCategory(models.Model):
    _inherit = 'product.category'
    beep_item_class = fields.Char('KRA item class', size=10)

    @api.constrains('beep_item_class')
    def _check_beep_item_class(self):
        _check_class(self, 'beep_item_class')


class UomUom(models.Model):
    _inherit = 'uom.uom'
    beep_kra_unit = fields.Char('KRA unit code', size=5, help="KRA's quantity unit code (code list 10), e.g. U, KG, LTR. Empty: U.")

    @api.constrains('beep_kra_unit')
    def _check_beep_kra_unit(self):
        for r in self:
            if r.beep_kra_unit and not (r.beep_kra_unit.isalnum() and r.beep_kra_unit.isupper() or r.beep_kra_unit.isdigit()):
                raise ValidationError('A KRA unit code is 1-5 capital letters or digits.')
