# The change to Beep Tax: payment types Beep Tax names differently, and what belonged to the previous service's account.
# The saved key stays (encrypted) so the settings can say that a new one is needed.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. License LGPL-3.0 or later.


def migrate(cr, version):
    if not version:
        return
    cr.execute("UPDATE beep_etims_config SET payment_type = CASE payment_type WHEN 'bank_check' THEN 'cheque' ELSE 'credit' END "
               "WHERE payment_type IN ('bank_check', 'cash_credit')")
    cr.execute('UPDATE beep_etims_config SET webhook_endpoint = NULL, webhook_secret_sealed = NULL, beep_account = NULL, status_text = NULL')
