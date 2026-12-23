from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestMedicalEquipmentMultiWarehouse(TransactionCase):
    """The request has a Warehouse and Source Location (the user's own Allowed
    Warehouses / Source Locations; administrators choose any). It starts with
    the warehouse holding its serials; the transfer is made automatically when
    the security deposit is received and left to the storekeeper, who may change
    its Source Location (the request follows); the request is Validated when the
    transfer is done."""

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

    def test_warehouse_and_location_on_the_request(self):
        fields_ = self.env['medical.equipment']._fields
        for name in ('warehouse_id', 'allowed_warehouse_ids', 'source_location_id', 'allowed_source_location_ids'):
            self.assertIn(name, fields_)

    def test_starts_where_the_serials_are(self):
        request = self._request(self.lot_store)
        self.assertEqual(request.warehouse_id, self.wh_store)
        self.assertEqual(request.source_location_id,
                         self.wh_store._program_type('medical_equipment').default_location_src_id)
        self.assertEqual(request.service_node_id, self.branch, 'the Branch / Site is not changed')

    def test_serials_of_the_source_location_only(self):
        request = self._request()
        line = request.medical_equipment_line_ids
        self.assertEqual(request.warehouse_id, self.wh_main)
        self.assertEqual(line.allowed_lot_ids, self.lot_main)
        self.assertEqual(line.on_hand_qty, 1)
        # another Source Location: its serials; those no longer there are taken off
        request.warehouse_id = self.wh_store
        self.assertEqual(request.source_location_id,
                         self.wh_store._program_type('medical_equipment').default_location_src_id)
        self.assertEqual(line.allowed_lot_ids, self.lot_store | self.lot_store2)
        self.assertEqual(line.on_hand_qty, 2)
        self.assertFalse(line.lot_ids & line.allowed_lot_ids)
        # on the form, the serials no longer in the Source Location are taken off
        new = self.env['medical.equipment'].new({
            'donee_id': self.donee.id, 'warehouse_id': self.wh_store.id,
            'medical_equipment_line_ids': [(0, 0, {'medical_equipment_category_id': self.category.id,
                                                   'lot_ids': [(6, 0, (self.lot_main | self.lot_store).ids)]})]})
        new._onchange_me_source_location()
        self.assertEqual(new.medical_equipment_line_ids.lot_ids.ids, self.lot_store.ids)

    def _validated(self, lots):
        """Security Received: the transfer is made automatically."""
        request = self._request(lots)
        request.write({'state': 'sd_received'})
        return request

    def test_transfer_made_when_the_deposit_is_received(self):
        request = self._validated(self.lot_store)
        picking = request.picking_id
        self.assertTrue(picking, 'no Validate button: made automatically')
        self.assertEqual(picking.picking_type_id, self.wh_store._program_type('medical_equipment'))
        self.assertEqual(picking.location_id, request.source_location_id)
        self.assertEqual(picking.state, 'assigned', 'reserved, not validated')
        self.assertEqual(picking.move_line_ids.lot_id, self.lot_store, "the request's own serial")
        self.assertEqual(picking.partner_id, self.donee)
        self.assertEqual(request.state, 'sd_received', 'Validated only when the transfer is done')
        self.assertTrue(request.bn_location_locked)
        with self.assertRaises(UserError):
            request.action_create_transfer()
        with self.assertRaises(UserError):
            request.with_user(self._branch_user('mw_lock', self.branch)).write(
                {'source_location_id': self.wh_main.lot_stock_id.id})
        storekeeper = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'mw_storekeeper', 'login': 'mw_storekeeper', 'all_nodes': True,
            'allowed_product_category_ids': [(6, 0, self.product.categ_id.ids)],
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref('stock.group_stock_user').id])]})
        picking.with_user(storekeeper).button_validate()
        self.assertEqual(picking.state, 'done')
        self.assertEqual(request.state, 'validate')

    def test_storekeeper_changes_the_source_on_the_transfer(self):
        shelf = self.env['stock.location'].create({'name': 'MW Shelf', 'location_id': self.wh_store.lot_stock_id.id})
        lot = self.env['stock.lot'].create({'name': 'MW-SHELF', 'product_id': self.product.id,
                                            'company_id': self.env.company.id})
        self.env['stock.quant']._update_available_quantity(self.product, shelf, 1, lot_id=lot)
        request = self._validated(lot)
        picking = request.picking_id
        self.assertEqual(picking.location_id, self.wh_store._program_type('medical_equipment').default_location_src_id)
        picking.location_id = shelf
        self.assertEqual(picking.move_ids.location_id, shelf)
        self.assertEqual(picking.move_line_ids.location_id, shelf)
        self.assertEqual(picking.move_line_ids.lot_id, lot)
        self.assertEqual(request.source_location_id, shelf, 'the request follows its transfer')
        # a source without the serial is refused
        with self.assertRaisesRegex(UserError, 'MW-SHELF'):
            picking.location_id = self.wh_main.lot_stock_id
        picking.button_validate()
        self.assertEqual(request.state, 'validate')
        self.assertEqual(self.env['stock.quant']._get_available_quantity(self.product, shelf, lot_id=lot), 0)

    def test_cancelled_transfer_made_again(self):
        request = self._validated(self.lot_store)
        request.picking_id.action_cancel()
        self.assertFalse(request.picking_id)
        self.assertEqual(request.state, 'sd_received')
        self.assertTrue(request.me_transfer_error, 'Create Transfer is offered')
        request.action_create_transfer()
        self.assertEqual(request.picking_id.state, 'assigned')
        self.assertFalse(request.me_transfer_error)

    def test_serials_not_in_the_source_keep_the_deposit(self):
        """Serials in two warehouses: the transfer cannot be made; the deposit is
        still received, the request says why and offers Create Transfer."""
        request = self._validated(self.lot_main | self.lot_store)
        self.assertEqual(request.state, 'sd_received')
        self.assertFalse(request.picking_id)
        self.assertIn('MW-', request.me_transfer_error)
        with self.assertRaises(UserError):
            request.action_create_transfer()
        # one serial taken off: Create Transfer works
        request.medical_equipment_line_ids.write({'lot_ids': [(6, 0, self.lot_main.ids)], 'quantity': 1})
        request.write({'warehouse_id': self.wh_main.id})
        request.action_create_transfer()
        self.assertEqual(request.picking_id.move_line_ids.lot_id, self.lot_main)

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

    def test_on_hand_for_branch_with_several_warehouses_and_no_default(self):
        # before: "has several warehouses" error from every On Hand column
        self.assertEqual(self.env['stock.warehouse']._on_hand_for_branch(self.product, self.branch), 3)

    def test_no_destination_asked(self):
        """A delivery to the donee: it goes to the destination of the Medical
        Equipment operation type."""
        request = self._request()
        picking_type, _source, destination = request._bn_route()
        self.assertEqual(destination, picking_type.default_location_dest_id
                         or self.env.ref('stock.stock_location_customers'))

    def _branch_user(self, login, nodes):
        ref = self.env.ref
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login, 'allowed_node_ids': [(6, 0, nodes.ids)],
            'groups_id': [(6, 0, [ref('base.group_user').id, ref('stock.group_stock_user').id,
                                  ref('bn_medical_equipment.medical_equipment_user_group').id])]})

    def test_served_at_is_the_creators_branch(self):
        """Served at (Branch / Site) is never typed in: the creator's branch (or
        the one given by the POS), not changed by any warehouse."""
        self.assertTrue(self.env['medical.equipment']._fields['service_node_id'].readonly)
        request = self._request()
        self.assertEqual(request.service_node_id, self.branch)
        self.assertEqual(request.node_id, self.branch)

    def test_choices_are_the_users_own_lists(self):
        """A user chooses among their Allowed Warehouses / Source Locations (user
        settings), whatever their Branches / Sites; the serials are those there."""
        plan = self.branch.plan_id
        other_branch = self.env['account.analytic.account'].create({'name': 'MW Far Branch', 'plan_id': plan.id})
        other_wh = self.env['stock.warehouse'].create({'name': 'MW Far WH', 'code': 'MWX', 'node_id': other_branch.id})
        far_lot = self._lot('MW-FAR', other_wh)
        user = self._branch_user('mw_branch_user', self.branch)
        # a warehouse of another Branch / Site, given to the user: allowed
        user.write({'program_warehouse_ids': [(6, 0, [self.wh_store.id, other_wh.id])],
                    'program_default_warehouse_id': other_wh.id})
        request = self.env['medical.equipment'].with_user(user).create({
            'donee_id': self.donee.id, 'actual_amount': 1000,
            'medical_equipment_line_ids': [(0, 0, {'medical_equipment_category_id': self.category.id,
                                                   'lot_ids': [(6, 0, far_lot.ids)], 'quantity': 1})]})
        self.assertEqual(request.warehouse_id, other_wh, 'the Default Warehouse of the user')
        # the defaults are the creator's, also when computed as the system
        self.assertEqual(request.sudo().with_user(self.env.ref('base.user_root'))._bn_location_user(), user)
        self.assertEqual(request.allowed_warehouse_ids, self.wh_store | other_wh)
        self.assertEqual(request.service_node_id, self.branch, 'the Branch / Site is not the warehouse\'s')
        line = request.medical_equipment_line_ids
        self.assertIn(far_lot, line.allowed_lot_ids)
        self.assertFalse(line.allowed_lot_ids & (self.lot_main | self.lot_store))
        with self.assertRaisesRegex(UserError, 'Allowed Warehouses'):
            request.write({'warehouse_id': self.wh_main.id})
        request.write({'warehouse_id': self.wh_store.id})
        self.assertEqual(request.source_location_id,
                         self.wh_store._program_type('medical_equipment').default_location_src_id)
        self.assertEqual(line.allowed_lot_ids & (self.lot_store | self.lot_store2), self.lot_store | self.lot_store2)
        self.assertNotIn(self.lot_main, line.allowed_lot_ids)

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
