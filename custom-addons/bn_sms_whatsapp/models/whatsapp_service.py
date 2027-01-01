import requests
import logging
from odoo import models

_logger = logging.getLogger(__name__)

# System parameters (Settings > Technical > System Parameters)
PARAM_PREFIX = 'bn_sms_whatsapp.'
WHATSAPP_DEFAULTS = {
    'whatsapp_url': 'https://wabsp.intelliconapp.com/v3/whatsApp/sendTemplateMessage',
    'whatsapp_template': 'oddo_receipt',
    'whatsapp_namespace': 'e8ae951d_c2e0_4b3a_b304_a4f7c4893315',
}


class WhatsAppService(models.Model):
    _name = 'whatsapp.service'
    _description = 'WhatsApp Service'

    def _get_param(self, key, required=True):
        value = self.env['ir.config_parameter'].sudo().get_param(PARAM_PREFIX + key) or WHATSAPP_DEFAULTS.get(key)
        if required and not value:
            raise Exception("System parameter %s%s is not set." % (PARAM_PREFIX, key))
        return value
    
    def format_number(self, mobile):
        mobile = ''.join(filter(str.isdigit, str(mobile)))

        if mobile.startswith('0'):
            mobile = mobile[1:]
        if mobile.startswith('92'):
            mobile = mobile[2:]

        return '92' + mobile

    def _post_template(self, payload):
        # Settings > SMS & WhatsApp > Send WhatsApp off: nothing goes out
        self.env.company._check_messaging('whatsapp')
        # the API token and sender number are credentials: kept out of the code
        token = self._get_param('whatsapp_token')
        sender = self._get_param('whatsapp_from')
        payload = dict(payload, **{"from": sender, "number": sender})

        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json"
        }
    
        response = requests.post(self._get_param('whatsapp_url'), headers=headers, json=payload, timeout=30)

        if not response.ok:
            _logger.error("WhatsApp API Error: %s", response.text)
            raise Exception(response.text)

        # The provider can answer HTTP 200 with a rejection in the body
        try:
            result = response.json()
        except ValueError:
            result = None
        if isinstance(result, dict):
            status = str(result.get("status") or "").lower()
            error = result.get("error")
            if result.get("success") is False or error or status in {"error", "failed", "failure", "rejected"}:
                message = result.get("message") or error or result
                _logger.error("WhatsApp provider rejected the message: %s", message)
                raise Exception(str(message))

        _logger.info("WhatsApp provider accepted the message (HTTP %s)", response.status_code)
        return True

    def send_template_message(self, mobile, document_link, filename):
        formatted_mobile = self.format_number(mobile)

        payload = {
            "toNumber": formatted_mobile,
            "messageType": "template",
            "name": self._get_param('whatsapp_template'),
            "language": "en",
            "namespace": self._get_param('whatsapp_namespace'),
            "header": {
                "parameters": [
                    {
                        "type": "document",
                        "document": {
                            "link": document_link,
                            "fileName": filename
                        }
                    }
                ]
            }
        }

        _logger.info("Sending WhatsApp to: %s", formatted_mobile)

        return self._post_template(payload)

    def send_document_template(self, mobile, template_name, namespace, document_link, filename, language='en'):
        """Send an approved template with a Document header and a fixed body (no placeholders)"""
        formatted_mobile = self.format_number(mobile)

        payload = {
            "toNumber": formatted_mobile,
            "messageType": "template",
            "name": template_name,
            "language": language or "en",
            "namespace": namespace or self._get_param('whatsapp_namespace'),
            "header": {
                "parameters": [
                    {
                        "type": "document",
                        "document": {
                            "link": document_link,
                            "fileName": filename
                        }
                    }
                ]
            }
        }

        # the link is not logged, its access token opens the document
        _logger.info("Sending WhatsApp template %s to: %s", template_name, formatted_mobile)

        return self._post_template(payload)

    def send_text_template(self, mobile, template_name, namespace, body_parameters, language='en'):
        """Send an approved template whose body has {{1}}, {{2}}, ... text placeholders"""
        formatted_mobile = self.format_number(mobile)

        payload = {
            "toNumber": formatted_mobile,
            "messageType": "template",
            "name": template_name,
            "language": language or "en",
            "namespace": namespace,
            "body": {
                "parameters": [
                    {"type": "text", "text": str(value or '')}
                    for value in body_parameters
                ]
            }
        }

        # parameters are not logged, they may hold credentials
        _logger.info("Sending WhatsApp template %s to: %s", template_name, formatted_mobile)

        return self._post_template(payload)
