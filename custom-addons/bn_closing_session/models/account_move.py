from odoo import models


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _post(self, soft=True):
        posted = super()._post(soft=soft)
        # the closing entry of a POS session, posted by Accounts after their
        # review: its reconciliations are made now
        sessions = self.env['pos.session'].sudo().search([('move_id', 'in', posted.ids)]) if posted else False
        if sessions:
            sessions._after_closing_entry_posted()
        return posted
