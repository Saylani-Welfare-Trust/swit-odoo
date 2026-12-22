from odoo import fields, models

from .pos_order import MEDICAL_DELIVERY


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    # the delivery of a prescription's bill (pos.order._bn_medical_deliver)
    medical_prescription_id = fields.Many2one(
        'medical.prescription', 'Prescription', readonly=True, copy=False, index='btree_not_null')

    def _prepare_picking_vals(self, partner, picking_type, location_id, location_dest_id):
        vals = super()._prepare_picking_vals(partner, picking_type, location_id, location_dest_id)
        # the goods of a prescription's bill leave from its location, not the counter's
        source = self.env.context.get(MEDICAL_DELIVERY)
        if source:
            vals['location_id'] = source
        return vals
