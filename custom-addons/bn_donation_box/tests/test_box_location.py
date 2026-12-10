from odoo.exceptions import ValidationError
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
        cls.model_town = new('Model Town B', cls.lahore)
        cls.head_office = new('Head Office B', country)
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
            'donation_box_request_id': request.id, 'city_id': self.lahore.id}, **vals))

    def test_registration_node_is_the_requests(self):
        """The Branch / Site of a registration is its request's when that lies in
        the box's City / Zone, and follows a correction of the request."""
        request = self.env['donation.box.request'].sudo().create({'warehouse_id': self.warehouse.id, 'picking_type_id': False})
        registration = self._registration(request)
        self.assertEqual(registration.node_id, self.gulberg)
        other = self.env['stock.warehouse'].create({'name': 'Box City WH 2', 'code': 'BXD',
                                                     'node_id': self.model_town.id})
        request.warehouse_id = other
        self.assertEqual(request.node_id, self.model_town)
        self.assertEqual(registration.node_id, self.model_town, 'follows its request')

    def test_request_from_another_place(self):
        """A box in Karachi whose (old) request was issued at Head Office, or in
        Lahore, is not moved there: it takes its Zone, else its City."""
        head_office = self.env['stock.warehouse'].create({'name': 'Box HO WH', 'code': 'BXH',
                                                          'node_id': self.head_office.id})
        request = self.env['donation.box.request'].sudo().create({'warehouse_id': head_office.id, 'picking_type_id': False})
        self.assertEqual(request.node_id, self.head_office)
        box = self._registration(request, city_id=self.karachi.id)
        self.assertEqual(box.node_id, self.karachi, 'its City, not Head Office')
        box.zone_id = self.gulshan
        self.assertEqual(box.node_id, self.gulshan, 'its Zone when set')
        lahore_box = self._registration(
            self.env['donation.box.request'].sudo().create({'warehouse_id': self.warehouse.id, 'picking_type_id': False}),
            city_id=self.karachi.id)
        self.assertEqual(lahore_box.node_id, self.karachi, 'a Lahore request does not move a Karachi box')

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

    def test_upgrade_moves_boxes_out_of_head_office(self):
        """The upgrade gives boxes stuck on their request's Head Office their
        own City, notes it on the box, and their complaints follow."""
        import importlib.util, os
        head_office = self.env['stock.warehouse'].create({'name': 'Box HO WH 2', 'code': 'BXI',
                                                          'node_id': self.head_office.id})
        request = self.env['donation.box.request'].sudo().create({'warehouse_id': head_office.id, 'picking_type_id': False})
        box = self._registration(request, city_id=self.karachi.id)
        complaint = self.env['donation.box.complain.center'].sudo().create({
            'donation_box_registration_installation_id': box.id, 'city_id': self.karachi.id})
        self.env.cr.execute('UPDATE donation_box_registration_installation SET node_id = %s WHERE id = %s',
                            (self.head_office.id, box.id))
        self.env.cr.execute('UPDATE donation_box_complain_center SET node_id = %s WHERE id = %s',
                            (self.head_office.id, complaint.id))
        self.env.invalidate_all()
        path = os.path.join(os.path.dirname(__file__), '..', 'migrations', '17.0.1.8.6', 'post-migrate.py')
        spec = importlib.util.spec_from_file_location('box_mig_1886', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.migrate(self.env.cr, '17.0.1.8.5')
        self.env.invalidate_all()
        self.assertEqual(box.node_id, self.karachi)
        self.assertEqual(complaint.node_id, self.karachi)
        self.assertIn('Branch / Site corrected', box.message_ids[:1].body)

    def _employee(self, name, branch):
        return self.env['hr.employee'].create({
            'name': name, 'analytic_account_id': branch.id if branch else False,
            'category_ids': [(4, self.env.ref('bn_donation_box.installer_hr_employee_category').id)]})

    def test_installer_of_the_requests_city(self):
        """The Installer picker of a request offers only the employees of its
        Branch / Site's City, and the server refuses another City's employee."""
        lahore_installer = self._employee('Lahore Installer', self.gulberg)
        karachi_installer = self._employee('Karachi Installer', self.gulshan)
        no_branch = self._employee('Installer Without Branch', False)
        Employee = self.env['hr.employee'].with_context(employee_node=self.gulberg.id)
        offered = Employee.browse([i for i, _n in Employee.name_search('Installer', limit=None)])
        self.assertIn(lahore_installer, offered)
        self.assertNotIn(karachi_installer, offered)
        self.assertNotIn(no_branch, offered)
        # a City node itself (no Branch below): its own City
        offered = self.env['hr.employee'].with_context(employee_node=self.lahore.id).search([('name', 'ilike', 'Installer')])
        self.assertEqual(offered, lahore_installer)
        # no Branch / Site yet: nothing filtered
        self.assertIn(karachi_installer, self.env['hr.employee'].with_context(employee_node=False).search([]))

        Request = self.env['donation.box.request'].sudo()
        request = Request.create({'warehouse_id': self.warehouse.id, 'picking_type_id': False,
                                  'rider_id': lahore_installer.id})
        with self.assertRaisesRegex(ValidationError, 'Lahore'):
            request.rider_id = karachi_installer
        with self.assertRaisesRegex(ValidationError, 'none'):
            Request.create({'warehouse_id': self.warehouse.id, 'picking_type_id': False, 'rider_id': no_branch.id})
        # the request moving to Karachi later does not block it; its next installer is a Karachi one
        other = self.env['stock.warehouse'].create({'name': 'Box City WH 3', 'code': 'BXE', 'node_id': self.gulshan.id})
        request.warehouse_id = other
        request.rider_id = karachi_installer

        # the picker passes the request's Branch / Site
        from lxml import etree
        arch = etree.fromstring(self.env['donation.box.request'].get_view(view_type='form')['arch'])
        self.assertIn("'employee_node': node_id", arch.xpath("//field[@name='rider_id']")[0].get('context'))

    def test_registration_installer_city(self):
        request = self.env['donation.box.request'].sudo().create({'warehouse_id': self.warehouse.id, 'picking_type_id': False})
        with self.assertRaises(ValidationError):
            self._registration(request, installer_id=self._employee('KHI', self.gulshan).id)
        self.assertTrue(self._registration(request, installer_id=self._employee('LHR', self.gulberg).id))

    def test_every_employee_picker_filters_by_city(self):
        """Each employee field a document checks against its City has a picker
        that passes the document's Branch / Site (unless it is read-only)."""
        from lxml import etree
        checked = 0
        for name in self.env.registry:
            Model = self.env[name]
            if not hasattr(Model, '_node_employee_fields') or Model._abstract or Model._transient:
                continue
            fields_ = Model._node_employee_fields()
            if not fields_:
                continue
            view = Model.get_view(view_type='form')
            if not view.get('id'):
                continue  # no form of its own (edited in its document's list)
            arch = etree.fromstring(view['arch'])
            if arch.get('edit') == '0':
                continue  # a read-only form (the line is edited in its document)
            for field in fields_:
                for node in arch.xpath("//field[@name='%s']" % field):
                    if node.get('readonly') == '1':
                        continue
                    checked += 1
                    self.assertIn('employee_node', node.get('context') or '',
                                  '%s.%s: its picker does not filter by City' % (name, field))
        self.assertGreater(checked, 0)

    def test_city_picker_lists_tree_cities(self):
        """Registration's City picker (location_level = city, within the
        user's Cities) offers Cities set up only by their place in the tree."""
        self.assertFalse(self.karachi.location_option_id)
        allowed = self.env['donation.box.registration.installation'].with_user(self.user).new({}).allowed_city_ids
        offered = self.env['account.analytic.account'].search(
            [('location_level', '=', 'city'), ('id', 'in', allowed.ids)])
        self.assertEqual(offered, self.lahore | self.karachi)
