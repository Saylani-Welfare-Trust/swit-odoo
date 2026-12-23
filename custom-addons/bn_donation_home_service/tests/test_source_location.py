from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDonationHomeServiceSource(TransactionCase):
    """Gate Out takes the items from the service's Warehouse / Source Location
    ("Gate Out From"), with that warehouse's DHS Gate Out operation type."""

    def test_gate_out_from_the_chosen_location(self):
        env = self.env
        goods = env['product.product'].create({'name': 'DHSS Bed', 'detailed_type': 'product'})
        wh = env['stock.warehouse'].create({'name': 'DHSS WH', 'code': 'DHSW'})
        shelf = env['stock.location'].create({'name': 'DHSS Shelf', 'location_id': wh.lot_stock_id.id})
        env['stock.quant']._update_available_quantity(goods, shelf, 3)
        dhs = env['donation.home.service'].create({
            'donor_id': env['res.partner'].create({'name': 'DHSS Donor'}).id, 'address': 'Street', 'tag_number': 'T1',
            'donation_home_service_line_ids': [(0, 0, {'product_id': goods.id, 'quantity': 2, 'amount': 10})]})
        self.assertTrue(dhs.warehouse_id, 'starts with a warehouse')
        dhs.write({'warehouse_id': wh.id, 'source_location_id': shelf.id})
        dhs.action_gate_out()
        picking = dhs.picking_id
        self.assertEqual(picking.picking_type_id, wh._program_type('dhs_gate_out'))
        self.assertEqual(picking.location_id, shelf)
        self.assertEqual(picking.move_ids.location_id, shelf)
        self.assertEqual(picking.state, 'done')
        self.assertEqual(goods.with_context(location=shelf.id).qty_available, 1)
        self.assertTrue(dhs.bn_location_locked)
