from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class LoanProductLine(models.Model):
    """A product of a scheme line: its Security Deposit, installment and the
    No. of Installments an application can choose."""
    _name = 'loan.product.line'
    _description = "Loan Product Line"

    product_id = fields.Many2one('product.product', string='Product', required=True,
                                 domain=[('is_microfinance', '=', True)])
    microfinance_scheme_line_id = fields.Many2one('microfinance.scheme.line', string='Microfinance Scheme Line',
                                                  ondelete='cascade', index=True)

    sd_amount = fields.Float('SD Amount')
    inst_amount = fields.Float('Ins. Amount')

    installment_ids = fields.One2many('loan.product.installment', 'loan_product_line_id', string='No. of Installments')

    _sql_constraints = [
        ('unique_product_per_scheme_line', 'unique(microfinance_scheme_line_id, product_id)',
         'A product is set up once per scheme line.'),
        ('amounts_positive', 'CHECK(sd_amount >= 0 AND inst_amount >= 0)',
         'The SD and installment amounts cannot be negative.'),
    ]

    @api.constrains('product_id', 'microfinance_scheme_line_id')
    def _check_unique_product(self):
        for setup in self:
            twins = setup.microfinance_scheme_line_id.loan_product_line_ids.filtered(
                lambda s: s != setup and s.product_id == setup.product_id)
            if twins:
                raise ValidationError(_('%(product)s is already set up on %(line)s.') % {
                    'product': setup.product_id.display_name, 'line': setup.microfinance_scheme_line_id.display_name})

    @api.ondelete(at_uninstall=False)
    def _unlink_unless_used(self):
        used = self.env['microfinance.product.line'].sudo().search([('loan_product_line_id', 'in', self.ids)], limit=1)
        if used:
            raise UserError(_('%(product)s is on application %(loan)s: its setup cannot be removed from the scheme.')
                            % {'product': used.product_id.display_name, 'loan': used.microfinance_id.name})
