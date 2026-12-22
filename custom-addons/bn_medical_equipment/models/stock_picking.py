from odoo import models, fields


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    is_medical_recovery = fields.Boolean('Is Medical Recovery')

    def button_validate(self):
        res = super().button_validate()
        # once the transfers are done (a wizard may still be open), as superuser:
        # the storekeeper needs no Medical Equipment rights
        Request = self.env['medical.equipment'].sudo()
        for picking in self.sudo().filtered(lambda p: p.state == 'done'):
            if picking.is_medical_recovery:
                Request.search([('name', '=', picking.origin),
                                ('state', '=', 'waiting_for_inventory_approval')], limit=1).state = 'recovered'
            else:
                Request.search([('picking_id', '=', picking.id)])._me_picking_done(picking)
        return res

    def action_cancel(self):
        res = super().action_cancel()
        Request = self.env['medical.equipment'].sudo()
        for picking in self.sudo().filtered(lambda p: p.state == 'cancel'):
            Request.search([('picking_id', '=', picking.id)])._me_picking_cancelled(picking)
        return res
