import logging

from odoo import _, api, models

_logger = logging.getLogger(__name__)


class PosOrder(models.Model):
    _inherit = 'pos.order'

    @api.model
    def _pos_process_products(self):
        """Donation Home Service charges: added by its POS Action (extra_data['dhs'])."""
        res = super()._pos_process_products()
        res['donation_home_service_product'] = ('dhs',)
        return res

    @api.model
    def _bn_program_audit_sources(self):
        charge = self._bn_setting_products('donation_home_service_product')
        return super()._bn_program_audit_sources() + [(
            _('Donation Home Service'), 'donation.home.service',
            lambda record: charge | record.donation_home_service_line_ids.product_id)]

    def _bn_reverse_programs(self, reason):
        """Its cheque cancelled before deposit: the Home Service it paid is
        back to Gate In, to be paid again."""
        res = super()._bn_reverse_programs(reason)
        Service = self.env['donation.home.service'].sudo()
        for order in self.sudo():
            domain = [('pos_order_id', '=', order.id)]
            if order.source_document:
                domain = ['|', ('name', '=', order.source_document)] + domain
            Service.search(domain + [('state', '=', 'paid')])._bn_undo_pos_payment(order, reason)
        return res

    def _pos_documents(self, extra_data):
        res = super()._pos_documents(extra_data)
        dhs_id = (extra_data.get('dhs') or {}).get('dhs_id')
        return res + [self.env['donation.home.service'].browse(dhs_id).exists() if dhs_id else self.env['donation.home.service']]

    @api.model
    def _process_order(self, order, draft, existing_order):
        """A Home Service settled at the POS is marked Paid once its order is
        saved (also an order paid offline and sent later)."""
        order_id = super()._process_order(order, draft, existing_order)
        dhs_data = ((order.get('data') or {}).get('extra_data') or {}).get('dhs')
        pos_order = self.browse(order_id)
        if dhs_data and not draft and pos_order.state in ('paid', 'done', 'invoiced'):
            try:
                with self.env.cr.savepoint():
                    pos_order.sudo()._bn_dhs_apply_payment(dhs_data)
            except Exception:
                # the money is taken (also offline): the order is kept, the Home Service is told
                _logger.exception("POS order %s: Donation Home Service payment not applied", pos_order.name)
                record = self._bn_dhs_record(dhs_data)
                if record:
                    record.message_post(body=_(
                        'POS order %(order)s (%(amount)s) was paid for this Home Service but could not be '
                        'applied to it. Apply it by hand.', order=pos_order.name, amount=pos_order.amount_total))
        return order_id

    @api.model
    def _bn_dhs_record(self, dhs_data):
        DHS = self.env['donation.home.service'].sudo()
        record = DHS.browse(dhs_data.get('dhs_id') or []).exists()
        if not record and dhs_data.get('record_number'):
            record = DHS.search([('name', '=', dhs_data['record_number'])], limit=1)
        return record

    def _bn_dhs_lines_check(self, record):
        """The Home Service's lines are on the order, with its service charges
        exactly (the donation lines are as the donor gives them)."""
        charge = self._bn_setting_products('donation_home_service_product')
        lines = self._bn_program_lines('dhs', charge | record.donation_home_service_line_ids.product_id)
        if not record.service_charges:
            return self._bn_program_check(record, 'dhs', label=_('Donation Home Service'), lines=lines)
        return self._bn_program_check(record, 'dhs', record.service_charges, label=_('Service Charges'),
                                      lines=lines.filtered(lambda line: line.product_id in charge))

    def _bn_dhs_apply_payment(self, dhs_data):
        self.ensure_one()
        record = self._bn_dhs_record(dhs_data)
        if not record:
            raise ValueError('Donation Home Service %s not found' % dhs_data.get('record_number'))
        if record.state == 'paid':
            # paid twice (two counters offline, or by Direct Deposit): keep the order, say so
            record.message_post(body=_(
                'POS order %(order)s (%(amount)s) was paid for this Home Service, which was already paid. '
                'Refund or adjust it.', order=self.name, amount=self.amount_total))
            return
        if record.state != 'gate_in':
            raise ValueError('Donation Home Service %s is %s, not Gate In' % (record.name, record.state))
        if not self._bn_dhs_lines_check(record):
            return
        record.state = 'paid'
        record.message_post(body=_('Paid at the POS: order %s.', self.name))
