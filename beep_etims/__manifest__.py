# Copyright (C) 2026 Beep Africa Technologies Limited. License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    'name': 'Beep eTIMS (KRA)',
    'version': '17.0.1.0.0',
    'summary': 'Every posted customer invoice signed by KRA eTIMS through the Beep eTIMS API, with the KRA invoice number and QR code on the PDF',
    'description': """
Beep eTIMS for Odoo
===================
Sends every posted customer invoice to KRA eTIMS through the Beep eTIMS API and prints the KRA invoice number,
receipt numbers, signature and QR code on the invoice. Credit notes become eTIMS credit notes. A queue with retries
keeps Odoo working when Beep or KRA is slow: posting never waits for KRA.
""",
    'author': 'Beep Africa Technologies Limited',
    'website': 'https://beepafrica.com/etims',
    'category': 'Accounting/Localizations',
    'license': 'LGPL-3',
    'depends': ['account'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/ir_cron.xml',
        'views/beep_etims_config_views.xml',
        'views/beep_etims_job_views.xml',
        'views/account_move_views.xml',
        'views/catalogue_views.xml',
        'views/menus.xml',
        'report/report_invoice.xml',
    ],
    'external_dependencies': {'python': ['cryptography']},
    'installable': True,
    'application': False,
}
