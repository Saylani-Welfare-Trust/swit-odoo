from odoo import models


class PosSession(models.Model):
    _inherit = 'pos.session'

    def _loader_params_res_partner(self):
        vals = super()._loader_params_res_partner()
        vals["search_params"]["fields"] += ["categories"]
        return vals

    def _loader_params_res_country(self):
        # the donor form offers the phone codes without asking the server (works offline)
        vals = super()._loader_params_res_country()
        vals["search_params"]["fields"] += ["phone_code"]
        return vals

    def _loader_params_res_users(self):
        vals = super()._loader_params_res_users()
        vals["search_params"]["fields"] += ["branch_code", "branch_name"]
        return vals
