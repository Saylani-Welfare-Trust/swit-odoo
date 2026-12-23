from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDirectDepositSourceLocation(TransactionCase):
    """A Direct Deposit's goods leave from its Warehouse / Source Location (the
    user's Branches / Sites; it starts with a warehouse holding them), with that
    warehouse's Direct Deposit operation type."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.donor = env['res.partner'].create({'name': 'DDS Donor'})
        cls.bank = env['account.journal'].search([('type', '=', 'bank')], limit=1) or \
            env['account.journal'].create({'name': 'DDS Bank', 'code': 'DDSB', 'type': 'bank'})
        cls.goods = env['product.product'].create({'name': 'DDS Ration', 'detailed_type': 'product', 'list_price': 100})
        cls.wh = env['stock.warehouse'].create({'name': 'DDS WH', 'code': 'DDSW'})
        cls.shelf = env['stock.location'].create({'name': 'DDS Shelf', 'location_id': cls.wh.lot_stock_id.id})
        env['stock.quant']._update_available_quantity(cls.goods, cls.shelf, 5)
        patcher = patch.object(type(env['direct.deposit']), '_create_invoice', lambda self: None)
        patcher.start()
        cls.addClassCleanup(patcher.stop)

    def test_goods_leave_from_the_chosen_location(self):
        result = self.env['direct.deposit'].create_dd_record({
            'donor_id': self.donor.id, 'transaction_ref': 'DDS-1', 'bank_id': self.bank.id,
            'order_lines': [{'product_id': self.goods.id, 'quantity': 2, 'price': 100}]})
        self.assertEqual(result['status'], 'success', result)
        deposit = self.env['direct.deposit'].browse(result['id'])
        self.assertTrue(deposit.warehouse_id)
        deposit.write({'warehouse_id': self.wh.id})
        self.assertEqual(deposit.source_location_id, self.wh._program_type('direct_deposit').default_location_src_id
                         or self.wh.lot_stock_id)
        deposit.source_location_id = self.shelf
        deposit.action_clear()
        picking = deposit.picking_id
        self.assertTrue(picking)
        self.assertEqual(picking.picking_type_id, self.wh._program_type('direct_deposit'))
        self.assertEqual(picking.location_id, self.shelf)
        self.assertEqual(picking.state, 'done')
        self.assertEqual(self.goods.with_context(location=self.shelf.id).qty_available, 3)
