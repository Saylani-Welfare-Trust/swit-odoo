from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.bn_pos_order.tests.common_pos_session import PosSessionCase


@tagged('post_install', '-at_install')
class TestChequeCancelPending(PosSessionCase):
    """A cheque still in the till (its session open) is cancelled: its order
    is refunded in the same session, the session takes nothing for it and
    makes no deposit slip for it. Once the session is closed it can only
    bounce and be settled."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.session.company_id.account_default_pos_neutrnal_receivable_account_id = cls.env['account.account'].create({
            'name': 'CHC Non Donation', 'code': 'CHCND1', 'account_type': 'asset_current'})
        cls.treasury = new_test_user(cls.env, 'chc_treasury', groups='base.group_user,bn_pos_cheque.pos_cheque_menu_group')
        cls.clerk = new_test_user(cls.env, 'chc_clerk', groups='base.group_user')

    def _cheque_order(self, number, payments):
        order = self._order(payments)
        cheque = self.env['pos.cheque'].create({'name': number, 'bank_name': 'HBL', 'pos_order_id': order.id})
        order.pos_cheque_id = cheque
        return order, cheque

    def test_cancel_refunds_in_the_same_session(self):
        order, cheque = self._cheque_order('CHC-1', [(self.bank, 7000)])
        kept, kept_cheque = self._cheque_order('CHC-2', [(self.bank, 3500)])
        refund = cheque.with_user(self.treasury).action_cancel_pending('Donor asked to stop the cheque')
        self.assertEqual(cheque.state, 'cancel')
        self.assertEqual(order.state, 'refund')
        self.assertEqual(refund.session_id, self.session, 'refunded in the session that took the cheque')
        self.assertEqual((refund.state, refund.amount_total, refund.amount_paid), ('paid', -7000, -7000))
        self.assertEqual(refund.payment_ids.mapped(lambda p: (p.payment_method_id, p.amount)), [(self.bank, -7000)])
        self.assertEqual(refund.lines.refunded_orderline_id, order.lines)
        self.assertEqual((refund.pos_cheque_id, refund.pos_cheque_order_id), (cheque, order.id))
        self.assertIn('Donor asked to stop the cheque', cheque.message_ids[0].body)
        # the session: only the other cheque goes to the bank
        lines = self.session.get_auto_slip_lines()
        self.assertEqual([(l['ref'], l['amount']) for l in lines], [('CHC-2', 3500)])
        expected = self.session._compute_closing_details()[self.bank.id]['neutral']
        self.assertEqual(expected, 3500, 'the cancelled cheque and its refund net to nothing')
        for line in lines:
            line['bank'] = str(self.bank_journal.id)
        slips = self.session._parse_slips({str(self.bank.id): {'neutral': lines}})
        self.assertEqual(sum(s[1] for s in slips[self.bank]), 3500)
        self.session._set_cheque_deposit_bank({str(self.bank.id): {'neutral': lines}})
        self.assertEqual(kept_cheque.bank_id, self.bank_journal)
        self.assertFalse(cheque.bank_id, 'a cancelled cheque is deposited nowhere')
        # nothing is given back twice
        with self.assertRaises(UserError):
            cheque.with_user(self.treasury).action_cancel_pending('again')
        with self.assertRaises(UserError):
            order.refund()

    def test_other_payments_given_back_by_their_method(self):
        order, cheque = self._cheque_order('CHC-3', [(self.bank, 5000), (self.cash, 500)])
        refund = cheque.action_cancel_pending('Wrong cheque date')
        self.assertEqual(sorted(refund.payment_ids.mapped(lambda p: (p.payment_method_id.name, p.amount))),
                         sorted([(self.bank.name, -5000), (self.cash.name, -500)]))
        self.assertFalse(self.session.get_auto_slip_lines())

    def test_reason_and_rights(self):
        order, cheque = self._cheque_order('CHC-4', [(self.bank, 1000)])
        with self.assertRaises(UserError):
            cheque.with_user(self.treasury).action_cancel_pending('  ')
        with self.assertRaises(AccessError):
            cheque.with_user(self.clerk).action_cancel_pending('not mine to cancel')
        self.assertEqual((cheque.state, order.state), ('draft', 'paid'))
        # a Point of Sale Administrator may, from the order
        manager = new_test_user(self.env, 'chc_pos_manager', groups='base.group_user,point_of_sale.group_pos_manager')
        manager.all_nodes = True  # the administrator of the counter's Branch / Site
        action = order.with_user(manager).action_cancel_cheque()
        wizard = self.env['pos.cheque.cancel.wizard'].with_user(manager).with_context(action['context']).create(
            {'reason': 'Signature missing'})
        self.assertEqual(wizard.cheque_id, cheque)
        wizard.action_confirm()
        self.assertEqual(cheque.state, 'cancel')

    def test_not_after_the_session_is_closed(self):
        order, cheque = self._cheque_order('CHC-5', [(self.bank, 2000)])
        self.session.sudo().write({'state': 'closed'})
        with self.assertRaisesRegex(UserError, 'Bounced'):
            cheque.action_cancel_pending('too late')
        self.assertEqual(cheque.state, 'draft')

    def test_only_a_pending_cheque(self):
        order, cheque = self._cheque_order('CHC-6', [(self.bank, 2000)])
        cheque.state = 'bounce'
        with self.assertRaises(UserError, msg='a bounced cheque is settled at the POS'):
            cheque.action_cancel_pending('bounced')
        cheque.state = 'draft'
        cheque.action_cancel_pending('pending')
        self.assertEqual(cheque.state, 'cancel')
