from odoo.tests import tagged

from odoo.addons.bn_pos_order.tests.common_pos_session import PosSessionCase


@tagged('post_install', '-at_install')
class TestClosingTotals(PosSessionCase):
    """Closing popup: the payments add up to the orders, and the deposit
    slips of each method (per category) add up to what the method took."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Category = cls.env['product.category']
        cls.session.company_id.write({'restricted_category': 'Zakat', 'unrestricted_category': 'Donation'})
        cls.zakat = cls.env['product.product'].create({
            'name': 'PSC Zakat', 'detailed_type': 'service', 'categ_id': Category.create({'name': 'Zakat'}).id})
        cls.donation = cls.env['product.product'].create({
            'name': 'PSC General', 'detailed_type': 'service', 'categ_id': Category.create({'name': 'Donation'}).id})

    def _data(self):
        self.env.flush_all()
        return self.session.get_closing_control_data()

    def _methods(self, data):
        cash = data['default_cash_details']
        return {cash['id']: (cash['payment_amount'], cash['breakdown']),
                **{m['id']: (m['amount'], m['breakdown']) for m in data['other_payment_methods']}}

    def test_payments_add_up_to_orders(self):
        self._order([(self.cash, 6000), (self.bank, 4000)])
        self._order([(self.bank, -1500)])
        data = self._data()
        paid = sum(amount for amount, _parts in self._methods(data).values())
        self.assertEqual(data['orders_details']['amount'], 8500)
        self.assertEqual(paid, 8500)

    def test_slips_add_up_to_each_method(self):
        # thirds that do not round evenly
        self._order([(self.cash, 100)], lines=[(self.zakat, 33.33), (self.donation, 33.33), (self.product, 33.34)])
        self._order([(self.cash, 200), (self.bank, 100)], lines=[(self.zakat, 100), (self.donation, 100), (self.product, 100)])
        for method_id, (amount, parts) in self._methods(self._data()).items():
            self.assertAlmostEqual(sum(parts.values()), amount, places=2, msg=method_id)
            for value in parts.values():
                self.assertEqual(value, round(value, 2))

    def test_zero_total_order_payments_are_counted(self):
        """Paid by card and given back in cash: the order totals 0 but each
        method still took money, its slips must cover it."""
        self._order([(self.bank, 500), (self.cash, -500)], lines=[(self.zakat, 0)])
        methods = self._methods(self._data())
        self.assertEqual(methods[self.bank.id][1]['neutral'], 500)
        self.assertEqual(methods[self.cash.id][1]['neutral'], -500)

    def test_opening_cash_is_the_previous_session(self):
        """The opening cash of the closing screen is the one of the session before this one."""
        later = self.env['pos.session'].create({'config_id': self.config.id, 'user_id': self.env.uid,
                                                'state': 'closed', 'cash_register_balance_end_real': 700})
        # a later session of the same counter (e.g. a rescue session) is not "before"
        self.assertGreater(later.id, self.session.id)
        self.assertEqual(self._data()['default_cash_details']['opening'], 0)
