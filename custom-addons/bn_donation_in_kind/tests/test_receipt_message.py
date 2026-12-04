from unittest.mock import patch

from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDonationInKindReceiptMessage(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.donor = cls.env['res.partner'].create({'name': 'DIN Msg Donor', 'mobile': '3001234567'})
        cls.rice = cls.env['product.product'].create({'name': 'DIN Msg Rice', 'detailed_type': 'product',
                                                      'is_donation_in_kind': True})
        cls.unit = cls.rice.uom_id.name

    def setUp(self):
        super().setUp()
        self.din = self.env['donation.in.kind'].new({
            'name': 'DIN/T/0001', 'donor_id': self.donor.id,
            'donation_in_kind_line_ids': [(0, 0, {'product_id': self.rice.id, 'quantity': 2.0})]})

    def test_pos_message(self):
        text = self.din._build_din_receipt_message()
        self.assertTrue(text.startswith('Dear DIN Msg Donor,'))
        self.assertIn('Reference: DIN/T/0001', text)
        self.assertIn('2 %s x DIN Msg Rice' % self.unit, text)
        self.assertNotIn('2.0', text)

    def test_received_message_is_sent(self):
        sent = []
        with patch.object(type(self.env['donor.notifier']), '_send',
                          lambda notifier, record, partner, message, **kw: sent.append(message('')) or
                          {'status': 'success', 'message': 'ok'}):
            result = self.din._send_receipt_notification()
        self.assertEqual(result['status'], 'success')
        self.assertIn('Items: 2 %s x DIN Msg Rice' % self.unit, sent[0])
        self.assertNotIn('2.0', sent[0])

    def test_broken_template_still_sends(self):
        self.env.company.donation_receipt_sms = 'Dear {donor'
        sent = []
        with patch.object(type(self.env['donor.notifier']), '_send',
                          lambda notifier, record, partner, message, **kw: sent.append(message('')) or
                          {'status': 'success', 'message': 'ok'}):
            self.assertEqual(self.din._send_receipt_notification()['status'], 'success')
        self.assertTrue(sent[0].startswith('Dear DIN Msg Donor,'), 'falls back to the default message')
