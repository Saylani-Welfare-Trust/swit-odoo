from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestWelfareDeliveryLocation(TransactionCase):
    """An In Kind line has Source / Destination Location dropdowns: it starts with
    the branch warehouse holding the goods, the user may choose another stock
    location of the branch, and the delivery leaves from the chosen one with the
    operation type of its warehouse."""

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
        return self.env['welfare.line'].create(dict({
            'welfare_id': welfare.id, 'product_id': self.product.id, 'quantity': 2,
            'disbursement_category_id': self.in_kind.id, 'collection_point': 'branch',
            'analytic_account_id': self.branch.id, 'collection_date': '2026-10-01'}, **vals))

    def test_default_source_is_the_warehouse_holding_the_goods(self):
        line = self._line()
        # only the store holds the ration (on its shelf): its Welfare Delivery source
        store_type = self.wh_store._program_type('welfare')
        self.assertEqual(line.source_location_id, store_type.default_location_src_id)
        # no Destination asked: the delivery goes to the operation type's destination
        self.assertFalse(line.destination_location_id)
        self.assertEqual(line._bn_route()[2], store_type.default_location_dest_id
                         or self.env.ref('stock.stock_location_customers'))
        self.assertIn(self.shelf, line.allowed_source_location_ids)
        self.assertIn(self.wh_main.lot_stock_id, line.allowed_source_location_ids)
        self.assertEqual(line.on_hand_qty, 5)

    def test_delivery_leaves_from_the_chosen_location(self):
        line = self._line()
        line.source_location_id = self.shelf
        self.assertEqual(line.on_hand_qty, 5, 'On Hand at the chosen location')
        line.action_delivered()
        picking = line.env['stock.picking'].search([('welfare_line_id', '=', line.id)])
        self.assertEqual(picking.location_id, self.shelf)
        self.assertEqual(picking.picking_type_id.warehouse_id, self.wh_store)
        self.assertEqual(line.state, 'delivered')

    def test_user_choice_kept_when_quantity_changes(self):
        line = self._line()
        line.source_location_id = self.wh_main.lot_stock_id
        line.quantity = 3
        self.assertEqual(line.source_location_id, self.wh_main.lot_stock_id)

    def test_location_of_another_branch_refused(self):
        other = self.env['stock.warehouse'].create({'name': 'WL Far', 'code': 'WLF'})
        line = self._line()
        line.source_location_id = other.lot_stock_id
        with self.assertRaises(UserError):
            line.action_delivered()

    def test_cash_line_has_no_source(self):
        cash = self.env.ref('bn_welfare.disbursement_category_Cash')
        line = self._line(disbursement_category_id=cash.id)
        self.assertFalse(line.source_location_id)
