# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError
from odoo.tools import format_amount


class AccountPaymentRegister(models.TransientModel):
    _inherit = 'account.payment.register'

    # The amount of the wizard stays the tax-included one, so the bill is settled for all of it;
    # the payment is created for what is left after the tax (see account.payment).
    payment_tax_id = fields.Many2one(
        'account.tax', string='Payment Tax', check_company=True, domain="[('type_tax_use', '=', 'purchase')]",
        help='Tax deducted from the tax-included amount.')
    payment_tax_amount = fields.Monetary(string='Tax Amount', compute='_compute_payment_tax_amount')
    payment_net_amount = fields.Monetary(string='Net Amount', compute='_compute_payment_tax_amount')

    @api.depends('payment_tax_id', 'amount', 'currency_id', 'partner_id')
    def _compute_payment_tax_amount(self):
        # Same figures as account.payment._get_payment_tax_values, on the amount of the wizard.
        for wizard in self:
            taxes = []
            if wizard.payment_tax_id and wizard.currency_id:
                taxes = wizard.payment_tax_id.compute_all(
                    wizard.amount, currency=wizard.currency_id, partner=wizard.partner_id)['taxes']
            wizard.payment_tax_amount = sum(abs(wizard.currency_id.round(tax['amount'])) for tax in taxes)
            wizard.payment_net_amount = wizard.amount - wizard.payment_tax_amount

    def _create_payment_vals_from_wizard(self, batch_result):
        vals = super()._create_payment_vals_from_wizard(batch_result)
        if self.payment_tax_id:
            vals.update({
                'payment_tax_id': self.payment_tax_id.id,
                'amount_tax_included': self.amount,
                'amount': self.payment_net_amount,
            })
        return vals

    def _create_payments(self):
        # Bills of a Purchase Order: confirmed by Finance and forwarded to Treasury first
        self.line_ids.move_id._check_treasury_payable()
        self.ensure_one()
        self._check_amount_not_above_due()
        if self.payment_tax_id and self.currency_id.compare_amounts(self.payment_net_amount, 0.0) <= 0:
            raise UserError(_('The tax %s takes the whole amount: nothing would be left to pay.', self.payment_tax_id.display_name))
        return super()._create_payments()

    def _check_amount_not_above_due(self):
        """A vendor bill can be paid in part, never for more than is still due on it.
        With a Payment Tax, the amount checked is the tax-included one, which is
        what the bill is settled for."""
        if not self.can_edit_wizard or not any(move.move_type == 'in_invoice' for move in self.line_ids.move_id):
            return
        batch = self._get_batches()[0]
        # Several bills not grouped: each is paid for what is due on it, the amount is not used
        # (the edit_mode of Odoo's _create_payments).
        if len(batch['lines']) != 1 and not self.group_payment:
            return
        # Without the early payment discount: paying the whole amount due stays allowed.
        amount_due = self._get_total_amount_in_wizard_currency_to_full_reconcile(batch, early_payment_discount=False)[0]
        if self.currency_id.compare_amounts(self.amount, amount_due) > 0:
            raise UserError(_(
                'The payment amount (%(amount)s) cannot be greater than the amount due (%(due)s).',
                amount=format_amount(self.env, self.amount, self.currency_id),
                due=format_amount(self.env, amount_due, self.currency_id)))
