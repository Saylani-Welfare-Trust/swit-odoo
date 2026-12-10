from odoo import api, models


class PosOrder(models.Model):
    _inherit = 'pos.order'

    @api.model
    def _pos_process_products(self):
        """Donation Home Service charges: added by its POS Action (extra_data['dhs'])."""
        res = super()._pos_process_products()
        res['donation_home_service_product'] = ('dhs',)
        return res

    def _pos_documents(self, extra_data):
        res = super()._pos_documents(extra_data)
        dhs_id = (extra_data.get('dhs') or {}).get('dhs_id')
        return res + [self.env['donation.home.service'].browse(dhs_id).exists() if dhs_id else self.env['donation.home.service']]
