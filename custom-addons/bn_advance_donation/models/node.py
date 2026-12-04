from odoo import api, models


class AdvanceDonationNode(models.Model):
    _name = 'advance.donation'
    _inherit = ['advance.donation', 'node.document.mixin']

    @api.model
    def _node_sources(self):
        return super()._node_sources() + []


class AdvanceDonationReceiptHeaderNode(models.Model):
    """Paid at a POS: that POS's Branch / Site; else that of its advance donation."""
    _inherit = 'advance.donation.receipt'

    @api.model
    def _node_sources(self):
        return super()._node_sources() + ['donation_id']
