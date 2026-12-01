from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    counter = fields.Integer(related="pos_config_id.counter", readonly=False)
