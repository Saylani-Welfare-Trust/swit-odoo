from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestBoxNodes(TransactionCase):
    """Every document about a box takes the Branch / Site of the box (its
    registration and request) first, and follows it."""

    def test_sources_and_depends(self):
        expected = {
            'donation.box.registration.installation': 'donation_box_request_id',
            'donation.box.complain.center': 'donation_box_registration_installation_id',
            'key': 'donation_box_registration_installation_id',
            'key.issuance': 'donation_box_registration_installation_id',
            'rider.collection': 'donation_box_registration_installation_id',
            'rider.schedule.day': 'rider_shift_id',
        }
        for model, parent in expected.items():
            Model = self.env[model]
            self.assertEqual(Model._node_sources()[0], parent, model)
            self.assertIn('%s.node_id' % parent, Model._fields['node_id'].get_depends(Model)[0], model)
        # a warehouse's or POS's Branch / Site is no document: a later change of it does not move documents
        Request = self.env['donation.box.request']
        self.assertNotIn('warehouse_id.node_id', Request._fields['node_id'].get_depends(Request)[0])

    def test_key_and_collection_follow_the_box(self):
        Plan = self.env['account.analytic.plan']
        plan = Plan.search([('name', '=', 'Location')], limit=1) or Plan.create({'name': 'Location'})
        Account = self.env['account.analytic.account']
        city = Account.create({'name': 'City K', 'plan_id': plan.id})
        branch = Account.create({'name': 'Branch K', 'plan_id': plan.id, 'parent_id': city.id})
        other = Account.create({'name': 'Branch K2', 'plan_id': plan.id, 'parent_id': city.id})
        warehouse = self.env['stock.warehouse'].create({'name': 'Key WH', 'code': 'KWH', 'node_id': branch.id})
        request = self.env['donation.box.request'].sudo().create({'warehouse_id': warehouse.id, 'picking_type_id': False})
        registration = self.env['donation.box.registration.installation'].sudo().create({
            'donation_box_request_id': request.id, 'city_id': city.id})
        key = self.env['key'].sudo().create({'donation_box_registration_installation_id': registration.id,
                                             'donation_box_request_id': request.id})
        collection = self.env['rider.collection'].sudo().create({
            'donation_box_registration_installation_id': registration.id})
        for record in (registration, key, collection):
            self.assertEqual(record.node_id, branch, record._name)
        warehouse2 = self.env['stock.warehouse'].create({'name': 'Key WH 2', 'code': 'KWI', 'node_id': other.id})
        request.warehouse_id = warehouse2
        self.assertEqual(registration.node_id, other)
        self.assertEqual(key.node_id, other)
        self.assertEqual(collection.node_id, other)

    def test_overdue_button_when_issued(self):
        """Overdue is possible from Issued only: the button shows there (it was
        hidden in Issued, so it never showed where it worked)."""
        view = self.env.ref('bn_key_management.key_issuance_view_form')
        from lxml import etree
        button = etree.fromstring(view.arch_db).xpath("//button[@name='action_overdue']")[0]
        self.assertEqual(button.get('invisible'), "state != 'issued'")
