# Every text the Python connectors show, in English and Kiswahili: the PHP core's table (strings_table.py, generated
# from core/src/Strings.php) plus the ERP wording below (invoices, not orders) and the Beep SMS texts.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

from .strings_table import TABLE

# ERPNext and Odoo sign invoices, not shop orders: the same keys, the ERP's words.
ERP = {
    'tagline': ('Send every submitted sales invoice to KRA eTIMS and print the KRA invoice number and QR code.',
                'Tuma kila ankara ya mauzo iliyowasilishwa kwa KRA eTIMS na uchapishe nambari ya ankara ya KRA na msimbo wa QR.'),
    'set.enabled': ('Send submitted sales invoices to eTIMS', 'Tuma ankara za mauzo zilizowasilishwa kwa eTIMS'),
    'set.mode_live': ('Live mode: submitted invoices are signed by KRA.', 'Hali halisi: ankara zilizowasilishwa zinasainiwa na KRA.'),
    'set.reference_help': ('Put before the invoice number on eTIMS, so invoices from this company never clash with your other systems on the same KRA PIN.',
                           'Huwekwa kabla ya nambari ya ankara kwenye eTIMS, ili ankara za kampuni hii zisigongane na mifumo yako mingine kwenye PIN ile ile ya KRA.'),
    'rc.pending_help': ('The invoice is kept and sent to KRA in order as soon as it can be; nothing more to do.',
                        'Ankara imehifadhiwa na itatumwa kwa KRA kwa mpangilio mara itakapowezekana; hakuna zaidi la kufanya.'),
    'rc.none': ('Not sent to eTIMS (the invoice is not submitted yet, or it was submitted before eTIMS was switched on).',
                'Haijatumwa kwa eTIMS (ankara bado haijawasilishwa, au iliwasilishwa kabla eTIMS kuwashwa).'),
    'rc.send_now': ('Send this invoice to eTIMS', 'Tuma ankara hii kwa eTIMS'),
    'err.currency': ('eTIMS invoices are in Kenya shillings; this invoice is in %s.', 'Ankara za eTIMS ni kwa shilingi za Kenya; ankara hii iko kwa %s.'),
    'err.no_lines': ('The invoice has no lines to send.', 'Ankara haina mistari ya kutuma.'),
    'ls.outage': ('Beep Tax has not answered since %s. Invoices are kept and sent in order when it answers.',
                  'Beep Tax haijajibu tangu %s. Ankara zimehifadhiwa na zitatumwa kwa mpangilio itakapojibu.'),
    'ls.order': ('Invoice', 'Ankara'),
    # ERP-only texts.
    'erp.totals': ('The invoice lines (%s) do not add up to its total (%s): check its taxes and charges.',
                   'Mistari ya ankara (%s) haifiki jumla yake (%s): angalia kodi na gharama zake.'),
    'erp.no_sale': ('The invoice this credit note returns was never sent to eTIMS.', 'Ankara ambayo hati hii ya mkopo inarejesha haikuwahi kutumwa kwa eTIMS.'),
    'erp.no_original': ('This credit note does not say which invoice it returns, so it cannot be sent to eTIMS. Cancel it and make the credit note from the invoice itself.',
                        'Hati hii ya mkopo haisemi inarejesha ankara ipi, hivyo haiwezi kutumwa kwa eTIMS. Ifute na utengeneze hati ya mkopo kutoka kwenye ankara yenyewe.'),
    'erp.below_zero': ('Its total is below zero: money given back is a credit note, so it is not sent to eTIMS as a sale.', 'Jumla yake iko chini ya sifuri: pesa zinazorudishwa ni noti ya mkopo, hivyo haitumwi kwa eTIMS kama mauzo.'),
    'erp.zero': ('It comes to 0.00: there is nothing to sign, so it is not sent to eTIMS.', 'Jumla ni 0.00: hakuna cha kusaini, hivyo haitumwi kwa eTIMS.'),
    'erp.opening': ('An opening invoice is a debt from before this system, not a new sale, so it is not sent to eTIMS.',
                    'Ankara ya kufungulia hesabu ni deni la kabla ya mfumo huu, si mauzo mapya, hivyo haitumwi kwa eTIMS.'),
    'erp.old': ("It is dated %s, more than 7 days ago, so it was not sent: KRA would sign it with today's date. Was it never sent to eTIMS before? Then send it again.",
                'Ina tarehe %s, zaidi ya siku 7 zilizopita, hivyo haikutumwa: KRA ingeisaini kwa tarehe ya leo. Je, haijawahi kutumwa kwa eTIMS? Basi itume tena.'),
    'erp.no_rate': ('This invoice is in %s without an exchange rate to Kenya shillings, so it was not sent.',
                    'Ankara hii iko kwa %s bila kiwango cha kubadilisha kwa shilingi za Kenya, hivyo haikutumwa.'),
    'erp.credit_left': ('Only %s of the invoice is left to credit.', 'Imebaki %s pekee ya ankara inayoweza kurejeshwa.'),
    'erp.credit_currency': ('This credit note is in %s and its invoice was sent in %s: make it in the currency of the invoice.',
                            'Hati hii ya mkopo iko kwa %s na ankara yake ilitumwa kwa %s: itengeneze kwa sarafu ya ankara.'),
    'erp.no_cancel': ('This invoice is signed by KRA eTIMS (or waiting for KRA): it cannot be cancelled or reset. Make a credit note (return) instead.',
                      'Ankara hii imesainiwa na KRA eTIMS (au inasubiri KRA): haiwezi kufutwa au kurudishwa. Tengeneza hati ya mkopo (marejesho) badala yake.'),
    'erp.answer_only': ('The KRA receipt is filled in by Beep Tax only and cannot be changed.', 'Risiti ya KRA hujazwa na Beep Tax pekee na haiwezi kubadilishwa.'),
    'erp.not_allowed': ('Only accountants and managers can change Beep Tax and Beep SMS.', 'Ni wahasibu na mameneja pekee wanaoweza kubadilisha Beep Tax na Beep SMS.'),
    'erp.https': ('Beep only sends webhooks to an https address; receipts will arrive by polling.', 'Beep hutuma webhook kwa anwani ya https pekee; risiti zitafika kwa kuuliza.'),
    'erp.reason': ('Credit note reason (KRA)', 'Sababu ya hati ya mkopo (KRA)'),
    'erp.no_branch': ('Branch %s is not active in Beep Tax for this key.', 'Tawi %s halitumiki kwenye Beep Tax kwa ufunguo huu.'),
    'err.duplicate': ('Beep Tax already has another document with the number %s, so this one was not sent. If another system uses the same numbers, set a reference prefix; then use Send again.',
                      'Beep Tax tayari ina hati nyingine yenye nambari %s, hivyo hii haikutumwa. Ikiwa mfumo mwingine unatumia nambari zile zile, weka kiambishi cha marejeleo; kisha tumia Tuma tena.'),
    # Beep SMS.
    'sms.name': ('Beep SMS', 'Beep SMS'),
    'sms.key': ('Beep SMS API key', 'Ufunguo wa API wa Beep SMS'),
    'sms.sender': ('Sender ID', 'Kitambulisho cha mtumaji'),
    'sms.sender_help': ('Your approved sender ID (up to 11 letters or digits).', 'Kitambulisho chako cha mtumaji kilichoidhinishwa (hadi herufi au tarakimu 11).'),
    'sms.on_submit': ('SMS the customer when an invoice is submitted', 'Tuma SMS kwa mteja ankara inapowasilishwa'),
    'sms.on_paid': ('SMS the customer when an invoice is paid', 'Tuma SMS kwa mteja ankara inapolipwa'),
    'sms.consent': ('Agrees to SMS about invoices', 'Anakubali SMS kuhusu ankara'),
    'sms.consent_help': ('SMS go only to customers who agreed and have a mobile number.', 'SMS hutumwa tu kwa wateja waliokubali na wenye nambari ya simu.'),
    'sms.gateway': ('Send the system\'s own SMS through Beep SMS', 'Tuma SMS za mfumo kupitia Beep SMS'),
    'sms.tpl_submit': ('%s: invoice %s for %s. Thank you.', '%s: ankara %s ya %s. Asante.'),
    'sms.tpl_paid': ('%s: we received your payment for invoice %s (%s). Thank you.', '%s: tumepokea malipo yako ya ankara %s (%s). Asante.'),
    'sms.tpl_kra': (' KRA invoice %s.', ' Ankara ya KRA %s.'),
    'sms.sent': ('SMS sent', 'SMS imetumwa'),
    'sms.failed': ('SMS not sent: %s', 'SMS haikutumwa: %s'),
    'sms.uncertain': ('Beep SMS did not answer in time, so the SMS may or may not have gone. It is not sent again by itself (that could send it twice): check and use Send again if needed.',
                      'Beep SMS haikujibu kwa wakati, hivyo huenda SMS imetumwa au la. Haitumwi tena yenyewe (ingeweza kutumwa mara mbili): angalia na utumie Tuma tena ikihitajika.'),
    'sms.no_number': ('No valid mobile number.', 'Hakuna nambari halali ya simu.'),
    'sms.test_ok': ('Connected to Beep SMS: %s credits left.', 'Imeunganishwa na Beep SMS: zimebaki salio %s.'),
}

_over = {}


def override(texts):
    """A platform's own wording for some texts, same shape as TABLE."""
    global _over
    _over = dict(texts)


def is_swahili(lang):
    return str(lang or '').lower().startswith('sw')


def t(key, lang='en', args=()):
    row = _over.get(key) or ERP.get(key) or TABLE.get(key)
    s = row[1 if is_swahili(lang) else 0] if row else key
    if not args:
        return s
    return s % tuple(str(a) for a in args)
