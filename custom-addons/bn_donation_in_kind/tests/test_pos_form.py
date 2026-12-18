from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestPosForm(TransactionCase):
    """POS Action Donation In Kind: the form filled at the counter is saved as
    one Draft record holding all the products given; each of them moves into
    stock and is valued on its own."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.warehouse = env['stock.warehouse'].create({'name': 'DIN Form WH', 'code': 'DINF'})
        cls.donor = env['res.partner'].create({'name': 'DIN Form Donor'})
        Account = env['account.account']
        cls.income_rice = Account.create({'name': 'DIN Income Rice', 'code': 'DINIR1', 'account_type': 'income'})
        cls.income_oil = Account.create({'name': 'DIN Income Oil', 'code': 'DINIO1', 'account_type': 'income'})
        # the default category carries the chart's stock valuation account
        categ = env.ref('product.product_category_all')
        Product = env['product.template']
        cls.rice = Product.create({'name': 'DIN Form Rice', 'detailed_type': 'product', 'standard_price': 100,
                                   'is_donation_in_kind': True, 'categ_id': categ.id,
                                   'property_account_income_id': cls.income_rice.id}).product_variant_id
        cls.oil = Product.create({'name': 'DIN Form Oil', 'detailed_type': 'product', 'standard_price': 500,
                                  'is_donation_in_kind': True, 'categ_id': categ.id,
                                  'property_account_income_id': cls.income_oil.id}).product_variant_id
        cls.other = Product.create({'name': 'DIN Form Other', 'detailed_type': 'consu'}).product_variant_id
        env['donation.in.kind.config'].search([]).unlink()
        cls.config = env['pos.config'].create({'name': 'DIN Form Counter', 'warehouse_id': cls.warehouse.id})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})

    def _save(self, lines, donor=True):
        Din = self.env['donation.in.kind'].with_context(pos_session_id=self.session.id)
        with patch.object(type(Din), '_send_din_notification', lambda self: {'status': 'success'}):
            return Din.create_din_record({'donor_id': donor and self.donor.id, 'favor': ' Family ', 'lines': lines})

    def test_one_record_with_all_lines(self):
        result = self._save([{'product_id': self.rice.id, 'quantity': 5, 'remarks': '5 bags'},
                             {'product_id': self.oil.id, 'quantity': 2}])
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(result['ids']), 1, 'one record for the whole form')
        din = self.env['donation.in.kind'].browse(result['id'])
        self.assertEqual(din.state, 'draft')
        self.assertEqual(din.favor, 'Family')
        self.assertEqual(din.donation_in_kind_line_ids.mapped('product_id'), self.rice | self.oil)
        self.assertEqual(din.donation_in_kind_line_ids.location_id, self.warehouse.lot_stock_id)
        self.assertEqual((din.product_id, din.quantity), (self.rice, 7), 'the header follows the lines')
        self.assertIn('DIN Form Oil x 2', din.products_summary)
        self.assertEqual(din.remarks, '5 bags')
        self.assertEqual(din.customer_note, '5 bags')
        self.assertEqual(din.pos_session_id, self.session) if 'pos_session_id' in din._fields else None

    def test_customer_note_from_line_remarks(self):
        result = self._save([{'product_id': self.rice.id, 'quantity': 5, 'remarks': ' 5 bags '},
                             {'product_id': self.oil.id, 'quantity': 2, 'remarks': 'sealed'}])
        din = self.env['donation.in.kind'].browse(result['id'])
        self.assertEqual(din.customer_note, '5 bags, sealed', 'the line Remarks, together, like a POS order')
        din.customer_note = 'Call before pickup'
        self.assertEqual(din.customer_note, 'Call before pickup', 'it can be changed afterwards')
        self.assertFalse(self.env['donation.in.kind'].browse(
            self._save([{'product_id': self.rice.id, 'quantity': 1}])['id']).customer_note)

    def test_refused_forms(self):
        self.assertEqual(self._save([{'product_id': self.rice.id, 'quantity': 1}], donor=False)['status'], 'error')
        self.assertEqual(self._save([])['status'], 'error')
        self.assertEqual(self._save([{'product_id': self.rice.id, 'quantity': 0}])['status'], 'error')
        result = self._save([{'product_id': self.other.id, 'quantity': 1}])
        self.assertEqual(result['status'], 'error')
        self.assertIn('DIN Form Other', result['body'])
        self.assertFalse(self.env['donation.in.kind'].search([('donor_id', '=', self.donor.id)]))

    def test_lines_change_in_draft(self):
        din = self.env['donation.in.kind'].browse(self._save([{'product_id': self.rice.id, 'quantity': 5}])['id'])
        din.write({'donation_in_kind_line_ids': [(0, 0, {'product_id': self.oil.id, 'quantity': 3,
                                                          'avg_price': 500, 'location_id': din.location_id.id})]})
        self.assertEqual(din.quantity, 8)

    def _validate(self, din):
        user = self.env.user
        user.groups_id |= (self.env.ref('bn_donation_in_kind.donation_in_kind_user_group')
                           | self.env.ref('bn_donation_in_kind.donation_in_kind_open_box_group')
                           | self.env.ref('bn_donation_in_kind.donation_in_kind_box_validate_group'))
        din.write({'state': 'delivered', 'truk_number': 'T-1'})
        din.action_validate()

    def _send_on_truck(self, din, location, truck):
        wizard = self.env['donation.in.kind.transfer.wizard'].create({'truk_number': truck, 'location_id': location.id})
        wizard.with_context(active_ids=din.ids).action_confirm_transfer()

    def test_not_delivered_is_marked_returned(self):
        din = self.env['donation.in.kind'].browse(self._save([{'product_id': self.rice.id, 'quantity': 5}])['id'])
        home = din.location_id
        hub = self.env['stock.warehouse'].create({'name': 'DIN Form Hub', 'code': 'DINH'}).lot_stock_id
        self.env.user.groups_id |= self.env.ref('bn_donation_in_kind.donation_in_kind_manager_group')
        self._send_on_truck(din, hub, 'T-9')
        self.assertEqual((din.state, din.location_id), ('delivered', hub))
        din.action_cancel()
        self.assertEqual((din.state, din.location_id, din.truk_number), ('draft', home, False))
        self.assertEqual(din.donation_in_kind_line_ids.location_id, home, 'the lines come back too')
        self.assertTrue(din.not_delivered)
        self.assertEqual((din.not_delivered_location_id, din.not_delivered_truk_number), (hub, 'T-9'))
        self.assertTrue(din.not_delivered_date)
        self.assertTrue(any('T-9' in str(message.body) for message in din.message_ids), 'told in the chatter')
        self.assertEqual(self.env['donation.in.kind'].search([('not_delivered', '=', True), ('id', '=', din.id)]), din)
        # sent again: no longer shown as returned
        self._send_on_truck(din, hub, 'T-10')
        self.assertFalse(din.not_delivered or din.not_delivered_location_id or din.not_delivered_truk_number)

    def test_only_draft_is_transferred(self):
        din = self.env['donation.in.kind'].browse(self._save([{'product_id': self.rice.id, 'quantity': 5}])['id'])
        self._validate(din)
        hub = self.env['stock.warehouse'].create({'name': 'DIN Form Hub 2', 'code': 'DINJ'}).lot_stock_id
        with self.assertRaises(UserError):
            din.action_open_transfer_wizard()
        with self.assertRaises(UserError):  # a wizard opened before it was validated
            self._send_on_truck(din, hub, 'T-11')
        self.assertEqual((din.state, din.truk_number), ('validate', 'T-1'))
        # a mixed selection sends only the Draft one
        draft = self.env['donation.in.kind'].browse(self._save([{'product_id': self.oil.id, 'quantity': 1}])['id'])
        self._send_on_truck(din | draft, hub, 'T-12')
        self.assertEqual((din.state, draft.state), ('validate', 'delivered'))

    def test_validate_moves_every_product(self):
        din = self.env['donation.in.kind'].browse(self._save([{'product_id': self.rice.id, 'quantity': 5},
                                                              {'product_id': self.oil.id, 'quantity': 2}])['id'])
        self._validate(din)
        self.assertEqual(din.state, 'validate')
        moves = din.picking_id.move_ids
        self.assertEqual({(m.product_id, m.product_uom_qty) for m in moves}, {(self.rice, 5), (self.oil, 2)})
        self.assertEqual((din.product_id, din.quantity), (self.rice, 7), 'kept after Validate')
        # opening the box and itemising does not change what came in
        din.action_box_open()
        din.donation_in_kind_line_ids.filtered(lambda l: l.product_id == self.oil).quantity = 1
        self.assertEqual(din.quantity, 7)

    def test_box_validate_income_per_product(self):
        din = self.env['donation.in.kind'].browse(self._save([{'product_id': self.rice.id, 'quantity': 5},
                                                              {'product_id': self.oil.id, 'quantity': 2}])['id'])
        din.journal_id = self.env['account.journal'].search(
            [('type', '=', 'general'), ('company_id', '=', self.env.company.id)], limit=1)
        self._validate(din)
        din.action_box_open()
        din.action_check()
        self.assertEqual(din.check_bool, 'no', 'priced items skip the committee')
        din.action_box_validate()
        credits = {line.account_id: line.credit for line in din.account_move_id.line_ids if line.credit}
        self.assertEqual(credits, {self.income_rice: 500, self.income_oil: 1000})
        self.assertEqual(din.state, 'box_validate')

    def test_hidden_and_refused_on_pos_orders(self):
        fields = self.session._loader_params_product_product()['search_params']['fields']
        products = (self.rice | self.other).read(fields)
        self.session._process_pos_ui_product_product(products)
        marked = {p['id']: p.get('bn_pos_process') for p in products}
        self.assertTrue(marked[self.rice.id])
        self.assertFalse(marked[self.other.id])
        with self.assertRaises(UserError):
            self.env['pos.order']._check_pos_process_products({
                'pos_session_id': self.session.id, 'lines': [[0, 0, {'product_id': self.rice.id, 'qty': 1}]]})
        self.env['pos.order']._check_pos_process_products({
            'pos_session_id': self.session.id, 'lines': [[0, 0, {'product_id': self.other.id, 'qty': 1}]]})

    # ------------------------------------------------------------------
    # Saved while the POS was offline, sent when the connection is back
    # ------------------------------------------------------------------
    def _send_offline(self, data):
        Din = self.env['donation.in.kind']   # no session in the context: it comes with the form
        with patch.object(type(Din), '_send_din_notification', lambda self: {'status': 'success'}):
            return Din.create_din_record(data)

    def test_offline_form_sent_twice_is_one_record(self):
        data = {'offline_ref': 'DIN-1-123-abc', 'pos_session_id': self.session.id, 'donor_id': self.donor.id,
                'lines': [{'product_id': self.rice.id, 'quantity': 4}]}
        first = self._send_offline(dict(data))
        self.assertEqual(first['status'], 'success')
        din = self.env['donation.in.kind'].browse(first['id'])
        self.assertEqual(din.pos_offline_ref, 'DIN-1-123-abc')
        self.assertEqual(din.location_id, self.warehouse.lot_stock_id, "the form's session gives the counter")
        again = self._send_offline(dict(data))
        self.assertEqual(again['id'], first['id'])
        self.assertTrue(again.get('already'))
        self.assertEqual(self.env['donation.in.kind'].search_count([('pos_offline_ref', '=', 'DIN-1-123-abc')]), 1)

    def test_offline_donor_created_with_the_form(self):
        vals = {'name': 'Offline DIN Donor', 'mobile': '3001231234', 'donor_type': 'individual'}
        created = []
        Partner = type(self.env['res.partner'])

        def create_from_ui(partner_self, values):
            partner = partner_self.create({'name': values['name'], 'mobile': values['mobile']})
            created.append(partner)
            return partner.id
        with patch.object(Partner, 'create_from_ui', create_from_ui, create=True):
            data = {'offline_ref': 'DIN-1-124-def', 'pos_session_id': self.session.id, 'donor_id': False,
                    'offline_partner': {'ref': 'P-REF-1', 'vals': vals},
                    'lines': [{'product_id': self.oil.id, 'quantity': 1}]}
            result = self._send_offline(data)
            self.assertEqual(result['status'], 'success')
            din = self.env['donation.in.kind'].browse(result['id'])
            self.assertEqual(din.donor_id, created[0])
            self.assertEqual(created[0].pos_offline_ref, 'P-REF-1')
            # a second form of the same offline donor finds the contact: not created twice
            data2 = dict(data, offline_ref='DIN-1-125-ghi')
            result2 = self._send_offline(data2)
            self.assertEqual(self.env['donation.in.kind'].browse(result2['id']).donor_id, created[0])
            self.assertEqual(len(created), 1)

    def test_offline_donor_that_cannot_be_created(self):
        Partner = type(self.env['res.partner'])

        def failing(partner_self, values):
            raise UserError('Mobile missing')
        with patch.object(Partner, 'create_from_ui', failing, create=True):
            result = self._send_offline({'offline_ref': 'DIN-1-126-jkl', 'pos_session_id': self.session.id,
                                         'offline_partner': {'ref': 'P-REF-2', 'vals': {'name': 'Bad Donor'}},
                                         'lines': [{'product_id': self.oil.id, 'quantity': 1}]})
        self.assertEqual(result['status'], 'error', 'kept on the POS with the reason')
        self.assertIn('Bad Donor', result['body'])
        self.assertFalse(self.env['donation.in.kind'].search([('pos_offline_ref', '=', 'DIN-1-126-jkl')]))

    def test_pos_loads_every_donation_in_kind_product(self):
        """The form lists every Donation In Kind product, whatever its POS
        settings; other products keep the shop's settings."""
        self.rice.write({'available_in_pos': False, 'sale_ok': False})
        self.oil.write({'available_in_pos': True})
        self.other.write({'available_in_pos': False})
        params = self.session._loader_params_product_product()
        products = {p['id']: p for p in self.session._get_pos_ui_product_product(params)}
        self.assertIn(self.rice.id, products, 'not Available in POS, still loaded')
        self.assertIn(self.oil.id, products)
        self.assertNotIn(self.other.id, products)
        self.assertTrue(products[self.rice.id]['is_donation_in_kind'])
        self.assertTrue(products[self.rice.id]['bn_pos_process'], 'hidden from the product list')
        self.assertEqual(sum(1 for p in products.values() if p['id'] == self.oil.id), 1, 'loaded once')

    def test_zero_quantity_line_is_refused(self):
        """Checked on the line itself (Odoo ignored the donation's dotted constraint)."""
        result = self._save([{'product_id': self.rice.id, 'quantity': 5}])
        line = self.env['donation.in.kind'].browse(result['id']).donation_in_kind_line_ids
        with self.assertRaisesRegex(Exception, 'more than zero'):
            with self.env.cr.savepoint():
                line.write({'quantity': 0})
        with self.assertRaisesRegex(Exception, 'more than zero'):
            with self.env.cr.savepoint():
                line.write({'quantity': -1})
        line.write({'quantity': 3})
        self.assertEqual(line.quantity, 3)

    def test_transfer_proposes_the_configured_destination(self):
        """Transfer proposes the configuration's Default Transfer Destination,
        else the donation's own location (no location found by its name)."""
        result = self._save([{'product_id': self.rice.id, 'quantity': 5}])
        din = self.env['donation.in.kind'].browse(result['id'])
        action = din.action_open_transfer_wizard()
        self.assertEqual(action['context']['default_location_id'], din.location_id.id)
        hub = self.env['stock.location'].create({'name': 'DIN Hub', 'usage': 'internal',
                                                 'location_id': self.warehouse.view_location_id.id})
        self.env['donation.in.kind.config'].create({'transfer_location_id': hub.id})
        action = din.action_open_transfer_wizard()
        self.assertEqual(action['context']['default_location_id'], hub.id)
