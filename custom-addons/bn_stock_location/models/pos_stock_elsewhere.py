from odoo import api, models


class POSOrderStockElsewhere(models.Model):
    _inherit = 'pos.order'

    def _bn_stock_elsewhere_lines(self):
        """Lines of these orders whose goods are moved by their program, not by
        the POS (e.g. the equipment of a Medical Equipment request, delivered
        from the program's location when the request is validated): the POS
        makes no stock move for them, else they would leave stock twice."""
        return self.env['pos.order.line']


class StockPickingStockElsewhere(models.Model):
    _inherit = 'stock.picking'

    @api.model
    def _create_picking_from_pos_order_lines(self, location_dest_id, lines, picking_type, partner=False):
        # at once (real-time) and at the closing of the session alike
        lines -= lines.order_id._bn_stock_elsewhere_lines()
        return super()._create_picking_from_pos_order_lines(location_dest_id, lines, picking_type, partner=partner)
