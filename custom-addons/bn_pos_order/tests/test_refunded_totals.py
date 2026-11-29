from odoo.tests import tagged

from .common_pos_session import PosSessionCase


@tagged('post_install', '-at_install')
class TestRefundedOrderTotals(PosSessionCase):
    """An order refunded in its session is "Refunded" but its money was taken:
    the session's Payments and the Daily Sale report keep counting it, like
    the session's Orders do, else they count its refund (negative) alone."""

    def setUp(self):
        super().setUp()
        self._order([(self.cash, 4000)])
        self.refunded = self._order([(self.cash, 10000)])
        self.refund = self._refund(self.refunded)

    def test_states(self):
        self.assertEqual((self.refunded.state, self.refund.state, self.refund.amount_total), ('refund', 'paid', -10000))

    def test_session_payments_match_orders(self):
        self.env.flush_all()
        self.session.invalidate_recordset(['total_payments_amount'])
        self.assertEqual(sum(self.session.order_ids.mapped('amount_total')), 4000)
        self.assertEqual(self.session.total_payments_amount, 4000)
        self.assertIn(self.refunded.payment_ids, self.env['pos.payment'].search(self.session._get_captured_payments_domain()))

    def test_daily_sale_report(self):
        self.env.flush_all()
        report = self.env['report.point_of_sale.report_saledetails'].get_sale_details(session_ids=[self.session.id])
        self.assertEqual(report['currency']['total_paid'], 4000)
        self.assertEqual(sum(p['total'] for p in report['payments']), 4000)

    def test_other_searches_unchanged(self):
        """Only the report's own list of paid orders gets the refunded ones."""
        paid = self.env['pos.order'].search([('session_id', '=', self.session.id), ('state', 'in', ['paid', 'invoiced', 'done'])])
        self.assertNotIn(self.refunded, paid)
