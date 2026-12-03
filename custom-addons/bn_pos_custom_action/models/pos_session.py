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


class PosSessionProcessProducts(models.Model):
    _inherit = 'pos.session'

    def _process_pos_ui_product_product(self, products):
        """Mark the process products (Donation Home Service charges,
        Microfinance Installment, ...): the POS hides them and only their POS
        Action adds them (``bn_pos_process``: the action's name)."""
        super()._process_pos_ui_product_product(products)
        process = self.env['pos.order']._pos_process_product_map(self.company_id)
        for product in products:
            product['bn_pos_process'] = process[product['id']][0] if product['id'] in process else False
