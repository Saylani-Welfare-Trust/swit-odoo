from odoo import models, fields

# the product the POS sells for money paid into the donor's account (bn_direct_deposit reads it the same way)
DONOR_ACCOUNT_NAME = 'donor a/c'


class ProductProduct(models.Model):
    _inherit = 'product.product'


    is_advance_donation = fields.Boolean(related='product_tmpl_id.is_advance_donation', string="Is Advance Donation")

    is_service_charge = fields.Boolean(
        related='product_tmpl_id.is_service_charge',
        store=True,
        readonly=False,
    )

    def _bn_is_donor_account(self):
        """Money paid into the donor's advance donation account: an Advance
        Donation product, or the one named Donor A/c (also when its Is Advance
        Donation box was never ticked)."""
        self.ensure_one()
        return self.is_advance_donation or ' '.join((self.name or '').split()).lower() == DONOR_ACCOUNT_NAME

    def _bn_donor_account_products(self):
        """Every product _bn_is_donor_account() takes, archived ones included."""
        Product = self.with_context(active_test=False)
        return Product.search(['|', ('product_tmpl_id.is_advance_donation', '=', True),
                               ('name', 'ilike', 'donor%a/c')]).filtered(lambda p: p._bn_is_donor_account())
