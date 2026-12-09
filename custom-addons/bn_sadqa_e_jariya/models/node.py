from odoo import api, fields, models


class SadqaJariyaNode(models.Model):
    _name = 'sadqa.jariya'
    _inherit = ['sadqa.jariya', 'node.document.mixin']

    @api.model
    def _node_employee_fields(self):
        return super()._node_employee_fields() + ['employee_id']

    @api.model
    def _node_sources(self):
        return super()._node_sources() + []


class SadqaJariyaLineNode(models.Model):
    _name = 'sadqa.jariya.line'
    _inherit = ['sadqa.jariya.line', 'bn.program.location.mixin']

    # --- Source / Destination Location dropdowns (In Kind deliveries) ---------
    _bn_location_program = 'sadqa_jariya'

    def _bn_location_depends(self):
        return ['product_id', 'quantity', 'disbursement_category_id', 'analytic_account_id', 'node_id']

    def _bn_location_branch(self):
        return self.pos_analytic_account_id or self.analytic_account_id or self.node_id

    def _bn_location_needs(self):
        if self.disbursement_category_id.name != 'In Kind':
            return []
        return [(self.product_id, self.quantity)]
    # Branch picker: only the user's branches (their Branches / Sites)
    analytic_account_id = fields.Many2one(context={'branch_scope': True})

    @api.model
    def _node_sources(self):
        # its own branch, else its application's Branch / Site
        return super()._node_sources() + ['analytic_account_id', 'application_id']


class SadqaJariyaRecurringLineNode(models.Model):
    _name = 'sadqa.jariya.recurring.line'
    _inherit = ['sadqa.jariya.recurring.line', 'bn.program.location.mixin']

    # --- Source / Destination Location dropdowns (In Kind deliveries) ---------
    _bn_location_program = 'sadqa_jariya'

    def _bn_location_depends(self):
        return ['product_id', 'quantity', 'disbursement_category_id', 'analytic_account_id', 'node_id']

    def _bn_location_branch(self):
        return self.pos_analytic_account_id or self.analytic_account_id or self.node_id

    def _bn_location_needs(self):
        if self.disbursement_category_id.name != 'In Kind':
            return []
        return [(self.product_id, self.quantity)]
    # Branch picker: only the user's branches (their Branches / Sites)
    analytic_account_id = fields.Many2one(context={'branch_scope': True})

    @api.model
    def _node_sources(self):
        # its own branch, else its application's Branch / Site
        return super()._node_sources() + ['analytic_account_id', 'application_id']
