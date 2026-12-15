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

    def _check_opened_by_current_user(self):
        # another user (any Branch / Site) cannot enter a session someone else opened:
        # their orders would land in it without that cashier closing it
        self.config_id._check_session_not_opened_by_another_user()

    def login(self):
        # /pos/ui reaches the session without the dashboard's Open / Continue button
        self._check_opened_by_current_user()
        return super().login()

    def load_pos_data(self):
        self._check_opened_by_current_user()
        return super().load_pos_data()
