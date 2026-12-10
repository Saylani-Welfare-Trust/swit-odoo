from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMedicalEquipmentMultiWarehouse(TransactionCase):
    """A Branch / Site may run several warehouses: the request ships from the one
    chosen (Ship From), its serials are picked there, and without a choice from
    the warehouse that holds them - never from a guessed one."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        plan = env['account.analytic.plan'].search([('name', '=', 'Location')], limit=1) \
            or env['account.analytic.plan'].create({'name': 'Location'})
        cls.branch = env['account.analytic.account'].create({'name': 'MW Branch', 'plan_id': plan.id})
        Warehouse = env['stock.warehouse']
        cls.wh_main = Warehouse.create({'name': 'MW Main', 'code': 'MWM', 'node_id': cls.branch.id})
        cls.wh_store = Warehouse.create({'name': 'MW Store', 'code': 'MWS', 'node_id': cls.branch.id})
        cls.product = env['product.product'].create({
            'name': 'MW Wheelchair', 'detailed_type': 'product', 'tracking': 'serial', 'is_medical_equipment': True})
        cls.category = env['medical.equipment.category'].create(
            {'name': 'MW Wheelchair', 'product_id': cls.product.id, 'security_deposit': 1000})
        cls.donee = env['res.partner'].create({'name': 'MW Patient'})
        cls.lot_main = cls._lot('MW-MAIN', cls.wh_main)
        cls.lot_store = cls._lot('MW-STORE', cls.wh_store)
        cls.lot_store2 = cls._lot('MW-STORE-2', cls.wh_store)

    @classmethod
    def _lot(cls, name, warehouse):
        lot = cls.env['stock.lot'].create({'name': name, 'product_id': cls.product.id,
                                           'company_id': cls.env.company.id})
        source = warehouse._program_type('medical_equipment').default_location_src_id
        cls.env['stock.quant']._update_available_quantity(cls.product, source, 1, lot_id=lot)
        return lot

    def _request(self, lots=None, **vals):
        # a serial product: a line always has its serial(s)
        line = {'medical_equipment_category_id': self.category.id,
                'lot_ids': [(6, 0, (lots or self.lot_main).ids)], 'quantity': len(lots or self.lot_main)}
        return self.env['medical.equipment'].create(dict({
            'donee_id': self.donee.id, 'actual_amount': 1000, 'service_node_id': self.branch.id,
            'medical_equipment_line_ids': [(0, 0, line)]}, **vals))

    def test_branch_warehouses_default_first(self):
        Warehouse = self.env['stock.warehouse']
        self.assertEqual(set(Warehouse._branch_warehouses(self.branch).ids), {self.wh_main.id, self.wh_store.id})
        self.branch.default_warehouse_id = self.wh_store
        self.assertEqual(Warehouse._branch_warehouses(self.branch)[0], self.wh_store)

    def test_goods_from_the_warehouse_that_holds_them(self):
        Warehouse = self.env['stock.warehouse']
        main_type = self.wh_main._program_type('medical_equipment')
        store_type = self.wh_store._program_type('medical_equipment')
        # two serials: only the store holds both, even with the main warehouse as default
        self.branch.default_warehouse_id = self.wh_main
        self.assertEqual(Warehouse._program_type_for_goods('medical_equipment', [(self.product, 2)], branch=self.branch),
                         store_type)
        # one: the default holds it, the default ships
        self.assertEqual(Warehouse._program_type_for_goods('medical_equipment', [(self.product, 1)], branch=self.branch),
                         main_type)
        # nobody holds 5: the default (Stop Negative Stock decides)
        self.assertEqual(Warehouse._program_type_for_goods('medical_equipment', [(self.product, 5)], branch=self.branch),
                         main_type)
        # no default and nobody holds it: refused with the stock of each, never guessed
        self.branch.default_warehouse_id = False
        with self.assertRaises(UserError) as error:
            Warehouse._program_type_for_goods('medical_equipment', [(self.product, 5)], branch=self.branch)
        self.assertIn('MW Store', str(error.exception))
        # no default, one holds it: that one (before: "several warehouses" error)
        self.assertEqual(Warehouse._program_type_for_goods('medical_equipment', [(self.product, 2)], branch=self.branch),
                         store_type)

    def test_ship_from_default_and_serials_of_that_warehouse(self):
        self.branch.default_warehouse_id = self.wh_main
        request = self._request()
        self.assertEqual(request.warehouse_id, self.wh_main, 'the branch default warehouse is proposed')
        self.assertEqual(set(request.allowed_warehouse_ids.ids), {self.wh_main.id, self.wh_store.id})
        line = request.medical_equipment_line_ids
        self.assertEqual(line.allowed_lot_ids, self.lot_main)
        self.assertEqual(line.on_hand_qty, 1)
        request.warehouse_id = self.wh_store
        line.invalidate_recordset(['allowed_lot_ids', 'on_hand_qty'])
        self.assertEqual(line.allowed_lot_ids, self.lot_store | self.lot_store2)
        self.assertEqual(line.on_hand_qty, 2)

    def test_no_choice_serials_of_every_warehouse(self):
        request = self._request()  # several warehouses, no default
        self.assertFalse(request.warehouse_id)
        line = request.medical_equipment_line_ids
        self.assertEqual(line.allowed_lot_ids, self.lot_main | self.lot_store | self.lot_store2)
        self.assertEqual(line.on_hand_qty, 3)

    def test_validate_ships_from_where_the_serial_is(self):
        request = self._request(self.lot_store)
        request.write({'state': 'sd_received'})
        request.action_validate()
        self.assertEqual(request.picking_id.picking_type_id.warehouse_id, self.wh_store)
        self.assertEqual(request.picking_id.state, 'done')
        self.assertEqual(request.warehouse_id, self.wh_store)

    def test_validate_chosen_warehouse_checks_serials(self):
        request = self._request(self.lot_store, warehouse_id=self.wh_main.id)
        request.write({'state': 'sd_received'})
        with self.assertRaises(UserError):
            request.action_validate()  # the serial is in the store, not in Ship From
        request.warehouse_id = self.wh_store
        request.action_validate()
        self.assertEqual(request.picking_id.location_id.warehouse_id, self.wh_store)

    def test_serials_in_two_warehouses_refused_without_choice(self):
        request = self._request(self.lot_main | self.lot_store)
        request.write({'state': 'sd_received'})
        with self.assertRaises(UserError):
            request.action_validate()

    def test_plan_line_follows_ship_from(self):
        if 'planning.line' not in self.env:
            self.skipTest('Planning not installed')
        request = self._request(self.lot_store, warehouse_id=self.wh_store.id)
        request.write({'state': 'approved'})  # several warehouses, no default: no error
        line = self.env['planning.line'].search([('source_model', '=', 'medical.equipment.line'),
                                                 ('source_id', 'in', request.medical_equipment_line_ids.ids),
                                                 ('source_role', '=', 'main')])
        self.assertEqual(line.warehouse_id, self.wh_store)
        request.warehouse_id = self.wh_main
        line.invalidate_recordset(['warehouse_id'])
        self.assertEqual(line.warehouse_id, self.wh_main)

    # --- Source / Destination Location dropdowns ---------------------------------
    def test_source_location_choices_are_the_branch_stock_locations(self):
        Warehouse = self.env['stock.warehouse']
        shelf = self.env['stock.location'].create({'name': 'Shelf A', 'location_id': self.wh_store.lot_stock_id.id})
        choices = Warehouse._stock_locations(self.branch)
        self.assertIn(self.wh_main.lot_stock_id, choices)
        self.assertIn(shelf, choices, 'sub-locations are choices too')
        self.assertFalse(choices.filtered(lambda l: l.usage != 'internal'))
        other = Warehouse.create({'name': 'MW Other', 'code': 'MWO'})
        self.assertNotIn(other.lot_stock_id, choices, 'not a warehouse of the branch')

    def test_program_route_follows_the_chosen_source(self):
        Warehouse = self.env['stock.warehouse']
        shelf = self.env['stock.location'].create({'name': 'Shelf B', 'location_id': self.wh_store.lot_stock_id.id})
        picking_type, source, destination = Warehouse._program_route(
            'medical_equipment', [(self.product, 1)], branch=self.branch, source=shelf)
        self.assertEqual(picking_type.warehouse_id, self.wh_store, 'the type of the chosen location\'s warehouse')
        self.assertEqual(source, shelf)
        self.assertEqual(destination, picking_type.default_location_dest_id)
        other = Warehouse.create({'name': 'MW Far', 'code': 'MWF'})
        with self.assertRaises(UserError):
            Warehouse._program_route('medical_equipment', [(self.product, 1)], branch=self.branch,
                                     source=other.lot_stock_id)

    def test_source_follows_ship_from_and_validate_uses_it(self):
        shelf = self.env['stock.location'].create({'name': 'ME Shelf', 'location_id': self.wh_store.lot_stock_id.id})
        lot = self.env['stock.lot'].create({'name': 'MW-SHELF', 'product_id': self.product.id,
                                            'company_id': self.env.company.id})
        self.env['stock.quant']._update_available_quantity(self.product, shelf, 1, lot_id=lot)
        request = self._request(lot, warehouse_id=self.wh_main.id)
        self.assertEqual(request.source_location_id.warehouse_id, self.wh_main)
        self.assertNotIn(shelf, request.allowed_source_location_ids, 'only locations of Ship From')
        request.warehouse_id = self.wh_store
        self.assertEqual(request.source_location_id.warehouse_id, self.wh_store, 'follows the new Ship From')
        self.assertIn(shelf, request.allowed_source_location_ids)
        request.source_location_id = shelf
        line = request.medical_equipment_line_ids
        line.invalidate_recordset(['allowed_lot_ids', 'on_hand_qty'])
        self.assertEqual(line.allowed_lot_ids, lot, 'serials of the chosen location only')
        request.write({'state': 'sd_received'})
        request.action_validate()
        self.assertEqual(request.picking_id.location_id, shelf)
        self.assertEqual(request.picking_id.location_dest_id, request.destination_location_id)
        self.assertEqual(request.picking_id.state, 'done')

    def test_no_ship_from_no_default_source(self):
        request = self._request(self.lot_store)
        self.assertFalse(request.source_location_id, 'the serials decide at Validate')
        self.assertIn(self.wh_store.lot_stock_id, request.allowed_source_location_ids)
        self.assertIn(self.wh_main.lot_stock_id, request.allowed_source_location_ids)

    def test_on_hand_for_branch_with_several_warehouses_and_no_default(self):
        # before: "has several warehouses" error from every On Hand column
        self.assertEqual(self.env['stock.warehouse']._on_hand_for_branch(self.product, self.branch), 3)

    def test_destination_choices_not_other_branches_nor_donation_boxes(self):
        """Destinations: shared customer locations and the branch's own; never another
        branch's customer location, nor a Donation Box location."""
        Location = self.env['stock.location']
        plan = self.branch.plan_id
        other_branch = self.env['account.analytic.account'].create({'name': 'MW Other', 'plan_id': plan.id})
        other_wh = self.env['stock.warehouse'].create({'name': 'MW Other WH', 'code': 'MWO', 'node_id': other_branch.id})
        own = Location.create({'name': 'MW Own Customer', 'usage': 'customer', 'location_id': self.wh_main.view_location_id.id})
        other = Location.create({'name': 'MW Other Customer', 'usage': 'customer', 'location_id': other_wh.view_location_id.id})
        box = Location.create({'name': 'MW Box', 'usage': 'customer', 'location_id': self.wh_main.view_location_id.id,
                               'is_donation_box_location': True})
        customers = self.env.ref('stock.stock_location_customers')
        request = self._request()
        allowed = request.allowed_destination_location_ids
        self.assertIn(customers, allowed)
        self.assertIn(own, allowed)
        self.assertNotIn(other, allowed, "another branch's customer location")
        self.assertNotIn(box, allowed, 'a Donation Box location')
