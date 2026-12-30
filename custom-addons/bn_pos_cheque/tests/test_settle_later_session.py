from odoo.tests import tagged

from odoo.addons.bn_pos_order.tests.common_pos_session import PosSessionCase


@tagged('post_install', '-at_install')
class TestSettleInLaterSession(PosSessionCase):
    """A bounced cheque settled ("Settle Order") in a later session is given
    back by the cheque's own payment method, never by cash: no money leaves
    the till, and the later session makes a negative cheque line for it."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.session.company_id.account_default_pos_neutrnal_receivable_account_id = cls.env['account.account'].create({
            'name': 'SLS Non Donation', 'code': 'SLSND1', 'account_type': 'asset_current'})

    def setUp(self):
        super().setUp()
        self.order = self._order([(self.bank, 5000)])
        self.cheque = self.env['pos.cheque'].create({'name': 'SLS-1', 'bank_name': 'HBL', 'pos_order_id': self.order.id})
        self.order.pos_cheque_id = self.cheque
        self.cheque.write({'state': 'bounce', 'bounce_count': 1})
        self.session.write({'state': 'closed'})

    def _return_in(self, session, method):
        ret = self.env['pos.order'].create({
            'session_id': session.id, 'partner_id': self.partner.id, 'pos_cheque_order_id': self.order.id,
            'amount_tax': 0, 'amount_total': -5000, 'amount_paid': 0, 'amount_return': 0,
            'lines': [(0, 0, {'product_id': self.product.id, 'qty': -1, 'price_unit': 5000,
                              'price_subtotal': -5000, 'price_subtotal_incl': -5000})]})
        ret.add_payment({'pos_order_id': ret.id, 'amount': -5000, 'payment_method_id': method.id})
        ret.action_pos_order_paid()
        return ret

    def test_given_back_by_the_cheque_method(self):
        later = self.env['pos.session'].create({'config_id': self.config.id, 'user_id': self.env.uid})
        ret = self._return_in(later, self.cash)
        self.assertTrue(ret._bn_return_cheque_in_its_session(self.order))
        self.assertEqual(ret.payment_ids.mapped(lambda p: (p.payment_method_id, p.amount)), [(self.bank, -5000)],
                         'no cash is paid out for a cheque that never paid')
        self.assertIn('no money leaves the till', ret.note)
        # the later session: nothing out of the cash, a negative line of the cheque
        lines = later.get_auto_slip_lines()
        self.assertEqual([(l['ref'], l['amount'], l['pos_cheque_id']) for l in lines], [('SLS-1', -5000, self.cheque.id)])
        details = later._compute_closing_details()
        self.assertEqual(details[self.bank.id]['neutral'], -5000)
        self.assertFalse(details.get(self.cash.id, {}).get('neutral'))

    def test_pos_without_the_cheque_method(self):
        journal = self.env['account.journal'].create({'name': 'SLS Cash 2', 'code': 'SLSC', 'type': 'cash'})
        cash = self.env['pos.payment.method'].create({'name': 'SLS Cash 2', 'journal_id': journal.id})
        other = self.env['pos.config'].create({'name': 'SLS Cash Only', 'payment_method_ids': [(6, 0, cash.ids)]})
        later = self.env['pos.session'].create({'config_id': other.id, 'user_id': self.env.uid})
        ret = self._return_in(later, cash)
        self.assertFalse(ret._bn_return_cheque_in_its_session(self.order))
        self.assertEqual(ret.payment_ids.payment_method_id, cash)
        self.assertIn('does not take', ret.note)
        self.assertIn('does not take', ' '.join(self.cheque.message_ids.mapped('body')))
