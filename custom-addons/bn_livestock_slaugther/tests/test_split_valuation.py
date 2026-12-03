from odoo.exceptions import ValidationError
from odoo.tests import tagged

from .test_nodes import LivestockCase


@tagged('post_install', '-at_install')
class TestSplitValuation(LivestockCase):
    """Split (Update Inventory): the animal's stock goes down, its cut products'
    stock goes up, and the animal's value moves to them (Cost Share)."""

    def _setup_split(self):
        category = self.env['product.category'].create({
            'name': 'LN FIFO', 'property_cost_method': 'fifo', 'property_valuation': 'manual_periodic'})
        goat = self.env['product.product'].create({'name': 'LN Split Goat', 'type': 'product', 'categ_id': category.id})
        meat = self.env['product.product'].create({'name': 'LN Split Meat', 'type': 'product', 'categ_id': category.id,
                                                   'standard_price': 1000})
        skin = self.env['product.product'].create({'name': 'LN Split Skin', 'type': 'product', 'categ_id': category.id,
                                                   'standard_price': 200})
        self.env['mrp.bom'].create({'product_tmpl_id': goat.product_tmpl_id.id, 'product_qty': 1, 'bom_line_ids': [
            (0, 0, {'product_id': meat.id, 'product_qty': 10}), (0, 0, {'product_id': skin.id, 'product_qty': 1})]})
        cut_at = self.karachi_cutting
        # the goat, bought for 50,000, is at the cutting location
        receipt = self.env['stock.move'].create({
            'name': 'goat in', 'product_id': goat.id, 'product_uom': goat.uom_id.id, 'product_uom_qty': 1,
            'price_unit': 50000, 'location_id': self.env.ref('stock.stock_location_suppliers').id,
            'location_dest_id': cut_at.id})
        receipt._action_confirm()
        receipt.quantity = 1
        receipt.picked = True
        receipt._action_done()
        record = self.env['livestock.slaugther'].create({
            'product_id': goat.id, 'quantity': 1, 'state': 'cutting', 'cutting_location_id': cut_at.id})
        record.with_user(self.manager).action_material_request()  # the Split
        return goat, meat, skin, cut_at, record.material_request_id

    def _qty(self, product, location):
        return self.env['stock.quant']._get_available_quantity(product, location, allow_negative=True)

    def _value(self, product):
        return sum(self.env['stock.valuation.layer'].search([('product_id', '=', product.id)]).mapped('value'))

    def test_split_moves_value_from_the_animal_to_its_products(self):
        goat, meat, skin, cut_at, split = self._setup_split()
        lines = split.livestock_cutting_material_line_ids
        self.assertEqual([(l.product_id, l.quantity, l.cost_share) for l in lines],
                         [(meat, 10, 98.04), (skin, 1, 1.96)], 'by cost x quantity: 10,000 and 200')
        split.with_user(self.manager).action_update_inventory()
        self.assertEqual(self._qty(goat, cut_at), 0, 'the animal stock goes down')
        self.assertEqual((self._qty(meat, cut_at), self._qty(skin, cut_at)), (10, 1), 'its products go up')
        self.assertEqual(split.animal_value, 50000)
        self.assertEqual(self._value(goat), 0, 'the goat left stock at its value')
        self.assertEqual((self._value(meat), self._value(skin)), (49020, 980), 'that value is in its products')
        self.assertEqual(sum(lines.mapped('value')), 50000)
        self.assertEqual(len(split.split_move_ids), 3)
        production = goat.property_stock_production
        self.assertEqual(split.split_move_ids.filtered(lambda m: m.product_id == goat).location_dest_id, production)
        with self.assertRaises(ValidationError):
            split.with_user(self.manager).action_update_inventory()  # once

    def test_cost_shares_must_add_up(self):
        _goat, _meat, _skin, _cut_at, split = self._setup_split()
        split.livestock_cutting_material_line_ids[0].cost_share = 90
        with self.assertRaisesRegex(ValidationError, '100'):
            split.with_user(self.manager).action_update_inventory()
        self.assertFalse(split.inventory_updated)

    def test_animal_must_be_there(self):
        goat, _meat, _skin, cut_at, split = self._setup_split()
        self.env['stock.quant']._update_available_quantity(goat, cut_at, -1)
        self.env.company.stop_negative_stock = True
        with self.assertRaisesRegex(ValidationError, 'Not enough'):
            split.with_user(self.manager).action_update_inventory()
        # Stop Negative Stock off: the split goes through, the animal's stock below zero
        self.env.company.stop_negative_stock = False
        split.with_user(self.manager).action_update_inventory()
        self.assertLess(goat.with_context(location=cut_at.id).qty_available, 0)
