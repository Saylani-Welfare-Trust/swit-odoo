"""Donation Box at the POS, also offline: the POS keeps the open collections
of the cashier (their Branch / Site only), each already checked, and the
server closes the box when it receives the paid POS order, once. A box that
cannot be closed keeps the order and gets a note on its chatter."""
from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .test_closed_box import BoxFlowCase


@tagged('post_install', '-at_install')
class TestDonationBoxPosOffline(BoxFlowCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env, ref = cls.env, cls.env.ref
        journal = env['account.journal'].create({'name': 'Box Cash', 'code': 'BXC', 'type': 'cash'})
        cls.cash_method = env['pos.payment.method'].create({'name': 'Cash Box', 'journal_id': journal.id})
        cls.config = env['pos.config'].create({'name': 'Box Counter', 'payment_method_ids': [(6, 0, cls.cash_method.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        cls.pay_product = env['product.product'].create({
            'name': 'Box Payment', 'detailed_type': 'service', 'available_in_pos': True, 'taxes_id': [(5,)]})
        Plan = env['account.analytic.plan']
        plan = Plan.search([('name', '=', 'Location')], limit=1) or Plan.create({'name': 'Location'})
        Account = env['account.analytic.account']
        # the boxes' Branch / Site: the zone the installer and rider work in
        cls.branch = cls.zone
        cls.other_branch = Account.create({'name': 'Box Branch B', 'plan_id': plan.id})
        cls.warehouse.node_id = cls.branch

        def user(login, *groups, **vals):
            return env['res.users'].with_context(no_reset_password=True).create(dict({
                'name': login, 'login': login,
                'groups_id': [(6, 0, [ref(g).id for g in ('base.group_user', 'point_of_sale.group_pos_user') + groups])],
            }, **vals))
        cls.cashier = user('box_off_cashier', 'bn_donation_box.donation_box_pos_action_group',
                           allowed_node_ids=[(6, 0, cls.branch.ids)])
        cls.other_cashier = user('box_off_other', 'bn_donation_box.donation_box_pos_action_group',
                                 allowed_node_ids=[(6, 0, cls.other_branch.ids)])
        cls.national = user('box_off_national', 'bn_donation_box.donation_box_pos_action_group', all_nodes=True)
        cls.plain = user('box_off_plain')
        cls.n = 0

    def _submitted(self, amount=750.0):
        """An installed box, its key out with the rider, the rider's collection submitted."""
        registration = self._install('LK%d' % self.n)
        type(self).n += 1
        issuance = self.env['key.issuance'].create({
            'rider_id': self.rider.id, 'key_id': registration.key_ids[:1].id, 'issue_date': fields.Date.today()})
        issuance.action_issue()
        collection = issuance.rider_collection_id
        collection.sudo().write({'state': 'donation_submit', 'amount': amount})
        return collection, issuance

    def _box_data(self, entry):
        return dict(entry, collection_id=entry['id'], check_validation=False, receipt_number='KHI-C1-2026-0001')

    def _send(self, box_data, user=None):
        """A paid order as the POS sends it, online or later from offline."""
        type(self).n += 1
        uid = '90004-001-%04d' % self.n
        amount = box_data['amount']
        date = fields.Datetime.to_string(fields.Datetime.now())
        line = {'product_id': self.pay_product.id, 'qty': 1, 'price_unit': amount, 'price_subtotal': amount,
                'price_subtotal_incl': amount, 'discount': 0, 'tax_ids': [[6, 0, []]], 'bn_program': 'donation_box'}
        ui = {'id': uid, 'to_invoice': False, 'data': {
            'name': 'Order %s' % uid, 'uid': uid, 'sequence_number': 1,
            'amount_paid': amount, 'amount_total': amount, 'amount_tax': 0, 'amount_return': 0,
            'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
            'partner_id': box_data.get('donor_id') or self.donor.id, 'user_id': self.env.uid,
            'creation_date': date, 'date_order': date, 'fiscal_position_id': False, 'lines': [[0, 0, line]],
            'extra_data': {'donation_box': box_data},
            'statement_ids': [[0, 0, {'name': date, 'payment_method_id': self.cash_method.id, 'amount': amount}]]}}
        Order = self.env['pos.order'].with_user(user) if user else self.env['pos.order']
        Order.create_from_ui([ui])
        return self.env['pos.order'].search([('pos_reference', '=', 'Order %s' % uid)])

    def _notes(self, record):
        record.invalidate_recordset(['message_ids'])
        return ' '.join(str(body) for body in record.message_ids.mapped('body'))

    def _kept(self, user, collection):
        data = self.env['rider.collection'].with_user(user).bn_pos_box_collections(self.session.id)
        return next((c for c in data['collections'] if c['id'] == collection.id), None), data

    # -- what the POS keeps -------------------------------------------------

    def test_kept_collections_checked_with_donor(self):
        collection, _issuance = self._submitted()
        entry, data = self._kept(self.cashier, collection)
        self.assertTrue(entry)
        self.assertEqual(entry['amount'], 750.0)
        self.assertEqual(entry['donor_id'], self.donor.id)
        self.assertFalse(entry['error'])
        self.assertIn(self.rider.id, [r['id'] for r in data['riders']])
        self.assertIn(self.donor.id, [p['id'] for p in data['partners']])
        # the donor is read with the fields the POS loads its partners with
        self.assertIn('name', data['partners'][0])

    def test_kept_collections_only_of_the_cashiers_branch(self):
        """Before, every branch's collections were listed (read as superuser)."""
        collection, _issuance = self._submitted()
        self.assertEqual(collection.node_id, self.branch)
        self.assertTrue(self._kept(self.cashier, collection)[0])
        self.assertTrue(self._kept(self.national, collection)[0])
        self.assertFalse(self._kept(self.other_cashier, collection)[0])
        listed = self.env['rider.collection'].with_user(self.other_cashier).get_rider_collection()
        self.assertNotIn(collection.id, [c['id'] for c in listed.get('collection_ids', [])])
        listed = self.env['rider.collection'].with_user(self.cashier).get_rider_collection()
        self.assertIn(collection.id, [c['id'] for c in listed['collection_ids']])

    def test_not_submitted_or_paid_not_kept(self):
        collection, _issuance = self._submitted()
        collection.sudo().state = 'paid'
        self.assertFalse(self._kept(self.cashier, collection)[0])

    def test_access(self):
        with self.assertRaises(AccessError):
            self.env['rider.collection'].with_user(self.plain).bn_pos_box_collections()

    def test_box_that_cannot_be_closed_says_why(self):
        collection, issuance = self._submitted()
        issuance._workflow_write({'rider_collection_id': False, 'state': 'returned'})
        entry = self._kept(self.cashier, collection)[0]
        self.assertEqual(entry['error'], 'Invalid Donation Box')

    def test_counterfeit_box_gets_its_donor(self):
        collection, _issuance = self._submitted()
        collection.sudo().remarks = 'CFB'
        entry = self._kept(self.cashier, collection)[0]
        self.assertEqual(self.env['res.partner'].browse(entry['donor_id']).name, 'Counterfeit Donor')

    # -- the order arrives ----------------------------------------------------

    def test_paid_order_closes_the_box_once(self):
        collection, issuance = self._submitted()
        box = self._box_data(self._kept(self.cashier, collection)[0])
        order = self._send(box, self.cashier)
        self.assertEqual(order.state, 'paid')
        self.assertEqual(collection.state, 'paid')
        self.assertEqual(collection.pos_order_id, order)
        self.assertEqual(issuance.state, 'donation_receive')
        self.assertNotIn('could not be closed', self._notes(collection))

    @mute_logger('odoo.addons.bn_pos_custom_action.models.pos_order')
    def test_wrong_amount_does_not_close_the_box(self):
        """The box's counted amount, exactly: an order for another amount
        (or without the box's line) leaves the box open, with a note."""
        collection, issuance = self._submitted()
        box = self._box_data(self._kept(self.cashier, collection)[0])
        order = self._send(dict(box, amount=collection.amount - 1), self.cashier)
        self.assertEqual(order.state, 'paid')
        self.assertNotEqual(collection.state, 'paid')
        self.assertFalse(collection.pos_order_id)
        self.assertTrue(order.bn_program_issue)
        # then the right amount closes it
        self._send(box, self.cashier)
        self.assertEqual(collection.state, 'paid')

    def test_audit_finds_boxes_closed_without_their_line(self):
        self.env.company.donation_box_product = self.pay_product.name
        collection, _issuance = self._submitted()
        order = self._send(self._box_data(self._kept(self.cashier, collection)[0]), self.cashier)
        Order = self.env['pos.order']
        self.assertNotIn(order, Order._bn_program_audit(), 'closed by an order with its line')
        # an older order that closed the box without the box's line
        other = self.env['product.product'].create({'name': 'Box Other Donation', 'detailed_type': 'service'})
        wrong_order = Order.create({
            'name': 'Box Audit Order', 'session_id': self.session.id, 'amount_total': 750, 'amount_tax': 0,
            'amount_paid': 750, 'amount_return': 0, 'state': 'paid',
            'lines': [(0, 0, {'product_id': other.id, 'qty': 1, 'price_unit': 750,
                              'price_subtotal': 750, 'price_subtotal_incl': 750})]})
        collection.sudo().pos_order_id = wrong_order
        self.assertIn(wrong_order, Order._bn_program_audit())
        self.assertIn('no Donation Box line', wrong_order.bn_program_issue)

    @mute_logger('odoo.addons.bn_rider_shift.models.pos_order')
    def test_paid_twice_keeps_the_order_with_a_note(self):
        """Two counters closed the same box offline: the second order is kept
        and the collection says so."""
        collection, _issuance = self._submitted()
        box = self._box_data(self._kept(self.cashier, collection)[0])
        first = self._send(box, self.cashier)
        second = self._send(box, self.cashier)
        self.assertEqual(second.state, 'paid')
        self.assertEqual(collection.pos_order_id, first)
        notes = self._notes(collection)
        self.assertIn('could not be closed', notes)
        self.assertIn('already paid', notes)
        self.assertIn(second.pos_reference, notes)

    @mute_logger('odoo.addons.bn_rider_shift.models.pos_order')
    def test_amount_changed_meanwhile_gives_a_note(self):
        collection, issuance = self._submitted()
        box = self._box_data(self._kept(self.cashier, collection)[0])
        collection.sudo().amount = 900
        order = self._send(box, self.cashier)
        self.assertEqual(order.state, 'paid')
        self.assertEqual(collection.state, 'donation_submit')
        self.assertIn('correct amount', self._notes(collection))

    @mute_logger('odoo.addons.bn_rider_shift.models.pos_order')
    def test_cashier_without_box_access_gives_a_note(self):
        collection, _issuance = self._submitted()
        box = self._box_data(self._kept(self.cashier, collection)[0])
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'box_off_noaccess', 'login': 'box_off_noaccess', 'all_nodes': True,
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id, self.env.ref('point_of_sale.group_pos_user').id])]})
        order = self._send(box, user)
        self.assertEqual(order.state, 'paid')
        self.assertEqual(collection.state, 'donation_submit')
        self.assertIn('Donation Box / POS Action', self._notes(collection))
