"""Stop Negative Stock (Inventory settings): no stock move may leave a
negative quantity in a warehouse location (internal), and no sale order is
confirmed for more than the warehouse has free. On Hand is shown on the lines
that take stock, so the user sees it before ordering."""
from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare


class ResCompany(models.Model):
    _inherit = 'res.company'

    stop_negative_stock = fields.Boolean(
        'Stop Negative Stock',
        help='No stock may go below zero in a warehouse location: deliveries, transfers, POS sales, '
             'consumptions and inventory adjustments taking more than is on hand are refused, and sale '
             'orders asking for more than the warehouse has free are not confirmed.')


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    stop_negative_stock = fields.Boolean(related='company_id.stop_negative_stock', readonly=False)


def _short_message(product, location, on_hand, wanted=None):
    unit = product.uom_id.name
    text = _('%(product)s at %(location)s: %(on_hand)s %(unit)s on hand',
             product=product.display_name, location=location.display_name,
             on_hand=round(on_hand, 4), unit=unit)
    if wanted is not None:
        text += _(', %(wanted)s %(unit)s asked', wanted=round(wanted, 4), unit=unit)
    return text


class StockWarehouse(models.Model):
    _inherit = 'stock.warehouse'

    @api.model
    def _on_hand_for_branch(self, product, branch):
        """On hand of ``product`` in the warehouse of a Branch / Site (its
        Default Warehouse, else the closest one up the tree); company-wide when
        the branch has none. Read as superuser: program users need not have
        Inventory rights."""
        product = product.sudo()
        if not product or product.type != 'product':
            return 0.0
        try:
            warehouse = self.sudo()._warehouse_for_branch(branch) if branch else self.browse()
        except UserError:
            # several warehouses and no Default Warehouse: all of them
            warehouse = self.sudo()._branch_warehouses(branch)
        if warehouse:
            product = product.with_context(warehouse=warehouse.ids)
        return product.qty_available


class StockMove(models.Model):
    _inherit = 'stock.move'

    source_on_hand_qty = fields.Float(
        'On Hand at Source', compute='_compute_source_on_hand_qty', compute_sudo=True, digits='Product Unit of Measure',
        help='On hand at the source location (in the product unit).')

    @api.depends('product_id', 'location_id')
    def _compute_source_on_hand_qty(self):
        for move in self:
            location = move.location_id
            move.source_on_hand_qty = move.product_id.with_context(location=location.id).qty_available \
                if move.product_id and location.usage == 'internal' else 0.0

    def _action_done(self, cancel_backorder=False):
        moves = super()._action_done(cancel_backorder=cancel_backorder)
        moves._check_negative_stock()
        return moves

    def _check_negative_stock(self):
        """Once moves are done: refused when a quant of what they took is
        below zero in an internal location (Stop Negative Stock)."""
        lines = self.move_line_ids.filtered(
            lambda l: l.location_id.usage == 'internal' and l.product_id.type == 'product'
            and l.company_id.stop_negative_stock)
        if not lines:
            return
        Quant = self.env['stock.quant'].sudo()
        quants = Quant.search([('product_id', 'in', lines.product_id.ids),
                               ('location_id', 'in', lines.location_id.ids), ('quantity', '<', 0)])
        pairs = {(line.product_id, line.location_id) for line in lines}
        short = defaultdict(float)
        for quant in quants:
            if (quant.product_id, quant.location_id) not in pairs:
                continue
            if float_compare(quant.quantity, 0.0, precision_rounding=quant.product_id.uom_id.rounding) < 0:
                short[(quant.product_id, quant.location_id)] += quant.quantity
        if not short:
            return
        details = []
        for (product, location) in short:
            on_hand = product.with_context(location=location.id).qty_available
            details.append(_short_message(product, location, on_hand))
        raise UserError(_('Not enough stock (Stop Negative Stock is on): this would leave a negative quantity.\n\n%s',
                          '\n'.join('• %s' % d for d in details)))


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _check_stock_before_confirm(self):
        """Stop Negative Stock: a sale order asks at most what its warehouse
        has free (on hand, not reserved), product by product."""
        for order in self.filtered(lambda o: o.company_id.stop_negative_stock and o.warehouse_id):
            wanted = defaultdict(float)
            for line in order.order_line.filtered(lambda l: l.product_id.type == 'product' and not l.display_type):
                wanted[line.product_id] += line.product_uom._compute_quantity(
                    line.product_uom_qty, line.product_id.uom_id)
            details = []
            for product, quantity in wanted.items():
                free = product.with_context(warehouse=order.warehouse_id.id).free_qty
                if float_compare(quantity, free, precision_rounding=product.uom_id.rounding) > 0:
                    details.append(_short_message(product, order.warehouse_id.lot_stock_id, free, quantity))
            if details:
                raise UserError(_('%(order)s cannot be confirmed: not enough stock (Stop Negative Stock is on).\n\n%(lines)s',
                                  order=order.name, lines='\n'.join('• %s' % d for d in details)))

    def action_confirm(self):
        self._check_stock_before_confirm()
        return super().action_confirm()


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    warehouse_on_hand_qty = fields.Float(
        'On Hand', compute='_compute_warehouse_on_hand_qty', digits='Product Unit of Measure',
        help="On hand in the order's warehouse (in the product unit).")
    warehouse_free_qty = fields.Float(
        'Free', compute='_compute_warehouse_on_hand_qty', digits='Product Unit of Measure',
        help="On hand in the order's warehouse and not reserved (in the product unit).")
    product_base_uom_id = fields.Many2one(related='product_id.uom_id', string='Product Unit')

    @api.depends('product_id', 'order_id.warehouse_id')
    def _compute_warehouse_on_hand_qty(self):
        for line in self:
            warehouse = line.order_id.warehouse_id
            if line.product_id.type == 'product' and warehouse:
                product = line.product_id.with_context(warehouse=warehouse.id)
                line.warehouse_on_hand_qty = product.qty_available
                line.warehouse_free_qty = product.free_qty
            else:
                line.warehouse_on_hand_qty = line.warehouse_free_qty = 0.0
