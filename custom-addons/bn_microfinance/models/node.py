from odoo import api, models


class MicrofinanceNode(models.Model):
    _name = 'microfinance'
    _inherit = ['microfinance', 'node.document.mixin']

    @api.model
    def _node_sources(self):
        return super()._node_sources() + ['warehouse_location_id', 'recovered_location_id']


class MicrofinanceInstallmentHeaderNode(models.Model):
    """Paid at a POS: that POS's Branch / Site; else that of its application."""
    _inherit = 'microfinance.installment'

    @api.model
    def _node_sources(self):
        return super()._node_sources() + ['microfinance_id']
