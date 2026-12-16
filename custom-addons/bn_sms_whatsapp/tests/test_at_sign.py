from unittest.mock import MagicMock, patch

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestAtSign(TransactionCase):
    """An @ (e-mail, portal login) must reach the phone: plain SMS drops it,
    so it goes as Unicode when the gateway's flag is set, else as (at).
    WhatsApp (JSON) carries it as typed."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.company.write({'send_sms': True, 'send_whatsapp': True})
        params = cls.env['ir.config_parameter'].sudo()
        params.set_param('bn_sms_whatsapp.sms_api_key', 'test-key')
        params.set_param('bn_sms_whatsapp.sms_unicode_params', False)
        params.set_param('bn_sms_whatsapp.whatsapp_token', 'test-token')
        params.set_param('bn_sms_whatsapp.whatsapp_from', '923001234567')
        cls.params = params

    def _send_sms(self, message):
        response = MagicMock(status_code=200, text='OK')
        with patch('requests.get', return_value=response) as get:
            self.assertTrue(self.env['sms.service'].send_sms('03001234567', message))
        return get.call_args.kwargs['params']

    def test_sms_without_unicode_flag_writes_at(self):
        sent = self._send_sms('Email: ali@swit.org\nPassword: Ab@12')
        self.assertEqual(sent['msg'], 'Email: ali(at)swit.org\nPassword: Ab(at)12')
        self.assertNotIn('@', sent['msg'])
        self.assertEqual(set(sent), {'apikey', 'msg', 'mobileno'})

    def test_sms_with_unicode_flag_keeps_at(self):
        self.params.set_param('bn_sms_whatsapp.sms_unicode_params', '&type=unicode&lang=ur')
        sent = self._send_sms('Email: ali@swit.org')
        self.assertEqual(sent['msg'], 'Email: ali@swit.org')
        self.assertEqual(sent['type'], 'unicode')
        self.assertEqual(sent['lang'], 'ur')

    def test_unicode_params_must_be_name_value(self):
        """'@' is no Unicode flag: Settings refuse it; set under System Parameters it is
        logged and ignored, the @ still goes as (at)"""
        self.params.set_param('bn_sms_whatsapp.sms_unicode_params', '@')
        with self.assertLogs('odoo.addons.bn_sms_whatsapp.models.sms_service', 'WARNING') as logs:
            sent = self._send_sms('Email: ali@swit.org')
        self.assertEqual(sent['msg'], 'Email: ali(at)swit.org')
        self.assertIn('not name=value', logs.output[0])
        Settings = self.env['res.config.settings']
        with self.assertRaises(ValidationError) as raised:
            Settings.create({'bn_sms_unicode_params': '@'})
        self.assertIn('name=value', str(raised.exception))
        Settings.create({'bn_sms_unicode_params': 'type=unicode'})
        Settings.create({'bn_sms_unicode_params': ''})

    def test_sms_without_at_unchanged(self):
        self.params.set_param('bn_sms_whatsapp.sms_unicode_params', 'type=unicode')
        sent = self._send_sms('Thank you for your donation of Rs. 500')
        self.assertEqual(sent['msg'], 'Thank you for your donation of Rs. 500')
        self.assertNotIn('type', sent, 'a message without @ keeps plain SMS (160 characters a part)')

    def test_whatsapp_keeps_at(self):
        response = MagicMock(ok=True, status_code=200)
        response.json.return_value = {'success': True}
        with patch('requests.post', return_value=response) as post:
            self.env['whatsapp.service'].send_text_template(
                '03001234567', 'login_tpl', 'ns', ['Ali', 'https://portal', 'ali@swit.org', 'Ab@12'])
        payload = post.call_args.kwargs['json']
        texts = [p['text'] for p in payload['body']['parameters']]
        self.assertEqual(texts, ['Ali', 'https://portal', 'ali@swit.org', 'Ab@12'])
        self.assertEqual(payload['toNumber'], '923001234567')
