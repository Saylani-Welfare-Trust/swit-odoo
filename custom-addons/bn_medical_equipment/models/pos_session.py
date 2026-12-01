from odoo import models


class POSSession(models.Model):
    _inherit = 'pos.session'


    def _loader_params_product_product(self):
        result = super()._loader_params_product_product()
        result['search_params']['fields'].append('is_medical_equipment')
        return result

    def _loader_params_res_company(self):
        vals = super()._loader_params_res_company()
        # the security deposit product of the Medical Equipment actions
        vals['search_params']['fields'] += ['medical_equipment_security_depsoit_product']
        return vals
