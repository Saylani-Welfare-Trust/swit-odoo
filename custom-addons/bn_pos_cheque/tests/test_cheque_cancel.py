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


@tagged('post_install', '-at_install')
class TestChequeGivenBackInItsSession(PosSessionCase):
    """A cheque bounced and given back ("Settle Order") while the session that
    took it is still open never left the till: its return gives it back by
    the cheque, and the closing shows no deposit line for it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.session.company_id.account_default_pos_neutrnal_receivable_account_id = cls.env['account.account'].create({
            'name': 'CHG Non Donation', 'code': 'CHGND1', 'account_type': 'asset_current'})

    def _cheque_order(self, number, amount):
        order = self._order([(self.bank, amount)])
        cheque = self.env['pos.cheque'].create({'name': number, 'bank_name': 'HBL', 'pos_order_id': order.id})
        order.pos_cheque_id = cheque
        return order, cheque

    def _settle(self, order, amount, method=None):
        """The POS return of a bounced cheque, paid back as the cashier chose."""
        order.pos_cheque_id.action_bounce()
        ret = self._order([(method or self.cash, -amount)], lines=[(self.product, -amount)])
        ret.pos_cheque_order_id = order.id
        order.pos_cheque_id.action_cancel()
        return ret

    def _slip_refs(self):
        return [(line['ref'], line['amount']) for line in self.session.get_auto_slip_lines()]

    def test_given_back_by_the_cheque(self):
        order, cheque = self._cheque_order('CHG-1', 7000)
        self._cheque_order('CHG-2', 3500)
        ret = self._settle(order, 7000)
        self.assertEqual(self._slip_refs(), [('CHG-1', 7000), ('CHG-2', 3500)], 'paid back in cash: still a line')
        self.assertTrue(ret._bn_return_cheque_in_its_session(order))
        self.assertEqual(ret.payment_ids.mapped(lambda p: (p.payment_method_id, p.amount)), [(self.bank, -7000)])
        self.assertEqual(ret.state, 'paid')
        self.assertIn('gives it back by the cheque', ret.note)
        self.assertEqual(self._slip_refs(), [('CHG-2', 3500)], 'the cancelled cheque is not deposited')
        details = self.session._compute_closing_details()
        self.assertEqual(details[self.bank.id]['neutral'], 3500)
        self.assertFalse(self.session._get_closed_orders().payment_ids.filtered(
            lambda p: p.payment_method_id == self.cash), 'the drawer gives nothing back')
        self.assertFalse(ret._bn_return_cheque_in_its_session(order), 'done once')

    def test_upgrade_corrects_returns_already_saved(self):
        import importlib.util
        from odoo.modules.module import get_module_path
        path = get_module_path('bn_pos_cheque') + '/migrations/17.0.1.6.2/post-return-cheque-in-its-session.py'
        spec = importlib.util.spec_from_file_location('bn_chg_migration', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        order, cheque = self._cheque_order('CHG-3', 4000)
        ret = self._settle(order, 4000)
        migration.migrate(self.env.cr, '17.0.1.6.1')
        ret.invalidate_recordset()
        self.assertEqual(ret.payment_ids.mapped(lambda p: (p.payment_method_id, p.amount)), [(self.bank, -4000)])
        self.assertFalse(self._slip_refs())

    def test_given_back_in_a_later_session_unchanged(self):
        order, cheque = self._cheque_order('CHG-4', 2000)
        ret = self._settle(order, 2000)
        self.session.sudo().write({'state': 'closed'})
        self.assertFalse(ret._bn_return_cheque_in_its_session(order))
        self.assertEqual(ret.payment_ids.payment_method_id, self.cash)

    def test_part_given_back_is_noted(self):
        order, cheque = self._cheque_order('CHG-5', 6000)
        ret = self._settle(order, 1000)
        self.assertFalse(ret._bn_return_cheque_in_its_session(order))
        self.assertEqual(ret.payment_ids.payment_method_id, self.cash)
        self.assertIn('not in full', ret.note)
        self.assertEqual(self._slip_refs(), [('CHG-5', 6000)])

    def test_old_refund_without_the_cheque_nets(self):
        """A refund made before refunds carried the cheque: it names the order."""
        order, cheque = self._cheque_order('CHG-6', 5000)
        ret = self._order([(self.bank, -5000)], lines=[(self.product, -5000)])
        ret.pos_cheque_order_id = order.id
        cheque.state = 'cancel'
        self.assertFalse(self._slip_refs())
