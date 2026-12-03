from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

# company setting → POS Action data (extra_data key) of the module that adds it
EXPECTED = {
    'donation_home_service_product': 'dhs',
    'medical_equipment_security_depsoit_product': 'medical_equipment',
    'microfinance_intallement_product': 'microfinance',
    'microfinance_security_depsoit_product': 'microfinance',
    'welfare_product': 'welfare',
    'donation_box_product': 'donation_box',
}


@tagged('post_install', '-at_install')
class TestProcessProducts(TransactionCase):
    """Donation Home Service charges, Microfinance Installment and the other
    products a program puts on its POS orders are added only by the
    program's POS Action: never sold directly at the Point of Sale."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.Order = env['pos.order']
        cls.company = env.company
        cls.settings = {f: key for f, key in EXPECTED.items() if f in cls.company._fields}
        cls.products = {}
        for fname in cls.settings:
            cls.products[fname] = env['product.product'].create({
                'name': 'PP %s' % fname, 'detailed_type': 'service', 'available_in_pos': True,
                'list_price': 0, 'taxes_id': [(5, 0, 0)]})
        cls.company.write({fname: product.name for fname, product in cls.products.items()})
        cls.donation = env['product.product'].create({
            'name': 'PP General Donation', 'detailed_type': 'service', 'available_in_pos': True,
            'list_price': 100, 'taxes_id': [(5, 0, 0)]})
        method = env['pos.payment.method'].create({'name': 'PP Cash'})
        config = env['pos.config'].create({'name': 'PP Counter', 'payment_method_ids': [(6, 0, method.ids)]})
        cls.session = env['pos.session'].create({'config_id': config.id, 'user_id': env.uid})

    def _data(self, product, extra_data=None, **line):
        return {'name': 'Order PP', 'pos_session_id': self.session.id, 'extra_data': extra_data or False,
                'lines': [[0, 0, dict({'product_id': product.id, 'qty': 1, 'price_unit': 500}, **line)]]}

    def _paid_order(self, product):
        return self.Order.create({
            'name': 'PP Paid %s' % product.id, 'session_id': self.session.id, 'amount_total': 500, 'amount_tax': 0, 'amount_paid': 500,
            'amount_return': 0, 'state': 'paid',
            'lines': [(0, 0, {'product_id': product.id, 'qty': 1, 'price_unit': 500,
                              'price_subtotal': 500, 'price_subtotal_incl': 500})]})

    def test_every_program_declares_its_product(self):
        declared = self.Order._pos_process_products()
        for fname, key in self.settings.items():
            self.assertIn(fname, declared, '%s is not locked to its POS Action' % fname)
            self.assertIn(key, declared[fname])

    def test_sold_directly_is_refused(self):
        for fname, product in self.products.items():
            with self.subTest(setting=fname), self.assertRaisesRegex(UserError, 'cannot be sold directly'):
                self.Order._check_pos_process_products(self._data(product))

    def test_added_by_its_pos_action_passes(self):
        for fname, product in self.products.items():
            with self.subTest(setting=fname):
                key = self.settings[fname]
                self.Order._check_pos_process_products(self._data(product, {key: {'id': 1}}))

    def test_another_programs_data_does_not_pass(self):
        if not {'donation_home_service_product', 'welfare_product'} <= set(self.products):
            self.skipTest('Donation Home Service and Welfare are not installed')
        dhs = self.products['donation_home_service_product']
        with self.assertRaises(UserError):
            self.Order._check_pos_process_products(self._data(dhs, {'welfare': {'welfare_id': 1}}))
        with self.assertRaises(UserError, msg='an empty entry is no document'):
            self.Order._check_pos_process_products(self._data(dhs, {'dhs': {}}))

    def test_other_products_are_not_affected(self):
        self.Order._check_pos_process_products(self._data(self.donation))

    def test_refund_of_its_order_passes(self):
        product = next(iter(self.products.values()))
        order = self._paid_order(product)
        self.Order._check_pos_process_products(
            self._data(product, qty=-1, refunded_orderline_id=order.lines.id))
        # a "refund" of another product's line is no refund of this one
        other = self._paid_order(self.donation)
        with self.assertRaises(UserError):
            self.Order._check_pos_process_products(
                self._data(product, qty=-1, refunded_orderline_id=other.lines.id))

    def test_pos_order_save_is_refused(self):
        """The check runs when the POS saves the order, before anything is created."""
        product = next(iter(self.products.values()))
        count = self.Order.search_count([])
        with self.assertRaisesRegex(UserError, 'cannot be sold directly'):
            self.Order._process_order({'data': self._data(product)}, False, False)
        self.assertEqual(self.Order.search_count([]), count)

    def test_setting_cleared_unlocks_the_product(self):
        fname, product = next(iter(self.products.items()))
        self.company[fname] = False
        self.Order._check_pos_process_products(self._data(product))

    def test_pos_loads_the_mark(self):
        ids = [p.id for p in self.products.values()] + [self.donation.id]
        loaded = {p['id']: p for p in self.session.get_pos_ui_product_product_by_params(
            {'domain': [('id', 'in', ids)]})}
        for fname, product in self.products.items():
            self.assertEqual(loaded[product.id]['bn_pos_process'], self.company._fields[fname].string)
        self.assertFalse(loaded[self.donation.id]['bn_pos_process'])
