from odoo import fields, models

TRANSFER_LOCATION_PARAM = 'bn_livestock_slaugther.transfer_location_id'


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    livestock_transfer_location_id = fields.Many2one(
        'stock.location', string='Livestock Transfer Destination', config_parameter=TRANSFER_LOCATION_PARAM,
        domain="[('usage', '=', 'internal')]",
        help="Proposed destination when slaughtered livestock is transferred (Transfer, not Bulk Transfer).")
