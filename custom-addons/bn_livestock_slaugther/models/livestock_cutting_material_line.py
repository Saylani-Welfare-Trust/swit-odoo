from odoo import api, fields, models


class LivestockCuttingMaterialLine(models.Model):
    _name = 'livestock.cutting.material.line'
    _description = "Livestock Cutting Material Line"


    livestock_cutting_material_id = fields.Many2one('livestock.cutting.material', string='Livestock Cutting Material')
    livestock_slaughter_id = fields.Many2one('livestock.slaugther', string='Livestock Slaughter')

    product_id = fields.Many2one('product.product', string='Product')
    stock_uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')

    quantity = fields.Float('Quantity')
    currency_id = fields.Many2one(related='livestock_cutting_material_id.currency_id')
    # the animal's cost is shared over the cut products (Update Inventory)
    cost_share = fields.Float('Cost Share (%)', digits=(16, 2),
                              help="The part of the animal's cost this product takes. The shares add up to 100.")
    value = fields.Monetary('Value', currency_field='currency_id', readonly=True, copy=False,
                            help="What it entered stock at: its share of the animal's value.")
    stock_move_id = fields.Many2one('stock.move', string='Stock Move', readonly=True, copy=False)
