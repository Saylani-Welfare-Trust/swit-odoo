from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBoxLocation(TransactionCase):
    """The boxes of a request leave from the warehouse's location marked
    Is Donation Box Location, else from the operation type's source."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.warehouse = env['stock.warehouse'].create({'name': 'Box WH', 'code': 'BOXW'})
        cls.other = env['stock.warehouse'].create({'name': 'Box WH 2', 'code': 'BOXO'})
        cls.store = env['stock.location'].create({'name': 'Box Store', 'usage': 'internal'})
        cls.picking_type = env['stock.picking.type'].create({
            'name': 'Box Issue', 'code': 'internal', 'sequence_code': 'BOXT', 'warehouse_id': cls.warehouse.id,
            'program_type': 'donation_box', 'default_location_src_id': cls.store.id,
            'default_location_dest_id': env.ref('stock.stock_location_customers').id})

    def _request(self, warehouse):
        return self.env['donation.box.request'].create({
            'warehouse_id': warehouse.id, 'picking_type_id': self.picking_type.id})

    def _flag(self, warehouse, name):
        return self.env['stock.location'].create({
            'name': name, 'usage': 'internal', 'location_id': warehouse.view_location_id.id,
            'is_donation_box_location': True})

    def _assert_deployed(self, request):
        """The destination: the warehouse's own deployed location (outside
        stock, marked Is Donation Box Location)."""
        dest = request.destination_location_id
        self.assertTrue(dest.is_donation_box_location)
        self.assertEqual(dest.usage, 'customer')
        self.assertEqual(dest.location_id, request.warehouse_id.view_location_id)

    def test_operation_type_source_without_flag(self):
        request = self._request(self.warehouse)
        self.assertEqual(request.source_location_id, self.store)
        self._assert_deployed(request)

    def test_marked_location_of_the_warehouse(self):
        boxes = self._flag(self.warehouse, 'Boxes')
        self._flag(self.other, 'Other Boxes')
        request = self._request(self.warehouse)
        self.assertEqual(request.source_location_id, boxes)
        self._assert_deployed(request)


@tagged('post_install', '-at_install')
class TestBoxCity(TransactionCase):
    """A box installed from a request is in the City of the request's Branch /
    Site, not in the first City of whoever made the request; a user's Cities
    are those of their Branches / Sites."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        Plan = env['account.analytic.plan']
        plan = Plan.search([('name', '=', 'Location')], limit=1) or Plan.create({'name': 'Location'})
        Account = env['account.analytic.account']
        new = lambda name, parent=None: Account.create({'name': name, 'plan_id': plan.id,
                                                        'parent_id': parent.id if parent else False})
        country = new('Pakistan B')
        province = new('Punjab B', country)
        cls.lahore = new('Lahore B', province)
        cls.karachi = new('Karachi B', new('Sindh B', country))
        cls.gulberg = new('Gulberg B', cls.lahore)
        cls.gulshan = new('Gulshan B', cls.karachi)
        cls.warehouse = env['stock.warehouse'].create({'name': 'Box City WH', 'code': 'BXC', 'node_id': cls.gulberg.id})
        cls.user = env['res.users'].create({
            'name': 'Box City User', 'login': 'box_city_user',
            'groups_id': [(6, 0, [env.ref('base.group_user').id])],
            'allowed_node_ids': [(6, 0, (cls.gulshan | cls.gulberg).ids)]})

    def test_user_cities_from_branches(self):
        self.assertEqual(self.user.city_access_ids, self.lahore | self.karachi)

    def test_registration_city_is_the_requests(self):
        request = self.env['donation.box.request'].with_user(self.user).sudo().create({'warehouse_id': self.warehouse.id, 'picking_type_id': False})
        self.assertEqual(request.node_id, self.gulberg)
        self.assertEqual(request._registration_city(), self.lahore,
                         'the City of its Branch, though the requester also has Karachi')

    def _registration(self, request, **vals):
        return self.env['donation.box.registration.installation'].sudo().create(dict({
            'donation_box_request_id': request.id, 'city_id': self.karachi.id}, **vals))

    def test_registration_node_is_the_requests(self):
        """The Branch / Site of a registration is its request's, not the City /
        Zone it is in nor its creator's, and follows a correction of the request."""
        request = self.env['donation.box.request'].sudo().create({'warehouse_id': self.warehouse.id, 'picking_type_id': False})
        registration = self._registration(request, zone_id=self.gulshan.id)
        self.assertEqual(registration.node_id, self.gulberg)
        other = self.env['stock.warehouse'].create({'name': 'Box City WH 2', 'code': 'BXD',
                                                     'node_id': self.gulshan.id})
        request.warehouse_id = other
        self.assertEqual(request.node_id, self.gulshan)
        self.assertEqual(registration.node_id, self.gulshan, 'follows its request')

    def test_registration_without_request(self):
        registration = self.env['donation.box.registration.installation'].sudo().create(
            {'city_id': self.lahore.id})
        self.assertEqual(registration.node_id, self.lahore, 'no request: its City')

    def test_complaint_node_is_the_boxs(self):
        request = self.env['donation.box.request'].sudo().create({'warehouse_id': self.warehouse.id, 'picking_type_id': False})
        registration = self._registration(request)
        complaint = self.env['donation.box.complain.center'].sudo().new({
            'donation_box_registration_installation_id': registration.id, 'city_id': self.karachi.id})
        self.assertEqual(complaint._node_from_sources(), self.gulberg)

    def test_correct_existing_documents(self):
        """The upgrade corrects registrations that got another Branch / Site."""
        request = self.env['donation.box.request'].sudo().create({'warehouse_id': self.warehouse.id, 'picking_type_id': False})
        registration = self._registration(request)
        self.env.cr.execute('UPDATE donation_box_registration_installation SET node_id = %s WHERE id = %s',
                            (self.karachi.id, registration.id))
        registration.invalidate_recordset(['node_id'])
        self.assertEqual(registration.node_id, self.karachi)
        counts = self.env['node.document.mixin']._correct_documents(['donation.box.registration.installation'])
        self.assertEqual(counts['donation.box.registration.installation'], 1)
        registration.invalidate_recordset(['node_id'])
        self.assertEqual(registration.node_id, self.gulberg)
