# A document that cannot be described for eTIMS (another currency, a tax rate with no eTIMS type): kept as
# "Needs attention" with the reason in plain words. Port of core/src/BuildError.php.
#
# Copyright (C) 2026 Beep Africa Technologies Limited. MIT licence (see LICENSE).

from . import strings


class BuildError(Exception):
    def __init__(self, key, args=()):
        self.key = key
        self.args_ = tuple(args)
        super().__init__(strings.t(key, 'en', self.args_))
