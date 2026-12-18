from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPosLocation(TransactionCase):
    """Goods given at a POS counter are received in that counter's warehouse."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.warehouse = env['stock.warehouse'].create({'name': 'DIN Counter WH', 'code': 'DINC'})
        cls.donor = env['res.partner'].create({'name': 'DIN Donor'})
        cls.product = env['product.template'].create({
            'name': 'DIN Rice', 'detailed_type': 'product', 'standard_price': 100, 'is_donation_in_kind': True}).product_variant_id
        env['donation.in.kind.config'].search([]).unlink()

    def _create(self, warehouse):
        config = self.env['pos.config'].create({'name': 'DIN Counter', 'warehouse_id': warehouse.id})
        if not warehouse:
            config.warehouse_id = False
        session = self.env['pos.session'].create({'config_id': config.id, 'user_id': self.env.uid})
        Din = self.env['donation.in.kind'].with_context(pos_session_id=session.id)
        with patch.object(type(Din), '_send_din_notification', lambda self: {'status': 'success'}):
            return Din.create_din_record({'donor_id': self.donor.id, 'order_lines': [
                {'product_id': self.product.id, 'quantity': 2, 'remarks': '2 bags'}]})

    def test_counter_warehouse(self):
        result = self._create(self.warehouse)
        self.assertEqual(result['status'], 'success')
        din = self.env['donation.in.kind'].browse(result['id'])
        stock = self.warehouse.lot_stock_id
        self.assertEqual(din.location_id, stock)
        self.assertEqual(din.donation_in_kind_line_ids.location_id, stock)
        self.assertEqual(din.picking_type_id.warehouse_id, self.warehouse)

    def test_no_location(self):
        result = self._create(self.env['stock.warehouse'])
        self.assertEqual(result['status'], 'error', "a message, not a database error")
        self.assertFalse(self.env['donation.in.kind'].search([('donor_id', '=', self.donor.id)]))

    def test_marked_donation_in_kind_location(self):
        """The warehouse's location marked Is Donation In Kind Location receives the
        goods (no set-up location for the whole country)."""
        receiving = self.env['stock.location'].create({
            'name': 'DIN Receiving', 'usage': 'internal', 'location_id': self.warehouse.view_location_id.id,
            'is_donation_in_kind_location': True})
        result = self._create(self.warehouse)
        din = self.env['donation.in.kind'].browse(result['id'])
        self.assertEqual(din.location_id, receiving)
        self.assertEqual(din.donation_in_kind_line_ids.location_id, receiving)
        self.assertEqual(self.env['donation.in.kind']._din_location(self.warehouse), receiving)

    def test_pos_action_group(self):
        """Only the Donation In Kind POS Action group records donations in kind
        at the counter (the button is shown to them only)."""
        from odoo.exceptions import AccessError
        groups = [self.env.ref('base.group_user').id, self.env.ref('point_of_sale.group_pos_user').id,
                  self.env.ref('bn_donation_in_kind.donation_in_kind_user_group').id]
        cashier = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'DIN Cashier', 'login': 'din_cashier', 'groups_id': [(6, 0, groups)]})
        with self.assertRaises(AccessError):
            self.env['donation.in.kind'].with_user(cashier).create_din_record({'order_lines': [{}]})
        cashier.groups_id = [(4, self.env.ref('bn_donation_in_kind.donation_in_kind_pos_action_group').id)]
        self.assertTrue(self.env['donation.in.kind'].with_user(cashier)._check_din_pos_access() is None)

    def test_draft_transfer(self):
        """A Draft donation moves on by its Transfer, from the POS > Donation In
        Kind list only: no Transfer button on the form, no Action menu entry."""
        din = self.env['donation.in.kind'].browse(self._create(self.warehouse)['id'])
        self.assertEqual(din.state, 'draft')
        self.env.user.groups_id |= self.env.ref('bn_donation_in_kind.donation_in_kind_user_group')
        Location = self.env['stock.location']
        sdc = Location.create({
            'name': 'SDC', 'usage': 'view',
            'location_id': self.env.ref('stock.stock_location_locations').id,
        })
        karachi = Location.create({'name': 'Karachi', 'usage': 'view', 'location_id': sdc.id})
        logistics = Location.create({'name': 'Highway Hub Logistics', 'usage': 'view', 'location_id': karachi.id})
        target = Location.create({'name': 'Donation in Kind', 'usage': 'internal', 'location_id': logistics.id})
        self.assertEqual(target.location_id.location_id.location_id.name, 'SDC')
        # the destination is the configuration's (filled by the 1.6.10 upgrade from this location)
        config = self.env['donation.in.kind.config'].search([], limit=1) or self.env['donation.in.kind.config'].create({})
        config.transfer_location_id = target

        arch = din.get_views([(False, 'form')])['views']['form']['arch']
        self.assertNotIn('action_open_transfer_wizard', arch, 'no Transfer button on the form')
        self.assertFalse(self.env.ref('bn_donation_in_kind.transfer_din_records_server_action',
                                      raise_if_not_found=False), 'no Transfer server action')
        self.assertFalse(self.env['ir.actions.server'].search([
            ('binding_model_id.model', '=', 'donation.in.kind')]), 'nothing in the Action menu')
        pos_list = self.env.ref('bn_donation_in_kind.pos_donation_in_kind_tree_view')
        self.assertIn('action_open_transfer_wizard', pos_list.arch, 'the POS list keeps Transfer')
        action = din.with_context(active_model='donation.in.kind', active_ids=din.ids,
                                  active_id=din.id).action_open_transfer_wizard()
        self.assertEqual(action['res_model'], 'donation.in.kind.transfer.wizard')
        self.assertEqual(action['context']['active_ids'], din.ids)
        self.assertEqual(action['context']['default_location_id'], target.id)
