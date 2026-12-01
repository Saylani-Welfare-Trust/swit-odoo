from odoo.tests import tagged

from odoo.addons.bn_pos_order.tests.common_pos_session import PosSessionCase


@tagged('post_install', '-at_install')
class TestOtherUserOrders(PosSessionCase):
    """A cashier allowed to see only the payments of their own orders closes a
    session with orders another user recorded: the closing counts every
    order's payments (it closed unbalanced, the other orders' sales without
    their payments)."""

    def setUp(self):
        super().setUp()
        env = self.env
        group = env['res.groups'].create({'name': 'CLS Own Orders Only'})
        env['ir.rule'].create({
            'name': 'CLS payments of own orders', 'model_id': env.ref('point_of_sale.model_pos_payment').id,
            'domain_force': "[('pos_order_id.user_id', '=', user.id)]", 'groups': [(6, 0, group.ids)]})
        self.cashier = env['res.users'].with_context(no_reset_password=True).create({
            'name': 'CLS Cashier', 'login': 'cls_cashier',
            'groups_id': [(6, 0, [env.ref('base.group_user').id, env.ref('point_of_sale.group_pos_user').id, group.id])]})
        self.other = env['res.users'].with_context(no_reset_password=True).create({
            'name': 'CLS Other', 'login': 'cls_other',
            'groups_id': [(6, 0, [env.ref('base.group_user').id, env.ref('point_of_sale.group_pos_user').id])]})
        # Branch / Site rules aside: the test is about the payment rule
        (self.cashier | self.other).write({'all_nodes': True})
        self.session.user_id = self.cashier
        self.own = self._order([(self.cash, 300)])
        self.own.user_id = self.cashier
        self.others = self._order([(self.cash, 20000)])
        self.others.user_id = self.other
        self.env.flush_all()

    def test_payments_of_every_order(self):
        session = self.session.with_user(self.cashier)
        Payment = self.env['pos.payment'].with_user(self.cashier)
        self.assertNotIn(self.others.payment_ids, Payment.search([('session_id', '=', self.session.id)]),
                         "the cashier does not see the other user's payment")
        orders = session._get_closed_orders()
        self.assertEqual(orders, self.own | self.others)
        self.assertEqual(sum(orders.payment_ids.mapped('amount')), 20300)
        data = session.get_closing_control_data()
        self.assertEqual(data['default_cash_details']['payment_amount'], 20300, "the popup expects all the cash")
        self.assertEqual(session._compute_closing_details()[self.cash.id]['neutral'], 20300)
