# What the settings page says after "Test the connection" (GET /account): which business, KRA PIN, mode and branches the
# key is for, and what is still missing.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

import datetime

from . import strings, view


def check(o, lang='en', branch=''):
    """{'ok', 'lines', 'account', 'business'}: ok only when the key is of one business of Beep Tax."""
    d = o.data
    if o.http != 200 or not isinstance(d.get('id'), int) or 'business' not in d:
        return _no(strings.t('set.test_fail', lang, (o.message or o.code or 'HTTP %s' % o.http,)))
    b = d['business']
    if not isinstance(b, dict):
        return _no(strings.t('set.key_several', lang))
    lines = [strings.t('set.test_ok', lang, (b.get('name') or '', b.get('tax_id') or '', d.get('mode') or ''))]
    active = [x for x in b.get('branches') or [] if isinstance(x, dict) and x.get('status') == 'active']
    if active:
        lines.append(strings.t('set.branches', lang, (', '.join(('%s %s' % (x.get('code') or '', x.get('name') or '')).strip() for x in active),)))
    if b.get('ready') is not True:
        lines.append(strings.t('set.not_ready', lang))
    elif (branch or '00') not in [x.get('code') for x in active]:
        lines.append(strings.t('erp.no_branch', lang, (branch or '00',)))
    return {'ok': True, 'lines': lines, 'account': str(d['id']), 'business': str(b.get('id') or '')[:64]}


def _no(text):
    return {'ok': False, 'lines': [text], 'account': '', 'business': ''}


def problem(store, shop, key_is_old, lang='en'):
    """Why nothing is being sent for a company, in words for its settings page; '' when all is well."""
    if key_is_old:
        return strings.t('set.key_old', lang)
    s = store.state(shop)
    kind, _, why = s['problem'].partition(':')
    if kind == 'auth':
        return strings.t('set.key_several', lang) if why == 'business_required' else strings.t('ls.auth', lang, (why,))
    if kind == 'hold':
        return strings.t('ls.balance', lang) if why.startswith('balance') else strings.t('ls.hold', lang, (why.partition('|')[2],))
    if kind == 'down' and s['failures'] >= 3:
        since = view.date(datetime.datetime.fromtimestamp(s['last_ok_at'], view.NAIROBI).isoformat()) if s['last_ok_at'] else '—'
        return strings.t('ls.outage', lang, (since,))
    return ''
