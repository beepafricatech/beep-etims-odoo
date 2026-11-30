# Copyright (C) 2026 Beep Africa Technologies Limited. License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    'name': 'Beep SMS',
    'version': '18.0.1.0.0',
    'summary': "SMS to customers when an invoice is posted or paid, and Odoo's own SMS sent through Beep SMS",
    'description': """
Beep SMS for Odoo
=================
* An SMS to the customer when an invoice is posted and when it is paid (only customers who agreed, with a mobile number).
* Optionally, every SMS Odoo itself sends (SMS templates, SMS marketing, reminders) goes through Beep SMS with your
  own approved sender ID instead of Odoo's SMS service.
""",
    'author': 'Beep Africa Technologies Limited',
    'website': 'https://beepafrica.com/sms',
    'category': 'Marketing/SMS',
    'license': 'LGPL-3',
    'depends': ['beep_etims', 'sms'],
    'data': [
        'security/ir.model.access.csv',
        'security/security.xml',
        'views/beep_sms_views.xml',
    ],
    'installable': True,
    'application': False,
}
