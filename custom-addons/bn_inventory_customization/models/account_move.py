from odoo import _, api, fields, models


class AccountMove(models.Model):
    _inherit = 'account.move'

    # The receipts (GRNs) this vendor bill was made from ("Confirm to Bill")
    receipt_picking_ids = fields.Many2many(
        'stock.picking', 'account_move_receipt_picking_rel', 'move_id', 'picking_id',
        string='Billed GRNs', copy=False, readonly=True)
    receipt_picking_count = fields.Integer(compute='_compute_receipt_picking_count')

    @api.depends('receipt_picking_ids')
    def _compute_receipt_picking_count(self):
        for move in self:
            move.receipt_picking_count = len(move.receipt_picking_ids)

    def action_view_receipt_pickings(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('GRNs billed on %s', self.name or _('the bill')),
            'res_model': 'stock.picking', 'view_mode': 'tree,form',
            'domain': [('id', 'in', self.receipt_picking_ids.ids)], 'context': {'create': False},
        }
