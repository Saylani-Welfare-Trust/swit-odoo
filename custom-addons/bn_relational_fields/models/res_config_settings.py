from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    relational_allow_create_open = fields.Boolean(
        'Allow Create and Open on Many2one / Many2many Fields',
        config_parameter='relational_fields.allow_create_open',
        help='Off (default): every many2one and many2many field only selects existing records. '
             'No "Create", no "Create and edit...", no link to open the record, and no "New" '
             'in the search dialog. Records are created from their own menus.')
