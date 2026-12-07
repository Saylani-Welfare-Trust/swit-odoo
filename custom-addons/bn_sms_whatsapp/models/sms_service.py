import logging
import re
from urllib.parse import parse_qsl

import requests
from odoo import _, models

_logger = logging.getLogger(__name__)

SMS_URL = "https://bsms.telecard.com.pk/SMSportal/Customer/apikey.aspx"
# The gateway answers HTTP 200 even when it refuses the message: its reply text says why
GATEWAY_REFUSAL = re.compile(r'error|invalid|fail|insufficient|denied|unauthori|expired|blocked|incorrect|not allowed',
                             re.IGNORECASE)


class SmsService(models.Model):
    _name = 'sms.service'
    _description = 'SMS Service'

    @staticmethod
    def format_number(mobile):
        """923001234567: profiles keep 10 digits (3001234567), others may have 03... or +92..."""
        digits = re.sub(r'\D', '', str(mobile or ''))
        if digits.startswith('0092'):
            digits = digits[4:]
        elif digits.startswith('92') and len(digits) == 12:
            digits = digits[2:]
        elif digits.startswith('0'):
            digits = digits[1:]
        return '92' + digits

    def send_sms(self, mobile, message):
        # Settings > SMS & WhatsApp > Send SMS off: nothing goes out
        self.env.company._check_messaging('sms')
        # System parameter: the API key is a credential, kept out of the code
        params_model = self.env['ir.config_parameter'].sudo()
        api_key = params_model.get_param('bn_sms_whatsapp.sms_api_key')
        if not api_key:
            raise Exception("System parameter bn_sms_whatsapp.sms_api_key is not set.")

        params = {
            "apikey": api_key,
            "msg": message,
            "mobileno": self.format_number(mobile),
        }
        # In plain SMS encoding @ is a zero byte, which networks / phones show as a blank space.
        # Sent as Unicode it arrives: the gateway's Unicode flag (e.g. type=unicode) goes in this
        # system parameter, only messages with an @ use it (Unicode parts hold 70 characters, not 160)
        unicode_params = params_model.get_param('bn_sms_whatsapp.sms_unicode_params')
        if unicode_params and '@' in message:
            params.update(parse_qsl(unicode_params.strip().lstrip('?&')))

        response = requests.get(params_model.get_param('bn_sms_whatsapp.sms_url') or SMS_URL, params=params, timeout=30)

        reply = (response.text or '').strip()
        # the message is not logged, it may hold a password
        _logger.info("SMS gateway reply for %s (HTTP %s): %s", params['mobileno'], response.status_code, reply[:300])
        if response.status_code != 200:
            raise Exception(reply or 'HTTP %s' % response.status_code)
        if GATEWAY_REFUSAL.search(reply):
            raise Exception(_("SMS gateway refused the message: %s") % reply[:300])

        return True
