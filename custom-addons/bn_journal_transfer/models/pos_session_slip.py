from odoo import _, models
from odoo.exceptions import UserError


class POSSessionSlip(models.Model):
    _inherit = 'pos.session.slip'

    def _sync_deposit_items(self, added=None, removed_items=None):
        # Journal Transfer pulls a slip's item once the session's entry is
        # posted, and the slip is locked from then on. A transfer pulled
        # before the entry went back to draft follows the slip as well; a
        # slip removed must not have one (cancelled first).
        Transfer = self.env['journal.transfer'].sudo()
        if removed_items:
            transfers = Transfer.search([('pos_move_line_id', 'in', removed_items.ids), ('state', '!=', 'cancel')])
            if transfers:
                raise UserError(_(
                    'Deposit slip %(slip)s has the Journal Transfer %(transfer)s: cancel the transfer before '
                    'removing the slip.', slip=transfers[0].deposit_slip_no or transfers[0].descripiton,
                    transfer=transfers[0].name))
        items = super()._sync_deposit_items(added=added, removed_items=removed_items)
        if items:
            Transfer.search([('pos_move_line_id', 'in', items.ids)])._follow_slip_item()
        return items
