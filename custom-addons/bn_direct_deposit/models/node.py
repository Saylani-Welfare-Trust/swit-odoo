from odoo import api, models


class DirectDepositNode(models.Model):
    _inherit = 'direct.deposit'

    @api.model
    def _node_sources(self):
        # its own branch, else the document it pays for
        return super()._node_sources() + ['analytic_account_id', 'microfinance_id', 'medical_security_deposit_id',
                                          'qurbani_order_id']
