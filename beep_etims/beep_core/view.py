# The KRA eTIMS block printed on invoices and shown on the invoice form (port of core/src/View.php receipt()). Every
# value is HTML-escaped here; the QR picture is a data: URI the platform makes from the checked KRA link.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import datetime
import html

from . import receipt as rcpt, strings

NAIROBI = datetime.timezone(datetime.timedelta(hours=3))
MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')
CSS = ('.beep-etims{margin:12px 0;font-size:11px}.beep-etims table{border-collapse:collapse}'
       '.beep-etims th{text-align:left;padding:1px 10px 1px 0;font-weight:600;vertical-align:top}'
       '.beep-etims code{word-break:break-all;font-size:10px}.beep-etims-test{color:#a15c00}.beep-etims-problem{color:#b42318}'
       '.beep-etims-qr img{width:110px;height:110px}.beep-etims-help{color:#555}')


def e(s):
    return html.escape(str(s), quote=True)


def date(iso):
    try:
        d = datetime.datetime.fromisoformat(str(iso).replace('Z', '+00:00'))
    except ValueError:
        return ''
    if d.tzinfo is None:
        d = d.replace(tzinfo=NAIROBI)
    d = d.astimezone(NAIROBI)
    return '%d %s %d, %02d:%02d' % (d.day, MONTHS[d.month - 1], d.year, d.hour, d.minute)


def rows(rc):
    rn = str(rc.get('receipt_no') or '')
    if rc.get('total_receipt_no'):
        rn = (rn + ' / ' + str(rc['total_receipt_no'])).strip(' /')
    cu = str(rc.get('sdc_id') or '')
    if rc.get('mrc_no'):
        cu = (cu + ' · ' + str(rc['mrc_no'])).strip(' ·')
    return [('rc.invoice_no', str(rc.get('invoice_no') or '')), ('rc.receipt_no', rn), ('rc.signed_at', date(rc.get('signed_at') or '')),
            ('rc.cu', cu), ('rc.internal_data', str(rc.get('internal_data') or '')), ('rc.signature', str(rc.get('signature') or ''))]


def receipt(rc, lang='en', qr_data_uri=''):
    h = ''
    if rc.get('test'):
        h += '<p class="beep-etims-test"><strong>%s</strong></p>' % e(strings.t('rc.test', lang))
    h += '<table class="beep-etims-receipt">'
    for k, v in rows(rc):
        if v:
            h += '<tr><th>%s</th><td><code>%s</code></td></tr>' % (e(strings.t(k, lang)), e(v))
    h += '</table>'
    if not rc.get('signature'):
        h += '<p class="beep-etims-help">%s</p>' % e(strings.t('rc.no_signature', lang))
    url = rcpt.safe_url(str(rc.get('qr_url') or ''))
    if url:
        img = ''
        if qr_data_uri and qr_data_uri.startswith('data:image/'):
            img = '<img src="%s" alt="%s"/>' % (e(qr_data_uri), e(strings.t('rc.qr', lang)))
        h += '<div class="beep-etims-qr">%s<div>%s · <a href="%s" target="_blank" rel="noopener noreferrer">%s</a></div></div>' % (
            img, e(strings.t('rc.qr', lang)), e(url), e(strings.t('rc.check', lang)))
    return h


def block(job, lang='en', qr_data_uri='', admin=False):
    """The whole block for one document: the receipt when signed, else its state (and the problem for staff)."""
    if not job:
        return ''
    title = strings.t('rc.title', lang) if job.get('kind') != 'credit' else strings.t('rc.credit', lang) + ' · ' + strings.t('rc.title', lang)
    h = '<div class="beep-etims"><div><strong>%s</strong></div>' % e(title)
    st = job.get('status')
    if st == 'signed':
        import json
        try:
            rc = json.loads(job.get('receipt') or '{}')
        except ValueError:
            rc = {}
        h += receipt(rc if isinstance(rc, dict) else {}, lang, qr_data_uri)
    elif st == 'failed':
        if admin:
            h += '<p class="beep-etims-problem">%s</p>' % e(strings.t('rc.failed', lang, (job.get('error') or '',)))
        else:
            h += '<p>%s</p>' % e(strings.t('rc.pending', lang))
    else:
        h += '<p><strong>%s</strong></p>' % e(strings.t('rc.pending', lang))
        if admin:
            h += '<p class="beep-etims-help">%s</p>' % e(strings.t('rc.pending_help', lang))
    return h + '</div>'
