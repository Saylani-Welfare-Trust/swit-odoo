"""Stop Negative Stock at the Point of Sale.

The POS loads, for each storable product, what its stock location can still
give: free there (on hand, not reserved), less what the open sessions of that location have sold
and not taken out of stock yet (stock updated at session closing). The POS
shows it on each product, greys out what has none and refuses quantities
above it; the server checks it again when the order comes in."""
from collections import defaultdict

from odoo import _, models
from odoo.exceptions import UserError
from odoo.tools import float_compare


class PosSession(models.Model):
    _inherit = 'pos.session'

    def _loader_params_res_company(self):
        vals = super()._loader_params_res_company()
        vals['search_params']['fields'] += ['stop_negative_stock']
        return vals

    def _bn_stock_location(self):
        return self.config_id.picking_type_id.default_location_src_id

    def _bn_pos_available_qty(self, products, exclude_orders=None):
        """{product id: what the session's stock location can still give}
        for the storable ``products``, in the product unit."""
        location = self._bn_stock_location()
        storable = products.filtered(lambda p: p.type == 'product')
        if not location or not storable:
            return {}
        # free: on hand and not reserved by other transfers
        on_hand = {product.id: product.free_qty
                   for product in storable.sudo().with_context(location=location.id)}
        pending = self.env['pos.order']._bn_pending_qty(storable, location, exclude_orders)
        return {pid: qty - pending.get(pid, 0.0) for pid, qty in on_hand.items()}

    def _process_pos_ui_product_product(self, products):
        super()._process_pos_ui_product_product(products)
        records = self.env['product.product'].browse([p['id'] for p in products])
        available = self._bn_pos_available_qty(records)
        types = {product.id: product.type for product in records.sudo()}
        for product in products:
            product['bn_tracks_stock'] = types.get(product['id']) == 'product'
            product['bn_available_qty'] = available.get(product['id'], 0.0)


class PosOrder(models.Model):
    _inherit = 'pos.order'

    def _bn_pending_qty(self, products, location, exclude_orders=None):
        """Sold at ``location`` in sessions not closed and not taken out of
        stock yet (no transfer): {product id: quantity}."""
        domain = [
            ('product_id', 'in', products.ids),
            ('order_id.state', 'in', ('paid', 'done', 'invoiced')),
            ('order_id.session_id.state', '!=', 'closed'),
            ('order_id.picking_ids', '=', False),
            ('order_id.config_id.picking_type_id.default_location_src_id', '=', location.id),
        ]
        if exclude_orders:
            domain.append(('order_id', 'not in', exclude_orders.ids))
        pending = defaultdict(float)
        lines = self.env['pos.order.line'].sudo().search(domain)
        # goods their program moves itself (not the POS) take nothing here
        for line in lines - lines.order_id._bn_stock_elsewhere_lines():
            pending[line.product_id.id] += line.qty
        return pending

    def _bn_check_stock(self):
        """Stop Negative Stock: what the order takes must still be there, free
        at the counter's stock location, whether stock is updated at closing or
        in real time (Odoo would otherwise leave the order's transfer waiting)."""
        for order in self:
            if not order.company_id.stop_negative_stock or order.picking_ids:
                continue
            wanted = defaultdict(float)
            lines = order.lines - order._bn_stock_elsewhere_lines()
            for line in lines.filtered(lambda l: l.product_id.type == 'product'):
                wanted[line.product_id] += line.qty
            products = self.env['product.product'].concat(*[p for p, q in wanted.items() if q > 0])
            if not products:
                continue
            available = order.session_id._bn_pos_available_qty(products, exclude_orders=order)
            location = order.session_id._bn_stock_location()
            details = []
            for product in products:
                left = available.get(product.id, 0.0)
                if float_compare(wanted[product], left, precision_rounding=product.uom_id.rounding) > 0:
                    details.append(_('%(product)s at %(location)s: %(left)s %(unit)s left, %(wanted)s %(unit)s sold',
                                     product=product.display_name, location=location.display_name,
                                     left=round(left, 4), wanted=round(wanted[product], 4),
                                     unit=product.uom_id.name))
            if details:
                raise UserError(_('%(order)s: not enough stock (Stop Negative Stock is on).\n\n%(lines)s',
                                  order=order.pos_reference or order.name,
                                  lines='\n'.join('• %s' % d for d in details)))

    def _process_saved_order(self, draft):
        if not draft:
            self._bn_check_stock()
        return super()._process_saved_order(draft)
