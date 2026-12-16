import logging
from urllib.parse import parse_qsl

import requests
from odoo import api, models

_logger = logging.getLogger(__name__)

SMS_URL = "https://bsms.telecard.com.pk/SMSportal/Customer/apikey.aspx"
# How an @ is written when the gateway has no Unicode flag set (see _sms_text)
AT_FALLBACK = "(at)"


class SmsService(models.Model):
    _name = 'sms.service'
    _description = 'SMS Service'

    @api.model
    def _parse_unicode_params(self, value):
        """'type=unicode&lang=ur' (a leading ? or & is fine) as a dict; {} when it holds no name=value"""
        return dict(parse_qsl((value or '').strip().lstrip('?&')))

    def _unicode_params(self):
        """The gateway's Unicode flag (Settings > SMS & WhatsApp > SMS Unicode Parameters), as a dict."""
        value = self.env['ir.config_parameter'].sudo().get_param('bn_sms_whatsapp.sms_unicode_params') or ''
        params = self._parse_unicode_params(value)
        if value.strip() and not params:
            # set under Technical > System Parameters, which skips the Settings check
            _logger.warning("SMS Unicode Parameters %r is not name=value (e.g. type=unicode): ignored, "
                            "an @ is sent as %s", value, AT_FALLBACK)
        return params

    def _sms_text(self, message):
        """(text to send, extra gateway parameters) for ``message``.

        In plain SMS encoding (GSM 7-bit) @ is the zero byte: the gateway / network
        drops it, so "ali@swit.org" reaches the phone as "ali swit.org". With the
        gateway's Unicode flag set the message goes as Unicode and the @ arrives.
        Without it the @ is written as (at), so an e-mail or login still reads right."""
        message = message or ''
        if '@' not in message:
            return message, {}
        unicode_params = self._unicode_params()
        if unicode_params:
            return message, unicode_params
        _logger.info("SMS has an @ and no SMS Unicode Parameters are set: @ sent as %s", AT_FALLBACK)
        return message.replace('@', AT_FALLBACK), {}

    def send_sms(self, mobile, message):
        # Settings > SMS & WhatsApp > Send SMS off: nothing goes out
        self.env.company._check_messaging('sms')
        # System parameter: the API key is a credential, kept out of the code
        params_model = self.env['ir.config_parameter'].sudo()
        api_key = params_model.get_param('bn_sms_whatsapp.sms_api_key')
        if not api_key:
            raise Exception("System parameter bn_sms_whatsapp.sms_api_key is not set.")

        text, extra = self._sms_text(message)
        params = {
            "apikey": api_key,
            "msg": text,
            "mobileno": mobile
        }
        params.update(extra)

        response = requests.get(params_model.get_param('bn_sms_whatsapp.sms_url') or SMS_URL, params=params, timeout=30)

        if response.status_code != 200:
            raise Exception(response.text)

        return True
