# -*- coding: utf-8 -*-
import logging
import re
import threading
from difflib import SequenceMatcher

from odoo import api, models
from odoo.exceptions import UserError

from .res_partner import skip_required_fields

_logger = logging.getLogger(__name__)

# "Saif ur Rahman" / "Saif ur rehman" is 0.92, "Jami Raza Khan" / "Jami raza" 0.80
SIMILAR_NAME = 0.85
CODE_RE = re.compile(r'\((\w+)\)\s*$')


def _normalize(text):
    """'Umair Parvaiz (15309)' and 'umair parvaiz(15309)' are the same name"""
    return re.sub(r'[\W_]+', '', text or '').lower()


class ResPartner(models.Model):
    _inherit = 'res.partner'

    @api.model
    def _similar_users(self, name, users):
        """The internal users whose name is spelled a little differently. The
        "(code)" after a name is compared on its own: another code is another person."""
        def split(text):
            code = CODE_RE.search(text or '')
            return _normalize(CODE_RE.sub('', text or '')), code and code.group(1)

        key, code = split(name)
        similar, same_code = users.browse(), users.browse()
        for user in users.filtered(lambda u: not u.share):
            user_key, user_code = split(user.name)
            if code and user_code and code != user_code:
                continue
            if SequenceMatcher(None, key, user_key, autojunk=False).ratio() >= SIMILAR_NAME:
                similar |= user
                if code and code == user_code:
                    same_code |= user
        return same_code or similar

    @api.model
    def _auto_register_users(self, names):
        """The users with these names or logins (archived ones too), else with
        a name spelled a little differently. A name that matches no user, or
        several, is left out with a warning."""
        all_users = self.env['res.users'].sudo().with_context(active_test=False).search([])
        users = self.env['res.users'].sudo()
        for name in names:
            key = _normalize(name)
            if not key:
                continue
            found = (all_users.filtered(lambda u: _normalize(u.login) == key)
                     or all_users.filtered(lambda u: _normalize(u.name) == key))
            code = CODE_RE.search(name)
            if not found and code:
                # "Name(code)": the code can be the login
                found = all_users.filtered(lambda u: _normalize(u.login) == _normalize(code.group(1)))
            if not found:
                found = self._similar_users(name, all_users)
                if len(found) == 1:
                    _logger.info('Auto register donees: "%s" taken as the user "%s" (login: %s).',
                                 name, found.name, found.login)
            if len(found) == 1:
                users |= found
            elif found:
                _logger.warning('Auto register donees: several users match "%s" (logins: %s), skipped. '
                                'Use the login in the scheduled action.', name, ', '.join(found.mapped('login')))
            else:
                _logger.warning('Auto register donees: no user "%s", skipped.', name)
        return users

    @api.model
    def _cron_register_draft_donees(self, user_names):
        """Scheduled action: register the donees in Draft or Change Request
        created by these users, even with required fields still empty. The other checks stay (duplicate,
        under 18, CNIC expiry): a donee failing one is logged and keeps its status."""
        users = self._auto_register_users(user_names)
        donee_tag = self.env.ref('bn_profile_management.donee_partner_category')
        donees = self.search([
            ('state', 'in', ('draft', 'change_request')),
            ('category_id', 'in', donee_tag.ids),
            ('create_uid', 'in', users.ids),
        ], order='id')
        testing = getattr(threading.current_thread(), 'testing', False)
        registered = self.browse()
        for donee in donees:
            try:
                with self.env.cr.savepoint(), skip_required_fields():
                    donee.action_register()
                registered |= donee
            except UserError as e:  # ValidationError included
                _logger.warning('Auto register donees: contact %s not registered: %s', donee.id, e)
            except Exception:
                _logger.exception('Auto register donees: contact %s not registered', donee.id)
            if not testing:
                # keeps what is done if the run hits the time limit, and frees the ID sequence
                self.env.cr.commit()
        _logger.info('Auto register donees: %s of %s draft / change request donees registered', len(registered), len(donees))
        return registered
