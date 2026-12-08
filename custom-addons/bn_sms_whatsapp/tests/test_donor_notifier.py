from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

REPORT = 'odoo.addons.base.models.ir_actions_report.IrActionsReport._render_qweb_pdf'


@tagged('post_install', '-at_install')
class TestDonorNotifier(TransactionCase):
    """Donation receipt: WhatsApp first, SMS only as the fallback."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Notifier = cls.env['donor.notifier']
        cls.sent = []
        cls.record = cls.env['res.partner'].create({'name': 'Receipt record'})

    def _send(self, partner, wa_fails=False, sms_fails=False, pdf_fails=False):
        sent = []

        def fake_wa(service, mobile, link, filename):
            if wa_fails:
                raise Exception('WA gateway down')
            sent.append(('whatsapp', mobile, link))
            return True

        def fake_sms(service, mobile, message):
            if sms_fails:
                raise Exception('SMS gateway down')
            sent.append(('sms', mobile, message))
            return True

        def fake_pdf(report, report_ref, res_ids=None, data=None):
            if pdf_fails:
                raise Exception('no wkhtmltopdf')
            return b'%PDF-1.4 fake', 'pdf'

        WA = type(self.env['whatsapp.service'])
        SMS = type(self.env['sms.service'])
        with patch.object(WA, 'send_template_message', fake_wa), \
                patch.object(SMS, 'send_sms', fake_sms), patch(REPORT, fake_pdf):
            result = self.Notifier._send(self.record, partner, lambda link: 'Thanks %s' % (link or ''),
                                         report_name='bn_pos_order.pos_whatsapp_donation_receipt_template',
                                         filename='Receipt_T.pdf')
        return result, sent

    def test_whatsapp_only_when_it_works(self):
        donor = self.env['res.partner'].create({'name': 'D1', 'whatsapp': '3001234567', 'mobile': '3001234567'})
        result, sent = self._send(donor)
        self.assertEqual(result['channel'], 'whatsapp')
        self.assertEqual([s[0] for s in sent], ['whatsapp'], 'no SMS when WhatsApp worked')
        self.assertIn('access_token=', sent[0][2])

    def test_sms_when_whatsapp_fails(self):
        donor = self.env['res.partner'].create({'name': 'D2', 'whatsapp': '3001234567', 'mobile': '3001234568'})
        result, sent = self._send(donor, wa_fails=True)
        self.assertEqual((result['status'], result['channel']), ('warning', 'sms'))
        self.assertEqual([s[0] for s in sent], ['sms'])
        self.assertIn('access_token=', sent[0][2], 'the SMS link keeps its token')

    def test_sms_when_no_whatsapp_number(self):
        # a donor's WhatsApp number defaults to the mobile; cleared here
        donor = self.env['res.partner'].create({'name': 'D3', 'mobile': '3001234569'})
        donor.whatsapp = False
        result, sent = self._send(donor)
        self.assertEqual((result['status'], result['channel']), ('success', 'sms'))
        self.assertEqual([s[0] for s in sent], ['sms'])

    def test_sms_without_link_when_receipt_fails(self):
        donor = self.env['res.partner'].create({'name': 'D4', 'whatsapp': '3001234567', 'mobile': '3001234570'})
        result, sent = self._send(donor, pdf_fails=True)
        self.assertEqual(result['channel'], 'sms')
        self.assertEqual(sent, [('sms', '3001234570', 'Thanks ')])

    def test_mobile_only_donor_gets_whatsapp_first(self):
        donor = self.env['res.partner'].create({'name': 'D7', 'mobile': '3001234572'})
        result, sent = self._send(donor)
        self.assertEqual([s[0] for s in sent], ['whatsapp'])

    def test_nothing_without_numbers(self):
        donor = self.env['res.partner'].create({'name': 'D5'})
        result, sent = self._send(donor)
        self.assertEqual(result['status'], 'error')
        self.assertFalse(sent)

    def test_logged_on_the_record(self):
        donor = self.env['res.partner'].create({'name': 'D6', 'mobile': '3001234571'})
        donor.whatsapp = False
        self._send(donor)
        self.assertIn('sent by SMS', self.record.message_ids[:1].body)

    def test_one_receipt_for_several_records(self):
        """Records of one donation (e.g. Donation In Kind lines of a POS order):
        one message, one receipt, logged on each record."""
        second = self.env['res.partner'].create({'name': 'Receipt record 2'})
        donor = self.env['res.partner'].create({'name': 'D8', 'whatsapp': '3001234573', 'mobile': '3001234573'})
        sent = []

        def fake_wa(service, mobile, link, filename):
            sent.append(('whatsapp', mobile, link))
            return True

        def fake_pdf(report, report_ref, res_ids=None, data=None):
            sent.append(('pdf', tuple(res_ids)))
            return b'%PDF-1.4 fake', 'pdf'

        WA = type(self.env['whatsapp.service'])
        with patch.object(WA, 'send_template_message', fake_wa), patch(REPORT, fake_pdf):
            result = self.Notifier._send(self.record | second, donor, lambda link: 'Thanks',
                                         report_name='bn_pos_order.pos_whatsapp_donation_receipt_template')
        self.assertEqual(result['channel'], 'whatsapp')
        self.assertEqual([s[0] for s in sent], ['pdf', 'whatsapp'])
        self.assertEqual(list(sent[0][1]), (self.record | second).ids)
        self.assertIn('WhatsApp', second.message_ids[:1].body)

    # --- Settings > SMS & WhatsApp: Send SMS / Send WhatsApp ------------------------
    def _switch(self, sms=True, whatsapp=True):
        self.env.company.write({'send_sms': sms, 'send_whatsapp': whatsapp})

    def test_switches_on_by_default(self):
        company = self.env['res.company'].create({'name': 'Switch Co T'})
        self.assertTrue(company.send_sms and company.send_whatsapp, 'upgrading keeps the messages going')

    def test_both_off_nothing_sent(self):
        self._switch(sms=False, whatsapp=False)
        donor = self.env['res.partner'].create({'name': 'D off', 'whatsapp': '3001234567', 'mobile': '3001234567'})
        result, sent = self._send(donor)
        self.assertEqual(result['status'], 'skipped')
        self.assertEqual(sent, [])
        self.assertIn('switched off', result['message'])

    def test_whatsapp_off_goes_by_sms(self):
        self._switch(whatsapp=False)
        donor = self.env['res.partner'].create({'name': 'D wa off', 'whatsapp': '3001234567', 'mobile': '3001234568'})
        result, sent = self._send(donor)
        self.assertEqual((result['status'], result['channel']), ('success', 'sms'))
        self.assertEqual([s[:2] for s in sent], [('sms', '3001234568')])

    def test_whatsapp_off_uses_the_whatsapp_number_for_sms(self):
        self._switch(whatsapp=False)
        donor = self.env['res.partner'].create({'name': 'D wa only', 'mobile': False})
        donor.whatsapp = '3001234569'
        result, sent = self._send(donor)
        self.assertEqual([s[:2] for s in sent], [('sms', '3001234569')])

    def test_sms_off_whatsapp_only(self):
        self._switch(sms=False)
        donor = self.env['res.partner'].create({'name': 'D sms off', 'whatsapp': '3001234567', 'mobile': '3001234567'})
        result, sent = self._send(donor)
        self.assertEqual(result['channel'], 'whatsapp')
        # WhatsApp fails: no SMS fallback, reported as an error
        result, sent = self._send(donor, wa_fails=True)
        self.assertEqual((result['status'], sent), ('error', []))
        # no WhatsApp number: nothing to send, not a failure
        donor.whatsapp = False
        result, sent = self._send(donor)
        self.assertEqual((result['status'], sent), ('skipped', []))

    def test_sms_number_and_gateway_reply(self):
        """The gateway gets 92XXXXXXXXXX, and its reply is kept: it answers HTTP 200 also when it refuses"""
        from unittest.mock import MagicMock
        self._switch(sms=True, whatsapp=False)
        self.env['ir.config_parameter'].sudo().set_param('bn_sms_whatsapp.sms_api_key', 'test-key')
        response = MagicMock(status_code=200, text='<html><body> Invalid Mobile No </body></html>')
        with patch('requests.get', return_value=response) as get:
            reply = self.env['sms.service'].send_sms('3001234567', 'hi')
        self.assertEqual(get.call_args.kwargs['params']['mobileno'], '923001234567')
        self.assertEqual(reply, 'Invalid Mobile No')
        # on the donation: the reply, and WhatsApp off named as the reason (not "no WhatsApp number")
        donor = self.env['res.partner'].create({'name': 'D10', 'whatsapp': '3001234580', 'mobile': '3001234580'})
        with patch('requests.get', return_value=response), patch(REPORT, lambda *a, **k: (b'%PDF-1.4 fake', 'pdf')):
            result = self.Notifier._send(self.record, donor, lambda link: 'Thanks')
        self.assertIn('switched off', result['message'])
        self.assertIn('Invalid Mobile No', result['message'])

    def test_services_refuse_when_off(self):
        """Any other caller (portal login, profile form ...) is stopped at the gateway."""
        from odoo.addons.bn_sms_whatsapp.models.res_company import MessagingSwitchedOff
        self._switch(sms=False, whatsapp=False)
        with patch('requests.get') as get, patch('requests.post') as post:
            with self.assertRaises(MessagingSwitchedOff):
                self.env['sms.service'].send_sms('3001234567', 'hi')
            with self.assertRaises(MessagingSwitchedOff):
                self.env['whatsapp.service'].send_text_template('3001234567', 't', 'n', ['a'])
            get.assert_not_called()
            post.assert_not_called()

    def test_pos_order_marked_not_sent(self):
        self._switch(sms=False, whatsapp=False)
        product = self.env['product.product'].create({'name': 'Switch Donation T', 'detailed_type': 'service',
                                                      'available_in_pos': True, 'list_price': 500})
        config = self.env['pos.config'].create({'name': 'Switch Counter T'})
        session = self.env['pos.session'].create({'config_id': config.id, 'user_id': self.env.uid})
        donor = self.env['res.partner'].create({'name': 'POS donor T', 'mobile': '3001234567'})
        order = self.env['pos.order'].create({
            'name': 'Switch Order T', 'session_id': session.id, 'partner_id': donor.id,
            'amount_total': 500, 'amount_tax': 0, 'amount_paid': 500, 'amount_return': 0, 'state': 'paid',
            'lines': [(0, 0, {'product_id': product.id, 'qty': 1, 'price_unit': 500,
                              'price_subtotal': 500, 'price_subtotal_incl': 500})]})
        with patch('requests.get') as get, patch('requests.post') as post:
            result = order.send_whatsapp_after_payment(order.id)
            get.assert_not_called()
            post.assert_not_called()
        self.assertEqual(result['status'], 'skipped')
        self.assertEqual(order.donor_receipt_state, 'off', 'held while switched off')

        # switched on again: queued for the cron, which then sends it
        with patch.object(type(self.env['ir.cron']), '_trigger') as trigger:
            self._switch(sms=True, whatsapp=False)
        self.assertEqual(order.donor_receipt_state, 'resend')
        trigger.assert_called()
        SMS = type(self.env['sms.service'])
        with patch.object(SMS, 'send_sms', lambda *a, **k: True), \
                patch(REPORT, lambda *a, **k: (b'%PDF-1.4', 'pdf')), \
                patch.object(type(self.env['ir.cron']), '_trigger'), \
                patch.object(type(self.env.cr), 'commit', lambda *a: None):
            self.env['pos.order']._cron_send_missing_donor_receipts()
        self.assertEqual(order.donor_receipt_state, 'sent')

    def test_settings_page_has_the_switches(self):
        settings = self.env['res.config.settings'].create({'send_sms': False, 'send_whatsapp': True,
                                                           'bn_sms_url': 'https://sms.example/api'})
        settings.execute()
        self.assertFalse(self.env.company.send_sms)
        self.assertEqual(self.env['ir.config_parameter'].sudo().get_param('bn_sms_whatsapp.sms_url'),
                         'https://sms.example/api')
