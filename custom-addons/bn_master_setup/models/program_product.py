from odoo import _, api, models
from odoo.exceptions import ValidationError


def _program_product_fields(company_model):
    """The company settings that name the product a program puts on its POS
    orders (Welfare disbursement, Microfinance installment, security deposits,
    Donation Box, Home Service): character fields named ``*_product``."""
    return [name for name, field in company_model._fields.items()
            if field.type == 'char' and name.endswith('_product')]


class ResCompany(models.Model):
    _inherit = 'res.company'

    def _program_product_names(self):
        fnames = _program_product_fields(self)
        return {company[fname] for company in self for fname in fnames if company[fname]}

    def write(self, vals):
        res = super().write(vals)
        if set(vals) & set(_program_product_fields(self)):
            products = self.env['product.template'].sudo().with_context(active_test=False).search(
                [('name', 'in', list(self.sudo()._program_product_names()))])
            products._check_program_product_taxes()
        return res


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    @api.constrains('taxes_id', 'name')
    def _check_program_product_taxes(self):
        """The POS adds a product's taxes on top of the amount a program
        approved or charges: a taxed program product would pay a donee more
        than approved, or charge more than the installment."""
        names = self.env['res.company'].sudo().search([])._program_product_names()
        taxed = self.filtered(lambda t: t.name in names and t.taxes_id)
        if taxed:
            raise ValidationError(_(
                'Remove the customer taxes of %s: it is a program product set in the company settings, '
                'and the Point of Sale would add the taxes to the approved amount.') % ', '.join(taxed.mapped('name')))
