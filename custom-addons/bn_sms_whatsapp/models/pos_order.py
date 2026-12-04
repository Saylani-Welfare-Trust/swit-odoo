from datetime import timedelta
import logging

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

class PosOrder(models.Model):
    _inherit = 'pos.order'

    donor_receipt_state = fields.Selection(
        [('sent', 'Sent'), ('failed', 'Failed'), ('skipped', 'Not Needed'),
         ('off', 'Held (switched off)'), ('resend', 'To Send (switched on again)')],
        string='Donor Receipt (WhatsApp / SMS)', copy=False, index='btree_not_null', readonly=True)
    donor_receipt_result = fields.Char('Donor Receipt Result', copy=False, readonly=True)

    @api.model  
    def sms_or_whatsapp_send_receipt(self, order_id):
        _logger.info('WHATSAPP: whatsapp_send_receipt called')
        return self.send_whatsapp_after_payment(order_id)

    def send_whatsapp_after_payment(self, order_id):
        """Donation receipt to the donor: WhatsApp first, SMS fallback
        (donor.notifier)."""
        if isinstance(order_id, list):
            order_id = order_id[0] if order_id else None
        order = self.browse(int(order_id)).exists() if order_id else None
        if not order:
            return {'status': 'error', 'message': 'Order not found'}
        if not order.partner_id:
            return {'status': 'error', 'message': 'No customer selected'}
        if order.donor_receipt_state == 'sent':
            return {'status': 'skipped', 'message': 'The donor receipt was already sent'}

        Notifier = self.env['donor.notifier']
        text = Notifier._receipt_message(
            order, 'pos',
            donor=order.partner_id.name,
            amount=Notifier._fmt_amount(order.amount_total, order.currency_id),
            reference=order._receipt_dn_number(),
            date=order.date_order and order._dn_datetime()[:10])

        def sms_message(link):
            return text + (f"\n\nReceipt: {link}" if link else '')

        result = self.env['donor.notifier']._send(
            order, order.partner_id, sms_message,
            report_name='bn_pos_order.pos_whatsapp_donation_receipt_template',
            filename=f"Receipt_{order.name.replace('/', '_')}.pdf")
        state = 'off' if result.get('switched_off') else \
            {'error': 'failed', 'skipped': 'skipped'}.get(result['status'], 'sent')
        order.sudo().write({
            'donor_receipt_state': state,
            'donor_receipt_result': result['message'],
        })
        return result

    def _receipt_dn_number(self):
        """DN # as printed on the receipt; the order reference until it has its number."""
        self.ensure_one()
        return self._dn_number() if self.pos_order_seq else (self.name or '')

    @api.model
    def _cron_send_missing_donor_receipts(self, limit=50):
        """Safety net: the POS screen asks for the receipt a few seconds after
        payment. When that call never arrived (screen closed, offline ...),
        the receipt of a paid donation still goes out from here. Orders the
        POS holds back (cheque not cleared yet) answer 'skipped' and are not
        asked again."""
        now = fields.Datetime.now()
        orders = self.search([
            ('partner_id', '!=', False),
            ('amount_total', '>', 0),
            ('state', 'in', ('paid', 'done', 'invoiced')),
            '|',
            # held while SMS / WhatsApp was off, queued again when switched on
            ('donor_receipt_state', '=', 'resend'),
            '&', '&', ('donor_receipt_state', '=', False),
            ('create_date', '<', now - timedelta(minutes=10)),
            ('create_date', '>', now - timedelta(days=2)),
        ], order='id', limit=limit)
        for order in orders:
            try:
                with self.env.cr.savepoint():
                    result = order.sms_or_whatsapp_send_receipt(order.id)
                    if result.get('status') == 'skipped' and order.donor_receipt_state in (False, 'resend'):
                        order.write({'donor_receipt_state': 'skipped',
                                     'donor_receipt_result': result.get('message')})
                self.env.cr.commit()
            except Exception as e:  # noqa: BLE001 - next order
                _logger.error('POS order %s: donor receipt failed: %s', order.name, e)
        if len(orders) == limit:
            self.env.ref('bn_sms_whatsapp.cron_send_missing_donor_receipts')._trigger()
