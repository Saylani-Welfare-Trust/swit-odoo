# -*- coding: utf-8 -*-
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestChequeRefund(TransactionCase):
    """An order paid by a cheque is given back once only: by "Settle Order"
    after the cheque bounces. While the cheque is pending, bounced or settled
    it cannot be refunded the ordinary way; a refunded order's cheque cannot
    bounce."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.bank = env['account.journal'].search([('type', '=', 'bank')], limit=1)
        cls.donor = env['res.partner'].create({'name': 'Refund Donor'})
        cls.product = env['product.product'].create({'name': 'Refund Donation', 'detailed_type': 'service',
                                                     'available_in_pos': True, 'list_price': 1000})
        cheque_method = env['pos.payment.method'].create({'name': 'Refund Cheque'})
        cls.config = env['pos.config'].create({'name': 'Refund Counter',
                                               'payment_method_ids': [(6, 0, cheque_method.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': env.uid})
        # the POS Cheques popup's right, as a cashier who settles cheques
        env.user.groups_id |= env.ref('bn_pos_cheque.pos_cheque_pos_action_group')

    def _order(self, cheque_state='draft', **vals):
        cheque = self.env['pos.cheque'].create({'name': 'CHQ-R%s' % self.env['pos.cheque'].search_count([]),
                                                'bank_id': self.bank.id})
        order = self.env['pos.order'].create(dict({
            'name': 'CHQ Order %s' % cheque.name, 'session_id': self.session.id, 'partner_id': self.donor.id, 'pos_cheque_id': cheque.id,
            'amount_total': 1000, 'amount_tax': 0, 'amount_paid': 1000, 'amount_return': 0, 'state': 'paid',
            'lines': [(0, 0, {'product_id': self.product.id, 'qty': 1, 'price_unit': 1000,
                              'price_subtotal': 1000, 'price_subtotal_incl': 1000})],
        }, **vals))
        cheque.write({'pos_order_id': order.id, 'state': cheque_state})
        return order

    def _ui_refund(self, order):
        """What the POS sends for Odoo's Refund of ``order``."""
        line = order.lines[:1]
        return {'data': {'name': 'Order 9-9-%s' % order.id, 'pos_session_id': self.session.id, 'lines': [
            [0, 0, {'product_id': self.product.id, 'qty': -1, 'refunded_orderline_id': line.id}]]}}

    def _ui_settle(self, order, name):
        return {'data': {'name': name, 'pos_session_id': self.session.id,
                         'pos_cheque_order_id': order.id, 'lines': []}}

    def test_pending_cheque_cannot_be_refunded(self):
        order = self._order('draft')
        self.assertIn('not cleared yet', self.env['pos.order'].check_cheque_refund(order.ids))
        with self.assertRaises(UserError):
            order.refund()
        with self.assertRaises(UserError):
            self.env['pos.order']._process_order(self._ui_refund(order), False, False)
        # nor settled: the bank has not refused it
        with self.assertRaises(UserError):
            order._check_cheque_settle()
        with self.assertRaises(UserError):
            self.env['pos.order']._process_order(self._ui_settle(order, 'Order 9-9-901'), False, False)
        with self.assertRaises(UserError):
            order.pos_cheque_id.action_cancel()
        self.assertEqual(order.pos_cheque_id.state, 'draft')

    def test_bounced_cheque_is_settled_once(self):
        order = self._order('bounce')
        self.assertIn('Settle Order', self.env['pos.order'].check_cheque_refund(order.ids))
        with self.assertRaises(UserError, msg='a bounced cheque is settled, not refunded'):
            order.refund()
        self.assertFalse(self.env['pos.order'].check_cheque_settle(order.id))
        # the settlement return is saved: the cheque is given back with it
        self.env['pos.order'].create({
            'session_id': self.session.id, 'partner_id': self.donor.id, 'pos_cheque_order_id': order.id,
            'pos_reference': 'Order 9-9-902', 'name': 'Settle 902', 'amount_total': -1000, 'amount_tax': 0, 'amount_paid': -1000,
            'amount_return': 0, 'state': 'paid'})
        order.pos_cheque_id.action_cancel()
        self.assertEqual(order.pos_cheque_id.state, 'cancel')
        # a second settlement, or a refund afterwards, would pay it back twice
        self.assertTrue(self.env['pos.order'].check_cheque_settle(order.id))
        with self.assertRaises(UserError):
            self.env['pos.order']._process_order(self._ui_settle(order, 'Order 9-9-903'), False, False)
        with self.assertRaises(UserError):
            order.refund()
        self.assertIn('settled', self.env['pos.order'].check_cheque_refund(order.ids))

    def test_settle_also_counts_another_open_return(self):
        """Two POS tabs settling the same bounced cheque: the second is refused."""
        order = self._order('bounce')
        self.env['pos.order'].create({
            'session_id': self.session.id, 'pos_cheque_order_id': order.id, 'pos_reference': 'Order 9-9-904', 'name': 'Settle 904',
            'amount_total': -1000, 'amount_tax': 0, 'amount_paid': -1000, 'amount_return': 0, 'state': 'paid'})
        with self.assertRaises(UserError):
            self.env['pos.order']._process_order(self._ui_settle(order, 'Order 9-9-905'), False, False)

    def test_cleared_cheque_is_refunded_normally(self):
        order = self._order('clear')
        self.assertFalse(self.env['pos.order'].check_cheque_refund(order.ids))
        order._check_cheque_refund()   # no error: the money came in

    def test_refunded_order_cheque_cannot_bounce(self):
        order = self._order('draft')
        # a refund made before this rule (data already in the database)
        refund = self.env['pos.order'].create({
            'name': 'Old Refund', 'session_id': self.session.id, 'partner_id': self.donor.id, 'amount_total': -1000, 'amount_tax': 0,
            'amount_paid': -1000, 'amount_return': 0, 'state': 'paid',
            'lines': [(0, 0, {'product_id': self.product.id, 'qty': -1, 'price_unit': 1000, 'price_subtotal': -1000,
                              'price_subtotal_incl': -1000, 'refunded_orderline_id': order.lines.id})]})
        self.assertTrue(refund)
        with self.assertRaises(UserError):
            order.pos_cheque_id.action_bounce()
        self.assertEqual(order.pos_cheque_id.state, 'draft')

    def test_order_without_cheque_unaffected(self):
        order = self._order('draft')
        order.pos_cheque_id = False
        self.assertFalse(self.env['pos.order'].check_cheque_refund(order.ids))
