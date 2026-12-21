from odoo import api, models


class ProductProduct(models.Model):
    _inherit = 'product.product'

    @api.model
    def name_search(self, name='', args=None, operator='ilike', limit=100):
        """The Category dropdown of the Refer popup offers the products of the chosen doctor, also those outside
        the user's Allowed Categories. As superuser, so only on that list: the domain received isn't used."""
        doctor_id = self.env.context.get('medical_refer_doctor_id')
        if doctor_id:
            products = self.env['medical.doctor'].browse(doctor_id).sudo().product_ids
            self, args = self.sudo(), [('id', 'in', products.ids)]
        return super().name_search(name, args, operator, limit)
