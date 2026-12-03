from odoo import models


class PosSession(models.Model):
    _inherit = 'pos.session'

    def _loader_params_res_company(self):
        vals = super()._loader_params_res_company()
        # the product of the welfare amounts given out at the POS
        vals['search_params']['fields'] += ['welfare_product']
        return vals
