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
