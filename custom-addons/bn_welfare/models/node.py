from odoo import api, fields, models


class WelfareNode(models.Model):
    _name = 'welfare'
    _inherit = ['welfare', 'node.document.mixin']

    @api.model
    def _node_employee_fields(self):
        return super()._node_employee_fields() + ['employee_id']

    @api.model
    def _node_sources(self):
        return super()._node_sources() + []


class WelfareLineNode(models.Model):
    _name = 'welfare.line'
    _inherit = ['welfare.line', 'bn.program.location.mixin']

    # --- Source / Destination Location dropdowns (In Kind deliveries) ---------
    _bn_location_program = 'welfare'

    def _bn_location_depends(self):
        return ['product_id', 'quantity', 'disbursement_category_id', 'analytic_account_id', 'node_id']

    def _bn_location_branch(self):
        return self.pos_analytic_account_id or self.analytic_account_id or self.node_id

    def _bn_location_needs(self):
        # only an In Kind line takes goods (by name: older databases have two)
        if self.disbursement_category_id.name != 'In Kind':
            return []
        return [(self.product_id, self.quantity)]

    @api.model
    def _node_employee_fields(self):
        return super()._node_employee_fields() + ['assigned_officer_id']

    # Branch picker: only the user's branches (their Branches / Sites)
    analytic_account_id = fields.Many2one(context={'branch_scope': True})

    @api.model
    def _node_sources(self):
        # its own branch, else its application's Branch / Site
        return super()._node_sources() + ['analytic_account_id', 'welfare_id']


class WelfareRecurringLineNode(models.Model):
    _name = 'welfare.recurring.line'
    _inherit = ['welfare.recurring.line', 'bn.program.location.mixin']

    # --- Source / Destination Location dropdowns (In Kind deliveries) ---------
    _bn_location_program = 'welfare'

    def _bn_location_depends(self):
        return ['product_id', 'quantity', 'disbursement_category_id', 'analytic_account_id', 'node_id']

    def _bn_location_branch(self):
        return self.analytic_account_id or self.node_id

    def _bn_location_needs(self):
        # only an In Kind line takes goods (by name: older databases have two)
        if self.disbursement_category_id.name != 'In Kind':
            return []
        return [(self.product_id, self.quantity)]

    @api.model
    def _node_employee_fields(self):
        return super()._node_employee_fields() + ['assigned_officer_id']

    # Branch picker: only the user's branches (their Branches / Sites)
    analytic_account_id = fields.Many2one(context={'branch_scope': True})

    @api.model
    def _node_sources(self):
        # its own branch, else its application's Branch / Site
        return super()._node_sources() + ['analytic_account_id', 'welfare_id']
