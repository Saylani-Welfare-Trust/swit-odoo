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
        # an administrator may ship from any warehouse of the company
        self.assertTrue((self.wh_main | self.wh_store) <= request.allowed_warehouse_ids)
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
        self.assertFalse(request.destination_location_id, 'no Destination asked')
        self.assertEqual(request.picking_id.location_dest_id,
                         self.wh_store._program_type('medical_equipment').default_location_dest_id)
        self.assertEqual(request.picking_id.state, 'done')

    def test_no_ship_from_no_default_source(self):
        request = self._request(self.lot_store)
        self.assertFalse(request.source_location_id, 'the serials decide at Validate')
        self.assertIn(self.wh_store.lot_stock_id, request.allowed_source_location_ids)
        self.assertIn(self.wh_main.lot_stock_id, request.allowed_source_location_ids)

    def test_on_hand_for_branch_with_several_warehouses_and_no_default(self):
        # before: "has several warehouses" error from every On Hand column
        self.assertEqual(self.env['stock.warehouse']._on_hand_for_branch(self.product, self.branch), 3)

    def test_no_destination_asked(self):
        """A delivery to the donee: no Destination Location is asked, the delivery
        goes to the destination of the Medical Equipment operation type."""
        request = self._request(warehouse_id=self.wh_main.id)
        self.assertFalse(request.destination_location_id)
        self.assertFalse(request.allowed_destination_location_ids)
        picking_type, _source, destination = request._bn_route()
        self.assertEqual(destination, picking_type.default_location_dest_id)

    def _branch_user(self, login, nodes):
        ref = self.env.ref
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login, 'allowed_node_ids': [(6, 0, nodes.ids)],
            'groups_id': [(6, 0, [ref('base.group_user').id, ref('stock.group_stock_user').id,
                                  ref('bn_medical_equipment.medical_equipment_user_group').id])]})

    def test_served_at_follows_ship_from(self):
        """Served at (Branch / Site) is never typed in: it is the branch of the Ship
        From warehouse chosen."""
        plan = self.branch.plan_id
        other_branch = self.env['account.analytic.account'].create({'name': 'MW Second', 'plan_id': plan.id})
        other_wh = self.env['stock.warehouse'].create({'name': 'MW Second WH', 'code': 'MWT', 'node_id': other_branch.id})
        self.assertTrue(self.env['medical.equipment']._fields['service_node_id'].readonly)
        request = self._request(warehouse_id=other_wh.id)
        self.assertEqual(request.service_node_id, other_branch, 'from the warehouse, not the given branch')
        self.assertEqual(request.node_id, other_branch)
        request.warehouse_id = self.wh_store
        self.assertEqual(request.service_node_id, self.branch)

    def test_warehouses_and_sources_of_the_users_branches_only(self):
        """A branch user is offered only the warehouses and stock locations of their
        Allowed Branches / Sites, never another branch's."""
        plan = self.branch.plan_id
        other_branch = self.env['account.analytic.account'].create({'name': 'MW Far Branch', 'plan_id': plan.id})
        other_wh = self.env['stock.warehouse'].create({'name': 'MW Far WH', 'code': 'MWX', 'node_id': other_branch.id})
        user = self._branch_user('mw_branch_user', self.branch)
        request = self._request(warehouse_id=self.wh_main.id).with_user(user)
        self.assertEqual(set(request.allowed_warehouse_ids.ids), {self.wh_main.id, self.wh_store.id})
        self.assertNotIn(other_wh, request.allowed_warehouse_ids)
        # no Ship From: the sources of the user's warehouses only
        request.sudo().warehouse_id = False
        request.invalidate_recordset(['allowed_source_location_ids'])
        sources = request.allowed_source_location_ids
        self.assertIn(self.wh_store.lot_stock_id, sources)
        self.assertNotIn(other_wh.lot_stock_id, sources)
        # a user of both branches may ship from the other one: it becomes the Served at
        both = self._branch_user('mw_both_user', self.branch | other_branch)
        request = request.with_user(both)
        self.assertIn(other_wh, request.allowed_warehouse_ids)

    def test_auditor_opens_the_request_lots(self):
        """Approvers and auditors have no Inventory or Manufacturing rights: the
        serials a line may take are searched as the system (the form crashed)."""
        request = self._request()
        line = request.medical_equipment_line_ids
        expected = line.allowed_lot_ids
        self.assertIn(self.lot_main, expected)
        auditor = self.env['res.users'].create({
            'name': 'me_aud_lots', 'login': 'me_aud_lots', 'all_nodes': True, 'groups_id': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('bn_medical_equipment.medical_equipment_audit_group').id])]})
        self.env.invalidate_all()
        as_auditor = line.with_user(auditor)
        self.assertEqual(as_auditor.allowed_lot_ids.ids, expected.ids)
