from odoo import models, fields, api


class PosSession(models.Model):
    _inherit = 'pos.session'

    analytic_account_id = fields.Many2one(
        'account.analytic.account', string="Analytic Account",
        compute="_set_employee_branch", store=True, tracking=True, index='btree_not_null')

    @api.depends('config_id')
    def _set_employee_branch(self):
        """The Branch of the shop, kept as it was when the session opened
        (changing the shop's Branch later does not retag old sessions). A shop
        without a Branch falls back to the cashier's."""
        for rec in self:
            rec.analytic_account_id = (
                rec.config_id.analytic_account_id or rec.user_id.employee_id.analytic_account_id)
