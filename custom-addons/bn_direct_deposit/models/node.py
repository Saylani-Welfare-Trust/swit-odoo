from odoo import api, models


class DirectDepositNode(models.Model):
    _name = 'direct.deposit'
    _inherit = ['direct.deposit', 'bn.program.location.mixin']

    # --- Source / Destination Location dropdowns (goods paid for) ------------
    _bn_location_program = 'direct_deposit'

    def _bn_location_depends(self):
        return ['analytic_account_id', 'user_id', 'direct_deposit_line_ids.product_id',
                'direct_deposit_line_ids.quantity']

    def _bn_location_branch(self):
        return self.analytic_account_id

    def _bn_location_user(self):
        return self.user_id or self.env.user

    def _bn_location_needs(self):
        return [(line.product_id, line.quantity) for line in self._get_non_donor_lines()
                if line.product_id.detailed_type == 'product']

    @api.model
    def _node_sources(self):
        # its own branch, else the document it pays for
        return super()._node_sources() + ['analytic_account_id', 'microfinance_id', 'medical_security_deposit_id',
                                          'qurbani_order_id']
