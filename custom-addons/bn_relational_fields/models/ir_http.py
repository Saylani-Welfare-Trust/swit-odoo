from odoo import api, models

PARAM = 'bn_relational_fields.allow_create_open'


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    @api.model
    def _bn_relational_lock(self):
        """On unless an administrator allows Create / Open again in Settings."""
        return not self.env['ir.config_parameter'].sudo().get_param(PARAM)

    def session_info(self):
        info = super().session_info()
        info['bn_relational_lock'] = self._bn_relational_lock()
        return info
