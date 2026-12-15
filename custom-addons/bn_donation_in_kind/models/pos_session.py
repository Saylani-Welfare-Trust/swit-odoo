from odoo import _, models


class POSSession(models.Model):
    _inherit = 'pos.session'

    def _loader_params_product_product(self):
        result = super()._loader_params_product_product()
        result['search_params']['fields'].append('is_donation_in_kind')
        return result

    def _process_pos_ui_product_product(self, products):
        """Donation In Kind products are given through the POS Action's form,
        never sold through the cart: the POS hides them like the process products."""
        super()._process_pos_ui_product_product(products)
        for product in products:
            if product.get('is_donation_in_kind') and not product.get('bn_pos_process'):
                product['bn_pos_process'] = _('Donation In Kind')

    def _get_pos_ui_product_product(self, params):
        """Every Donation In Kind product of the company is loaded, whatever
        its POS settings (Available in POS, Can be Sold, the shop's
        categories): the Donation In Kind form lists them all, also offline.
        They stay hidden from the product list (process products)."""
        products = super()._get_pos_ui_product_product(params)
        loaded = {product['id'] for product in products}
        din = self.env['product.product'].with_context(**params['context']).search([
            *self.env['product.product']._check_company_domain(self.company_id),
            ('is_donation_in_kind', '=', True),
            ('id', 'not in', list(loaded)),
        ])
        if din:
            extra = din.read(params['search_params']['fields'])
            self._process_pos_ui_product_product(extra)
            products.extend(extra)
        return products
