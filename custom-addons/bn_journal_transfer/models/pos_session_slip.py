from odoo import models


class POSSessionSlip(models.Model):
    _inherit = 'pos.session.slip'

    def _sync_deposit_items(self):
        # Journal Transfer pulls a slip's item once the session's entry is
        # posted, and the slip is locked from then on. A transfer pulled
        # before the entry went back to draft follows the slip as well.
        items = super()._sync_deposit_items()
        if items:
            self.env['journal.transfer'].sudo().search([('pos_move_line_id', 'in', items.ids)])._follow_slip_item()
        return items
