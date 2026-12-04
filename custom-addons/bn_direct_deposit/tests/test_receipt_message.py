from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDirectDepositReceiptMessage(TransactionCase):

    def test_message_formats(self):
        product = self.env['product.product'].create({'name': 'DD Ration T', 'detailed_type': 'service'})
        deposit = self.env['direct.deposit'].new({
            'name': 'DD/T/0001', 'donor_id': self.env['res.partner'].create({'name': 'DD Donor T'}).id,
            'amount': 5000.0,
            'direct_deposit_line_ids': [(0, 0, {'product_id': product.id, 'quantity': 2, 'amount': 2500.0})]})
        notifier = self.env['donor.notifier']
        currency = deposit.currency_id
        text = deposit._build_dd_receipt_message()
        self.assertTrue(text.startswith('Dear DD Donor T,'))
        self.assertIn('Reference: DD/T/0001', text)
        self.assertIn('Amount: %s' % notifier._fmt_amount(5000.0, currency), text)
        self.assertIn('2 x DD Ration T = %s' % notifier._fmt_amount(5000.0, currency), text)
        self.assertNotIn('.0 PKR', text)
        self.assertNotIn('2.0 x', text)
        self.assertNotIn('\n\n\n', text)

    def test_custom_message(self):
        self.env.company.donation_receipt_sms = '{donor} | {amount} | {items}'
        product = self.env['product.product'].create({'name': 'DD Blanket T', 'detailed_type': 'service'})
        deposit = self.env['direct.deposit'].new({
            'name': 'DD/T/0002', 'donor_id': self.env['res.partner'].create({'name': 'Donor B'}).id, 'amount': 300.0,
            'direct_deposit_line_ids': [(0, 0, {'product_id': product.id, 'quantity': 3, 'amount': 100.0})]})
        amount = self.env['donor.notifier']._fmt_amount(300.0, deposit.currency_id)
        self.assertEqual(deposit._build_dd_receipt_message(), 'Donor B | %s | 3 x DD Blanket T = %s' % (amount, amount))
