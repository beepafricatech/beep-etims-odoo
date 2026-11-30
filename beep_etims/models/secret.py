# Keys at rest: ir.config_parameter is plain text and readable by more people than should see an API key, so keys
# are kept in fields only administrators can read (groups="base.group_system"), encrypted with Fernet (AES-128-CBC +
# HMAC-SHA256, from the cryptography package Odoo already needs). The encryption key comes from the server's
# configuration file (option beep_etims_secret, recommended: then a database dump alone does not reveal the keys),
# else from the database's own secret.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. License LGPL-3.0 or later.

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken

from odoo.tools import config


def _fernet(env):
    seed = config.get('beep_etims_secret') or env['ir.config_parameter'].sudo().get_param('database.secret') or ''
    if not seed:
        raise ValueError('no secret to encrypt with')
    key = base64.urlsafe_b64encode(hashlib.sha256(('beep-etims-keys|' + seed).encode()).digest())
    return Fernet(key)


def seal(env, plain):
    if not plain:
        return False
    return _fernet(env).encrypt(plain.encode()).decode()


def unseal(env, sealed):
    if not sealed:
        return ''
    try:
        return _fernet(env).decrypt(sealed.encode()).decode()
    except (InvalidToken, ValueError):
        return ''
