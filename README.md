# Beep eTIMS and Beep SMS for Odoo (Community 17.0)

Two Odoo modules (LGPL-3), built on the connectors' Python core (`beep_etims/beep_core`, a copy of `pycore/`, MIT):

| Module | Depends on | What it does |
|---|---|---|
| `beep_etims` | `account` | every posted customer invoice → KRA eTIMS through the Beep eTIMS API (queued, sent by a cron after the commit); credit notes → eTIMS credit notes; receipt + QR on the form and the PDF; signed invoices cannot be reset or cancelled |
| `beep_sms` | `beep_etims`, `sms` | SMS on posted / paid invoices (consent field on contacts), Odoo's own SMS through Beep SMS (`res.company._get_sms_api_class`, `sms.sms._split_by_api`) |

Install: unzip into an addons folder, update the apps list, install **Beep eTIMS (KRA)** (and **Beep SMS**). Set up:

Server options (odoo.conf, for tests only): `beep_etims_api_url`, `beep_sms_api_url` (a local fake; https host names or
127.0.0.1 only); `beep_etims_secret` (recommended in production: the key that encrypts the stored API keys).

This branch is for Odoo 17.0. Source and tests: Beep's eTIMS connectors.
