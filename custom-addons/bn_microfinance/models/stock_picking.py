from odoo import models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def button_validate(self):
        """Override to auto-complete microfinance record when picking is validated"""
        res = super().button_validate()
        
        # Check if this picking is linked to a microfinance record
        for picking in self:
            if picking.origin and picking.state == 'done':
                # Search for microfinance record with this origin
                # Warehouse users need no Microfinance rights: the loan only
                # moves on when its own delivery / recovery is done.
                microfinance = self.env['microfinance'].sudo().search([
                    ('name', '=', picking.origin),
                    # ('state', '=', 'wfd')
                ], limit=1)
                
                if microfinance:
                    # Complete the microfinance record
                    microfinance._complete_application()
        
        return res

    def action_cancel(self):
        """A cancelled Microfinance delivery puts its loan back to Approved:
        Proceed makes a new one."""
        res = super().action_cancel()
        for picking in self.sudo().filtered(
                lambda p: p.state == 'cancel' and p.picking_type_id.program_type == 'microfinance_delivery'):
            loan = self.env['microfinance'].sudo().search([('picking_ids', 'in', picking.id)], limit=1)
            if loan.state == 'wfd' and not loan.in_recovery:
                loan._mf_set_state('approve')
        return res
