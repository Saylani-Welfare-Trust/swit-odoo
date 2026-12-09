from odoo import _, models
from odoo.exceptions import UserError


class PosConfig(models.Model):
    _inherit = 'pos.config'

    def _open_session_of_another_user(self):
        """The shop's open session when someone other than the current user opened it.

        Read with sudo: the "POS Session User Only" and Branch / Site rules hide
        another user's session, and Odoo would then let this user walk into it.
        """
        self.ensure_one()
        session = self.env['pos.session'].sudo().search([
            ('config_id', '=', self.id),
            ('state', 'in', ('opening_control', 'opened', 'closing_control')),
            ('rescue', '=', False),
        ], limit=1)
        if session and session.user_id != self.env.user and not self.env.user._is_superuser():
            return session
        return self.env['pos.session']

    def _check_session_not_opened_by_another_user(self):
        for config in self:
            session = config._open_session_of_another_user()
            if session:
                raise UserError(_(
                    "%(shop)s is open by %(user)s (session %(session)s).\n\n"
                    "Only %(user)s can continue selling in it. It can be opened by "
                    "another user once %(user)s has closed the session.",
                    shop=config.name, user=session.user_id.name, session=session.name,
                ))

    def open_ui(self):
        self._check_session_not_opened_by_another_user()
        return super().open_ui()
