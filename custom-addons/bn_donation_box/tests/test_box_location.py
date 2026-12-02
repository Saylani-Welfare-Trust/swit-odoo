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
        request = self.env['donation.box.request'].with_user(self.user).sudo().create({'warehouse_id': self.warehouse.id})
        self.assertEqual(request.node_id, self.gulberg)
        self.assertEqual(request._registration_city(), self.lahore,
                         'the City of its Branch, though the requester also has Karachi')
