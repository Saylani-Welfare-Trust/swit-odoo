from odoo import _, api, models
from odoo.exceptions import UserError


class PosOrder(models.Model):
    _inherit = 'pos.order'

    @api.model
    def _check_pos_process_products(self, data):
        """A Donation In Kind product is recorded by the POS Action's form, not
        sold on a POS order (refund lines of an older order that had it pass)."""
        super()._check_pos_process_products(data)
        Product = self.env['product.product'].sudo()
        Line = self.env['pos.order.line'].sudo()
        refused = set()
        for line in data.get('lines') or []:
            vals = line[2] if isinstance(line, (list, tuple)) and len(line) > 2 else line
            if not isinstance(vals, dict) or not vals.get('product_id'):
                continue
            product = Product.browse(vals['product_id']).exists()
            if not product.is_donation_in_kind:
                continue
            refunded = vals.get('refunded_orderline_id') and Line.browse(vals['refunded_orderline_id']).exists()
            if refunded and refunded.product_id == product:
                continue
            refused.add(product.display_name)
        if refused:
            raise UserError(_(
                '%s cannot be sold on a POS order: record it with Actions → Donation In Kind.',
                ', '.join(sorted(refused))))
