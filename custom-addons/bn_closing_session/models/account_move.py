from odoo import models


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _post(self, soft=True):
        # the closing of a POS session leaves its entry in draft for Accounts:
        # Odoo posts it before matching its cash lines (the matches are
        # deferred, see pos.session._validate_session)
        keep_draft = self.env.context.get('bn_closing_draft_move_ids')
        if keep_draft:
            self = self.filtered(lambda move: move.id not in keep_draft)
        posted = super()._post(soft=soft)
        # the closing entry of a POS session, posted by Accounts after their
        # review: its reconciliations are made now
        sessions = self.env['pos.session'].sudo().search([('move_id', 'in', posted.ids)]) if posted else False
        if sessions:
            sessions._after_closing_entry_posted()
        return posted
