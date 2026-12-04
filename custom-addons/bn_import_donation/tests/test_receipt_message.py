from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDonationReceiptMessage(TransactionCase):

    def test_message(self):
        product = self.env['product.product'].create({'name': 'Zakat Msg T', 'type': 'service'})
        donation = self.env['donation'].new({
            'name': 'DON/T/0001', 'donor_id': self.env['res.partner'].create({'name': 'Online Donor T'}).id,
            'product_id': product.id, 'amount': 1000.0, 'transaction_id': 'TX-77', 'date': '2026-10-01'})
        text = donation._build_donation_receipt_message()
        self.assertTrue(text.startswith('Dear Online Donor T,'))
        for part in ('Reference: DON/T/0001', 'Transaction ID: TX-77', 'Purpose: Zakat Msg T', '1,000'):
            self.assertIn(part, text)
        self.assertNotIn('False', text)
        if 'donor.notifier' in self.env:
            self.assertIn('Amount: %s' % self.env['donor.notifier']._fmt_amount(1000.0, donation.currency_id), text)
            self.env.company.donation_receipt_sms = '{donor}: {amount} on {date}'
            self.assertEqual(donation._build_donation_receipt_message(), 'Online Donor T: %s on 2026-10-01' %
                             self.env['donor.notifier']._fmt_amount(1000.0, donation.currency_id))
