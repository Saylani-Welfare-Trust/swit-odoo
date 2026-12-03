from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestStopNegativeStock(TransactionCase):
    """Stop Negative Stock (Inventory settings): nothing takes more than is on
    hand - transfers, inventory adjustments, sale orders and the POS."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.stop_negative_stock = True
        cls.warehouse = cls.env['stock.warehouse'].search([('company_id', '=', cls.company.id)], limit=1)
        cls.stock = cls.warehouse.lot_stock_id
        cls.customers = cls.env.ref('stock.stock_location_customers')
        cls.sugar = cls.env['product.product'].create({
            'name': 'SNS Sugar', 'detailed_type': 'product', 'available_in_pos': True,
            'list_price': 100, 'taxes_id': [(5,)]})
        cls.bags = cls.env['product.product'].create({'name': 'SNS Bags', 'detailed_type': 'consu'})
        cls.env['stock.quant']._update_available_quantity(cls.sugar, cls.stock, 50)
        cls.customer = cls.env['res.partner'].create({'name': 'SNS Customer'})

    def _deliver(self, product, quantity):
        picking = self.env['stock.picking'].create({
            'picking_type_id': self.warehouse.out_type_id.id,
            'location_id': self.stock.id, 'location_dest_id': self.customers.id,
            'move_ids': [(0, 0, {'name': product.name, 'product_id': product.id, 'product_uom': product.uom_id.id,
                                 'product_uom_qty': quantity, 'location_id': self.stock.id,
                                 'location_dest_id': self.customers.id})]})
        picking.action_confirm()
        picking.move_ids.quantity = quantity
        picking.move_ids.picked = True
        picking._action_done()
        return picking

    def _on_hand(self, product=None):
        return (product or self.sugar).with_context(location=self.stock.id).qty_available

    # ── transfers and adjustments ────────────────────────────────────────
    def test_setting(self):
        settings = self.env['res.config.settings'].create({})
        self.assertTrue(settings.stop_negative_stock)

    def test_delivery_above_on_hand_refused(self):
        with self.assertRaises(UserError):
            self._deliver(self.sugar, 60)
        self.assertEqual(self._on_hand(), 50)
        self._deliver(self.sugar, 50)
        self.assertEqual(self._on_hand(), 0)
        with self.assertRaises(UserError):
            self._deliver(self.sugar, 1)

    def test_setting_off_allows_negative(self):
        self.company.stop_negative_stock = False
        self._deliver(self.sugar, 60)
        self.assertEqual(self._on_hand(), -10)

    def test_consumables_not_checked(self):
        self._deliver(self.bags, 5)

    def test_inventory_adjustment_below_zero_refused(self):
        quant = self.env['stock.quant'].search([('product_id', '=', self.sugar.id), ('location_id', '=', self.stock.id)])
        quant.inventory_quantity = -5
        with self.assertRaises(UserError):
            quant.action_apply_inventory()
        quant.inventory_quantity = 20
        quant.action_apply_inventory()
        self.assertEqual(self._on_hand(), 20)

    def test_on_hand_on_the_move(self):
        picking = self.env['stock.picking'].create({
            'picking_type_id': self.warehouse.out_type_id.id,
            'location_id': self.stock.id, 'location_dest_id': self.customers.id,
            'move_ids': [(0, 0, {'name': 'x', 'product_id': self.sugar.id, 'product_uom': self.sugar.uom_id.id,
                                 'product_uom_qty': 1, 'location_id': self.stock.id,
                                 'location_dest_id': self.customers.id})]})
        self.assertEqual(picking.move_ids.source_on_hand_qty, 50)

    def test_on_hand_for_branch(self):
        Warehouse = self.env['stock.warehouse']
        self.assertEqual(Warehouse._on_hand_for_branch(self.sugar, self.env['account.analytic.account']), 50)
        self.assertEqual(Warehouse._on_hand_for_branch(self.bags, self.env['account.analytic.account']), 0)

    # ── sale orders ──────────────────────────────────────────────────────
    def _sale(self, quantity):
        return self.env['sale.order'].create({
            'partner_id': self.customer.id, 'warehouse_id': self.warehouse.id,
            'order_line': [(0, 0, {'product_id': self.sugar.id, 'product_uom_qty': quantity})]})

    def test_sale_order_above_free_stock_refused(self):
        """4 kg on hand, 4 kg sold: another 4 kg is not confirmed."""
        first = self._sale(50)
        self.assertEqual(first.order_line.warehouse_on_hand_qty, 50)
        self.assertEqual(first.order_line.warehouse_free_qty, 50)
        self.assertEqual(first.order_line.product_base_uom_id, self.sugar.uom_id)
        first.action_confirm()
        second = self._sale(1)
        self.assertEqual(second.order_line.warehouse_free_qty, 0, 'reserved by the first order')
        with self.assertRaises(UserError):
            second.action_confirm()
        self.assertEqual(second.state, 'draft')

    def test_sale_order_in_another_unit(self):
        dozen = self.env.ref('uom.product_uom_dozen')
        order = self.env['sale.order'].create({
            'partner_id': self.customer.id, 'warehouse_id': self.warehouse.id,
            'order_line': [(0, 0, {'product_id': self.sugar.id, 'product_uom_qty': 5, 'product_uom': dozen.id})]})
        with self.assertRaises(UserError):
            order.action_confirm()  # 60 units
        order.order_line.product_uom_qty = 4
        order.action_confirm()  # 48 units

    def test_sale_order_setting_off(self):
        self.company.stop_negative_stock = False
        self._sale(500).action_confirm()


@tagged('post_install', '-at_install')
class TestStopNegativeStockPos(TransactionCase):
    """The POS loads what its stock location can still give, and refuses an
    order taking more."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.company = env.company
        cls.company.write({'stop_negative_stock': True, 'point_of_sale_update_stock_quantities': 'closing'})
        cash_journal = env['account.journal'].create({'name': 'SNS Cash', 'code': 'SNSC', 'type': 'cash'})
        cls.cash = env['pos.payment.method'].create({'name': 'SNS Cash', 'journal_id': cash_journal.id})
        cls.config = env['pos.config'].create({'name': 'SNS Counter', 'payment_method_ids': [(6, 0, cls.cash.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        cls.location = cls.config.picking_type_id.default_location_src_id
        cls.sugar = env['product.product'].create({
            'name': 'SNS POS Sugar', 'detailed_type': 'product', 'available_in_pos': True,
            'list_price': 10, 'taxes_id': [(5,)]})
        cls.donation = env['product.product'].create({
            'name': 'SNS POS Donation', 'detailed_type': 'service', 'available_in_pos': True, 'taxes_id': [(5,)]})
        env['stock.quant']._update_available_quantity(cls.sugar, cls.location, 50)

    def _order(self, quantity, product=None, paid=True):
        product = product or self.sugar
        total = quantity * 10
        order = self.env['pos.order'].create({
            'session_id': self.session.id, 'amount_tax': 0, 'amount_total': total,
            'amount_paid': 0, 'amount_return': 0,
            'lines': [(0, 0, {'product_id': product.id, 'qty': quantity, 'price_unit': 10,
                              'price_subtotal': total, 'price_subtotal_incl': total})]})
        order.add_payment({'pos_order_id': order.id, 'amount': total, 'payment_method_id': self.cash.id})
        if paid:
            order.action_pos_order_paid()
        return order

    def _available(self, product=None):
        return self.session._bn_pos_available_qty(product or self.sugar).get((product or self.sugar).id)

    def test_company_setting_loaded(self):
        params = self.session._loader_params_res_company()
        self.assertIn('stop_negative_stock', params['search_params']['fields'])

    def test_products_carry_what_is_left(self):
        params = self.session._loader_params_product_product()['search_params']
        products = self.env['product.product'].search_read(
            [('id', 'in', (self.sugar | self.donation).ids)], params['fields'], order='id')
        self.session._process_pos_ui_product_product(products)
        sugar, donation = products
        self.assertTrue(sugar['bn_tracks_stock'])
        self.assertEqual(sugar['bn_available_qty'], 50)
        self.assertFalse(donation['bn_tracks_stock'], 'a donation is not stock')

    def test_sold_in_open_session_is_not_left(self):
        self.assertTrue(self.session.update_stock_at_closing)
        self._order(30)
        self.assertEqual(self._available(), 20)
        refund = self._order(-5)
        self.assertTrue(refund)
        self.assertEqual(self._available(), 25)

    def test_order_above_what_is_left_refused(self):
        self._order(30)
        too_much = self._order(30, paid=False)
        with self.assertRaises(UserError):
            too_much._process_saved_order(False)
        fits = self._order(20, paid=False)
        fits._bn_check_stock()  # no error: exactly what is left

    def test_services_and_setting_off(self):
        self._order(5, product=self.donation, paid=False)._bn_check_stock()
        self.company.stop_negative_stock = False
        self._order(500, paid=False)._bn_check_stock()

    def test_real_time_order_refused(self):
        """Stock updated in real time: the order is refused too (Odoo would
        leave its transfer waiting), and an order that fits goes through."""
        self.company.point_of_sale_update_stock_quantities = 'real'
        journal = self.env['account.journal'].create({'name': 'SNS Cash 2', 'code': 'SNSD', 'type': 'cash'})
        cash = self.env['pos.payment.method'].create({'name': 'SNS Cash 2', 'journal_id': journal.id})
        session = self.env['pos.session'].create({'config_id': self.env['pos.config'].create({
            'name': 'SNS Real Time', 'payment_method_ids': [(6, 0, cash.ids)]}).id, 'user_id': self.env.uid})
        self.assertFalse(session.update_stock_at_closing)

        def order(quantity):
            return self.env['pos.order'].create({
                'session_id': session.id, 'amount_tax': 0, 'amount_total': quantity * 10,
                'amount_paid': quantity * 10, 'amount_return': 0,
                'lines': [(0, 0, {'product_id': self.sugar.id, 'qty': quantity, 'price_unit': 10,
                                  'price_subtotal': quantity * 10, 'price_subtotal_incl': quantity * 10})]})

        with self.assertRaises(UserError):
            order(60)._bn_check_stock()
        fits = order(40)
        fits._bn_check_stock()
        fits._create_order_picking()
        self.assertEqual(fits.picking_ids.state, 'done')
        self.assertEqual(self.sugar.with_context(location=self.location.id).qty_available, 10)
        # its transfer done, the order no longer counts as pending
        self.assertEqual(session._bn_pos_available_qty(self.sugar)[self.sugar.id], 10)
        # a transfer that would go below zero is left waiting, never done
        late = order(20)
        late._create_order_picking()
        self.assertNotEqual(late.picking_ids.state, 'done')
        self.assertEqual(self.sugar.with_context(location=self.location.id).qty_available, 10)

    def test_reserved_stock_is_not_left(self):
        customers = self.env.ref('stock.stock_location_customers')
        picking = self.env['stock.picking'].create({
            'picking_type_id': self.config.picking_type_id.warehouse_id.out_type_id.id,
            'location_id': self.location.id, 'location_dest_id': customers.id,
            'move_ids': [(0, 0, {'name': 'x', 'product_id': self.sugar.id, 'product_uom': self.sugar.uom_id.id,
                                 'product_uom_qty': 15, 'location_id': self.location.id,
                                 'location_dest_id': customers.id})]})
        picking.action_confirm()
        picking.action_assign()
        self.assertEqual(self._available(), 35)


@tagged('post_install', '-at_install')
class TestPosPackaging(TransactionCase):
    """Selling in a packaging (Carton of 10) at the POS: the line's quantity
    stays in units, so stock moves the right quantity."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        env.company.point_of_sale_update_stock_quantities = 'closing'
        journal = env['account.journal'].create({'name': 'PKG Cash', 'code': 'PKGC', 'type': 'cash'})
        cls.cash = env['pos.payment.method'].create({'name': 'PKG Cash', 'journal_id': journal.id})
        cls.config = env['pos.config'].create({'name': 'PKG Counter', 'payment_method_ids': [(6, 0, cls.cash.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        cls.tablets = env['product.product'].create({
            'name': 'PKG Tablets', 'detailed_type': 'product', 'available_in_pos': True,
            'list_price': 5, 'taxes_id': [(5,)]})
        cls.carton = env['product.packaging'].create({'name': 'Carton', 'qty': 10, 'product_id': cls.tablets.id})
        cls.other = env['product.product'].create({'name': 'PKG Syrup', 'detailed_type': 'product'})
        cls.other_pack = env['product.packaging'].create({'name': 'Box', 'qty': 6, 'product_id': cls.other.id})
        env['stock.quant']._update_available_quantity(
            cls.tablets, cls.config.picking_type_id.default_location_src_id, 100)

    def test_packagings_loaded_with_the_products(self):
        params = self.session._loader_params_product_product()['search_params']
        products = self.env['product.product'].search_read([('id', '=', self.tablets.id)], params['fields'])
        self.session._process_pos_ui_product_product(products)
        self.assertEqual(products[0]['bn_packagings'], [{'id': self.carton.id, 'name': 'Carton', 'qty': 10.0}])

    def test_line_in_cartons_moves_units(self):
        order = self.env['pos.order'].create({
            'session_id': self.session.id, 'amount_tax': 0, 'amount_total': 100, 'amount_paid': 0, 'amount_return': 0,
            'lines': [(0, 0, {'product_id': self.tablets.id, 'qty': 20, 'price_unit': 5, 'bn_packaging_id': self.carton.id,
                              'price_subtotal': 100, 'price_subtotal_incl': 100})]})
        line = order.lines
        self.assertEqual(line.bn_packaging_qty, 2, '20 units = 2 cartons')
        self.assertEqual(self.env['pos.order.line']._export_for_ui(line)['bn_packaging_id'], self.carton.id)
        order.add_payment({'pos_order_id': order.id, 'amount': 100, 'payment_method_id': self.cash.id})
        order.action_pos_order_paid()
        order._create_order_picking()
        self.session.write({'state': 'closing_control'})
        self.session._create_picking_at_end_of_session()
        moves = self.env['stock.move'].search([('product_id', '=', self.tablets.id), ('state', '=', 'done')])
        self.assertEqual(sum(moves.mapped('product_uom_qty')), 20)

    def test_packaging_of_another_product_refused(self):
        with self.assertRaises(ValidationError):
            self.env['pos.order'].create({
                'session_id': self.session.id, 'amount_tax': 0, 'amount_total': 5, 'amount_paid': 0,
                'amount_return': 0,
                'lines': [(0, 0, {'product_id': self.tablets.id, 'qty': 1, 'price_unit': 5,
                                  'bn_packaging_id': self.other_pack.id, 'price_subtotal': 5,
                                  'price_subtotal_incl': 5})]})
