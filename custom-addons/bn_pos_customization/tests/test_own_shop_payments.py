from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestOwnShopPayments(TransactionCase):
    """An Own Shop Only user sees a session's payments as they see its orders:
    the session's Payments add up to its Orders, whoever recorded them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        base = [env.ref('base.group_user').id, env.ref('point_of_sale.group_pos_user').id]
        own_shop = env.ref('bn_pos_customization.pos_customization_user_group')
        Users = env['res.users'].with_context(no_reset_password=True)
        cls.cashier = Users.create({'name': 'OSP Cashier', 'login': 'osp_cashier', 'all_nodes': True,
                                    'groups_id': [(6, 0, base + own_shop.ids)]})
        cls.other = Users.create({'name': 'OSP Other', 'login': 'osp_other', 'all_nodes': True,
                                  'groups_id': [(6, 0, base)]})
        journal = env['account.journal'].create({'name': 'OSP Cash', 'code': 'OSPC', 'type': 'cash'})
        cls.method = env['pos.payment.method'].create({'name': 'OSP Cash', 'journal_id': journal.id})
        cls.config = env['pos.config'].create({'name': 'OSP Shop', 'payment_method_ids': [(6, 0, cls.method.ids)],
                                               'user_ids': [(6, 0, cls.cashier.ids)]})
        cls.session = env['pos.session'].create({'config_id': cls.config.id, 'user_id': cls.cashier.id})
        cls.product = env['product.product'].create({'name': 'OSP Donation', 'detailed_type': 'service',
                                                     'available_in_pos': True, 'taxes_id': [(5,)]})

    def _order(self, user, amount):
        order = self.env['pos.order'].create({
            'session_id': self.session.id, 'user_id': user.id,
            'amount_tax': 0, 'amount_total': amount, 'amount_paid': 0, 'amount_return': 0,
            'lines': [(0, 0, {'product_id': self.product.id, 'qty': 1 if amount > 0 else -1,
                              'price_unit': abs(amount), 'price_subtotal': amount, 'price_subtotal_incl': amount})]})
        order.add_payment({'pos_order_id': order.id, 'amount': amount, 'payment_method_id': self.method.id})
        order.action_pos_order_paid()
        return order

    def test_payments_add_up_to_orders(self):
        orders = self._order(self.cashier, 1000) | self._order(self.other, 20000) | self._order(self.other, -3000)
        self.env.flush_all()
        session = self.session.with_user(self.cashier)
        visible = self.env['pos.order'].with_user(self.cashier).search([('session_id', '=', self.session.id)])
        self.assertEqual(visible, orders, "the cashier sees every order of the shop")
        self.assertEqual(session.total_payments_amount, sum(orders.mapped('amount_total')),
                         "Payments = Orders (18,000), the other user's included")
