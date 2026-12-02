"""Selling in a packaging at the POS (e.g. Carton of 10): the line keeps its
quantity in the product's unit, so stock and prices follow; the packaging
chosen is only kept to show "2 Carton" on the line and the receipt."""
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class PosOrderLine(models.Model):
    _inherit = 'pos.order.line'

    bn_packaging_id = fields.Many2one('product.packaging', string='Sold in Packaging', readonly=True,
                                      help='The quantity is in the product unit: Quantity / packaging quantity packs.')
    bn_packaging_qty = fields.Float('Packs', compute='_compute_bn_packaging_qty', digits='Product Unit of Measure')

    @api.depends('qty', 'bn_packaging_id')
    def _compute_bn_packaging_qty(self):
        for line in self:
            pack = line.bn_packaging_id
            line.bn_packaging_qty = line.qty / pack.qty if pack and pack.qty else 0.0

    def _export_for_ui(self, orderline):
        result = super()._export_for_ui(orderline)
        result['bn_packaging_id'] = orderline.bn_packaging_id.id
        return result

    @api.constrains('bn_packaging_id', 'product_id')
    def _check_bn_packaging(self):
        for line in self.filtered('bn_packaging_id'):
            if line.bn_packaging_id.product_id != line.product_id or line.bn_packaging_id.qty <= 0:
                raise ValidationError(_('%(packaging)s is not a packaging of %(product)s.',
                                        packaging=line.bn_packaging_id.display_name,
                                        product=line.product_id.display_name))


class PosSession(models.Model):
    _inherit = 'pos.session'

    def _process_pos_ui_product_product(self, products):
        super()._process_pos_ui_product_product(products)
        packagings = self.env['product.packaging'].sudo().search_read(
            [('product_id', 'in', [p['id'] for p in products]), ('qty', '>', 0)],
            ['product_id', 'name', 'qty'], order='qty')
        by_product = {}
        for packaging in packagings:
            by_product.setdefault(packaging['product_id'][0], []).append(
                {'id': packaging['id'], 'name': packaging['name'], 'qty': packaging['qty']})
        for product in products:
            product['bn_packagings'] = by_product.get(product['id'], [])
