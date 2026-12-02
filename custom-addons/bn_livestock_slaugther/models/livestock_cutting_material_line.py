from odoo import models, fields


class LivestockCuttingMaterialLine(models.Model):
    _name = 'livestock.cutting.material.line'
    _description = "Livestock Cutting Material Line"


    livestock_cutting_material_id = fields.Many2one('livestock.cutting.material', string='Livestock Cutting Material')
    livestock_slaughter_id = fields.Many2one('livestock.slaugther', string='Livestock Slaughter')

    product_id = fields.Many2one('product.product', string='Product')
    stock_uom_id = fields.Many2one(related='product_id.uom_id', string='Unit')

    quantity = fields.Float('Quantity')
