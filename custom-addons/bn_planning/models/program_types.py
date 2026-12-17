from odoo import _, api, models


class StockWarehouse(models.Model):
    _inherit = 'stock.warehouse'

    @api.model
    def _program_type_specs(self):
        """Operation types of this module, one per warehouse
        (see bn_stock_location stock_warehouse.py)."""
        specs = super()._program_type_specs()
        specs.update({
            'planning': {
                'name': _('Monthly Planning'), 'code': 'internal', 'sequence_code': 'MPL',
                'src': 'stock', 'dest': None,
            },
        })
        return specs

    @api.model
    def _setup_program_types(self):
        """Each program module installed or upgraded: the planning programs
        get its operation types (once)."""
        res = super()._setup_program_types()
        self.env['planning.program']._setup_default_types()
        return res
