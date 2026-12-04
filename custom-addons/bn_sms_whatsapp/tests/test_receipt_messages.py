from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.bn_sms_whatsapp.models.res_company import DEFAULT_DONATION_RECEIPT_SMS, DEFAULT_POS_RECEIPT_SMS


@tagged('post_install', '-at_install')
class TestReceiptMessages(TransactionCase):
    """Receipt SMS texts come from Settings > SMS & WhatsApp > Receipt Messages,
    with amounts and quantities written the way a donor reads them."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Notifier = cls.env['donor.notifier']
        cls.company = cls.env.company
        cls.pkr = cls.company.currency_id

    def test_defaults(self):
        self.assertEqual(self.company.pos_receipt_sms, DEFAULT_POS_RECEIPT_SMS)
        self.assertEqual(self.company.donation_receipt_sms, DEFAULT_DONATION_RECEIPT_SMS)

    def test_amount_and_quantity_formats(self):
        symbol = self.pkr.symbol
        amount = self.Notifier._fmt_amount(1000.0, self.pkr)
        self.assertIn('1,000', amount)
        self.assertEqual(amount, '%s 1,000' % symbol, 'symbol first, thousands separated')
        self.pkr.position = 'after'
        self.assertEqual(self.Notifier._fmt_amount(1000.0, self.pkr), '%s 1,000' % symbol)
        self.assertNotIn('.0', amount)
        self.assertIn('1,250.50', self.Notifier._fmt_amount(1250.5, self.pkr))
        self.assertEqual(self.Notifier._fmt_qty(2.0), '2')
        self.assertEqual(self.Notifier._fmt_qty(1.5), '1.5')
        self.assertEqual(self.Notifier._fmt_qty(0.125), '0.125')
        self.assertEqual(self.Notifier._fmt_qty(False), '0')

    def test_custom_template_used(self):
        self.company.pos_receipt_sms = 'JazakAllah {donor}! {amount} received, DN # {reference} ({company}).'
        text = self.company._receipt_sms('pos', {'donor': 'Ali', 'amount': 'Rs. 500', 'reference': 'KHI-C1-2026-0001'})
        self.assertEqual(text, 'JazakAllah Ali! Rs. 500 received, DN # KHI-C1-2026-0001 (%s).' % self.company.name)

    def test_unknown_placeholder_kept_and_no_false(self):
        self.company.donation_receipt_sms = 'Dear {donor}, ref {reference} {unknown}'
        text = self.company._receipt_sms('donation', {'donor': False, 'reference': None})
        self.assertEqual(text, 'Dear , ref  {unknown}')
        self.assertNotIn('False', text)
        self.assertNotIn('None', text)

    def test_broken_template_falls_back_to_default(self):
        self.company.pos_receipt_sms = 'Thank you {amount'  # missing brace
        text = self.company._receipt_sms('pos', {'amount': 'Rs. 500', 'reference': 'DN1'})
        self.assertIn('Thank you for your donation of Rs. 500', text)
        self.assertIn('DN # DN1', text)
        self.company.pos_receipt_sms = 'Thank you {0}'  # positional field
        self.assertIn('DN # DN1', self.company._receipt_sms('pos', {'amount': 'Rs. 500', 'reference': 'DN1'}))

    def test_empty_template_uses_default(self):
        self.company.donation_receipt_sms = False
        text = self.company._receipt_sms('donation', {'donor': 'Ali', 'reference': 'DD/1', 'details': ''})
        self.assertTrue(text.startswith('Dear Ali,'))
        self.assertNotIn('\n\n\n', text, 'an empty {details} leaves no blank lines')
        self.assertTrue(text.endswith('- SWIT'))

    def test_settings_page_saves_the_messages(self):
        settings = self.env['res.config.settings'].create({'pos_receipt_sms': 'POS {amount}',
                                                           'donation_receipt_sms': 'Donation {reference}'})
        settings.execute()
        self.assertEqual(self.company.pos_receipt_sms, 'POS {amount}')
        self.assertEqual(self.company.donation_receipt_sms, 'Donation {reference}')

    def _pos_order(self, amount=1000.0, seq=True):
        product = self.env['product.product'].create({'name': 'Receipt Donation T', 'detailed_type': 'service',
                                                      'available_in_pos': True, 'list_price': amount})
        config = self.env['pos.config'].create({'name': 'Receipt Counter T'})
        session = self.env['pos.session'].create({'config_id': config.id, 'user_id': self.env.uid})
        donor = self.env['res.partner'].create({'name': 'POS Receipt Donor', 'mobile': '3001234567'})
        order = self.env['pos.order'].create({
            'name': 'Receipt Order T', 'session_id': session.id, 'partner_id': donor.id,
            'amount_total': amount, 'amount_tax': 0, 'amount_paid': amount, 'amount_return': 0, 'state': 'paid',
            'lines': [(0, 0, {'product_id': product.id, 'qty': 1, 'price_unit': amount,
                              'price_subtotal': amount, 'price_subtotal_incl': amount})]})
        if not seq:
            order.pos_order_seq = False
        elif not order.pos_order_seq:
            order.pos_order_seq = '0042'
        return order

    def _sms_of(self, order):
        sent = []
        with patch.object(type(self.Notifier), '_send',
                          lambda notifier, record, partner, message, **kw: sent.append(message('')) or
                          {'status': 'success', 'message': 'ok'}):
            result = order.send_whatsapp_after_payment(order.id)
        self.assertEqual(result['status'], 'success')
        return sent[0]

    def test_pos_receipt_sms(self):
        order = self._pos_order(1000.0)
        text = self._sms_of(order)
        self.assertIn('Thank you for your donation of %s to Saylani Welfare Trust.' %
                      self.Notifier._fmt_amount(1000.0, order.currency_id), text)
        self.assertIn('DN # %s' % order._dn_number(), text, 'the same DN # as on the printed receipt')
        self.assertNotIn('1000.0', text)
        self.assertNotIn('False', text)
        self.assertEqual(order.donor_receipt_state, 'sent')

    def test_pos_receipt_sms_without_sequence(self):
        order = self._pos_order(seq=False)
        text = self._sms_of(order)
        self.assertIn('DN # %s' % order.name, text)
        self.assertNotIn('False', text)

    def test_pos_receipt_link_added_at_the_end(self):
        order = self._pos_order()
        sent = []
        with patch.object(type(self.Notifier), '_send',
                          lambda notifier, record, partner, message, **kw: sent.append(message('https://r.example/1')) or
                          {'status': 'success', 'message': 'ok'}):
            order.send_whatsapp_after_payment(order.id)
        self.assertTrue(sent[0].endswith('\n\nReceipt: https://r.example/1'))

    def test_pos_custom_message(self):
        self.company.pos_receipt_sms = '{donor}: {amount} / {reference} / {date}'
        order = self._pos_order(250.0)
        text = self._sms_of(order)
        self.assertEqual(text, 'POS Receipt Donor: %s / %s / %s' % (
            self.Notifier._fmt_amount(250.0, order.currency_id), order._dn_number(), order._dn_datetime()[:10]))
