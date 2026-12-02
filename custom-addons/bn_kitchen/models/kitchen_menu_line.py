from odoo import models, fields


class KitchenMenuLine(models.Model):
    _name = 'kitchen.menu.line'
    _description = "Kitchen Menu Line"


    kitchen_menu_id = fields.Many2one('kitchen.menu', string="Kitchen Menu")

    product_id = fields.Many2one('product.product', domain=[('is_kitchen', '=', True)], string="Product")
    stock_uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')

    quantity = fields.Float('Quantity', default=1)