from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger


@tagged('post_install', '-at_install')
class TestDonationHomeServicePosOffline(TransactionCase):
    """Donation Home Service at the POS, also offline: Settle Order finds the
    orders kept on the POS and the server marks the order Paid when it receives
    the POS order (once); Create Order saved offline is created once when sent."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env, ref = cls.env, cls.env.ref
        cls.service = env['product.product'].create({
            'name': 'DHS Pickup', 'detailed_type': 'service', 'lst_price': 500, 'taxes_id': [(5,)]})
        cls.goods = env['product.product'].create({
            'name': 'DHS Fridge', 'detailed_type': 'consu', 'lst_price': 2000, 'taxes_id': [(5,)]})
        cls.donor = env['res.partner'].create({'name': 'DHS Donor'})
        journal = env['account.journal'].create({'name': 'DHS Cash', 'code': 'DHSC', 'type': 'cash'})
        cls.cash_method = env['pos.payment.method'].create({'name': 'Cash DHS', 'journal_id': journal.id})
        cls.config = env['pos.config'].create({'name': 'DHS Counter', 'payment_method_ids': [(6, 0, cls.cash_method.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        cls.pay_product = env['product.product'].create({
            'name': 'DHS Payment', 'detailed_type': 'service', 'available_in_pos': True, 'taxes_id': [(5,)]})
        cls.charges = env['product.product'].create({
            'name': 'DHS Service Charges', 'detailed_type': 'service', 'available_in_pos': True, 'taxes_id': [(5,)]})
        env.company.donation_home_service_product = cls.charges.name

        def user(login, *groups):
            return env['res.users'].create({
                'name': login, 'login': login, 'all_nodes': True,
                'allowed_product_category_ids': [(6, 0, env.ref('product.product_category_all').ids)],
                'groups_id': [
                (6, 0, [ref('base.group_user').id, ref('point_of_sale.group_pos_user').id]
                 + [ref('bn_donation_home_service.donation_home_service_%s_group' % g).id for g in groups])]})
        cls.cashier = user('dhs_cashier', 'pos_action')
        cls.no_pos = user('dhs_none')
        cls.n = 0

    def _record(self, state):
        rec = self.env['donation.home.service'].create({
            'donor_id': self.donor.id, 'service_charges': 100,
            'donation_home_service_line_ids': [(0, 0, {'product_id': self.service.id, 'quantity': 2, 'amount': 500})]})
        rec.write({'state': state})
        return rec

    def _send(self, dhs_data, amount=1100, charges=100):
        """A paid order as the POS sends it, online or later from offline:
        the donation lines and the service charges, tagged with their program."""
        type(self).n += 1
        uid = '90003-001-%04d' % self.n
        date = fields.Datetime.to_string(fields.Datetime.now())

        def line(product, price):
            return [0, 0, {'product_id': product.id, 'qty': 1, 'price_unit': price, 'price_subtotal': price,
                           'price_subtotal_incl': price, 'discount': 0, 'tax_ids': [[6, 0, []]], 'bn_program': 'dhs'}]
        lines = [line(self.pay_product, amount - charges)] + ([line(self.charges, charges)] if charges else [])
        ui = {'id': uid, 'to_invoice': False, 'data': {
            'name': 'Order %s' % uid, 'uid': uid, 'sequence_number': 1,
            'amount_paid': amount, 'amount_total': amount, 'amount_tax': 0, 'amount_return': 0,
            'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
            'partner_id': self.donor.id, 'user_id': self.env.uid, 'creation_date': date, 'date_order': date,
            'fiscal_position_id': False, 'lines': lines,
            'extra_data': {'dhs': dhs_data},
            'statement_ids': [[0, 0, {'name': date, 'payment_method_id': self.cash_method.id, 'amount': amount}]]}}
        Order = self.env['pos.order']
        Order.create_from_ui([ui])
        return Order.search([('pos_reference', '=', 'Order %s' % uid)])

    def _settle(self, record):
        return {'dhs_id': record.id, 'record_number': record.name}

    def _notes(self, record):
        record.invalidate_recordset(['message_ids'])
        return ' '.join(str(body) for body in record.message_ids.mapped('body'))

    # -- what the POS keeps -------------------------------------------------

    def test_orders_kept_on_the_pos(self):
        gate_in, draft, paid = self._record('gate_in'), self._record('draft'), self._record('paid')
        DHS = self.env['donation.home.service']
        # no Home Service POS right: an empty answer, no access error logged on each POS load
        self.assertEqual(DHS.with_user(self.no_pos).bn_pos_dhs_requests(self.session.id),
                         {'no_access': True, 'requests': [], 'partners': []})
        data = DHS.with_user(self.cashier).bn_pos_dhs_requests(self.session.id)
        ids = [r['id'] for r in data['requests']]
        self.assertIn(gate_in.id, ids)
        self.assertNotIn(draft.id, ids)
        self.assertNotIn(paid.id, ids)
        entry = next(r for r in data['requests'] if r['id'] == gate_in.id)
        self.assertEqual(entry['service_charges'], 100)
        self.assertEqual(entry['donor_id'], self.donor.id)
        self.assertEqual(entry['lines'], [{'id': gate_in.donation_home_service_line_ids.id,
                                           'product_id': self.service.id, 'quantity': 2, 'amount': 500}])
        self.assertIn(self.donor.id, [p['id'] for p in data['partners']])
        # one order by its number, whatever its state (the POS says why it cannot be settled)
        one = DHS.with_user(self.cashier).bn_pos_dhs_request(' %s ' % paid.name, self.session.id)
        self.assertEqual([r['id'] for r in one['requests']], [paid.id])
        self.assertEqual(one['requests'][0]['state'], 'paid')

    # -- settle -------------------------------------------------------------

    def test_settled_order_marked_paid(self):
        record = self._record('gate_in')
        order = self._send(self._settle(record))
        self.assertEqual(order.state, 'paid')
        self.assertEqual(record.state, 'paid')
        self.assertIn(order.name, self._notes(record))

    def test_settled_by_number_when_id_unknown(self):
        record = self._record('gate_in')
        self._send({'dhs_id': 999999999, 'record_number': record.name})
        self.assertEqual(record.state, 'paid')

    def test_paid_twice_keeps_the_order_with_a_note(self):
        record = self._record('gate_in')
        self._send(self._settle(record))
        second = self._send(self._settle(record))
        self.assertEqual(second.state, 'paid', 'the money taken is kept')
        self.assertEqual(record.state, 'paid')
        self.assertIn('already paid', self._notes(record))
        self.assertIn(second.name, self._notes(record))

    @mute_logger('odoo.addons.bn_donation_home_service.models.pos_order')
    def test_wrong_state_keeps_the_order_with_a_note(self):
        record = self._record('gate_out')
        order = self._send(self._settle(record))
        self.assertEqual(order.state, 'paid')
        self.assertEqual(record.state, 'gate_out')
        self.assertIn('could not be applied', self._notes(record))

    @mute_logger('odoo.addons.bn_donation_home_service.models.pos_order')
    def test_unknown_order_keeps_the_pos_order(self):
        order = self._send({'dhs_id': 999999999, 'record_number': 'DHS/NOPE'})
        self.assertEqual(order.state, 'paid')

    def test_order_sent_twice_applied_once(self):
        record = self._record('gate_in')
        order = self._send(self._settle(record))
        type(self).n -= 1   # same uid: a sync retry
        again = self._send(self._settle(record))
        self.assertEqual(again, order)
        self.assertNotIn('already paid', self._notes(record))

    # -- create order (also saved offline) -----------------------------------

    def _create_data(self, **kw):
        data = {'donor_id': self.donor.id, 'address': 'House 1', 'service_charges': 100,
                'order_lines': [{'product_id': self.service.id, 'quantity': 1, 'price': 500, 'remarks': 'r'}]}
        data.update(kw)
        return data

    def test_create_needs_the_pos_action(self):
        with self.assertRaises(AccessError):
            self.env['donation.home.service'].with_user(self.no_pos).create_dhs_record(self._create_data())

    def test_create_online(self):
        result = self.env['donation.home.service'].with_user(self.cashier).create_dhs_record(
            self._create_data(pos_session_id=self.session.id))
        self.assertEqual(result['status'], 'success')
        record = self.env['donation.home.service'].browse(result['id'])
        self.assertEqual(result['name'], record.name)
        self.assertEqual(record.state, 'gate_in', 'service only: ready to settle')
        self.assertEqual(record.pos_session_id, self.session)
        self.assertFalse(record.pos_offline_ref)

    def test_offline_create_is_made_once(self):
        DHS = self.env['donation.home.service'].with_user(self.cashier)
        data = self._create_data(offline_ref='DHS-1-261208-101010-ABCD', pos_session_id=self.session.id,
                                 order_lines=[{'product_id': self.goods.id, 'quantity': 1, 'price': 2000}])
        first = DHS.create_dhs_record(dict(data))
        self.assertEqual(first['status'], 'success')
        record = self.env['donation.home.service'].browse(first['id'])
        self.assertEqual(record.pos_offline_ref, 'DHS-1-261208-101010-ABCD')
        self.assertEqual(record.state, 'draft', 'goods go through Gate Out / Gate In')
        again = DHS.create_dhs_record(dict(data))
        self.assertEqual(again['id'], first['id'])
        self.assertTrue(again.get('already'))
        self.assertEqual(self.env['donation.home.service'].search_count(
            [('pos_offline_ref', '=', 'DHS-1-261208-101010-ABCD')]), 1)

    def test_offline_donor_created_with_the_order(self):
        created = []
        Partner = type(self.env['res.partner'])

        def create_from_ui(partner_self, values):
            partner = partner_self.sudo().create({'name': values['name'], 'mobile': values['mobile']})
            created.append(partner)
            return partner.id
        vals = {'name': 'Offline DHS Donor', 'mobile': '3001239999', 'donor_type': 'individual'}
        DHS = self.env['donation.home.service'].with_user(self.cashier)
        with patch.object(Partner, 'create_from_ui', create_from_ui, create=True):
            data = self._create_data(offline_ref='DHS-1-261208-101011-EFGH', donor_id=False,
                                     offline_partner={'ref': 'P-DHS-1', 'vals': vals})
            result = DHS.create_dhs_record(dict(data))
            self.assertEqual(result['status'], 'success')
            self.assertEqual(self.env['donation.home.service'].browse(result['id']).donor_id, created[0])
            # another order of the same offline donor: the contact is not created twice
            result2 = DHS.create_dhs_record(dict(data, offline_ref='DHS-1-261208-101012-IJKL'))
            self.assertEqual(self.env['donation.home.service'].browse(result2['id']).donor_id, created[0])
            self.assertEqual(len(created), 1)

    def test_offline_donor_that_cannot_be_created(self):
        Partner = type(self.env['res.partner'])

        def failing(partner_self, values):
            raise UserError('Mobile missing')
        with patch.object(Partner, 'create_from_ui', failing, create=True), \
                mute_logger('odoo.addons.bn_pos_customization.models.pos_order'):
            result = self.env['donation.home.service'].with_user(self.cashier).create_dhs_record(self._create_data(
                offline_ref='DHS-1-261208-101013-MNOP', donor_id=False,
                offline_partner={'ref': 'P-DHS-2', 'vals': {'name': 'Bad DHS Donor'}}))
        self.assertEqual(result['status'], 'error', 'kept on the POS with the reason')
        self.assertIn('Bad DHS Donor', result['body'])
        self.assertFalse(self.env['donation.home.service'].search([('pos_offline_ref', '=', 'DHS-1-261208-101013-MNOP')]))

    # -- cheque cancelled before deposit ------------------------------------

    def test_cancelled_cheque_back_to_gate_in(self):
        record = self._record('gate_in')
        order = self._send(self._settle(record))
        self.assertEqual(record.state, 'paid')
        order._bn_reverse_programs('Donor stopped the cheque')
        self.assertEqual(record.state, 'gate_in')
        self.assertIn('Donor stopped the cheque', self._notes(record))
        # settled again
        self._send(self._settle(record))
        self.assertEqual(record.state, 'paid')

    # -- refund from the backend --------------------------------------------

    def test_refund_back_to_gate_in(self):
        record = self._record('gate_in')
        order = self._send(self._settle(record))
        self.assertEqual(record.state, 'paid')
        refund = self.env['pos.order'].browse(order.refund()['res_id'])
        self.assertEqual(record.state, 'paid', 'only checked when requested')
        refund.add_payment({'pos_order_id': refund.id, 'amount': refund.amount_total,
                            'payment_method_id': self.cash_method.id})
        refund.action_pos_order_paid()
        self.assertEqual(record.state, 'gate_in', 'to be settled again')
        self.assertIn(refund.name, self._notes(record))
        self.assertTrue(order.bn_programs_undone)

    def test_settled_bounced_cheque_back_to_gate_in(self):
        """A bounced cheque given back at the POS (Settle Order): the Home Service is to be paid again."""
        record = self._record('gate_in')
        order = self._send(self._settle(record))
        cheque = self.env['pos.cheque'].create({'name': 'DHS-SET-1', 'pos_order_id': order.id})
        order.pos_cheque_id = cheque
        cheque.state = 'bounce'
        cheque.action_cancel()
        self.assertEqual((cheque.state, record.state), ('cancel', 'gate_in'))
        self.assertTrue(order.bn_programs_undone)

    def test_settled_cheque_kept_when_the_undo_is_refused(self):
        record = self._record('gate_in')
        order = self._send(self._settle(record))
        cheque = self.env['pos.cheque'].create({'name': 'DHS-SET-2', 'pos_order_id': order.id})
        order.pos_cheque_id = cheque
        cheque.state = 'bounce'
        Order = type(self.env['pos.order'])

        def refuse(orders, reason):
            raise UserError('already collected by the rider')
        with patch.object(Order, '_bn_reverse_programs', refuse):
            cheque.action_cancel()
        self.assertEqual(cheque.state, 'cancel', 'the settlement is kept')
        self.assertFalse(order.bn_programs_undone)
        self.assertIn('already collected by the rider', order.bn_program_issue or '')
        cheque.invalidate_recordset(['message_ids'])
        self.assertIn('could not be undone', cheque.message_ids[0].body)

    def test_cheque_pending_banner(self):
        record = self._record('gate_in')
        order = self._send(self._settle(record))
        self.assertEqual(record.pos_order_id, order)
        self.assertFalse(record.pos_cheque_pending, 'paid in cash')
        cheque = self.env['pos.cheque'].create({'name': 'DHS-PEND-1', 'pos_order_id': order.id})
        order.pos_cheque_id = cheque
        record.invalidate_recordset(['pos_cheque_pending'])
        self.assertTrue(record.pos_cheque_pending, 'the cheque is not cleared yet')
        cheque.state = 'bounce'
        record.invalidate_recordset(['pos_cheque_pending'])
        self.assertTrue(record.pos_cheque_pending)
        cheque.state = 'clear'
        record.invalidate_recordset(['pos_cheque_pending'])
        self.assertFalse(record.pos_cheque_pending)
