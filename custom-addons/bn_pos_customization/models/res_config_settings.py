from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    pos_bn_kept_refresh_minutes = fields.Integer(
        related='pos_config_id.bn_kept_refresh_minutes', readonly=False)
