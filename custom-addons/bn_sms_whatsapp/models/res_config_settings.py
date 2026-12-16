from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

PREFIX = 'bn_sms_whatsapp.'


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    send_sms = fields.Boolean(related='company_id.send_sms', readonly=False)
    send_whatsapp = fields.Boolean(related='company_id.send_whatsapp', readonly=False)
    pos_receipt_sms = fields.Text(related='company_id.pos_receipt_sms', readonly=False)
    donation_receipt_sms = fields.Text(related='company_id.donation_receipt_sms', readonly=False)
    # gateway connection (were only under Technical > System Parameters)
    bn_sms_url = fields.Char('SMS Gateway URL', config_parameter=PREFIX + 'sms_url')
    bn_sms_api_key = fields.Char('SMS API Key', config_parameter=PREFIX + 'sms_api_key')
    bn_sms_unicode_params = fields.Char('SMS Unicode Parameters', config_parameter=PREFIX + 'sms_unicode_params')
    bn_whatsapp_url = fields.Char('WhatsApp API URL', config_parameter=PREFIX + 'whatsapp_url')
    bn_whatsapp_token = fields.Char('WhatsApp API Token', config_parameter=PREFIX + 'whatsapp_token')
    bn_whatsapp_from = fields.Char('WhatsApp Sender Number', config_parameter=PREFIX + 'whatsapp_from')
    bn_whatsapp_template = fields.Char('Receipt Template', config_parameter=PREFIX + 'whatsapp_template')
    bn_whatsapp_namespace = fields.Char('Template Namespace', config_parameter=PREFIX + 'whatsapp_namespace')

    @api.constrains('bn_sms_unicode_params')
    def _check_sms_unicode_params(self):
        # read the way sms.service reads it: a value it cannot use would be ignored without a word
        for settings in self:
            value = settings.bn_sms_unicode_params
            if value and value.strip() and not self.env['sms.service']._parse_unicode_params(value):
                raise ValidationError(_(
                    "SMS Unicode Parameters is the gateway's Unicode flag written as name=value, "
                    "e.g. type=unicode (ask Telecard for it). Not the @ itself: once the flag is set, "
                    "an @ in the message arrives as typed."))
