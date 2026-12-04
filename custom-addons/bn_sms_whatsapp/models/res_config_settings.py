from odoo import fields, models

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
