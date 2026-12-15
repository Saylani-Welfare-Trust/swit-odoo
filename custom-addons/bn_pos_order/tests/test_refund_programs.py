from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common_pos_session import PosSessionCase


@tagged('post_install', '-at_install')
class TestRefundPrograms(PosSessionCase):
    """Refunds are made only from the backend (Return Products → CFO approval
    → paid). When the refund is paid, what its order paid on its programs is
    undone, once; a refund whose program cannot be undone is refused before
    the money goes out; program lines are given back whole or not at all."""

    def setUp(self):
        super().setUp()
        self.calls = []
        test = self

        def reverse(orders, reason):
            test.calls.append((orders.ids, reason))
            if test.refuse:
                raise UserError('cannot be undone: %s' % test.refuse)
            return True
        self.refuse = False
        patcher = patch.object(type(self.env['pos.order']), '_bn_reverse_programs', reverse)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _program_order(self, qty=1, extra=0):
        """An order with one program line (as a POS Action adds it) and maybe a plain donation line."""
        lines = [(0, 0, {'product_id': self.product.id, 'qty': qty, 'price_unit': 100, 'bn_program': 'dhs',
                         'price_subtotal': 100 * qty, 'price_subtotal_incl': 100 * qty})]
        if extra:
            lines.append((0, 0, {'product_id': self.product.id, 'qty': 1, 'price_unit': extra,
                                 'price_subtotal': extra, 'price_subtotal_incl': extra}))
        total = 100 * qty + extra
        order = self.env['pos.order'].create({
            'session_id': self.session.id, 'partner_id': self.partner.id, 'amount_tax': 0,
            'amount_total': total, 'amount_paid': 0, 'amount_return': 0, 'lines': lines})
        order.add_payment({'pos_order_id': order.id, 'amount': total, 'payment_method_id': self.cash.id})
        order.action_pos_order_paid()
        return order

    def _return(self, order):
        return self.env['pos.order'].browse(order.refund()['res_id'])

    def _pay(self, refund):
        refund.add_payment({'pos_order_id': refund.id, 'amount': refund.amount_total,
                            'payment_method_id': self.cash.id})
        refund.action_pos_order_paid()

    # -- the POS screen --------------------------------------------------

    def test_pos_screen_refund_refused(self):
        order = self._program_order()
        date = fields.Datetime.to_string(fields.Datetime.now())
        ui = {'id': '90009-001-0001', 'to_invoice': False, 'data': {
            'name': 'Order 90009-001-0001', 'uid': '90009-001-0001', 'sequence_number': 1,
            'amount_paid': -100, 'amount_total': -100, 'amount_tax': 0, 'amount_return': 0,
            'pos_session_id': self.session.id, 'pricelist_id': self.config.pricelist_id.id,
            'partner_id': self.partner.id, 'user_id': self.env.uid, 'creation_date': date, 'date_order': date,
            'fiscal_position_id': False,
            'lines': [[0, 0, {'product_id': self.product.id, 'qty': -1, 'price_unit': 100, 'price_subtotal': -100,
                              'price_subtotal_incl': -100, 'discount': 0, 'tax_ids': [[6, 0, []]],
                              'refunded_orderline_id': order.lines.id}]],
            'statement_ids': [[0, 0, {'name': date, 'payment_method_id': self.cash.id, 'amount': -100}]]}}
        with self.assertRaisesRegex(UserError, 'Return Products'):
            self.env['pos.order']._process_order(ui, False, False)
        self.assertFalse(order.refund_orders_count, 'nothing given back')
        self.assertFalse(self.calls)

    def test_pos_return_without_refund_link_allowed(self):
        """A return line not linked to an order (Settle Order of a bounced cheque) is not a refund."""
        self.env['pos.order']._check_pos_refund({'lines': [[0, 0, {'qty': -1, 'refunded_orderline_id': False}]]})

    # -- the backend refund -----------------------------------------------

    def test_paid_refund_undoes_the_programs_once(self):
        order = self._program_order()
        refund = self._return(order)
        self.assertEqual(len(self.calls), 1, 'checked (dry run) when requested')
        self.assertFalse(order.bn_programs_undone, 'the check changes nothing')
        refund.action_cfo_approval()
        self.assertEqual(len(self.calls), 2, 'checked again when approved')
        self.assertFalse(order.bn_programs_undone)
        self._pay(refund)
        self.assertEqual(self.calls[-1], (order.ids, 'refund %s' % refund.name))
        self.assertTrue(order.bn_programs_undone)
        order._bn_undo_programs('again')
        self.assertEqual(len(self.calls), 3, 'never undone twice')

    def test_refund_refused_when_the_program_cannot_be_undone(self):
        order = self._program_order()
        self.refuse = 'animal received'
        with self.assertRaisesRegex(UserError, 'animal received'):
            self._return(order)
        self.assertEqual(order.state, 'paid', 'nothing changed')
        self.assertFalse(order.refund_orders_count)

    def test_refusal_found_at_cfo_approval(self):
        order = self._program_order()
        refund = self._return(order)
        self.refuse = 'used since'
        with self.assertRaisesRegex(UserError, 'used since'):
            refund.action_cfo_approval()
        self.assertNotEqual(refund.state, 'cfo_approval')

    def test_part_of_the_program_lines_refused(self):
        order = self._program_order(qty=2)
        refund = self._return(order)
        refund.lines.qty = -1
        with self.assertRaisesRegex(UserError, 'part of the program lines'):
            refund.action_cfo_approval()

    def test_only_the_plain_donation_given_back(self):
        order = self._program_order(extra=300)
        refund = self._return(order)
        refund.lines.filtered(lambda l: l.refunded_orderline_id.bn_program).unlink()
        refund._onchange_amount_all()
        self.calls.clear()
        refund.action_cfo_approval()
        self._pay(refund)
        self.assertFalse(self.calls, 'the program stays paid')
        self.assertFalse(order.bn_programs_undone)

    def test_plain_order_refund_undoes_nothing_specific(self):
        """An order without program lines: the hook runs (modules find nothing of theirs)."""
        order = self._order([(self.cash, 500)])
        refund = self._return(order)
        self._pay(refund)
        self.assertTrue(order.bn_programs_undone)
