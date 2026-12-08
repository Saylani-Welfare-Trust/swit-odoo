import base64
import logging
import threading

from odoo import SUPERUSER_ID, _, api, models

_logger = logging.getLogger(__name__)


class DonorNotifier(models.AbstractModel):
    """Donation receipt to the donor, used by every donation flow (POS order,
    direct deposit, imported / online donation, donation in kind ...).

    WhatsApp comes first: the PDF receipt on the donor's WhatsApp number.
    SMS is the fallback, only when the donor has no WhatsApp number or the
    WhatsApp message could not be sent, so a donor gets one message, not two.
    The SMS carries the receipt link when the receipt could be generated.
    Each attempt is logged on the donation's chatter."""
    _name = 'donor.notifier'
    _description = 'Donation receipt: WhatsApp first, SMS fallback'

    @api.model
    def _receipt_url(self, record, report_name, filename):
        """Render ``report_name`` for ``record`` (one receipt for all of them when
        several records make one donation), attach it to the first one and return
        a link with an access token (the attachment itself is not public)."""
        pdf_data, _type = self.env['ir.actions.report'].sudo()._render_qweb_pdf(report_name, record.ids)
        record = record[:1]
        if not pdf_data or not pdf_data.startswith(b'%PDF'):
            raise Exception("Invalid PDF generated")
        if getattr(threading.current_thread(), 'testing', False):
            attachment = self._attach_receipt(self.env, record, filename, pdf_data)
        else:
            # WhatsApp downloads the PDF from the link straight away, before this
            # request commits: the attachment is saved in its own transaction so
            # the link already works when the provider opens it.
            with self.env.registry.cursor() as cr:
                attachment = self._attach_receipt(api.Environment(cr, SUPERUSER_ID, {}), record, filename, pdf_data)
        # Earlier copies of this receipt are removed here, in this request's own
        # transaction (removing them in the other one could wait on this one).
        self.env['ir.attachment'].sudo().search([
            ('res_model', '=', record._name), ('res_id', '=', record.id),
            ('name', '=', filename), ('id', '!=', attachment['id']),
        ]).unlink()
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
        return f"{base_url}/web/content/{attachment['id']}?access_token={attachment['access_token']}&download=true"

    @api.model
    def _attach_receipt(self, env, record, filename, pdf_data):
        attachment = env['ir.attachment'].sudo().create({
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(pdf_data),
            'res_model': record._name,
            'res_id': record.id,
            'mimetype': 'application/pdf',
        })
        attachment.generate_access_token()
        return {'id': attachment.id, 'access_token': attachment.access_token}

    @api.model
    def _send(self, record, partner, sms_message, report_name=None, filename=None):
        """Send the receipt of ``record`` to ``partner``.

        ``sms_message`` is a callable taking the receipt link (or None) and
        returning the SMS text. Returns {'status', 'channel', 'message'}:
        status 'success' (sent by the expected channel), 'warning' (sent by
        SMS because WhatsApp failed), 'skipped' (not sent: the channels it
        needed are switched off in Settings) or 'error' (nothing sent)."""
        if not partner:
            return self._log(record, 'error', None, _('Donation receipt not sent: no donor.'))
        # Settings > SMS & WhatsApp: a channel switched off is not used ('skipped': not a failure)
        company = record[:1].company_id if 'company_id' in record._fields and record[:1].company_id \
            else self.env.company
        self = self.with_company(company)
        whatsapp_on, sms_on = company.send_whatsapp, company.send_sms
        if not whatsapp_on and not sms_on:
            return dict(self._log(record, 'skipped', None,
                                  _('Donation receipt not sent: WhatsApp and SMS are switched off in Settings.')),
                        switched_off=True)
        label = ', '.join(name or str(rec.id) for rec, name in zip(record, record.mapped('display_name')))
        filename = filename or 'Receipt_%s.pdf' % (record[:1].display_name or record[:1].id).replace('/', '_')
        url, url_error = None, None

        def receipt():
            nonlocal url, url_error
            if url is None and url_error is None and report_name:
                try:
                    url = self._receipt_url(record, report_name, filename)
                except Exception as e:  # noqa: BLE001 - the message still goes out by SMS
                    url_error = str(e)
                    _logger.error('%s: receipt PDF failed: %s', label, url_error)
            return url

        whatsapp_number = partner.whatsapp if 'whatsapp' in partner._fields else False
        whatsapp = whatsapp_number if whatsapp_on else False
        whatsapp_error = None
        if whatsapp:
            try:
                link = receipt()
                if not link:
                    raise Exception(url_error or 'no receipt to send')
                self.env['whatsapp.service'].send_template_message(whatsapp, link, filename)
                return self._log(record, 'success', 'whatsapp',
                                 _('Donation receipt sent by WhatsApp to %s.', whatsapp))
            except Exception as e:  # noqa: BLE001 - fall back to SMS
                whatsapp_error = str(e)
                _logger.error('%s: WhatsApp failed: %s', label, whatsapp_error)

        if not sms_on:
            if whatsapp_error:
                return self._log(record, 'error', None, _('Donation receipt not sent. WhatsApp failed: %s '
                                                          '(SMS is switched off in Settings).', whatsapp_error))
            return dict(self._log(record, 'skipped', None, _('Donation receipt not sent: the donor has no WhatsApp '
                                                             'number and SMS is switched off in Settings.')),
                        switched_off=True)
        mobile = partner.mobile or partner.phone or whatsapp_number
        if not mobile:
            return self._log(record, 'error', None,
                             _('Donation receipt not sent: the donor has no WhatsApp or mobile number.'))
        try:
            reply = self.env['sms.service'].send_sms(mobile, sms_message(receipt()))
        except Exception as e:  # noqa: BLE001
            _logger.error('%s: SMS failed: %s', label, e)
            reason = _('WhatsApp failed: %s. ', whatsapp_error) if whatsapp else ''
            return self._log(record, 'error', None,
                             _('Donation receipt not sent. %sSMS failed: %s', reason, e))
        # the gateway's own answer: it can refuse a message and still answer "OK" over HTTP
        gateway = _(' SMS gateway replied: %s', reply) if isinstance(reply, str) and reply else ''
        if whatsapp:
            return self._log(record, 'warning', 'sms',
                             _('Donation receipt sent by SMS to %s (WhatsApp failed: %s).', mobile, whatsapp_error)
                             + gateway)
        why = _('WhatsApp is switched off in Settings') if whatsapp_number and not whatsapp_on \
            else _('no WhatsApp number')
        return self._log(record, 'success', 'sms',
                         _('Donation receipt sent by SMS to %s (%s).', mobile, why) + gateway)

    # ---------- receipt message values ----------
    @api.model
    def _fmt_amount(self, amount, currency=None):
        """Rs. 1,000 (no trailing .0); paisa shown only when there are any."""
        currency = currency or self.env.company.currency_id
        amount = currency.round(amount or 0.0)
        text = '{:,.0f}'.format(amount) if float(amount).is_integer() else '{:,.2f}'.format(amount)
        # always "Rs. 1,000" in a message, whatever side the currency prints its symbol
        return f"{currency.symbol or currency.name or ''} {text}".strip()

    @api.model
    def _fmt_qty(self, quantity):
        """2 instead of 2.0, 1.5 stays 1.5"""
        quantity = float(quantity or 0.0)
        return '{:,.0f}'.format(quantity) if quantity.is_integer() else ('%.3f' % quantity).rstrip('0').rstrip('.')

    @api.model
    def _receipt_message(self, record, kind, **values):
        """Receipt SMS of ``record`` from the company's template (Settings > SMS & WhatsApp)."""
        record = record[:1]
        company = record.company_id if 'company_id' in record._fields and record.company_id else self.env.company
        if 'date' not in values:
            date = record['date'] if 'date' in record._fields else False
            values['date'] = date.strftime('%d-%m-%Y') if hasattr(date, 'strftime') else (date or '')
        return company._receipt_sms(kind, values)

    @api.model
    @api.model
    def _requeue_held_receipts(self, companies):
        """SMS or WhatsApp was switched back on for ``companies``: the receipts
        held while it was off are queued again. Extended by the modules that
        keep a receipt status."""
        orders = self.env['pos.order'].sudo().search([
            ('donor_receipt_state', '=', 'off'), ('company_id', 'in', companies.ids)])
        if orders:
            orders.write({'donor_receipt_state': 'resend'})
            self.env.ref('bn_sms_whatsapp.cron_send_missing_donor_receipts')._trigger()
        # imported / online donations (bn_import_donation): 'skipped' is "Not Sent (switched off)"
        if 'donation' in self.env and 'notification_state' in self.env['donation']._fields:
            Donation = self.env['donation'].sudo()
            domain = [('notification_state', '=', 'skipped')]
            if 'company_id' in Donation._fields:
                domain.append(('company_id', 'in', companies.ids))
            held = Donation.search(domain)
            if held:
                held.write({'notification_state': 'pending', 'notification_result': False})
                cron = self.env.ref('bn_import_donation.send_donation_notification_cron', raise_if_not_found=False)
                if cron:
                    cron._trigger()
        return True

    def _log(self, record, status, channel, message):
        for rec in record:
            if not hasattr(rec, 'message_post'):
                continue
            try:
                with self.env.cr.savepoint():
                    rec.sudo().message_post(body=message)
            except Exception as e:  # noqa: BLE001 - logging must not stop the flow
                _logger.warning('%s: could not log the receipt message: %s', rec.display_name, e)
        return {'status': status, 'channel': channel, 'message': message}
