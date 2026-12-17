from odoo import fields, models


class PosCategory(models.Model):
    _inherit = 'pos.category'

    # switched on, category by category, in Medical & Health > Configuration > Categories:
    # a sub-category is not included through its parent
    mh_prescription = fields.Boolean(
        string="Prescription", index=True,
        help="The products of this category can be added to the product lines of a prescription.",
    )
