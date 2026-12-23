from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestWelfareDeliveryLocation(TransactionCase):
    """An In Kind line has a Warehouse and Source Location (of the user's Branches / Sites;
    it starts with the warehouse holding the goods). Its delivery is made with
    the Welfare type of that warehouse from that location, reserved by Odoo and
    left to the storekeeper, who may change its Source Location (the line
    follows); the line is Disbursed when the transfer is done, back to Draft
    when it is cancelled."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        plan = env['account.analytic.plan'].search([('name', '=', 'Location')], limit=1) \
            or env['account.analytic.plan'].create({'name': 'Location'})
        cls.branch = env['account.analytic.account'].create({'name': 'WL Branch', 'plan_id': plan.id})
        cls.wh_main = env['stock.warehouse'].create({'name': 'WL Main', 'code': 'WLM', 'node_id': cls.branch.id})
        cls.wh_store = env['stock.warehouse'].create({'name': 'WL Store', 'code': 'WLS', 'node_id': cls.branch.id})
        cls.branch.default_warehouse_id = cls.wh_main
        cls.shelf = env['stock.location'].create({'name': 'WL Shelf', 'location_id': cls.wh_store.lot_stock_id.id})
        cls.product = env['product.product'].create({'name': 'WL Ration', 'detailed_type': 'product'})
        cls.product.product_tmpl_id.is_welfare = True
        env['stock.quant']._update_available_quantity(cls.product, cls.shelf, 5)
        cls.in_kind = env['disbursement.category'].search([('name', '=', 'In Kind')], limit=1) \
            or env['disbursement.category'].create({'name': 'In Kind'})
        cls.donee = env['res.partner'].create({'name': 'WL Donee'})

    def _line(self, **vals):
        welfare = self.env['welfare'].create({'donee_id': self.donee.id, 'order_type': 'one_time'})
        welfare.sudo().write({'state': 'approve'})
        return self.env['welfare.line'].create(dict({
            'welfare_id': welfare.id, 'product_id': self.product.id, 'quantity': 2,
            'disbursement_category_id': self.in_kind.id, 'collection_point': 'branch',
            'analytic_account_id': self.branch.id, 'collection_date': '2026-10-01'}, **vals))

    def _delivered(self, **vals):
        line = self._line(**vals)
        line.action_delivered()
        return line, self.env['stock.picking'].search([('welfare_line_id', '=', line.id)])

    def test_warehouse_and_location_on_the_line(self):
        for name in ('warehouse_id', 'source_location_id', 'allowed_warehouse_ids', 'allowed_source_location_ids'):
            self.assertIn(name, self.env['welfare.line']._fields)
            self.assertIn(name, self.env['welfare.recurring.line']._fields)
        line = self._line()
        self.assertEqual(line.warehouse_id, self.wh_store, 'the warehouse holding the ration')
        self.assertEqual(line.source_location_id, self.wh_store._program_type('welfare').default_location_src_id)

    def test_chosen_source_is_the_delivery_source(self):
        self.env['stock.quant']._update_available_quantity(self.product, self.wh_main.lot_stock_id, 3)
        line = self._line()
        line.write({'warehouse_id': self.wh_main.id})
        self.assertEqual(line.source_location_id, self.wh_main._program_type('welfare').default_location_src_id)
        self.assertEqual(line.on_hand_qty, 3, 'on hand in the Source Location')
        line.source_location_id = self.wh_main.lot_stock_id
        line.action_delivered()
        picking = self.env['stock.picking'].search([('welfare_line_id', '=', line.id)])
        self.assertEqual(picking.picking_type_id, self.wh_main._program_type('welfare'))
        self.assertEqual(picking.location_id, self.wh_main.lot_stock_id)
        self.assertEqual(picking.move_line_ids.location_id, self.wh_main.lot_stock_id)
        self.assertTrue(line.bn_location_locked)

    def test_delivery_from_the_warehouse_holding_the_goods(self):
        line, picking = self._delivered()
        store_type = self.wh_store._program_type('welfare')
        self.assertEqual(picking.picking_type_id, store_type, 'only the store holds the ration')
        self.assertEqual(picking.location_id, store_type.default_location_src_id)
        self.assertEqual(picking.state, 'assigned', 'reserved by Odoo, not by hand')
        self.assertEqual(picking.move_line_ids.location_id, self.shelf, 'reserved where the goods are')
        self.assertEqual(line.state, 'delivered')
        self.assertEqual(line.on_hand_qty, 5, 'on hand in the branch warehouses')

    def test_storekeeper_changes_the_source(self):
        other_shelf = self.env['stock.location'].create({'name': 'WL Other Shelf',
                                                         'location_id': self.wh_store.lot_stock_id.id})
        self.env['stock.quant']._update_available_quantity(self.product, other_shelf, 4)
        line, picking = self._delivered()
        picking.location_id = other_shelf
        self.assertEqual(picking.move_line_ids.location_id, other_shelf, 'the reservation follows the source')
        self.assertEqual(line.source_location_id, other_shelf, 'the line follows its transfer')
        self.assertEqual(sum(picking.move_line_ids.mapped('quantity')), 2)
        picking.button_validate()
        self.assertEqual(self.product.with_context(location=other_shelf.id).qty_available, 2)
        self.assertEqual(self.product.with_context(location=self.shelf.id).qty_available, 5)
        self.assertEqual(line.state, 'disbursed')

    def test_storekeeper_without_welfare_access_disburses(self):
        line, picking = self._delivered()
        storekeeper = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'wl_storekeeper', 'login': 'wl_storekeeper', 'all_nodes': True,
            'allowed_product_category_ids': [(6, 0, self.product.categ_id.ids)],
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref('stock.group_stock_user').id])]})
        picking.with_user(storekeeper).button_validate()
        self.assertEqual(line.state, 'disbursed')

    def test_not_disbursed_before_the_transfer_is_done(self):
        line, picking = self._delivered(quantity=2)
        picking.move_ids.quantity = 1
        picking.move_ids.picked = True
        action = picking.button_validate()
        self.assertIsInstance(action, dict, 'the backorder question is asked')
        self.assertNotEqual(picking.state, 'done')
        self.assertEqual(line.state, 'delivered')

    def test_cancelled_delivery_back_to_draft(self):
        line, picking = self._delivered()
        picking.action_cancel()
        self.assertEqual(line.state, 'draft')
        line.action_delivered()
        self.assertEqual(self.env['stock.picking'].search_count([('welfare_line_id', '=', line.id)]), 2)

    def test_location_of_another_branch_not_used(self):
        other = self.env['stock.warehouse'].create({'name': 'WL Far', 'code': 'WLF'})
        self.env['stock.quant']._update_available_quantity(self.product, other.lot_stock_id, 50)
        _line, picking = self._delivered()
        self.assertEqual(picking.picking_type_id.warehouse_id, self.wh_store)

    def test_cash_line_has_no_delivery(self):
        cash = self.env.ref('bn_welfare.disbursement_category_Cash')
        line = self._line(disbursement_category_id=cash.id)
        line.action_delivered()
        self.assertFalse(self.env['stock.picking'].search([('welfare_line_id', '=', line.id)]))
