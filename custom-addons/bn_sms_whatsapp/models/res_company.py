from odoo import _, fields, models


class MessagingSwitchedOff(Exception):
    """The channel is switched off in Settings: nothing is sent (not a failure)."""


class ResCompany(models.Model):
    _inherit = 'res.company'

    send_sms = fields.Boolean('Send SMS', default=True,
                              help="Off: the system sends no SMS (donation receipts, portal logins ...).")
    send_whatsapp = fields.Boolean('Send WhatsApp', default=True,
                                   help="Off: the system sends no WhatsApp message (donation receipts, "
                                        "profile forms, portal logins ...).")

    def _check_messaging(self, channel):
        """Raise MessagingSwitchedOff unless ``channel`` ('sms' / 'whatsapp') is on."""
        company = self[:1] or self.env.company
        if channel == 'sms' and not company.send_sms:
            raise MessagingSwitchedOff(_("Sending SMS is switched off in Settings."))
        if channel == 'whatsapp' and not company.send_whatsapp:
            raise MessagingSwitchedOff(_("Sending WhatsApp is switched off in Settings."))
