from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPickingSourceChange(TransactionCase):
    """Every program chooses its source on the transfer: a new Source Location
    moves the reservation there (Odoo keeps the old shelf's reservation, so the
    goods would still leave from it)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.warehouse = env['stock.warehouse'].create({'name': 'SC WH', 'code': 'SCW'})
        stock = cls.warehouse.lot_stock_id
        cls.shelf_a = env['stock.location'].create({'name': 'SC A', 'location_id': stock.id})
        cls.shelf_b = env['stock.location'].create({'name': 'SC B', 'location_id': stock.id})
        cls.customers = env.ref('stock.stock_location_customers')
        cls.product = env['product.product'].create({'name': 'SC Rice', 'detailed_type': 'product'})
        cls.serial = env['product.product'].create({'name': 'SC Chair', 'detailed_type': 'product', 'tracking': 'serial'})
        Quant = env['stock.quant']
        Quant._update_available_quantity(cls.product, cls.shelf_a, 5)
        Quant._update_available_quantity(cls.product, cls.shelf_b, 5)
        cls.lot = env['stock.lot'].create({'name': 'SC-1', 'product_id': cls.serial.id, 'company_id': env.company.id})
        Quant._update_available_quantity(cls.serial, cls.shelf_a, 1, lot_id=cls.lot)

    def _picking(self, product, qty, source):
        picking = self.env['stock.picking'].create({
            'picking_type_id': self.warehouse.out_type_id.id, 'location_id': source.id,
            'location_dest_id': self.customers.id,
            'move_ids': [(0, 0, {'name': product.name, 'product_id': product.id, 'product_uom_qty': qty,
                                 'product_uom': product.uom_id.id, 'location_id': source.id,
                                 'location_dest_id': self.customers.id})]})
        picking.action_confirm()
        picking.action_assign()
        return picking

    def _qty(self, location, product=None):
        return (product or self.product).with_context(location=location.id).qty_available

    def test_goods_leave_from_the_new_source(self):
        picking = self._picking(self.product, 3, self.shelf_a)
        self.assertEqual(picking.move_line_ids.location_id, self.shelf_a)
        picking.location_id = self.shelf_b
        self.assertEqual(picking.move_ids.location_id, self.shelf_b)
        self.assertEqual(picking.move_line_ids.location_id, self.shelf_b)
        self.assertEqual(picking.state, 'assigned')
        picking.button_validate()
        self.assertEqual((self._qty(self.shelf_a), self._qty(self.shelf_b)), (5, 2))

    def test_new_source_short_of_goods_partly_reserved(self):
        picking = self._picking(self.product, 7, self.warehouse.lot_stock_id)
        self.assertEqual(sum(picking.move_line_ids.mapped('quantity')), 7)
        picking.location_id = self.shelf_b
        self.assertEqual(sum(picking.move_line_ids.mapped('quantity')), 5)
        self.assertEqual(picking.move_line_ids.location_id, self.shelf_b)

    def test_narrower_source_keeps_reservations_inside_it(self):
        picking = self._picking(self.product, 3, self.warehouse.lot_stock_id)
        reserved = picking.move_line_ids.location_id
        picking.location_id = reserved
        self.assertEqual(picking.move_line_ids.location_id, reserved)

    def test_serial_follows_or_is_refused(self):
        picking = self._picking(self.serial, 1, self.warehouse.lot_stock_id)
        self.assertEqual(picking.move_line_ids.lot_id, self.lot)
        picking.location_id = self.shelf_a
        self.assertEqual((picking.move_line_ids.lot_id, picking.move_line_ids.location_id), (self.lot, self.shelf_a))
        with self.assertRaisesRegex(UserError, 'SC-1'):
            picking.location_id = self.shelf_b
        self.assertEqual(picking.location_id, self.shelf_a)

    def test_done_picking_untouched(self):
        picking = self._picking(self.product, 1, self.shelf_a)
        picking.button_validate()
        line = picking.move_line_ids
        picking.write({'location_id': self.shelf_b.id})
        self.assertEqual(line.location_id, self.shelf_a)
