import logging

from odoo import _, fields, models

_logger = logging.getLogger(__name__)

# Receipt messages (Settings > SMS & WhatsApp > Receipt Messages); {placeholders}
# are filled per donation, the receipt link is added at the end when there is one
DEFAULT_POS_RECEIPT_SMS = (
    "Thank you for your donation of {amount} to Saylani Welfare Trust. DN # {reference}. "
    "Your generosity will make an immediate difference in the lives of needy families.")
DEFAULT_DONATION_RECEIPT_SMS = (
    "Dear {donor},\n\nThank you for your donation!\n\nReference: {reference}\n{details}\n\n"
    "May Allah bless you!\n\n- SWIT")
RECEIPT_PLACEHOLDERS = "{donor} {amount} {reference} {items} {details} {date} {company}"


class _KeepUnknown(dict):
    """An unknown {placeholder} stays as typed instead of failing the message."""
    def __missing__(self, key):
        return '{%s}' % key


class MessagingSwitchedOff(Exception):
    """The channel is switched off in Settings: nothing is sent (not a failure)."""


class ResCompany(models.Model):
    _inherit = 'res.company'

    send_sms = fields.Boolean('Send SMS', default=True,
                              help="Off: the system sends no SMS (donation receipts, portal logins ...).")
    send_whatsapp = fields.Boolean('Send WhatsApp', default=True,
                                   help="Off: the system sends no WhatsApp message (donation receipts, "
                                        "profile forms, portal logins ...).")

    pos_receipt_sms = fields.Text(
        'POS Receipt Message', default=DEFAULT_POS_RECEIPT_SMS, translate=False,
        help="SMS to the donor of a POS donation. Placeholders: " + RECEIPT_PLACEHOLDERS)
    donation_receipt_sms = fields.Text(
        'Donation Receipt Message', default=DEFAULT_DONATION_RECEIPT_SMS, translate=False,
        help="SMS of Direct Deposit, Donation in Kind and imported / online donations. "
             "Placeholders: " + RECEIPT_PLACEHOLDERS)

    def _receipt_sms(self, kind, values):
        """The receipt message of ``kind`` ('pos' / 'donation') filled with ``values``;
        a template that cannot be filled falls back to the default one."""
        company = self[:1] or self.env.company
        default = DEFAULT_POS_RECEIPT_SMS if kind == 'pos' else DEFAULT_DONATION_RECEIPT_SMS
        template = (company.pos_receipt_sms if kind == 'pos' else company.donation_receipt_sms) or default
        values = _KeepUnknown({key: '' if value in (None, False) else str(value) for key, value in values.items()})
        values.setdefault('company', company.name or '')
        try:
            text = template.format_map(values)
        except (ValueError, IndexError, AttributeError, TypeError) as e:
            _logger.warning('Receipt message template of %s cannot be filled (%s): default used', company.name, e)
            text = default.format_map(values)
        # an empty {details} / {items} leaves no blank lines behind
        while '\n\n\n' in text:
            text = text.replace('\n\n\n', '\n\n')
        return text.strip()

    def write(self, vals):
        switching_on = self.browse()
        if vals.get('send_sms') or vals.get('send_whatsapp'):
            switching_on = self.filtered(lambda c: (vals.get('send_sms') and not c.send_sms)
                                         or (vals.get('send_whatsapp') and not c.send_whatsapp))
        res = super().write(vals)
        if switching_on:
            self.env['donor.notifier'].sudo()._requeue_held_receipts(switching_on)
        return res

    def _check_messaging(self, channel):
        """Raise MessagingSwitchedOff unless ``channel`` ('sms' / 'whatsapp') is on."""
        company = self[:1] or self.env.company
        if channel == 'sms' and not company.send_sms:
            raise MessagingSwitchedOff(_("Sending SMS is switched off in Settings."))
        if channel == 'whatsapp' and not company.send_whatsapp:
            raise MessagingSwitchedOff(_("Sending WhatsApp is switched off in Settings."))
