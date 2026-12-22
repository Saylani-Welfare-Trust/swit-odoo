from odoo import models, fields


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    recurring_line_id = fields.Many2one('welfare.recurring.line', string='Welfare Recurring Line', store=True)
    welfare_line_id = fields.Many2one('welfare.line', string='Welfare Line', store=True)

    def button_validate(self):
        """A validated delivery disburses its line: once the transfer is done (a
        backorder or confirmation wizard may still be open), as superuser (the
        warehouse user needs no Welfare access)."""
        res = super().button_validate()
        for picking in self.sudo().filtered(lambda p: p.state == 'done'):
            line = picking.recurring_line_id or picking.welfare_line_id
            if line.state == 'delivered':
                line.action_disbursed()
        return res

    def action_cancel(self):
        """A cancelled delivery puts its line back to Draft: it can be delivered again."""
        res = super().action_cancel()
        for picking in self.sudo().filtered(lambda p: p.state == 'cancel'):
            line = picking.recurring_line_id or picking.welfare_line_id
            if line.state == 'delivered':
                line.state = 'draft'
        return res
