from odoo import models, fields


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    # saved as the system parameter create_dhs_record reads (it was not saved before)
    enable_qurbani = fields.Boolean(
        'Enable Qurbani', config_parameter='enable_qurbani',
        help="A Donation Home Service created from the POS books its Qurbani (hissa).")
