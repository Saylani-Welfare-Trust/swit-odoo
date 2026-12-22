from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDirectDepositCustomerNote(TransactionCase):
    """The customer notes typed on the POS order lines show on the deposit."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.donor = env['res.partner'].create({'name': 'DD Note Donor'})
        cls.bank = env['account.journal'].create({'name': 'DD Note Bank', 'code': 'DDNB', 'type': 'bank'})
        cls.product = env['product.product'].create({'name': 'DD Note Gift', 'detailed_type': 'service',
                                                     'list_price': 500})

    def test_line_notes_on_the_deposit(self):
        result = self.env['direct.deposit'].create_dd_record({
            'donor_id': self.donor.id, 'transaction_ref': 'TRX-NOTE-1', 'bank_id': self.bank.id,
            'order_lines': [
                {'product_id': self.product.id, 'quantity': 1, 'price': 500, 'remarks': ' For Ahmed '},
                {'product_id': self.product.id, 'quantity': 1, 'price': 500, 'remarks': ''},
                {'product_id': self.product.id, 'quantity': 2, 'price': 500, 'remarks': 'For Sara'},
            ]})
        self.assertEqual(result['status'], 'success', result)
        deposit = self.env['direct.deposit'].browse(result['id'])
        self.assertEqual(deposit.customer_note, 'For Ahmed, For Sara')

        deposit.direct_deposit_line_ids[1].remarks = 'For Bilal'
        self.assertEqual(deposit.customer_note, 'For Ahmed, For Bilal, For Sara')

    def test_no_note(self):
        result = self.env['direct.deposit'].create_dd_record({
            'donor_id': self.donor.id, 'transaction_ref': 'TRX-NOTE-2', 'bank_id': self.bank.id,
            'order_lines': [{'product_id': self.product.id, 'quantity': 1, 'price': 500}]})
        self.assertFalse(self.env['direct.deposit'].browse(result['id']).customer_note)
