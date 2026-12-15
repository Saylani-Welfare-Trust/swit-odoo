from odoo import api, models

POS_GROUP = 'bn_advance_donation.advance_donation_pos_action_group'


class POSSession(models.Model):
    _inherit = 'pos.session'

    @api.model_create_multi
    def create(self, vals_list):
        """Opening a session gives its Point of Sale the Advance Donation payment
        method (open contracts), made by the system: nobody configures it."""
        for vals in vals_list:
            config = self.env['pos.config'].browse(vals.get('config_id') or self.env.context.get('default_config_id'))
            if config:
                config._add_advance_donation_payment_method()
        return super().create(vals_list)

    def _loader_params_product_product(self):
        """Advance Donation products are loaded in the POS of the cashiers of the
        POS Action group only."""
        result = super()._loader_params_product_product()
        result['search_params']['fields'].append('is_advance_donation')
        if not self.env.user.has_group(POS_GROUP):
            domain = result['search_params'].get('domain') or []
            result['search_params']['domain'] = ['&', ('is_advance_donation', '=', False)] + list(domain) \
                if domain else [('is_advance_donation', '=', False)]
        return result

    def _loader_params_pos_payment_method(self):
        result = super()._loader_params_pos_payment_method()
        result['search_params']['fields'].append('is_advance_donation')
        return result
