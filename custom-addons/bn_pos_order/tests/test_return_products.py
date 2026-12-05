from odoo.exceptions import UserError
from odoo.tests import tagged

from .common_pos_session import PosSessionCase


@tagged('post_install', '-at_install')
class TestReturnProducts(PosSessionCase):
    """Return Products: only a paid order, once, and never a refund itself."""

    def _refund(self, order):
        return self.env['pos.order'].browse(order.refund()['res_id'])

    def _pay(self, order):
        order.add_payment({'pos_order_id': order.id, 'amount': order.amount_total,
                           'payment_method_id': self.cash.id})
        order.action_pos_order_paid()

    def test_refunded_order_cannot_be_returned_again(self):
        order = self._order([(self.cash, 500)])
        self._refund(order)
        self.assertEqual(order.state, 'refund')
        with self.assertRaises(UserError):
            order.refund()

    def test_refund_cannot_be_returned(self):
        order = self._order([(self.cash, 500)])
        refund = self._refund(order)
        self._pay(refund)
        self.assertIn(refund.state, ('paid', 'done', 'invoiced'))
        with self.assertRaises(UserError):
            refund.refund()

    def test_button_hidden_unless_returnable(self):
        arch = self.env['pos.order'].get_view(self.env.ref('point_of_sale.view_pos_pos_form').id)['arch']
        self.assertIn("state not in ('paid', 'done', 'invoiced') or not has_refundable_lines or refunded_orders_count",
                      arch.replace('&apos;', "'"))
